import math
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services import news_cache
from app.services.news_collector import NewsCollectorService
from app.services.news_decay import (
    DEFAULT_HALF_LIFE_HOURS,
    DEFAULT_IMPORTANCE_SCORE,
    compute_article_effective_weight,
    compute_effective_weight,
    parse_article_timestamp,
)
from app.services.news_repository import NewsRepository

client = TestClient(app)
_UTC = timezone(timedelta(0))


@pytest.fixture
def hardened_repo(tmp_path, monkeypatch) -> NewsRepository:
    news_cache.clear()
    cache_dir = tmp_path / "hardened_cache"
    db_path = tmp_path / "hardened_news.db"
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", str(db_path))
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    repo = NewsRepository(str(db_path))
    repo.ensure_schema()
    yield repo
    news_cache.clear()


def test_repository_chunks_sqlite_in_clauses_past_variable_limit(
    hardened_repo: NewsRepository,
):
    articles = [
        {
            "title": f"Apple bulk article {i}",
            "url": f"https://example.com/bulk-{i}",
            "published_at": "2026-06-10T10:00:00Z",
        }
        for i in range(1205)
    ]
    inserted = hardened_repo.upsert_articles("AAPL", articles, fetched_at=1000.0)
    assert inserted == 1205

    all_hashes = [a["article_hash"] for a in hardened_repo.get_articles("AAPL", include_metadata=True)]
    found = hardened_repo.get_existing_hashes("AAPL", [*all_hashes, "nonexistent-hash"])
    assert len(found) == 1205
    assert "nonexistent-hash" not in found

    active_ids = [
        a["id"] for a in hardened_repo.list_active_articles(symbol="AAPL")
    ]
    archived = hardened_repo.archive_articles(active_ids, expires_at=2000.0)
    assert archived == 1205
    assert hardened_repo.list_active_articles(symbol="AAPL") == []


def test_repository_sanitizes_invalid_importance_metadata(hardened_repo: NewsRepository):
    hardened_repo.upsert_articles(
        "AAPL",
        [
            {
                "title": "Malformed metadata article",
                "url": "https://example.com/malformed-meta",
                "published_at": "2026-06-10T10:00:00Z",
                "importance_tier": "invalid-tier",
                "importance_score": float("nan"),
                "half_life_hours": -10.0,
            }
        ],
        fetched_at=1000.0,
    )

    stored = hardened_repo.get_articles("AAPL", include_metadata=True)
    assert len(stored) == 1
    assert stored[0]["importance_tier"] == "tactical"
    assert stored[0]["importance_score"] == DEFAULT_IMPORTANCE_SCORE
    assert stored[0]["half_life_hours"] == DEFAULT_HALF_LIFE_HOURS


@pytest.mark.parametrize(
    ("score", "half_life", "age"),
    [
        (float("nan"), 120.0, 10.0),
        (0.5, float("nan"), 10.0),
        (0.5, 120.0, float("inf")),
        (0.5, -5.0, 10.0),
        (float("inf"), 120.0, 10.0),
    ],
)
def test_compute_effective_weight_rejects_non_finite_or_non_positive_inputs(
    score: float, half_life: float, age: float
):
    with pytest.raises(ValueError):
        compute_effective_weight(score, half_life, age)


def test_decay_handles_malformed_fields_future_dates_and_timestamps():
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()

    assert parse_article_timestamp("20260610T120000") == pytest.approx(now)
    assert parse_article_timestamp("not-a-date", fallback_timestamp=123.0) == 123.0

    # Future timestamps clamp age to 0.0 instead of inflating weight past score.
    future_article = {
        "title": "Future article",
        "published_at": "2026-06-11T12:00:00Z",
        "importance_score": 0.8,
        "half_life_hours": 18.0,
    }
    assert compute_article_effective_weight(future_article, now=now) == pytest.approx(0.8)

    corrupt_article = {
        "title": "Corrupt numeric metadata",
        "published_at": "2026-06-10T12:00:00Z",
        "importance_score": "not-a-number",
        "half_life_hours": math.nan,
    }
    assert compute_article_effective_weight(corrupt_article, now=now) == pytest.approx(
        DEFAULT_IMPORTANCE_SCORE
    )


def test_news_cache_get_uses_explicit_now_for_deterministic_staleness(
    hardened_repo: NewsRepository, monkeypatch
):
    monkeypatch.setattr(news_cache, "_repository", hardened_repo)
    base_now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    article_iso = datetime(2026, 6, 10, 11, 0, tzinfo=_UTC).isoformat()

    hardened_repo.upsert_articles(
        "AAPL",
        [
            {
                "title": "Apple releases quarterly security update",
                "url": "https://example.com/aapl-sec",
                "published_at": article_iso,
                "importance_tier": "tactical",
                "importance_score": 0.6,
                "half_life_hours": 120.0,
            }
        ],
        fetched_at=base_now,
    )
    hardened_repo.update_sync_state(
        "AAPL",
        last_fetched_at=base_now,
        next_fetch_at=base_now + settings.NEWS_CACHE_TTL_SECONDS,
        last_status="ok",
    )

    articles_fresh, is_stale_fresh = news_cache.get("AAPL", now=base_now + 60.0)
    assert articles_fresh is not None
    assert len(articles_fresh) == 1
    assert is_stale_fresh is False

    articles_stale, is_stale_expired = news_cache.get(
        "AAPL", now=base_now + settings.NEWS_CACHE_TTL_SECONDS + 10.0
    )
    assert articles_stale is not None
    assert is_stale_expired is True


@pytest.mark.anyio
async def test_collector_truncates_oversized_provider_fields_without_validation_error(
    hardened_repo: NewsRepository,
):
    class OversizedProvider:
        name = "oversized_provider"

        async def fetch_news(self, symbol: str):
            return [
                {
                    "title": ("Apple innovation update " * 20).strip(),
                    "source": "Wire",
                    "url": "https://example.com/oversized",
                    "published_at": "2026-06-10T10:00:00Z" + ("x" * 50),
                    "description": "Apple detail " * 200,
                    "content": "Apple full text " * 1000,
                    "category": "Technology," * 30,
                    "relevance_score": 1.8,
                }
            ]

    collector = NewsCollectorService(
        repository=hardened_repo,
        providers_factory=lambda: [OversizedProvider()],
    )
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()

    outcome = await collector.sync_symbol("AAPL", now=now)
    assert outcome.status == "ok"
    assert outcome.new_articles_inserted == 1
    assert outcome.articles_classified == 1


@pytest.mark.anyio
async def test_collector_run_cycle_dedupes_symbols_clamps_batch_size_and_isolates_errors(
    hardened_repo: NewsRepository,
):
    synced: list[str] = []

    class FlakyCollector(NewsCollectorService):
        async def sync_symbol(self, symbol: str, *, now: float | None = None):
            synced.append(symbol)
            if symbol == "AAPL":
                raise RuntimeError("Unexpected per-symbol failure")
            return await super().sync_symbol(symbol, now=now)

    class EmptyProvider:
        name = "empty_provider"

        async def fetch_news(self, symbol: str):
            return []

    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    # Seed an old expired article to verify pruning still runs even after a symbol error.
    hardened_repo.upsert_articles(
        "NVDA",
        [
            {
                "title": "Why NVDA moved weeks ago",
                "url": "https://example.com/nvda-old-noise",
                "published_at": "2026-05-01T12:00:00Z",
                "importance_tier": "ephemeral",
                "importance_score": 0.25,
                "half_life_hours": 18.0,
            }
        ],
        fetched_at=now - 86400.0,
    )

    collector = FlakyCollector(
        repository=hardened_repo,
        providers_factory=lambda: [EmptyProvider()],
    )

    summary = await collector.run_cycle(
        symbols=["aapl", "AAPL", "msft"],
        batch_size=5,
        now=now,
    )
    assert synced == ["AAPL", "MSFT"]
    assert summary.symbols_processed == 2
    assert [o.status for o in summary.outcomes] == ["error", "ok"]
    assert summary.pruned_archived == 1

    # Negative batch_size is clamped safely to at least 1 instead of slicing [:-1].
    synced.clear()
    clamped = await collector.run_cycle(symbols=["MSFT", "NVDA"], batch_size=0, now=now)
    assert clamped.symbols_processed == 1
    assert synced == ["MSFT"]


def test_sync_endpoint_validates_limit_and_empty_symbol_list(
    hardened_repo: NewsRepository, monkeypatch
):
    collector = NewsCollectorService(
        repository=hardened_repo,
        providers_factory=list,
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.news_sync.get_news_collector",
        lambda: collector,
    )

    empty_resp = client.post("/api/v1/stocks/sync", json={"symbols": []})
    assert empty_resp.status_code == 200
    assert empty_resp.json()["symbols_processed"] == 0

    bad_limit = client.post("/api/v1/stocks/sync?limit=0")
    assert bad_limit.status_code == 422
