import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.agents.news_importance import NewsImportanceAgent
from app.api.v1.endpoints import news_sync
from app.core.config import settings
from app.jobs.sync_news import run_sync_job
from app.main import app
from app.services import news_cache
from app.services.news_collector import NewsCollectorService
from app.services.news_providers import NewsRateLimitError
from app.services.news_repository import NewsRepository

_UTC = timezone(timedelta(0))


class StubProvider:
    def __init__(self, name: str, articles_by_symbol: dict | None = None, error: Exception | None = None):
        self.name = name
        self.articles_by_symbol = articles_by_symbol or {}
        self.error = error
        self.calls: list[str] = []

    async def fetch_news(self, symbol: str):
        self.calls.append(symbol)
        if self.error is not None:
            raise self.error
        return list(self.articles_by_symbol.get(symbol, []))


class SpyImportanceLLM:
    def __init__(self):
        self.calls: list[str] = []

    async def generate_json(self, **kwargs):
        self.calls.append(kwargs["prompt"])
        return {
            "classifications": [
                {
                    "article_index": 1,
                    "importance_tier": "structural",
                    "importance_score": 0.9,
                    "reason": "Strategic corporate announcement.",
                },
                {
                    "article_index": 2,
                    "importance_tier": "tactical",
                    "importance_score": 0.6,
                    "reason": "Analyst commentary.",
                },
            ]
        }


@pytest.fixture
def collector_repo(tmp_path, monkeypatch) -> NewsRepository:
    news_cache.clear()
    cache_dir = tmp_path / "collector_cache"
    db_path = tmp_path / "collector.db"
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", str(db_path))
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    repo = NewsRepository(str(db_path))
    repo.ensure_schema()
    yield repo
    news_cache.clear()


@pytest.mark.anyio
async def test_collector_deduplicates_and_classifies_only_new_articles(
    collector_repo: NewsRepository,
):
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    today_iso = datetime(2026, 6, 10, 10, 0, tzinfo=_UTC).isoformat()

    article_1 = {
        "title": "Apple unveils new AI platform at WWDC",
        "source": "Reuters",
        "url": "https://example.com/apple-ai-wwdc",
        "published_at": today_iso,
        "description": "Apple announced system-wide AI features.",
        "content": "Apple announced system-wide AI features.",
        "relevance_score": 0.9,
    }
    irrelevant = {
        "title": "Unrelated copper mining update",
        "source": "Mining News",
        "url": "https://example.com/copper",
        "published_at": today_iso,
        "description": "Copper output rose.",
        "content": "Copper output rose.",
        "relevance_score": 0.01,
    }
    article_2 = {
        "title": "Morgan Stanley lifts Apple price target",
        "source": "CNBC",
        "url": "https://example.com/apple-target",
        "published_at": today_iso,
        "description": "Analyst sees iPhone upgrade cycle.",
        "content": "Analyst sees iPhone upgrade cycle.",
        "relevance_score": 0.85,
    }

    batch_state = {"items": [article_1, irrelevant]}

    def make_providers():
        return [StubProvider("primary", {"AAPL": batch_state["items"]})]

    spy_llm = SpyImportanceLLM()
    collector = NewsCollectorService(
        repository=collector_repo,
        providers_factory=make_providers,
        importance_agent=NewsImportanceAgent(llm_client=spy_llm),
    )

    first = await collector.sync_symbol("AAPL", now=now)
    assert first.status == "ok"
    assert first.new_articles_inserted == 1
    assert first.articles_classified == 1
    assert first.skipped_irrelevant == 1
    assert len(spy_llm.calls) == 1

    # Second sync sees article_1 (already persisted) + article_2 (new):
    # only article_2 should be sent to the LLM.
    batch_state["items"] = [article_1, article_2]
    second = await collector.sync_symbol("AAPL", now=now + 60)
    assert second.new_articles_inserted == 1
    assert second.articles_classified == 1
    assert len(spy_llm.calls) == 2
    assert "Apple unveils new AI platform at WWDC" not in spy_llm.calls[1]
    assert "Morgan Stanley lifts Apple price target" in spy_llm.calls[1]

    persisted = collector_repo.get_articles("AAPL", include_metadata=True)
    assert len(persisted) == 2
    tiers_by_title = {item["title"]: item["importance_tier"] for item in persisted}
    assert tiers_by_title["Apple unveils new AI platform at WWDC"] == "structural"


@pytest.mark.anyio
async def test_collector_run_cycle_respects_budget_priority_and_pruning(
    collector_repo: NewsRepository,
):
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    fresh_iso = datetime(2026, 6, 10, 11, 0, tzinfo=_UTC).isoformat()
    old_iso = datetime(2026, 6, 6, 11, 0, tzinfo=_UTC).isoformat()

    # Seed old ephemeral article that should be pruned at the end of run_cycle
    collector_repo.upsert_articles(
        "AAPL",
        [
            {
                "title": "Why AAPL stock moved 1% last week",
                "url": "https://example.com/old-aapl-noise",
                "published_at": old_iso,
                "importance_tier": "ephemeral",
                "importance_score": 0.25,
                "half_life_hours": 18.0,
            }
        ],
        fetched_at=now - 4 * 86400,
    )

    collector_repo.update_sync_state("AAPL", is_watched=True, priority=1, next_fetch_at=now - 10)
    collector_repo.update_sync_state("NVDA", is_watched=True, priority=10, next_fetch_at=now - 10)
    collector_repo.update_sync_state("MSFT", is_watched=True, priority=5, next_fetch_at=now - 10)
    collector_repo.update_sync_state("TSLA", is_watched=True, priority=99, next_fetch_at=now + 3600)

    provider = StubProvider(
        "primary",
        {
            "NVDA": [
                {
                    "title": "NVIDIA expands Blackwell server deliveries",
                    "url": "https://example.com/nvda-blackwell",
                    "published_at": fresh_iso,
                    "description": "Strong datacenter GPU demand.",
                }
            ],
            "MSFT": [
                {
                    "title": "Microsoft Azure adds new regions",
                    "url": "https://example.com/msft-azure",
                    "published_at": fresh_iso,
                    "description": "Cloud expansion continues.",
                }
            ],
        },
    )

    collector = NewsCollectorService(
        repository=collector_repo,
        providers_factory=lambda: [provider],
        importance_agent=NewsImportanceAgent(llm_client=SpyImportanceLLM()),
    )

    summary = await collector.run_cycle(batch_size=2, now=now)

    assert provider.calls == ["NVDA", "MSFT"]
    assert summary.symbols_processed == 2
    assert summary.new_articles_inserted == 2
    assert summary.pruned_archived == 1
    assert summary.pruned_deleted == 0


@pytest.mark.anyio
async def test_collector_schedules_backoff_when_rate_limited(collector_repo: NewsRepository):
    now = 10_000.0
    rate_limited_primary = StubProvider("alpha_vantage", error=NewsRateLimitError("429"))
    empty_secondary = StubProvider("yahoo_finance", {})

    collector = NewsCollectorService(
        repository=collector_repo,
        providers_factory=lambda: [rate_limited_primary, empty_secondary],
        backoff_seconds=7200,
    )

    outcome = await collector.sync_symbol("AAPL", now=now)
    sync_state = collector_repo.get_sync_state("AAPL")

    assert outcome.status == "rate_limited"
    assert sync_state is not None
    assert sync_state["last_status"] == "rate_limited"
    assert sync_state["next_fetch_at"] == now + 7200


def test_manual_sync_endpoint_triggers_collector_and_validates_symbols(
    collector_repo: NewsRepository, monkeypatch
):
    provider = StubProvider(
        "primary",
        {
            "AAPL": [
                {
                    "title": "Why AAPL stock is trading higher today",
                    "url": "https://example.com/aapl-intraday",
                    "published_at": datetime.now(_UTC).isoformat(),
                    "description": "Morning move.",
                }
            ]
        },
    )
    collector = NewsCollectorService(
        repository=collector_repo,
        providers_factory=lambda: [provider],
        importance_agent=NewsImportanceAgent(llm_client=SpyImportanceLLM()),
    )
    monkeypatch.setattr(news_sync, "get_news_collector", lambda: collector)

    client = TestClient(app)
    bad_response = client.post("/api/v1/stocks/sync", json={"symbols": ["BAD!"]})
    assert bad_response.status_code == 400

    response = client.post("/api/v1/stocks/sync?limit=3", json={"symbols": ["aapl"]})
    assert response.status_code == 200
    payload = response.json()
    assert payload["symbols_processed"] == 1
    assert payload["new_articles_inserted"] == 1
    assert payload["articles_classified"] == 1
    assert payload["outcomes"][0]["symbol"] == "AAPL"


def test_lifespan_starts_and_cancels_background_sync_only_when_enabled(monkeypatch):
    cycle_calls = {"n": 0}

    class FakeCollector:
        async def run_cycle(self):
            cycle_calls["n"] += 1
            from app.services.news_collector import SyncCycleSummary

            return SyncCycleSummary()

    monkeypatch.setattr(main_module, "get_news_collector", lambda: FakeCollector())
    monkeypatch.setattr(settings, "NEWS_SYNC_INTERVAL_SECONDS", 60)

    # Disabled by default -> zero background calls
    monkeypatch.setattr(settings, "NEWS_SYNC_ENABLED", False)
    with TestClient(app):
        pass
    assert cycle_calls["n"] == 0

    # Enabled -> background task runs cycle on startup and cancels cleanly on exit
    monkeypatch.setattr(settings, "NEWS_SYNC_ENABLED", True)
    with TestClient(app):
        asyncio.run(asyncio.sleep(0.05))
    assert cycle_calls["n"] >= 1


@pytest.mark.anyio
async def test_cli_sync_job_executes_collector(collector_repo: NewsRepository, monkeypatch):
    from app.jobs import sync_news as sync_news_job

    provider = StubProvider("primary", {"MSFT": []})
    collector = NewsCollectorService(
        repository=collector_repo,
        providers_factory=lambda: [provider],
    )
    monkeypatch.setattr(sync_news_job, "get_news_collector", lambda: collector)

    summary = await run_sync_job(symbols=["MSFT"], limit=1)
    assert summary["symbols_processed"] == 1
    assert summary["outcomes"][0]["symbol"] == "MSFT"
