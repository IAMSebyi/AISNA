import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.database import init_database, reset_initialized_paths
from app.main import app
from app.services.persistence_repository import (
    AnalysisArchiveRepository,
    PortfolioRepository,
)

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_persistence_db(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_path = tmp_path / "persistence.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    init_database(str(db_path))
    yield db_path


def _sample_report(symbol: str = "AAPL", action: str = "Buy") -> dict:
    return {
        "summary": {
            "symbol": symbol,
            "short_summary": f"{symbol} posted strong quarterly revenue.",
            "detailed_summary": f"The supplied article notes {symbol} delivered record quarterly revenue growth.",
            "key_points": ["Revenue beat consensus estimates."],
            "risks": ["Margin pressure in hardware."],
            "source_count": 1,
            "citations": [
                {
                    "article_index": 1,
                    "title": f"{symbol} Q2 earnings beat estimates",
                    "url": f"https://example.com/{symbol.lower()}-earnings",
                }
            ],
        },
        "sentiment": {
            "symbol": symbol,
            "overall_sentiment": "positive",
            "confidence": 0.85,
            "source_count": 1,
            "positive_count": 1,
            "negative_count": 0,
            "neutral_count": 0,
            "key_drivers": ["Strong revenue growth"],
            "article_sentiments": [
                {
                    "article_index": 1,
                    "title": f"{symbol} Q2 earnings beat estimates",
                    "sentiment": "positive",
                    "confidence": 0.85,
                    "reason": "Earnings exceeded expectations.",
                }
            ],
        },
        "recommendation": {
            "action": action,
            "confidence": 0.78,
            "score": 0.68,
            "reasoning": "Positive earnings beat supports Buy.",
            "factors": ["Overall news sentiment is positive."],
        },
    }


def _sample_articles(symbol: str = "AAPL") -> list[dict]:
    return [
        {
            "title": f"{symbol} Q2 earnings beat estimates",
            "source": "Reuters",
            "url": f"https://example.com/{symbol.lower()}-earnings",
            "published_at": "2026-06-01T12:00:00Z",
            "description": f"{symbol} reported quarterly growth above expectations.",
            "content": f"{symbol} beat estimates on revenue and EPS.",
            "sentiment": "Bullish",
            "category": "Earnings",
            "relevance_score": 0.92,
            "sentiment_score": 0.45,
            "effective_weight": 0.88,
            "importance_tier": "structural",
            "importance_score": 0.9,
        }
    ]


def test_portfolio_transaction_crud_lifecycle(isolated_persistence_db):
    create_aapl = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "id": "tx-aapl-1",
            "symbol": " aapl ",
            "shares": 10.5,
            "price": 195.25,
            "date": "2026-06-01",
        },
    )
    assert create_aapl.status_code == 201
    created = create_aapl.json()
    assert created["id"] == "tx-aapl-1"
    assert created["symbol"] == "AAPL"
    assert created["shares"] == 10.5
    assert created["price"] == 195.25
    assert created["date"] == "2026-06-01"

    create_msft = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "symbol": "msft",
            "shares": 3,
            "price": 410.0,
            "date": "2026-06-02",
        },
    )
    assert create_msft.status_code == 201
    msft_id = create_msft.json()["id"]
    assert msft_id.startswith("tx-")

    # List all transactions
    list_all = client.get("/api/v1/portfolio/transactions")
    assert list_all.status_code == 200
    assert [item["symbol"] for item in list_all.json()] == ["AAPL", "MSFT"]

    # Filter by symbol
    filtered = client.get("/api/v1/portfolio/transactions?symbol=aapl")
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert filtered.json()[0]["id"] == "tx-aapl-1"

    # Durable read through fresh repository instance
    fresh_repo = PortfolioRepository(str(isolated_persistence_db))
    assert len(fresh_repo.list_transactions()) == 2

    # Delete and verify 404 afterwards
    delete_resp = client.delete(f"/api/v1/portfolio/transactions/{msft_id}")
    assert delete_resp.status_code == 200
    assert delete_resp.json() == {"deleted": True, "id": msft_id}

    delete_missing = client.delete(f"/api/v1/portfolio/transactions/{msft_id}")
    assert delete_missing.status_code == 404


def test_portfolio_transaction_bulk_import_is_idempotent():
    client.post(
        "/api/v1/portfolio/transactions",
        json={
            "id": "tx-existing",
            "symbol": "NVDA",
            "shares": 2,
            "price": 120.0,
            "date": "2026-06-01",
        },
    )

    bulk_resp = client.post(
        "/api/v1/portfolio/transactions/bulk",
        json={
            "transactions": [
                {
                    "id": "tx-existing",
                    "symbol": "NVDA",
                    "shares": 2,
                    "price": 120.0,
                    "date": "2026-06-01",
                },
                {
                    "id": "tx-legacy-1",
                    "symbol": "TSLA",
                    "shares": 4,
                    "price": 250.0,
                    "date": "2026-06-03",
                },
            ]
        },
    )
    assert bulk_resp.status_code == 200
    body = bulk_resp.json()
    assert body["imported"] == 1
    assert body["skipped"] == 1
    assert {item["id"] for item in body["transactions"]} == {"tx-existing", "tx-legacy-1"}


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"symbol": "INVALID!", "shares": 1, "price": 10.0, "date": "2026-06-01"},
        {"symbol": "AAPL", "shares": 0, "price": 10.0, "date": "2026-06-01"},
        {"symbol": "AAPL", "shares": 1, "price": -5.0, "date": "2026-06-01"},
        {"symbol": "AAPL", "shares": 1, "price": 10.0, "date": "not-a-date"},
    ],
)
def test_portfolio_transaction_validation_errors(bad_payload: dict):
    resp = client.post("/api/v1/portfolio/transactions", json=bad_payload)
    assert resp.status_code == 422

    bad_filter = client.get("/api/v1/portfolio/transactions?symbol=BAD!")
    assert bad_filter.status_code == 400


def test_analysis_archive_crud_dedup_and_clear(isolated_persistence_db):
    first = client.post(
        "/api/v1/analysis/archive",
        json={
            "id": "AAPL-1",
            "signature": "analysis-aapl-v1",
            "symbol": "aapl",
            "riskProfile": "Aggressive",
            "createdAt": "2026-06-01T10:00:00Z",
            "articles": _sample_articles("AAPL"),
            "report": _sample_report("AAPL", "Buy"),
        },
    )
    assert first.status_code == 201
    first_body = first.json()
    assert first_body["symbol"] == "AAPL"
    assert first_body["articleCount"] == 1
    assert first_body["headlines"] == ["AAPL Q2 earnings beat estimates"]
    assert first_body["articles"][0]["effective_weight"] == 0.88

    # Duplicate signature refreshes existing record rather than duplicating rows.
    duplicate = client.post(
        "/api/v1/analysis/archive",
        json={
            "id": "AAPL-1-refreshed",
            "signature": "analysis-aapl-v1",
            "symbol": "AAPL",
            "riskProfile": "Aggressive",
            "createdAt": "2026-06-02T10:00:00Z",
            "articles": _sample_articles("AAPL"),
            "report": _sample_report("AAPL", "Hold"),
        },
    )
    assert duplicate.status_code == 201

    second = client.post(
        "/api/v1/analysis/archive",
        json={
            "symbol": "MSFT",
            "riskProfile": "Conservative",
            "createdAt": "2026-06-03T10:00:00Z",
            "articles": _sample_articles("MSFT"),
            "report": _sample_report("MSFT", "Buy"),
        },
    )
    assert second.status_code == 201
    assert second.json()["signature"].startswith("analysis-")

    listed = client.get("/api/v1/analysis/archive")
    assert listed.status_code == 200
    items = listed.json()
    assert [item["symbol"] for item in items] == ["MSFT", "AAPL"]
    assert items[1]["report"]["recommendation"]["action"] == "Hold"

    filtered = client.get("/api/v1/analysis/archive?symbol=msft")
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    msft_id = filtered.json()[0]["id"]

    # Durable read through fresh repository instance
    fresh_repo = AnalysisArchiveRepository(str(isolated_persistence_db))
    assert len(fresh_repo.list_analyses()) == 2

    delete_one = client.delete(f"/api/v1/analysis/archive/{msft_id}")
    assert delete_one.status_code == 200
    assert delete_one.json() == {"deleted": True, "id": msft_id}

    delete_missing = client.delete(f"/api/v1/analysis/archive/{msft_id}")
    assert delete_missing.status_code == 404

    clear_all = client.delete("/api/v1/analysis/archive")
    assert clear_all.status_code == 200
    assert clear_all.json() == {"deleted": 1}
    assert client.get("/api/v1/analysis/archive").json() == []


def test_analysis_archive_bulk_import_and_validation():
    bad = client.post(
        "/api/v1/analysis/archive",
        json={
            "symbol": "AAPL",
            "articles": _sample_articles("AAPL"),
            "report": {"summary": {}},
        },
    )
    assert bad.status_code == 422

    bulk = client.post(
        "/api/v1/analysis/archive/bulk",
        json={
            "records": [
                {
                    "id": "rec-1",
                    "signature": "sig-1",
                    "symbol": "AAPL",
                    "riskProfile": "Balanced",
                    "createdAt": "2026-06-01T08:00:00Z",
                    "articles": _sample_articles("AAPL"),
                    "report": _sample_report("AAPL"),
                },
                {
                    "id": "rec-1-dup",
                    "signature": "sig-1",
                    "symbol": "AAPL",
                    "riskProfile": "Balanced",
                    "createdAt": "2026-06-01T09:00:00Z",
                    "articles": _sample_articles("AAPL"),
                    "report": _sample_report("AAPL"),
                },
                {
                    "id": "rec-2",
                    "signature": "sig-2",
                    "symbol": "NVDA",
                    "riskProfile": "Aggressive",
                    "createdAt": "2026-06-02T08:00:00Z",
                    "articles": _sample_articles("NVDA"),
                    "report": _sample_report("NVDA"),
                },
            ]
        },
    )
    assert bulk.status_code == 200
    body = bulk.json()
    assert body["imported"] == 2
    assert body["skipped"] == 1
    assert len(body["records"]) == 2


def test_portfolio_simulator_transaction_types_clear_and_legacy_migration(tmp_path):
    # Create all 5 transaction types through CRUD API
    sell_resp = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "id": "tx-sell-1",
            "type": "SELL",
            "symbol": "AAPL",
            "shares": 2.5,
            "price": 215.0,
            "date": "2026-07-01",
            "notes": "Trimmed winners",
        },
    )
    assert sell_resp.status_code == 201
    assert sell_resp.json()["type"] == "SELL"
    assert sell_resp.json()["amount"] == 537.5

    div_resp = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "id": "tx-div-1",
            "type": "DIVIDEND",
            "symbol": "SCHD",
            "amount": 125.4,
            "date": "2026-07-02",
        },
    )
    assert div_resp.status_code == 201
    assert div_resp.json()["shares"] == 0.0
    assert div_resp.json()["amount"] == 125.4

    cash_resp = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "id": "tx-dep-1",
            "type": "DEPOSIT",
            "amount": 5000.0,
            "date": "2026-07-03",
        },
    )
    assert cash_resp.status_code == 201
    assert cash_resp.json()["symbol"] == "CASH"
    assert cash_resp.json()["type"] == "DEPOSIT"

    clear_resp = client.delete("/api/v1/portfolio/transactions")
    assert clear_resp.status_code == 200
    assert clear_resp.json() == {"deleted": 3}
    assert client.get("/api/v1/portfolio/transactions").json() == []

    # Verify automatic migration of legacy SQLite schema (with CHECK (shares > 0) and no tx_type)
    import sqlite3

    legacy_db = tmp_path / "legacy_portfolio.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.executescript(
            """
            CREATE TABLE portfolio_transactions (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                shares REAL NOT NULL CHECK (shares > 0),
                price REAL NOT NULL CHECK (price >= 0),
                trade_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO portfolio_transactions (id, symbol, shares, price, trade_date, created_at)
            VALUES ('old-1', 'MSFT', 5, 400.0, '2026-05-01', '2026-05-01T10:00:00Z');
            """
        )

    reset_initialized_paths()
    init_database(str(legacy_db))
    migrated_repo = PortfolioRepository(str(legacy_db))
    migrated_rows = migrated_repo.list_transactions()
    assert len(migrated_rows) == 1
    assert migrated_rows[0].type == "BUY"
    assert migrated_rows[0].amount == 2000.0

    # Verify legacy numeric epoch timestamps in createdAt are coerced cleanly
    numeric_bulk = client.post(
        "/api/v1/portfolio/transactions/bulk",
        json={
            "transactions": [
                {
                    "id": "tx-epoch-ms",
                    "type": "BUY",
                    "symbol": "AAPL",
                    "shares": 1,
                    "price": 190.0,
                    "date": "2026-06-05",
                    "createdAt": 1794683545119,
                }
            ]
        },
    )
    assert numeric_bulk.status_code == 200
    assert numeric_bulk.json()["transactions"][0]["createdAt"].endswith("Z")
