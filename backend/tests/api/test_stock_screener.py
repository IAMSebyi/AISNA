from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import stocks
from app.db.database import init_database, sqlite_connection
from app.main import app
from app.services.stock_directory import search_local_directory
from app.services.stock_screener import (
    DEFAULT_DISCOVERY_PROFILES,
    assess_screener_signal,
    classify_market_cap_tier,
    clear_screener_cache,
    get_screener_stocks,
)

client = TestClient(app)
_UTC = timezone(timedelta(0))


@pytest.fixture(autouse=True)
def _reset_screener_cache():
    clear_screener_cache()
    yield
    clear_screener_cache()


def _fake_ticker_factory(records: dict[str, dict]):
    def _factory(symbol: str):
        item = records.get(symbol)
        if item is None:
            raise KeyError(symbol)
        if item.get("error"):
            raise RuntimeError(f"Provider failure for {symbol}")
        dates = item.get("rating_dates") or []
        grades = (
            pd.DataFrame(
                {"Firm": [f"Firm{i}" for i in range(len(dates))]},
                index=pd.to_datetime(dates),
            )
            if dates
            else pd.DataFrame()
        )
        return SimpleNamespace(
            info=item["info"],
            upgrades_downgrades=grades,
        )

    return _factory


def _sample_records() -> dict[str, dict]:
    return {
        "NVDA": {
            "info": {
                "shortName": "NVIDIA Corp.",
                "sector": "Technology",
                "marketCap": 3_200_000_000_000.0,
                "currentPrice": 120.0,
                "targetMeanPrice": 150.0,
                "targetLowPrice": 110.0,
                "targetHighPrice": 180.0,
                "numberOfAnalystOpinions": 42,
            },
            "rating_dates": ["2026-11-12T10:00:00Z"],
        },
        "RXRX": {
            "info": {
                "shortName": "Recursion Pharma",
                "sector": "Healthcare",
                "marketCap": 1_800_000_000.0,
                "currentPrice": 8.0,
                "targetMeanPrice": 12.0,
                "targetLowPrice": 6.0,
                "targetHighPrice": 18.0,
                "numberOfAnalystOpinions": 7,
            },
            "rating_dates": ["2026-11-10T10:00:00Z"],
        },
        "JPM": {
            "info": {
                "shortName": "JPMorgan Chase",
                "sector": "Financial Services",
                "marketCap": 620_000_000_000.0,
                "currentPrice": 210.0,
                "targetMeanPrice": 195.0,
                "targetLowPrice": 175.0,
                "targetHighPrice": 230.0,
                "numberOfAnalystOpinions": 24,
            },
            "rating_dates": ["2026-11-11T10:00:00Z"],
        },
        "PLUG": {
            "info": {
                "shortName": "Plug Power",
                "sector": "Energy",
                "marketCap": 1_100_000_000.0,
                "currentPrice": 2.50,
                "targetMeanPrice": 3.50,
            },
            "rating_dates": ["2026-08-10T10:00:00Z"],
        },
        "BROKEN": {"error": True},
    }


def test_classify_market_cap_tier_buckets():
    assert classify_market_cap_tier(500_000_000_000.0) == "Mega"
    assert classify_market_cap_tier(50_000_000_000.0) == "Large"
    assert classify_market_cap_tier(5_000_000_000.0) == "Mid"
    assert classify_market_cap_tier(900_000_000.0) == "Small"
    assert classify_market_cap_tier(None) == "Unknown"


def test_assess_screener_signal_distinguishes_cap_risk_and_staleness():
    mega_sig, _ = assess_screener_signal(
        market_cap_tier="Mega",
        upside_percent=22.0,
        rating_age_days=5.0,
        analyst_count=35,
    )
    small_sig, _ = assess_screener_signal(
        market_cap_tier="Small",
        upside_percent=45.0,
        rating_age_days=5.0,
        analyst_count=4,
    )
    stale_sig, _ = assess_screener_signal(
        market_cap_tier="Mega",
        upside_percent=25.0,
        rating_age_days=60.0,
        analyst_count=30,
    )
    over_sig, _ = assess_screener_signal(
        market_cap_tier="Mega",
        upside_percent=-12.0,
        rating_age_days=3.0,
        analyst_count=20,
    )

    assert mega_sig == "high_conviction"
    assert small_sig == "speculative_upside"
    assert stale_sig == "stale_target"
    assert over_sig == "overextended"


def test_get_screener_stocks_sorts_filters_and_tolerates_partial_failures():
    now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()
    factory = _fake_ticker_factory(_sample_records())

    full = get_screener_stocks(
        symbols=["NVDA", "RXRX", "JPM", "PLUG", "BROKEN"],
        ticker_factory=factory,
        now_ts=now_ts,
    )

    # BROKEN fails cleanly while remaining items sort descending by upside_percent
    assert [item.symbol for item in full.items] == ["RXRX", "PLUG", "NVDA", "JPM"]
    assert full.items[0].upside_percent == 50.0
    assert full.items[0].signal == "speculative_upside"
    assert full.items[1].signal == "stale_target"
    assert full.items[2].signal == "high_conviction"
    assert full.items[3].signal == "overextended"
    assert full.available_sectors == ["Energy", "Financial Services", "Healthcare", "Technology"]
    assert full.available_market_caps == ["Mega", "Small"]

    tech_only = get_screener_stocks(
        symbols=["NVDA", "RXRX", "JPM", "PLUG"],
        sector="Technology",
        ticker_factory=factory,
        now_ts=now_ts,
    )
    assert [item.symbol for item in tech_only.items] == ["NVDA"]
    assert "Healthcare" in tech_only.available_sectors

    mega_only = get_screener_stocks(
        symbols=["NVDA", "RXRX", "JPM", "PLUG"],
        market_cap_tier="Mega",
        sort_by="market_cap_desc",
        ticker_factory=factory,
        now_ts=now_ts,
    )
    assert [item.symbol for item in mega_only.items] == ["NVDA", "JPM"]


def test_screener_endpoint_handles_queries_and_precedes_symbol_route(monkeypatch):
    captured = {}

    async def _fake_get_screener_data(**kwargs):
        captured.update(kwargs)
        now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()
        return get_screener_stocks(
            symbols=kwargs["symbols"] or ["NVDA", "RXRX"],
            extra_symbols=kwargs["extra_symbols"],
            sector=kwargs["sector"],
            market_cap_tier=kwargs["market_cap_tier"],
            sort_by=kwargs["sort_by"],
            refresh=kwargs["refresh"],
            ticker_factory=_fake_ticker_factory(_sample_records()),
            now_ts=now_ts,
        )

    monkeypatch.setattr(stocks, "get_screener_data", _fake_get_screener_data)

    resp = client.get(
        "/api/v1/stocks/screener?sector=Healthcare&market_cap=Small&sort_by=upside_desc&symbols=nvda,rxrx"
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert [item["symbol"] for item in payload["items"]] == ["RXRX"]
    assert captured["symbols"] == ["NVDA", "RXRX"]
    assert captured["sector"] == "Healthcare"
    assert captured["market_cap_tier"] == "Small"


def test_screener_endpoint_rejects_invalid_symbol():
    resp = client.get("/api/v1/stocks/screener?symbols=BAD$TICKER")
    assert resp.status_code == 400


def test_screener_discover_endpoint_triggers_expand_and_validates_params(monkeypatch):
    captured = {}

    async def _fake_get_screener_data(**kwargs):
        captured.update(kwargs)
        now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()
        return get_screener_stocks(
            symbols=["NVDA", "RXRX"],
            ticker_factory=_fake_ticker_factory(_sample_records()),
            now_ts=now_ts,
        )

    monkeypatch.setattr(stocks, "get_screener_data", _fake_get_screener_data)

    resp = client.post(
        "/api/v1/stocks/screener/discover?target_sector=Technology&target_market_cap=Mega&batch_size=15&extra_symbols=amd"
    )
    assert resp.status_code == 200
    assert captured["expand"] is True
    assert captured["batch_size"] == 15
    assert captured["target_sector"] == "Technology"
    assert captured["target_market_cap"] == "Mega"
    assert captured["extra_symbols"] == ["AMD"]


def test_priority_queue_discovers_via_yf_screen_persists_sqlite_and_expands(tmp_path):
    db_file = str(tmp_path / "screener_pq.db")
    init_database(db_file)
    now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()

    records = _sample_records()
    for sym, sector in (
        ("AMZN", "Consumer Cyclical"),
        ("BRK-B", "Financial Services"),
        ("GE", "Industrials"),
        ("GOOGL", "Communication Services"),
        ("WMT", "Consumer Defensive"),
        ("XOM", "Energy"),
        ("SPCX", "Industrials"),
    ):
        records[sym] = {
            "info": {
                "shortName": f"{sym} Corp.",
                "sector": sector,
                "marketCap": 400_000_000_000.0,
                "currentPrice": 100.0,
                "targetMeanPrice": 120.0,
                "numberOfAnalystOpinions": 25,
            },
            "rating_dates": ["2026-11-12T10:00:00Z"],
        }
    records.update(
        {
            "AAPL": {
                "info": {
                    "shortName": "Apple Inc.",
                    "sector": "Technology",
                    "marketCap": 3_400_000_000_000.0,
                    "currentPrice": 220.0,
                    "targetMeanPrice": 250.0,
                    "numberOfAnalystOpinions": 40,
                },
                "rating_dates": ["2026-11-12T10:00:00Z"],
            },
            "MSFT": {
                "info": {
                    "shortName": "Microsoft Corp.",
                    "sector": "Technology",
                    "marketCap": 3_100_000_000_000.0,
                    "currentPrice": 400.0,
                    "targetMeanPrice": 460.0,
                    "numberOfAnalystOpinions": 45,
                },
                "rating_dates": ["2026-11-13T10:00:00Z"],
            },
            "LLY": {
                "info": {
                    "shortName": "Eli Lilly",
                    "sector": "Healthcare",
                    "marketCap": 780_000_000_000.0,
                    "currentPrice": 800.0,
                    "targetMeanPrice": 960.0,
                    "numberOfAnalystOpinions": 28,
                },
                "rating_dates": ["2026-11-12T10:00:00Z"],
            },
            "DISC1": {
                "info": {
                    "shortName": "Discovered One Corp.",
                    "sector": "Technology",
                    "marketCap": 500_000_000_000.0,
                    "currentPrice": 50.0,
                    "targetMeanPrice": 70.0,
                    "numberOfAnalystOpinions": 18,
                },
                "rating_dates": ["2026-11-13T10:00:00Z"],
            },
            "NOANALYST": {
                "info": {
                    "shortName": "No Coverage Corp",
                    "sector": "Energy",
                    "marketCap": 500_000_000.0,
                    "currentPrice": 10.0,
                },
            },
        }
    )

    screen_calls = []

    def _fake_screen(query, **kwargs):
        screen_calls.append((query, kwargs))
        if len(screen_calls) == 1:
            return {
                "quotes": [
                    {
                        "symbol": "DISC1",
                        "shortName": "Discovered One Corp.",
                        "longName": "Discovered One Corporation",
                        "sector": "Technology",
                        "exchDisp": "NASDAQ",
                        "marketCap": 500_000_000_000.0,
                        "quoteType": "EQUITY",
                    },
                    {
                        "symbol": "IGNOREDOPT",
                        "shortName": "Ignored Option",
                        "quoteType": "OPTION",
                    },
                ]
            }
        return {"quotes": []}

    # Cold load evaluates top K=3 from core universe + runs 1st Yahoo discovery pass.
    first = get_screener_stocks(
        batch_size=3,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=_fake_screen,
        now_ts=now_ts,
    )
    assert len(screen_calls) == 1
    assert screen_calls[0][0] == DEFAULT_DISCOVERY_PROFILES[0]
    assert first.batch_processed == 3
    assert first.evaluated_count == 3
    assert first.discovered_count >= 1
    assert first.universe_total > 70
    assert first.pending_in_queue > 0
    # Discovered ticker also entered SQLite stock_directory for autocomplete.
    dir_hits = search_local_directory("Discovered One", limit=5, db_path=db_file)
    assert dir_hits and dir_hits[0].symbol == "DISC1"

    # Immediate revisit reads cached SQLite snapshots without evaluating another batch.
    second = get_screener_stocks(
        batch_size=3,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=_fake_screen,
        now_ts=now_ts + 30.0,
    )
    assert second.cached is True
    assert second.batch_processed == 0
    assert second.evaluated_count == 3

    # Adding a portfolio transaction & watched symbol boosts those tickers to the front on next expand.
    with sqlite_connection(db_file) as conn:
        conn.execute(
            """
            INSERT INTO portfolio_transactions (id, symbol, shares, price, trade_date, created_at)
            VALUES ('tx-1', 'NOANALYST', 10, 10.0, '2026-11-10', '2026-11-10T10:00:00Z')
            """
        )

    third = get_screener_stocks(
        batch_size=4,
        expand=True,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=_fake_screen,
        now_ts=now_ts + 60.0,
    )
    assert len(screen_calls) == 2
    assert screen_calls[1][0] == DEFAULT_DISCOVERY_PROFILES[1]
    assert third.batch_processed == 4
    # NOANALYST has no analyst target coverage, so it failed and received exponential retry backoff.
    with sqlite_connection(db_file) as conn:
        row = conn.execute(
            "SELECT consecutive_failures, next_retry_at FROM screener_universe WHERE symbol = 'NOANALYST'"
        ).fetchone()
    assert row["consecutive_failures"] == 1
    assert row["next_retry_at"] > now_ts + 60.0


def test_targeted_equity_query_expands_sparse_sector_and_market_cap(tmp_path):
    db_file = str(tmp_path / "screener_targeted.db")
    init_database(db_file)
    now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()

    records = {
        "SMENR": {
            "info": {
                "shortName": "Small Solar Co.",
                "sector": "Energy",
                "marketCap": 650_000_000.0,
                "currentPrice": 10.0,
                "targetMeanPrice": 14.0,
                "numberOfAnalystOpinions": 6,
            },
            "rating_dates": ["2026-11-12T10:00:00Z"],
        }
    }

    captured_queries = []

    def _fake_screen(query, **kwargs):
        captured_queries.append((query, kwargs))
        if not isinstance(query, str):
            return {
                "quotes": [
                    {
                        "symbol": "SMENR",
                        "shortName": "Small Solar Co.",
                        "sector": "Energy",
                        "marketCap": 650_000_000.0,
                        "quoteType": "EQUITY",
                    }
                ]
            }
        return {"quotes": []}

    resp = get_screener_stocks(
        sector="Energy",
        market_cap_tier="Small",
        batch_size=5,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=_fake_screen,
        now_ts=now_ts,
    )

    assert len(captured_queries) == 2
    targeted_query, targeted_kwargs = captured_queries[1]
    assert not isinstance(targeted_query, str)
    query_dict = targeted_query.to_dict()
    assert "Energy" in str(query_dict)
    assert "2000000000" in str(query_dict)
    assert targeted_kwargs["size"] == 30
    assert [item.symbol for item in resp.items] == ["SMENR"]
    assert resp.items[0].market_cap_tier == "Small"
    assert resp.items[0].upside_percent == 40.0
