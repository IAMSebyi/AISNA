import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services import news_cache, news_decay, news_providers
from app.services.news_decay import (
    MIN_ACTIVE_WEIGHT,
    PRUNE_THRESHOLD,
    compute_effective_weight,
    prune_expired_articles,
    score_and_sort_articles,
)
from app.services.news_repository import NewsRepository

client = TestClient(app)
_UTC = timezone(timedelta(0))


class _BlockedAsyncClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def get(self, url, *, params, timeout):
        raise httpx.ConnectError("Network calls are blocked in unit tests")


class _EmptyYFinanceTicker:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.news = []


@pytest.fixture(autouse=True)
def isolate_external_providers(monkeypatch):
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", _BlockedAsyncClient)
    monkeypatch.setattr(news_providers.yf, "Ticker", _EmptyYFinanceTicker)


@pytest.fixture
def decay_repo(tmp_path, monkeypatch) -> NewsRepository:
    news_cache.clear()
    cache_dir = tmp_path / "decay_cache"
    db_path = tmp_path / "decay_news.db"
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", str(db_path))
    repo = NewsRepository(str(db_path))
    repo.ensure_schema()
    yield repo
    news_cache.clear()


def test_compute_effective_weight_half_life_math():
    assert compute_effective_weight(0.8, 120.0, 0.0) == pytest.approx(0.8)
    assert compute_effective_weight(0.8, 120.0, 120.0) == pytest.approx(0.4)
    assert compute_effective_weight(0.8, 120.0, 240.0) == pytest.approx(0.2)

    with pytest.raises(ValueError, match="positive"):
        compute_effective_weight(0.8, 0.0, 10.0)


def test_ephemeral_noise_decays_fast_while_structural_stays_active():
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    three_days_ago = datetime(2026, 6, 7, 12, 0, tzinfo=_UTC).isoformat()
    ten_days_ago = datetime(2026, 5, 31, 12, 0, tzinfo=_UTC).isoformat()

    ephemeral_article = {
        "title": "Why AAPL stock moved 2% today",
        "published_at": three_days_ago,  # 72h -> 4 half-lives of 18h -> 0.4 * 0.0625 = 0.025
        "importance_tier": "ephemeral",
        "importance_score": 0.4,
        "half_life_hours": 18.0,
    }
    structural_article = {
        "title": "Apple quarterly earnings exceed expectations",
        "published_at": ten_days_ago,  # 240h -> 1/3 of 720h -> 0.95 * 0.5^(1/3) ≈ 0.754
        "importance_tier": "structural",
        "importance_score": 0.95,
        "half_life_hours": 720.0,
    }
    tactical_article = {
        "title": "Analyst upgrades Apple rating to Outperform",
        "published_at": three_days_ago,  # 72h -> 0.65 * 0.5^(72/120) ≈ 0.429
        "importance_tier": "tactical",
        "importance_score": 0.65,
        "half_life_hours": 120.0,
    }

    active = score_and_sort_articles(
        [ephemeral_article, tactical_article, structural_article],
        now=now,
        min_active_weight=MIN_ACTIVE_WEIGHT,
    )

    assert [a["title"] for a in active] == [
        "Apple quarterly earnings exceed expectations",
        "Analyst upgrades Apple rating to Outperform",
    ]
    assert active[0]["effective_weight"] > active[1]["effective_weight"] >= MIN_ACTIVE_WEIGHT


def test_prune_expired_articles_archives_and_purges_after_retention(decay_repo: NewsRepository):
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    old_ephemeral = {
        "title": "Pre-market movers: Apple up 0.5%",
        "url": "https://example.com/old-ephemeral",
        "published_at": datetime(2026, 6, 7, 12, 0, tzinfo=_UTC).isoformat(),
        "importance_tier": "ephemeral",
        "importance_score": 0.3,
        "half_life_hours": 18.0,
    }
    fresh_structural = {
        "title": "Apple announces major M&A deal",
        "url": "https://example.com/fresh-structural",
        "published_at": datetime(2026, 6, 9, 12, 0, tzinfo=_UTC).isoformat(),
        "importance_tier": "structural",
        "importance_score": 0.95,
        "half_life_hours": 720.0,
    }
    decay_repo.upsert_articles("AAPL", [old_ephemeral, fresh_structural], fetched_at=t0)

    first_prune = prune_expired_articles(
        decay_repo,
        now=t0,
        prune_threshold=PRUNE_THRESHOLD,
        archive_retention_days=7,
    )
    assert first_prune == {"archived": 1, "deleted": 0}

    active = decay_repo.get_articles("AAPL", include_archived=False)
    all_rows = decay_repo.get_articles("AAPL", include_archived=True)
    assert [a["title"] for a in active] == ["Apple announces major M&A deal"]
    assert len(all_rows) == 2

    # Advance past 7-day archive retention window
    after_retention = t0 + 8 * 86400
    second_prune = prune_expired_articles(
        decay_repo,
        now=after_retention,
        prune_threshold=PRUNE_THRESHOLD,
        archive_retention_days=7,
    )
    assert second_prune["deleted"] == 1

    remaining_all = decay_repo.get_articles("AAPL", include_archived=True)
    assert len(remaining_all) == 1
    assert remaining_all[0]["title"] == "Apple announces major M&A deal"


def test_stock_news_endpoint_sorts_by_effective_weight_and_exposes_optional_metadata(
    decay_repo: NewsRepository, monkeypatch
):
    now = datetime(2026, 6, 10, 12, 0, tzinfo=_UTC).timestamp()
    monkeypatch.setattr(news_decay, "get_current_timestamp", lambda: now)

    recent_ephemeral = {
        "title": "Why Apple stock is trading flat today",
        "source": "MarketWatch",
        "url": "https://example.com/ephemeral-today",
        "published_at": datetime(2026, 6, 10, 10, 0, tzinfo=_UTC).isoformat(),
        "description": "Minor intraday trading move.",
        "content": "Minor intraday trading move.",
        "importance_tier": "ephemeral",
        "importance_score": 0.25,
        "half_life_hours": 18.0,
        "importance_reason": "Intraday price chatter.",
    }
    older_structural = {
        "title": "Apple unveils long-term AI platform roadmap",
        "source": "Reuters",
        "url": "https://example.com/structural-week",
        "published_at": datetime(2026, 6, 5, 12, 0, tzinfo=_UTC).isoformat(),
        "description": "Strategic multi-year platform announcement.",
        "content": "Strategic multi-year platform announcement.",
        "importance_tier": "structural",
        "importance_score": 0.92,
        "half_life_hours": 720.0,
        "importance_reason": "Major strategic product roadmap.",
    }
    decayed_noise = {
        "title": "Pre-market movers: Apple ticks down 0.2%",
        "source": "SeekingAlpha",
        "url": "https://example.com/decayed-noise",
        "published_at": datetime(2026, 6, 6, 12, 0, tzinfo=_UTC).isoformat(),
        "description": "Old pre-market noise.",
        "content": "Old pre-market noise.",
        "importance_tier": "ephemeral",
        "importance_score": 0.25,
        "half_life_hours": 18.0,
        "importance_reason": "Intraday pre-market noise.",
    }

    decay_repo.upsert_articles(
        "AAPL",
        [recent_ephemeral, older_structural, decayed_noise],
        fetched_at=now,
    )
    decay_repo.update_sync_state(
        "AAPL",
        last_fetched_at=time.time(),
        next_fetch_at=time.time() + 3600,
        last_status="ok",
    )

    resp_default = client.get("/api/v1/stocks/AAPL/news?limit=5")
    assert resp_default.status_code == 200
    default_items = resp_default.json()
    assert [item["title"] for item in default_items] == [
        "Apple unveils long-term AI platform roadmap",
        "Why Apple stock is trading flat today",
    ]
    assert "effective_weight" not in default_items[0]

    resp_with_meta = client.get("/api/v1/stocks/AAPL/news?limit=5&include_importance=true")
    assert resp_with_meta.status_code == 200
    meta_items = resp_with_meta.json()
    assert len(meta_items) == 2
    assert meta_items[0]["importance_tier"] == "structural"
    assert meta_items[0]["importance_score"] == 0.92
    assert meta_items[0]["half_life_hours"] == 720.0
    assert meta_items[0]["importance_reason"] == "Major strategic product roadmap."
    assert meta_items[0]["effective_weight"] > meta_items[1]["effective_weight"] >= MIN_ACTIVE_WEIGHT
