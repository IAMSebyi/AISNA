import sqlite3

from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.database import (
    DEFAULT_DATABASE_PATH,
    init_database,
    reset_initialized_paths,
    resolve_database_path,
    sqlite_connection,
)
from app.main import app
from app.services.news_repository import NewsRepository, resolve_news_db_path


def test_init_database_creates_all_common_tables_idempotently(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_path = tmp_path / "nested" / "aisna.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))

    resolved = init_database()
    assert resolved == str(db_path)
    # Re-running init_database is safe and idempotent.
    assert init_database() == str(db_path)

    with sqlite3.connect(resolved) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]

    assert {
        "portfolio_transactions",
        "analysis_archive",
        "news_articles",
        "news_sync_state",
        "stock_directory",
        "screener_universe",
        "screener_snapshots",
        "screener_state",
        "user_profile",
        "billing_invoices",
    }.issubset(tables)
    assert journal_mode.lower() == "wal"

    with sqlite3.connect(resolved) as conn:
        screener_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(screener_universe)").fetchall()
        }
    assert {
        "symbol",
        "priority_score",
        "consecutive_failures",
        "next_retry_at",
    }.issubset(screener_cols)


def test_database_path_resolution_and_news_repository_unification(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_path = tmp_path / "unified.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(settings, "NEWS_DB_PATH", None)
    monkeypatch.setattr(settings, "NEWS_CACHE_DIR", ".cache/news")

    assert resolve_database_path() == str(db_path)
    assert resolve_news_db_path() == str(db_path)

    news_repo = NewsRepository()
    news_repo.upsert_articles(
        "AAPL",
        [{"title": "Apple unified DB test", "url": "https://example.com/aapl-db"}],
        fetched_at=1000.0,
    )

    # Confirm news row and persistence tables share the exact same SQLite file.
    with sqlite_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM news_articles WHERE symbol = 'AAPL'").fetchone()[0]
        archive_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(analysis_archive)").fetchall()
        }
    assert count == 1
    assert {"id", "signature", "symbol", "risk_profile", "report_json"}.issubset(archive_cols)


def test_resolve_database_path_defaults_when_unset(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_PATH", None)
    assert resolve_database_path() == DEFAULT_DATABASE_PATH


def test_fastapi_lifespan_initializes_database_on_startup(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_path = tmp_path / "lifespan.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(settings, "NEWS_SYNC_ENABLED", False)

    assert not db_path.exists()
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert db_path.exists()

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {
        "portfolio_transactions",
        "analysis_archive",
        "news_articles",
        "news_sync_state",
        "stock_directory",
        "screener_universe",
        "screener_snapshots",
        "screener_state",
        "user_profile",
        "billing_invoices",
    }.issubset(tables)
