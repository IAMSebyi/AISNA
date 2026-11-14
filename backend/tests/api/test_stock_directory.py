"""Tests for the SQLite stock directory service and /stocks/search endpoint."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.v1.endpoints import stocks as stocks_endpoint
from app.db.database import init_database
from app.main import app
from app.schemas.stock import StockSearchResult
from app.services.stock_directory import (
    SEED_DIRECTORY_ENTRIES,
    search_local_directory,
    search_stocks_async,
    seed_stock_directory,
)


def _init_temp_db(tmp_path: Path) -> str:
    db_file = str(tmp_path / "directory_test.db")
    init_database(db_file)
    return db_file


def test_seed_stock_directory_is_idempotent(tmp_path):
    db_file = _init_temp_db(tmp_path)

    first_count = seed_stock_directory(db_file)
    second_count = seed_stock_directory(db_file)

    assert first_count == len(SEED_DIRECTORY_ENTRIES)
    assert second_count == len(SEED_DIRECTORY_ENTRIES)


def test_search_local_directory_supports_empty_symbol_partial_and_aliases(tmp_path):
    db_file = _init_temp_db(tmp_path)

    popular = search_local_directory("", limit=5, db_path=db_file)
    assert len(popular) == 5
    assert popular[0].symbol == "AAPL"

    assert search_local_directory("aapl", limit=5, db_path=db_file)[0].symbol == "AAPL"
    assert "MSFT" in [item.symbol for item in search_local_directory("micro", limit=8, db_path=db_file)]
    assert search_local_directory("facebook", limit=5, db_path=db_file)[0].symbol == "META"
    assert search_local_directory("google", limit=5, db_path=db_file)[0].symbol == "GOOGL"
    assert search_local_directory("ozempic", limit=5, db_path=db_file)[0].symbol == "NVO"
    assert search_local_directory("mcdonalds", limit=5, db_path=db_file)[0].symbol == "MCD"
    assert search_local_directory("berkshire", limit=5, db_path=db_file)[0].symbol == "BRK-B"
    assert search_local_directory("spacex", limit=5, db_path=db_file)[0].symbol == "SPCX"
    assert search_local_directory("starlink", limit=5, db_path=db_file)[0].symbol == "SPCX"


def test_search_stocks_async_learns_from_live_yahoo_and_persists_to_sqlite(tmp_path):
    db_file = _init_temp_db(tmp_path)
    calls: list[dict] = []

    def fake_search_factory(query, **kwargs):
        calls.append({"query": query, **kwargs})
        return SimpleNamespace(
            quotes=[
                {
                    "symbol": "XYZQ",
                    "shortname": "Quantum Example Corp",
                    "longname": "Quantum Example Corporation",
                    "exchDisp": "NASDAQ",
                    "sectorDisp": "Technology",
                    "quoteType": "EQUITY",
                },
                {
                    "symbol": "XYZQ250117C00100000",
                    "shortname": "Option Contract",
                    "quoteType": "OPTION",
                },
            ]
        )

    results = asyncio.run(
        search_stocks_async(
            "Quantum Example",
            limit=5,
            include_live=True,
            db_path=db_file,
            search_factory=fake_search_factory,
        )
    )

    assert len(calls) == 1
    assert [item.symbol for item in results] == ["XYZQ"]
    assert results[0].source == "yfinance"
    assert results[0].exchange == "NASDAQ"
    assert results[0].sector == "Technology"

    # Subsequent local-only lookup resolves from SQLite without live network calls.
    offline_results = asyncio.run(
        search_stocks_async(
            "Quantum",
            limit=5,
            include_live=False,
            db_path=db_file,
        )
    )
    assert [item.symbol for item in offline_results] == ["XYZQ"]


def test_search_stocks_async_handles_live_yahoo_errors_gracefully(tmp_path):
    db_file = _init_temp_db(tmp_path)

    def failing_factory(*_args, **_kwargs):
        raise ValueError("Yahoo offline")

    results = asyncio.run(
        search_stocks_async(
            "Apple",
            limit=8,
            include_live=True,
            db_path=db_file,
            search_factory=failing_factory,
        )
    )
    assert results[0].symbol == "AAPL"


def test_stocks_search_endpoint_precedes_symbol_route_and_validates_params(monkeypatch):
    captured: dict = {}

    async def fake_search_directory(query: str, *, limit: int = 8, include_live: bool = True):
        captured["query"] = query
        captured["limit"] = limit
        captured["include_live"] = include_live
        return [
            StockSearchResult(
                symbol="AAPL",
                name="Apple Inc.",
                aliases=["Apple"],
                exchange="NASDAQ",
                sector="Technology",
                source="seed",
            )
        ]

    monkeypatch.setattr(stocks_endpoint, "search_stock_directory", fake_search_directory)
    client = TestClient(app)

    response = client.get("/api/v1/stocks/search?q=apple&limit=5&live=false")
    assert response.status_code == 200
    assert response.json()[0]["symbol"] == "AAPL"
    assert captured == {"query": "apple", "limit": 5, "include_live": False}

    invalid = client.get("/api/v1/stocks/search?limit=0")
    assert invalid.status_code == 422
