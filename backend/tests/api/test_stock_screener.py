from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import stocks
from app.core.config import settings
from app.db.database import init_database, reset_initialized_paths, sqlite_connection
from app.main import app
from app.services import stock_screener as screener_service
from app.services.stock_directory import search_local_directory
from app.services.stock_screener import (
    DEFAULT_DISCOVERY_PROFILES,
    FAILURE_BACKOFF_BASE_SECONDS,
    FAILURE_BACKOFF_MAX_SECONDS,
    SCREENER_CACHE_TTL_SECONDS,
    QueuedScreenerCandidate,
    _build_targeted_equity_query,
    _select_priority_batch,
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


def _candidate(
    symbol: str,
    *,
    sector: str = "Technology",
    cap: str = "Large",
    priority: float = 80.0,
    last_refreshed_at: float | None = None,
    snapshot_updated_at: float | None = None,
) -> QueuedScreenerCandidate:
    return QueuedScreenerCandidate(
        symbol=symbol,
        fallback_name=f"{symbol} Corp",
        fallback_sector=sector,
        market_cap_tier=cap,
        source="core",
        priority_score=priority,
        last_refreshed_at=last_refreshed_at,
        consecutive_failures=0,
        next_retry_at=0.0,
        snapshot_updated_at=snapshot_updated_at,
        snapshot_sector=sector if snapshot_updated_at is not None else None,
        snapshot_cap_tier=cap if snapshot_updated_at is not None else None,
    )


def test_select_priority_batch_enforces_exact_queue_ordering_and_refresh_modes():
    now_ts = 1_000_000.0
    candidates = [
        _candidate("FRESH_OLD", priority=95.0, last_refreshed_at=now_ts - 200.0, snapshot_updated_at=now_ts - 200.0),
        _candidate("FRESH_NEW", priority=95.0, last_refreshed_at=now_ts - 50.0, snapshot_updated_at=now_ts - 50.0),
        _candidate("STALE_LOW", priority=60.0, last_refreshed_at=now_ts - SCREENER_CACHE_TTL_SECONDS - 10.0, snapshot_updated_at=now_ts - SCREENER_CACHE_TTL_SECONDS - 10.0),
        _candidate("STALE_HIGH", priority=90.0, last_refreshed_at=now_ts - SCREENER_CACHE_TTL_SECONDS - 5.0, snapshot_updated_at=now_ts - SCREENER_CACHE_TTL_SECONDS - 5.0),
        _candidate("UNSEEN_OTHER", sector="Energy", cap="Mid", priority=99.0),
        _candidate("UNSEEN_SEG_LO", sector="Healthcare", cap="Mega", priority=75.0),
        _candidate("UNSEEN_SEG_HI", sector="Healthcare", cap="Mega", priority=92.0),
        _candidate("EXTRA_NEW", sector="Financials", cap="Small", priority=50.0),
    ]

    # When evaluated_count > 0 with expand=True and a target segment:
    # 1) extra_symbols missing snapshot first
    # 2) segment-matching unseen (highest priority first)
    # 3) remaining unseen / stale sorted by freshness bucket -> -priority -> oldest_ts -> symbol
    batch = _select_priority_batch(
        candidates,
        batch_size=8,
        now_ts=now_ts,
        extra_symbols={"EXTRA_NEW"},
        sector="Healthcare",
        market_cap_tier="Mega",
        evaluated_count=4,
        refresh=False,
        expand=True,
    )
    assert [c.symbol for c in batch] == [
        "EXTRA_NEW",
        "UNSEEN_SEG_HI",
        "UNSEEN_SEG_LO",
        "UNSEEN_OTHER",
        "STALE_HIGH",
        "STALE_LOW",
    ]

    # Without expand or segment filter and refresh=False: only stale snapshots are selected
    stale_only = _select_priority_batch(
        candidates,
        batch_size=5,
        now_ts=now_ts,
        extra_symbols=set(),
        sector=None,
        market_cap_tier=None,
        evaluated_count=4,
        refresh=False,
        expand=False,
    )
    assert [c.symbol for c in stale_only] == ["STALE_HIGH", "STALE_LOW"]

    # With refresh=True: even fresh snapshots are eligible, breaking same-priority ties by oldest_ts
    forced_refresh = _select_priority_batch(
        candidates[:2],
        batch_size=2,
        now_ts=now_ts,
        extra_symbols=set(),
        sector=None,
        market_cap_tier=None,
        evaluated_count=2,
        refresh=True,
        expand=False,
    )
    assert [c.symbol for c in forced_refresh] == ["FRESH_OLD", "FRESH_NEW"]


def test_screener_exponential_backoff_ceiling_and_recovery_reset(tmp_path):
    db_file = str(tmp_path / "screener_backoff.db")
    init_database(db_file)
    base_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()

    records: dict[str, dict] = {
        "FLAKY": {"error": True},
    }

    def empty_screen(*_args, **_kwargs):
        return {"quotes": []}

    # Failure 1 via extra_symbols -> backoff 1800s (30m)
    get_screener_stocks(
        extra_symbols=["FLAKY"],
        batch_size=1,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=empty_screen,
        now_ts=base_ts,
    )
    with sqlite_connection(db_file) as conn:
        row1 = conn.execute(
            "SELECT consecutive_failures, next_retry_at FROM screener_universe WHERE symbol = 'FLAKY'"
        ).fetchone()
    assert row1["consecutive_failures"] == 1
    assert row1["next_retry_at"] == pytest.approx(base_ts + FAILURE_BACKOFF_BASE_SECONDS)

    # While still inside backoff window, normal discovery/queue skips FLAKY (extra_symbols absent)
    eval_calls: list[str] = []

    def tracking_factory(sym: str):
        eval_calls.append(sym)
        return _fake_ticker_factory(records)(sym)

    # Trigger failures #2..#6 using extra_symbols so reset_retry allows us to hit the max ceiling
    expected_backoffs = [
        FAILURE_BACKOFF_BASE_SECONDS * 2,
        FAILURE_BACKOFF_BASE_SECONDS * 4,
        FAILURE_BACKOFF_BASE_SECONDS * 8,
        FAILURE_BACKOFF_BASE_SECONDS * 16,  # 28800 clamped to 21600
        FAILURE_BACKOFF_MAX_SECONDS,
    ]
    t = base_ts
    for idx, expected_delay in enumerate(expected_backoffs, start=2):
        t += 10.0
        get_screener_stocks(
            extra_symbols=["FLAKY"],
            batch_size=1,
            db_path=db_file,
            ticker_factory=tracking_factory,
            screen_factory=empty_screen,
            now_ts=t,
        )
        with sqlite_connection(db_file) as conn:
            row = conn.execute(
                "SELECT consecutive_failures, next_retry_at FROM screener_universe WHERE symbol = 'FLAKY'"
            ).fetchone()
        assert row["consecutive_failures"] == idx
        assert row["next_retry_at"] == pytest.approx(t + min(FAILURE_BACKOFF_MAX_SECONDS, expected_delay))

    # Next regular queue run before next_retry_at must NOT evaluate FLAKY
    eval_calls.clear()
    get_screener_stocks(
        batch_size=1,
        db_path=db_file,
        ticker_factory=tracking_factory,
        screen_factory=empty_screen,
        now_ts=t + 60.0,
    )
    assert "FLAKY" not in eval_calls

    # Once FLAKY recovers and returns valid analyst data, consecutive_failures & next_retry_at reset
    records["FLAKY"] = {
        "info": {
            "shortName": "Flaky No More Inc.",
            "sector": "Technology",
            "marketCap": 25_000_000_000.0,
            "currentPrice": 50.0,
            "targetMeanPrice": 75.0,
            "numberOfAnalystOpinions": 10,
        },
        "rating_dates": ["2026-11-14T10:00:00Z"],
    }
    resp = get_screener_stocks(
        extra_symbols=["FLAKY"],
        batch_size=1,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=empty_screen,
        now_ts=t + 120.0,
    )
    assert [item.symbol for item in resp.items] == ["FLAKY"]
    assert resp.items[0].upside_percent == 50.0

    with sqlite_connection(db_file) as conn:
        recovered = conn.execute(
            "SELECT consecutive_failures, next_retry_at FROM screener_universe WHERE symbol = 'FLAKY'"
        ).fetchone()
    assert recovered["consecutive_failures"] == 0
    assert recovered["next_retry_at"] == 0.0


def test_screener_watchlist_news_sync_state_and_malformed_snapshot_resilience(tmp_path):
    db_file = str(tmp_path / "screener_watchlist.db")
    init_database(db_file)
    now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()

    with sqlite_connection(db_file) as conn:
        conn.execute(
            "INSERT INTO news_sync_state (symbol, last_fetched_at, is_watched) VALUES (?, ?, 1)",
            ("WLVW", now_ts),
        )
        conn.execute(
            """
            INSERT INTO screener_snapshots (
                symbol, sector, market_cap_tier, upside_percent, freshness_weight, item_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("CORRUPT", "Technology", "Large", 10.0, 0.9, "{not valid json", now_ts),
        )

    records = {
        "WLVW": {
            "info": {
                "shortName": "Watchlist View Corp",
                "sector": "Industrials",
                "marketCap": 15_000_000_000.0,
                "currentPrice": 40.0,
                "targetMeanPrice": 52.0,
                "numberOfAnalystOpinions": 7,
            },
            "rating_dates": ["2026-11-13T10:00:00Z"],
        }
    }

    resp = get_screener_stocks(
        batch_size=3,
        expand=True,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=lambda *_a, **_k: {"quotes": []},
        now_ts=now_ts,
    )

    assert [item.symbol for item in resp.items] == ["WLVW"]
    assert resp.items[0].upside_percent == 30.0
    with sqlite_connection(db_file) as conn:
        wl_row = conn.execute(
            "SELECT source, priority_score FROM screener_universe WHERE symbol = 'WLVW'"
        ).fetchone()
    assert wl_row["source"] == "watchlist"
    assert wl_row["priority_score"] == pytest.approx(94.0)


def test_screener_discovery_profile_cursor_wraps_and_survives_yf_screen_error(tmp_path):
    db_file = str(tmp_path / "screener_cursor.db")
    init_database(db_file)
    now_ts = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp()

    records = {
        "AAPL": {
            "info": {
                "shortName": "Apple Inc.",
                "sector": "Technology",
                "marketCap": 3_400_000_000_000.0,
                "currentPrice": 200.0,
                "targetMeanPrice": 240.0,
                "numberOfAnalystOpinions": 25,
            },
            "rating_dates": ["2026-11-13T10:00:00Z"],
        }
    }
    seen_profiles: list[str] = []

    def flaky_screen(query, **_kwargs):
        if isinstance(query, str):
            seen_profiles.append(query)
            if len(seen_profiles) == 1:
                raise RuntimeError("Yahoo screener 503")
        return {"quotes": []}

    # Even when profile 0 throws, core/extra evaluation still succeeds & cursor still advances!
    first = get_screener_stocks(
        extra_symbols=["AAPL"],
        batch_size=2,
        db_path=db_file,
        ticker_factory=_fake_ticker_factory(records),
        screen_factory=flaky_screen,
        now_ts=now_ts,
    )
    assert [item.symbol for item in first.items] == ["AAPL"]

    # Step through remaining discovery profiles to confirm exact rotation & modulo wrap-around
    for step in range(1, len(DEFAULT_DISCOVERY_PROFILES) + 1):
        get_screener_stocks(
            expand=True,
            batch_size=1,
            db_path=db_file,
            ticker_factory=_fake_ticker_factory(records),
            screen_factory=flaky_screen,
            now_ts=now_ts + step,
        )

    assert len(seen_profiles) == len(DEFAULT_DISCOVERY_PROFILES) + 1
    assert seen_profiles[: len(DEFAULT_DISCOVERY_PROFILES)] == list(DEFAULT_DISCOVERY_PROFILES)
    assert seen_profiles[-1] == DEFAULT_DISCOVERY_PROFILES[0]


def test_build_targeted_equity_query_handles_all_caps_and_unknown_sector():
    assert _build_targeted_equity_query(sector="Crypto", market_cap_tier="Large") is None

    mega_q = _build_targeted_equity_query(sector="Technology", market_cap_tier="Mega")
    large_q = _build_targeted_equity_query(sector="healthcare", market_cap_tier="Large")
    mid_q = _build_targeted_equity_query(sector="Financial Services", market_cap_tier="Mid")
    small_q = _build_targeted_equity_query(sector=None, market_cap_tier="Small")

    assert mega_q is not None and "200000000000" in str(mega_q.to_dict())
    assert large_q is not None and "Healthcare" in str(large_q.to_dict()) and "10000000000" in str(large_q.to_dict())
    assert mid_q is not None and "2000000000" in str(mid_q.to_dict()) and "10000000000" in str(mid_q.to_dict())
    assert small_q is not None and "2000000000" in str(small_q.to_dict())


def test_http_screener_and_discover_endpoints_end_to_end_with_isolated_sqlite(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_file = tmp_path / "screener_http_e2e.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_file))
    init_database(str(db_file))

    records = {
        "AAPL": {
            "info": {
                "shortName": "Apple Inc.",
                "sector": "Technology",
                "marketCap": 3_400_000_000_000.0,
                "currentPrice": 200.0,
                "targetMeanPrice": 260.0,
                "numberOfAnalystOpinions": 30,
            },
            "rating_dates": ["2026-11-12T10:00:00Z"],
        },
        "XOM": {
            "info": {
                "shortName": "Exxon Mobil Corp",
                "sector": "Energy",
                "marketCap": 480_000_000_000.0,
                "currentPrice": 110.0,
                "targetMeanPrice": 132.0,
                "numberOfAnalystOpinions": 19,
            },
            "rating_dates": ["2026-11-13T10:00:00Z"],
        },
        "DISCE": {
            "info": {
                "shortName": "Discovery Energy Co",
                "sector": "Energy",
                "marketCap": 6_000_000_000.0,
                "currentPrice": 25.0,
                "targetMeanPrice": 35.0,
                "numberOfAnalystOpinions": 8,
            },
            "rating_dates": ["2026-11-14T08:00:00Z"],
        },
    }

    monkeypatch.setattr(screener_service.yf, "Ticker", _fake_ticker_factory(records))
    monkeypatch.setattr(
        screener_service.yf,
        "screen",
        lambda query, **_kw: (
            {
                "quotes": [
                    {
                        "symbol": "DISCE",
                        "shortName": "Discovery Energy Co",
                        "sector": "Energy",
                        "marketCap": 6_000_000_000.0,
                        "quoteType": "EQUITY",
                    }
                ]
            }
            if not isinstance(query, str)
            else {"quotes": []}
        ),
    )

    resp = client.get("/api/v1/stocks/screener?extra_symbols=AAPL&batch_size=3&sort_by=upside_desc")
    assert resp.status_code == 200
    body = resp.json()
    assert body["universe_total"] >= 70
    assert body["evaluated_count"] >= 1
    assert any(item["symbol"] == "AAPL" for item in body["items"])

    disc = client.post(
        "/api/v1/stocks/screener/discover?target_sector=Energy&target_market_cap=Mid&batch_size=5"
    )
    assert disc.status_code == 200
    disc_body = disc.json()
    assert disc_body["discovered_count"] >= 1
    assert any(item["symbol"] == "DISCE" for item in disc_body["items"])

    # FastAPI query bounds and invalid symbol validation
    assert client.get("/api/v1/stocks/screener?batch_size=0").status_code == 422
    assert client.get("/api/v1/stocks/screener?batch_size=51").status_code == 422
    assert client.post("/api/v1/stocks/screener/discover?batch_size=0").status_code == 422
    assert client.get("/api/v1/stocks/screener?symbols=BAD%20TICKER!").status_code == 400
    assert client.get("/api/v1/stocks/screener?extra_symbols=BAD%20TICKER!").status_code == 400
    reset_initialized_paths()
