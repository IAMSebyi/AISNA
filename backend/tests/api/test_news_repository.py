import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.services import news_cache
from app.services.news_repository import NewsRepository, compute_article_hash

_UTC = timezone(timedelta(0))


@pytest.fixture
def isolated_repo(tmp_path, monkeypatch) -> NewsRepository:
    news_cache.clear()
    cache_dir = tmp_path / "news_cache"
    db_path = tmp_path / "news.db"
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", str(db_path))
    repo = NewsRepository(str(db_path))
    repo.ensure_schema()
    yield repo
    news_cache.clear()


def test_repository_creates_tables_and_deduplicates_articles(isolated_repo: NewsRepository):
    with sqlite3.connect(isolated_repo.db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {"news_articles", "news_sync_state"}.issubset(tables)

    article_with_url = {
        "title": "Apple launches M5 chip",
        "source": "Reuters",
        "url": "https://example.com/apple-m5",
        "published_at": "2026-05-10",
        "description": "Apple unveiled its latest silicon.",
        "content": "Apple unveiled its latest silicon.",
    }
    article_without_url = {
        "title": "Apple expands retail footprint",
        "source": "Bloomberg",
        "url": "",
        "published_at": "2026-05-09",
        "description": "New stores opening in Europe.",
        "content": "New stores opening in Europe.",
    }
    third_article = {
        "title": "Apple services hit record revenue",
        "source": "CNBC",
        "url": "https://example.com/apple-services",
        "published_at": "2026-05-11",
        "description": "Services segment grew 15%.",
        "content": "Services segment grew 15%.",
    }

    inserted_first = isolated_repo.upsert_articles(
        "aapl", [article_with_url, article_without_url], fetched_at=1000.0
    )
    inserted_second = isolated_repo.upsert_articles(
        "AAPL", [article_with_url, article_without_url, third_article], fetched_at=2000.0
    )

    assert inserted_first == 2
    assert inserted_second == 1

    stored = isolated_repo.get_articles("AAPL")
    assert len(stored) == 3
    assert [item["title"] for item in stored] == [
        "Apple services hit record revenue",
        "Apple launches M5 chip",
        "Apple expands retail footprint",
    ]


def test_repository_upsert_preserves_classification_and_coalesces_signals(
    isolated_repo: NewsRepository,
):
    av_article = {
        "title": "Apple reports Q2 earnings beat",
        "source": "Reuters",
        "url": "https://example.com/apple-q2",
        "published_at": "2026-05-10",
        "description": "Strong iPhone and services growth.",
        "content": "Strong iPhone and services growth.",
        "sentiment": "Bullish",
        "sentiment_score": 0.65,
        "relevance_score": 0.92,
        "overall_sentiment": "Positive",
        "importance_tier": "structural",
        "importance_score": 0.9,
        "half_life_hours": 720.0,
        "importance_reason": "Quarterly earnings report.",
    }
    isolated_repo.upsert_articles("AAPL", [av_article], fetched_at=1000.0)

    yf_duplicate = {
        "title": "Apple reports Q2 earnings beat",
        "source": "Yahoo Finance",
        "url": "https://example.com/apple-q2",
        "published_at": "2026-05-10",
        "description": "",
        "content": "",
        "sentiment": None,
        "sentiment_score": None,
        "relevance_score": None,
        "overall_sentiment": None,
        "importance_tier": "ephemeral",
        "importance_score": 0.2,
        "half_life_hours": 18.0,
        "importance_reason": "Should not overwrite existing classification.",
    }
    inserted = isolated_repo.upsert_articles("AAPL", [yf_duplicate], fetched_at=2000.0)
    assert inserted == 0

    stored = isolated_repo.get_articles("AAPL", include_metadata=True)
    assert len(stored) == 1
    row = stored[0]
    assert row["fetched_at"] == 2000.0
    assert row["sentiment"] == "Bullish"
    assert row["sentiment_score"] == 0.65
    assert row["relevance_score"] == 0.92
    assert row["importance_tier"] == "structural"
    assert row["importance_score"] == 0.9
    assert row["half_life_hours"] == 720.0
    assert row["importance_reason"] == "Quarterly earnings report."


def test_repository_get_existing_hashes_identifies_persisted_articles(
    isolated_repo: NewsRepository,
):
    a1 = {
        "title": "Microsoft Azure growth",
        "url": "https://example.com/msft-1",
        "published_at": "2026-05-10",
    }
    a2 = {
        "title": "Microsoft Copilot update",
        "url": "https://example.com/msft-2",
        "published_at": "2026-05-11",
    }
    isolated_repo.upsert_articles("MSFT", [a1], fetched_at=1000.0)

    h1 = compute_article_hash(a1)
    h2 = compute_article_hash(a2)
    existing = isolated_repo.get_existing_hashes("MSFT", [h1, h2])

    assert existing == {h1}


def test_repository_sync_state_and_due_symbols_ordering(isolated_repo: NewsRepository):
    now = 5000.0
    isolated_repo.update_sync_state(
        "AAPL",
        is_watched=True,
        priority=1,
        last_fetched_at=1000.0,
        next_fetch_at=4000.0,
        last_status="ok",
    )
    isolated_repo.update_sync_state(
        "NVDA",
        is_watched=True,
        priority=10,
        last_fetched_at=1000.0,
        next_fetch_at=4500.0,
        last_status="rate_limited",
    )
    isolated_repo.update_sync_state(
        "TSLA",
        is_watched=True,
        priority=5,
        last_fetched_at=4900.0,
        next_fetch_at=9000.0,
        last_status="ok",
    )
    isolated_repo.update_sync_state(
        "META",
        is_watched=False,
        priority=99,
        next_fetch_at=1000.0,
    )

    due = isolated_repo.list_due_symbols(now=now, limit=10)
    assert [item["symbol"] for item in due] == ["NVDA", "AAPL"]
    assert due[0]["last_status"] == "rate_limited"


def test_news_cache_accumulates_incrementally_and_persists_across_clear(
    isolated_repo: NewsRepository,
):
    today = datetime.now(_UTC).date()
    yesterday = (today - timedelta(days=1)).isoformat()
    today_iso = today.isoformat()

    first_batch = [
        {
            "title": "Apple announces MacBook Air update",
            "source": "Reuters",
            "url": "https://example.com/macbook-air",
            "published_at": yesterday,
            "description": "Updated M-series processor.",
            "content": "Updated M-series processor.",
        }
    ]
    second_batch = [
        {
            "title": "Apple opens new AI research lab",
            "source": "Bloomberg",
            "url": "https://example.com/apple-ai-lab",
            "published_at": today_iso,
            "description": "Focus on on-device models.",
            "content": "Focus on on-device models.",
        }
    ]

    news_cache.set("AAPL", first_batch)
    news_cache.set("AAPL", second_batch)

    # Clear in-memory view to simulate process restart; SQLite still has both articles
    news_cache.clear()
    cached, is_stale = news_cache.get("AAPL")

    assert cached is not None
    assert is_stale is False
    assert len(cached) == 2
    assert cached[0]["title"] == "Apple opens new AI research lab"
    assert cached[1]["title"] == "Apple announces MacBook Air update"


def test_news_cache_migrates_legacy_json_file(tmp_path, monkeypatch):
    news_cache.clear()
    cache_dir = tmp_path / "legacy_news"
    cache_dir.mkdir(parents=True)
    db_path = tmp_path / "migrated.db"
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", str(db_path))

    today_iso = datetime.now(_UTC).date().isoformat()
    legacy_file = cache_dir / "TSLA.json"
    legacy_file.write_text(
        json.dumps(
            {
                "fetched_at": time.time(),
                "data": [
                    {
                        "title": "Tesla expands charging network",
                        "source": "Reuters",
                        "url": "https://example.com/tesla-charging",
                        "published_at": today_iso,
                        "description": "More Supercharger stations announced.",
                        "content": "More Supercharger stations announced.",
                    }
                ],
            }
        )
    )

    articles, is_stale = news_cache.get("TSLA")
    assert articles is not None
    assert is_stale is False
    assert len(articles) == 1
    assert articles[0]["title"] == "Tesla expands charging network"
