import asyncio
import heapq
import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import yfinance as yf
from pydantic import ValidationError
from yfinance import EquityQuery

from app.db.database import sqlite_connection
from app.schemas.stock import (
    MarketCapTier,
    ScreenerSignal,
    StockScreenerItem,
    StockScreenerResponse,
    StockSearchResult,
)
from app.services.market_valuation import (
    RECOVERABLE_YAHOO_ERRORS,
    compute_base_target_freshness,
    extract_latest_rating_info,
    positive_finite,
)
from app.services.news_decay import get_current_timestamp
from app.services.stock_directory import upsert_directory_entries

logger = logging.getLogger(__name__)

SCREENER_CACHE_TTL_SECONDS = 900.0
DISCOVERY_TTL_SECONDS = 3600.0
DEFAULT_SCREENER_BATCH_SIZE = 25
MAX_SCREENER_BATCH_SIZE = 50
MAX_SCREENER_WORKERS = 12
MAX_SCREENER_CUSTOM_SYMBOLS = 100
MIN_SEGMENT_SNAPSHOTS = 12
FAILURE_BACKOFF_BASE_SECONDS = 1800.0
FAILURE_BACKOFF_MAX_SECONDS = 21600.0

MEGA_CAP_MIN = 200_000_000_000.0
LARGE_CAP_MIN = 10_000_000_000.0
MID_CAP_MIN = 2_000_000_000.0
STALE_TARGET_AGE_DAYS = 45.0
MARKET_CAP_TIER_ORDER: tuple[MarketCapTier, ...] = ("Mega", "Large", "Mid", "Small")

_UTC = timezone(timedelta(0))
_VALID_SYMBOL_RE = re.compile(r"^[A-Z0-9.-]{1,12}$")
_ALLOWED_QUOTE_TYPES = {"EQUITY", ""}

DEFAULT_DISCOVERY_PROFILES: tuple[str, ...] = (
    "most_actives",
    "undervalued_large_caps",
    "growth_technology_stocks",
    "undervalued_growth_stocks",
    "aggressive_small_caps",
    "small_cap_gainers",
    "day_gainers",
)

YAHOO_EQUITY_SECTORS: frozenset[str] = frozenset(
    {
        "Technology",
        "Healthcare",
        "Financial Services",
        "Consumer Cyclical",
        "Consumer Defensive",
        "Communication Services",
        "Industrials",
        "Energy",
        "Basic Materials",
        "Utilities",
        "Real Estate",
    }
)


@dataclass(frozen=True)
class UniverseEntry:
    """Default screener ticker entry with fallback company name and sector."""

    symbol: str
    fallback_name: str
    fallback_sector: str


@dataclass(frozen=True)
class QueuedScreenerCandidate:
    """In-memory projection of a candidate row from SQLite screener_universe."""

    symbol: str
    fallback_name: str
    fallback_sector: str
    market_cap_tier: MarketCapTier
    source: str
    priority_score: float
    last_refreshed_at: float | None
    consecutive_failures: int
    next_retry_at: float
    snapshot_updated_at: float | None
    snapshot_sector: str | None
    snapshot_cap_tier: MarketCapTier | None


DEFAULT_SCREENER_UNIVERSE: tuple[UniverseEntry, ...] = (
    # Technology (Mega -> Small)
    UniverseEntry("NVDA", "NVIDIA Corp.", "Technology"),
    UniverseEntry("AAPL", "Apple Inc.", "Technology"),
    UniverseEntry("MSFT", "Microsoft Corp.", "Technology"),
    UniverseEntry("AVGO", "Broadcom Inc.", "Technology"),
    UniverseEntry("AMD", "Advanced Micro Devices, Inc.", "Technology"),
    UniverseEntry("ORCL", "Oracle Corp.", "Technology"),
    UniverseEntry("CRM", "Salesforce, Inc.", "Technology"),
    UniverseEntry("ADBE", "Adobe Inc.", "Technology"),
    UniverseEntry("PLTR", "Palantir Technologies Inc.", "Technology"),
    UniverseEntry("CRWD", "CrowdStrike Holdings", "Technology"),
    UniverseEntry("SNOW", "Snowflake Inc.", "Technology"),
    UniverseEntry("NET", "Cloudflare Inc.", "Technology"),
    UniverseEntry("DOCN", "DigitalOcean Holdings", "Technology"),
    UniverseEntry("AI", "C3.ai Inc.", "Technology"),
    # Healthcare (Mega -> Small)
    UniverseEntry("LLY", "Eli Lilly and Co.", "Healthcare"),
    UniverseEntry("NVO", "Novo Nordisk A/S", "Healthcare"),
    UniverseEntry("UNH", "UnitedHealth Group", "Healthcare"),
    UniverseEntry("JNJ", "Johnson & Johnson", "Healthcare"),
    UniverseEntry("ABBV", "AbbVie Inc.", "Healthcare"),
    UniverseEntry("ISRG", "Intuitive Surgical, Inc.", "Healthcare"),
    UniverseEntry("VRTX", "Vertex Pharmaceuticals", "Healthcare"),
    UniverseEntry("MRNA", "Moderna, Inc.", "Healthcare"),
    UniverseEntry("HIMS", "Hims & Hers Health", "Healthcare"),
    UniverseEntry("RXRX", "Recursion Pharmaceuticals", "Healthcare"),
    # Financial Services (Mega -> Small)
    UniverseEntry("BRK-B", "Berkshire Hathaway Inc.", "Financial Services"),
    UniverseEntry("JPM", "JPMorgan Chase & Co.", "Financial Services"),
    UniverseEntry("V", "Visa Inc.", "Financial Services"),
    UniverseEntry("MA", "Mastercard Inc.", "Financial Services"),
    UniverseEntry("GS", "Goldman Sachs Group, Inc.", "Financial Services"),
    UniverseEntry("MS", "Morgan Stanley", "Financial Services"),
    UniverseEntry("PYPL", "PayPal Holdings", "Financial Services"),
    UniverseEntry("COIN", "Coinbase Global, Inc.", "Financial Services"),
    UniverseEntry("SOFI", "SoFi Technologies", "Financial Services"),
    UniverseEntry("UPST", "Upstart Holdings", "Financial Services"),
    # Consumer Cyclical (Mega -> Small)
    UniverseEntry("AMZN", "Amazon.com Inc.", "Consumer Cyclical"),
    UniverseEntry("TSLA", "Tesla Inc.", "Consumer Cyclical"),
    UniverseEntry("HD", "The Home Depot, Inc.", "Consumer Cyclical"),
    UniverseEntry("MCD", "McDonald's Corp.", "Consumer Cyclical"),
    UniverseEntry("SBUX", "Starbucks Corp.", "Consumer Cyclical"),
    UniverseEntry("BKNG", "Booking Holdings Inc.", "Consumer Cyclical"),
    UniverseEntry("ABNB", "Airbnb, Inc.", "Consumer Cyclical"),
    UniverseEntry("NKE", "NIKE Inc.", "Consumer Cyclical"),
    UniverseEntry("ETSY", "Etsy Inc.", "Consumer Cyclical"),
    UniverseEntry("RIVN", "Rivian Automotive", "Consumer Cyclical"),
    # Consumer Defensive (Mega & Large)
    UniverseEntry("WMT", "Walmart Inc.", "Consumer Defensive"),
    UniverseEntry("COST", "Costco Wholesale Corp.", "Consumer Defensive"),
    UniverseEntry("PG", "The Procter & Gamble Company", "Consumer Defensive"),
    UniverseEntry("KO", "The Coca-Cola Company", "Consumer Defensive"),
    UniverseEntry("PEP", "PepsiCo, Inc.", "Consumer Defensive"),
    UniverseEntry("TGT", "Target Corp.", "Consumer Defensive"),
    # Communication Services (Mega -> Small)
    UniverseEntry("GOOGL", "Alphabet Inc.", "Communication Services"),
    UniverseEntry("META", "Meta Platforms Inc.", "Communication Services"),
    UniverseEntry("NFLX", "Netflix Inc.", "Communication Services"),
    UniverseEntry("DIS", "The Walt Disney Company", "Communication Services"),
    UniverseEntry("SPOT", "Spotify Technology S.A.", "Communication Services"),
    UniverseEntry("TMUS", "T-Mobile US, Inc.", "Communication Services"),
    UniverseEntry("SNAP", "Snap Inc.", "Communication Services"),
    UniverseEntry("ROKU", "Roku Inc.", "Communication Services"),
    # Industrials & Aerospace (Mega -> Small)
    UniverseEntry("SPCX", "Space Exploration Technologies Corp.", "Industrials"),
    UniverseEntry("GE", "GE Aerospace", "Industrials"),
    UniverseEntry("CAT", "Caterpillar Inc.", "Industrials"),
    UniverseEntry("BA", "The Boeing Company", "Industrials"),
    UniverseEntry("LMT", "Lockheed Martin Corp.", "Industrials"),
    UniverseEntry("UBER", "Uber Technologies, Inc.", "Industrials"),
    UniverseEntry("RKLB", "Rocket Lab USA", "Industrials"),
    UniverseEntry("ASTS", "AST SpaceMobile, Inc.", "Industrials"),
    UniverseEntry("LUNR", "Intuitive Machines, Inc.", "Industrials"),
    # Energy & Renewables (Mega -> Small)
    UniverseEntry("XOM", "Exxon Mobil Corp.", "Energy"),
    UniverseEntry("CVX", "Chevron Corp.", "Energy"),
    UniverseEntry("SLB", "SLB (Schlumberger)", "Energy"),
    UniverseEntry("FSLR", "First Solar Inc.", "Energy"),
    UniverseEntry("ENPH", "Enphase Energy", "Energy"),
    UniverseEntry("PLUG", "Plug Power Inc.", "Energy"),
)

_UNIVERSE_BY_SYMBOL = {entry.symbol: entry for entry in DEFAULT_SCREENER_UNIVERSE}
_ITEM_CACHE: dict[str, tuple[float, StockScreenerItem | None]] = {}

SORT_KEY_EXTRACTORS: dict[str, tuple[Callable[[StockScreenerItem], Any], bool]] = {
    "upside_desc": (lambda item: (item.upside_percent, item.market_cap or 0.0), True),
    "upside_asc": (lambda item: (item.upside_percent, -(item.market_cap or 0.0)), False),
    "market_cap_desc": (
        lambda item: (item.market_cap if item.market_cap is not None else -1.0, item.upside_percent),
        True,
    ),
    "freshness_desc": (lambda item: (item.freshness_weight, item.upside_percent), True),
    "symbol_asc": (lambda item: item.symbol, False),
}


def _compute_core_seed_priorities() -> dict[str, float]:
    """Assign balanced sector-interleaved priority scores so the top-K initial batch spans all sectors."""
    per_sector_index: dict[str, int] = {}
    priorities: dict[str, float] = {}
    for entry in DEFAULT_SCREENER_UNIVERSE:
        idx = per_sector_index.get(entry.fallback_sector, 0)
        per_sector_index[entry.fallback_sector] = idx + 1
        priorities[entry.symbol] = max(60.0, 89.0 - idx * 2.0)
    return priorities


_CORE_SEED_PRIORITIES = _compute_core_seed_priorities()


def clear_screener_cache() -> None:
    """Clear the in-memory screener item TTL cache."""
    _ITEM_CACHE.clear()


def classify_market_cap_tier(market_cap: float | None) -> MarketCapTier:
    """Map a numeric market capitalization (USD) to Mega/Large/Mid/Small."""
    if market_cap is None or market_cap <= 0:
        return "Unknown"
    if market_cap >= MEGA_CAP_MIN:
        return "Mega"
    if market_cap >= LARGE_CAP_MIN:
        return "Large"
    if market_cap >= MID_CAP_MIN:
        return "Mid"
    return "Small"


def assess_screener_signal(
    *,
    market_cap_tier: MarketCapTier,
    upside_percent: float,
    rating_age_days: float | None,
    analyst_count: int | None,
) -> tuple[ScreenerSignal, str]:
    """Classify target upside vs. market-cap risk and rating recency."""
    if rating_age_days is not None and rating_age_days > STALE_TARGET_AGE_DAYS:
        days_int = round(rating_age_days)
        return (
            "stale_target",
            f"Latest analyst rating is {days_int} days old; verify recent catalysts before acting.",
        )

    if upside_percent <= -5.0:
        return (
            "overextended",
            "Current price already trades above the average analyst target price.",
        )

    if market_cap_tier in {"Small", "Mid"} and upside_percent >= 25.0:
        return (
            "speculative_upside",
            (
                f"{market_cap_tier}-cap stock with steep +{upside_percent:.1f}% implied upside; "
                "higher execution, liquidity, or target-lag risk."
            ),
        )

    if market_cap_tier in {"Mega", "Large"} and upside_percent >= 10.0:
        coverage = (
            f" across {analyst_count} analysts"
            if analyst_count is not None and analyst_count > 0
            else ""
        )
        return (
            "high_conviction",
            (
                f"{market_cap_tier}-cap leader with +{upside_percent:.1f}% analyst upside"
                f"{coverage} and fresh rating coverage."
            ),
        )

    return (
        "balanced",
        "Current price is broadly aligned with consensus analyst targets.",
    )


def fetch_screener_item(
    symbol: str,
    *,
    fallback_name: str = "",
    fallback_sector: str = "Other",
    ticker_factory: Callable[[str], Any] | None = None,
    now_ts: float | None = None,
    refresh: bool = False,
) -> tuple[StockScreenerItem | None, bool]:
    """Fetch and score a single stock screener item, returning (item, was_cached)."""
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        return None, False

    current_time = now_ts if now_ts is not None else get_current_timestamp()
    use_cache = ticker_factory is None and now_ts is None
    if use_cache and not refresh:
        cached = _ITEM_CACHE.get(normalized_symbol)
        if cached is not None and (current_time - cached[0]) < SCREENER_CACHE_TTL_SECONDS:
            return cached[1], True

    item = _load_screener_item_from_yfinance(
        normalized_symbol,
        fallback_name=fallback_name,
        fallback_sector=fallback_sector,
        ticker_factory=ticker_factory or yf.Ticker,
        now_ts=current_time,
    )
    if use_cache:
        _ITEM_CACHE[normalized_symbol] = (current_time, item)
    return item, False


async def get_screener_stocks_async(
    *,
    symbols: Sequence[str] | None = None,
    extra_symbols: Sequence[str] | None = None,
    sector: str | None = None,
    market_cap_tier: MarketCapTier | None = None,
    target_sector: str | None = None,
    target_market_cap: MarketCapTier | None = None,
    sort_by: str = "upside_desc",
    refresh: bool = False,
    expand: bool = False,
    batch_size: int = DEFAULT_SCREENER_BATCH_SIZE,
    db_path: str | None = None,
    ticker_factory: Callable[[str], Any] | None = None,
    screen_factory: Callable[..., Any] | None = None,
    now_ts: float | None = None,
) -> StockScreenerResponse:
    """Async wrapper running screener priority-queue collection in a worker thread."""
    return await asyncio.to_thread(
        get_screener_stocks,
        symbols=symbols,
        extra_symbols=extra_symbols,
        sector=sector,
        market_cap_tier=market_cap_tier,
        target_sector=target_sector,
        target_market_cap=target_market_cap,
        sort_by=sort_by,
        refresh=refresh,
        expand=expand,
        batch_size=batch_size,
        db_path=db_path,
        ticker_factory=ticker_factory,
        screen_factory=screen_factory,
        now_ts=now_ts,
    )


def get_screener_stocks(
    *,
    symbols: Sequence[str] | None = None,
    extra_symbols: Sequence[str] | None = None,
    sector: str | None = None,
    market_cap_tier: MarketCapTier | None = None,
    target_sector: str | None = None,
    target_market_cap: MarketCapTier | None = None,
    sort_by: str = "upside_desc",
    refresh: bool = False,
    expand: bool = False,
    batch_size: int = DEFAULT_SCREENER_BATCH_SIZE,
    db_path: str | None = None,
    ticker_factory: Callable[[str], Any] | None = None,
    screen_factory: Callable[..., Any] | None = None,
    now_ts: float | None = None,
) -> StockScreenerResponse:
    """Collect, classify, filter, and sort stocks using explicit symbols or SQLite priority queue."""
    if symbols is not None:
        return _get_explicit_symbols_response(
            symbols=symbols,
            extra_symbols=extra_symbols,
            sector=sector,
            market_cap_tier=market_cap_tier,
            sort_by=sort_by,
            refresh=refresh,
            ticker_factory=ticker_factory,
            now_ts=now_ts,
        )

    return _run_priority_queue_screener(
        extra_symbols=extra_symbols,
        sector=sector,
        market_cap_tier=market_cap_tier,
        target_sector=target_sector,
        target_market_cap=target_market_cap,
        sort_by=sort_by,
        refresh=refresh,
        expand=expand,
        batch_size=batch_size,
        db_path=db_path,
        ticker_factory=ticker_factory,
        screen_factory=screen_factory,
        now_ts=now_ts,
    )


def seed_screener_universe(
    db_path: str | None = None,
    *,
    now_ts: float | None = None,
) -> int:
    """Idempotently populate screener_universe with curated core stocks and active watchlist tickers."""
    current_time = now_ts if now_ts is not None else get_current_timestamp()
    rows = [
        (
            entry.symbol,
            entry.fallback_name,
            entry.fallback_sector,
            "Unknown",
            "core",
            _CORE_SEED_PRIORITIES.get(entry.symbol, 70.0),
            current_time,
        )
        for entry in DEFAULT_SCREENER_UNIVERSE
    ]
    with sqlite_connection(db_path) as conn:
        inserted = _upsert_universe_rows_conn(conn, rows, boost_existing=False)
        watched_count = _sync_watchlist_and_portfolio_conn(conn, current_time)
    return inserted + watched_count


def _run_priority_queue_screener(
    *,
    extra_symbols: Sequence[str] | None,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    target_sector: str | None,
    target_market_cap: MarketCapTier | None,
    sort_by: str,
    refresh: bool,
    expand: bool,
    batch_size: int,
    db_path: str | None,
    ticker_factory: Callable[[str], Any] | None,
    screen_factory: Callable[..., Any] | None,
    now_ts: float | None,
) -> StockScreenerResponse:
    current_time = now_ts if now_ts is not None else get_current_timestamp()
    safe_batch = max(1, min(int(batch_size), MAX_SCREENER_BATCH_SIZE))
    clean_extra = _normalize_symbol_list(extra_symbols)
    clean_sector = _normalize_sector_filter(target_sector or sector)
    clean_cap = _normalize_cap_filter(target_market_cap or market_cap_tier)

    with sqlite_connection(db_path) as conn:
        _upsert_universe_rows_conn(
            conn,
            [
                (
                    entry.symbol,
                    entry.fallback_name,
                    entry.fallback_sector,
                    "Unknown",
                    "core",
                    _CORE_SEED_PRIORITIES.get(entry.symbol, 70.0),
                    current_time,
                )
                for entry in DEFAULT_SCREENER_UNIVERSE
            ],
            boost_existing=False,
        )
        _sync_watchlist_and_portfolio_conn(conn, current_time)
        if clean_extra:
            _upsert_universe_rows_conn(
                conn,
                [
                    (
                        symbol,
                        _UNIVERSE_BY_SYMBOL.get(symbol, UniverseEntry(symbol, symbol, "Other")).fallback_name,
                        _UNIVERSE_BY_SYMBOL.get(symbol, UniverseEntry(symbol, symbol, "Other")).fallback_sector,
                        "Unknown",
                        "user_search",
                        100.0,
                        current_time,
                    )
                    for symbol in clean_extra
                ],
                boost_existing=True,
                reset_retry=True,
            )

        evaluated_count = conn.execute("SELECT COUNT(*) FROM screener_snapshots").fetchone()[0]
        segment_count = _count_matching_snapshots_conn(conn, clean_sector, clean_cap)
        last_discovery_at = _get_screener_float_state(conn, "last_discovery_at")
        discovery_cursor = int(_get_screener_float_state(conn, "discovery_cursor") or 0)

    needs_general_discovery = (
        expand
        or evaluated_count == 0
        or last_discovery_at is None
        or (current_time - last_discovery_at) >= DISCOVERY_TTL_SECONDS
    )
    needs_segment_discovery = (clean_sector is not None or clean_cap is not None) and (
        segment_count < MIN_SEGMENT_SNAPSHOTS or expand
    )

    discovered_count = 0
    if needs_general_discovery or needs_segment_discovery:
        discovered_count = _perform_screener_discovery(
            db_path=db_path,
            current_time=current_time,
            discovery_cursor=discovery_cursor,
            run_general=needs_general_discovery,
            sector=clean_sector if needs_segment_discovery else None,
            market_cap_tier=clean_cap if needs_segment_discovery else None,
            screen_factory=screen_factory,
        )

    with sqlite_connection(db_path) as conn:
        candidates = _load_queue_candidates_conn(conn, current_time, extra_set=set(clean_extra))

    selected_batch = _select_priority_batch(
        candidates,
        batch_size=safe_batch,
        now_ts=current_time,
        extra_symbols=set(clean_extra),
        sector=clean_sector,
        market_cap_tier=clean_cap,
        evaluated_count=evaluated_count,
        refresh=refresh,
        expand=expand,
    )

    batch_results: list[tuple[QueuedScreenerCandidate, StockScreenerItem | None]] = []
    if selected_batch:
        batch_results = _evaluate_batch_parallel(
            selected_batch,
            ticker_factory=ticker_factory or yf.Ticker,
            now_ts=current_time,
        )

    with sqlite_connection(db_path) as conn:
        if batch_results:
            _persist_batch_results_conn(conn, batch_results, current_time)
        all_items, oldest_snapshot_ts = _load_all_snapshots_conn(conn)
        universe_total = conn.execute("SELECT COUNT(*) FROM screener_universe").fetchone()[0]
        evaluated_after = conn.execute("SELECT COUNT(*) FROM screener_snapshots").fetchone()[0]
        pending_after = conn.execute(
            "SELECT COUNT(*) FROM screener_universe WHERE last_refreshed_at IS NULL AND next_retry_at <= ?",
            (current_time,),
        ).fetchone()[0]

    generated_at = (
        datetime.fromtimestamp(current_time, tz=_UTC)
        if selected_batch or oldest_snapshot_ts is None
        else datetime.fromtimestamp(oldest_snapshot_ts, tz=_UTC)
    )
    response = _build_screener_response(
        all_items,
        sector=sector,
        market_cap_tier=market_cap_tier,
        sort_by=sort_by,
        cached=(len(selected_batch) == 0 and evaluated_after > 0),
        generated_at=generated_at,
    )
    response.universe_total = universe_total
    response.evaluated_count = evaluated_after
    response.pending_in_queue = pending_after
    response.batch_processed = len(selected_batch)
    response.discovered_count = discovered_count
    return response


def _get_explicit_symbols_response(
    *,
    symbols: Sequence[str],
    extra_symbols: Sequence[str] | None,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    sort_by: str,
    refresh: bool,
    ticker_factory: Callable[[str], Any] | None,
    now_ts: float | None,
) -> StockScreenerResponse:
    """Direct explicit-symbol screener mode preserved for deterministic symbol overrides/tests."""
    target_entries = _resolve_universe_entries(symbols, extra_symbols)
    all_items: list[StockScreenerItem] = []
    any_cached = False

    with ThreadPoolExecutor(max_workers=MAX_SCREENER_WORKERS) as executor:
        futures = [
            executor.submit(
                fetch_screener_item,
                entry.symbol,
                fallback_name=entry.fallback_name,
                fallback_sector=entry.fallback_sector,
                ticker_factory=ticker_factory,
                now_ts=now_ts,
                refresh=refresh,
            )
            for entry in target_entries
        ]
        for future in futures:
            try:
                item, was_cached = future.result(timeout=10.0)
            except (TimeoutError, *RECOVERABLE_YAHOO_ERRORS) as exc:
                logger.debug("Screener worker failed for ticker: %s", exc)
                continue
            any_cached = any_cached or was_cached
            if item is not None:
                all_items.append(item)

    response = _build_screener_response(
        all_items,
        sector=sector,
        market_cap_tier=market_cap_tier,
        sort_by=sort_by,
        cached=any_cached,
    )
    response.universe_total = len(target_entries)
    response.evaluated_count = len(all_items)
    response.pending_in_queue = 0
    response.batch_processed = len(target_entries)
    response.discovered_count = 0
    return response


def _perform_screener_discovery(
    *,
    db_path: str | None,
    current_time: float,
    discovery_cursor: int,
    run_general: bool,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    screen_factory: Callable[..., Any] | None,
) -> int:
    """Discover new public equities from Yahoo Finance screen queries and persist to SQLite."""
    screen_fn = screen_factory or yf.screen
    discovered_universe_rows: list[tuple[Any, ...]] = []
    discovered_dir_entries: list[StockSearchResult] = []
    seen_symbols: set[str] = set()
    next_cursor = discovery_cursor

    queries_to_run: list[tuple[str | EquityQuery, dict[str, Any], float]] = []
    if run_general:
        profile = DEFAULT_DISCOVERY_PROFILES[discovery_cursor % len(DEFAULT_DISCOVERY_PROFILES)]
        next_cursor = discovery_cursor + 1
        queries_to_run.append((profile, {"count": 50}, 68.0))

    if sector is not None or market_cap_tier is not None:
        targeted = _build_targeted_equity_query(sector=sector, market_cap_tier=market_cap_tier)
        if targeted is not None:
            queries_to_run.append(
                (
                    targeted,
                    {"size": 30, "sortField": "intradaymarketcap", "sortAsc": False},
                    92.0,
                )
            )

    for query_obj, query_kwargs, default_priority in queries_to_run:
        try:
            payload = screen_fn(query_obj, **query_kwargs)
        except (TimeoutError, *RECOVERABLE_YAHOO_ERRORS) as exc:
            logger.debug("Yahoo screener discovery failed for %r: %s", query_obj, exc)
            continue

        quotes = payload.get("quotes") if isinstance(payload, Mapping) else getattr(payload, "quotes", None)
        if not isinstance(quotes, Sequence):
            continue

        for quote in quotes:
            parsed = _parse_discovered_quote(
                quote,
                fallback_sector=sector or "Other",
                fallback_cap_tier=market_cap_tier or "Unknown",
                priority_score=default_priority,
                now_ts=current_time,
            )
            if parsed is None:
                continue
            universe_row, dir_entry = parsed
            symbol = universe_row[0]
            if symbol in seen_symbols:
                continue
            seen_symbols.add(symbol)
            discovered_universe_rows.append(universe_row)
            discovered_dir_entries.append(dir_entry)

    inserted = 0
    if discovered_universe_rows:
        with sqlite_connection(db_path) as conn:
            inserted = _upsert_universe_rows_conn(
                conn,
                discovered_universe_rows,
                boost_existing=bool(sector or market_cap_tier),
            )
            _set_screener_state(conn, "last_discovery_at", str(current_time))
            if run_general:
                _set_screener_state(conn, "discovery_cursor", str(next_cursor))
        upsert_directory_entries(discovered_dir_entries, db_path=db_path)
    elif run_general:
        with sqlite_connection(db_path) as conn:
            _set_screener_state(conn, "last_discovery_at", str(current_time))
            _set_screener_state(conn, "discovery_cursor", str(next_cursor))

    return inserted


def _build_targeted_equity_query(
    *,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
) -> EquityQuery | None:
    """Build a Yahoo Finance EquityQuery constrained by region, sector, and/or cap tier."""
    clauses: list[EquityQuery] = [EquityQuery("eq", ["region", "us"])]
    if sector:
        matched_sector = _match_yahoo_sector(sector)
        if matched_sector:
            clauses.append(EquityQuery("eq", ["sector", matched_sector]))
        else:
            return None

    if market_cap_tier == "Mega":
        clauses.append(EquityQuery("gte", ["intradaymarketcap", int(MEGA_CAP_MIN)]))
    elif market_cap_tier == "Large":
        clauses.append(EquityQuery("btwn", ["intradaymarketcap", int(LARGE_CAP_MIN), int(MEGA_CAP_MIN)]))
    elif market_cap_tier == "Mid":
        clauses.append(EquityQuery("btwn", ["intradaymarketcap", int(MID_CAP_MIN), int(LARGE_CAP_MIN)]))
    elif market_cap_tier == "Small":
        clauses.append(EquityQuery("lt", ["intradaymarketcap", int(MID_CAP_MIN)]))

    if len(clauses) == 1:
        return clauses[0]
    return EquityQuery("and", clauses)


def _match_yahoo_sector(sector: str) -> str | None:
    lowered = sector.strip().lower()
    for candidate in YAHOO_EQUITY_SECTORS:
        if candidate.lower() == lowered:
            return candidate
    return None


def _parse_discovered_quote(
    quote: Any,
    *,
    fallback_sector: str,
    fallback_cap_tier: MarketCapTier,
    priority_score: float,
    now_ts: float,
) -> tuple[tuple[Any, ...], StockSearchResult] | None:
    if not isinstance(quote, Mapping):
        return None
    symbol = str(quote.get("symbol") or "").strip().upper()
    if not _VALID_SYMBOL_RE.fullmatch(symbol):
        return None
    quote_type = str(quote.get("quoteType") or "").strip().upper()
    if quote_type and quote_type not in _ALLOWED_QUOTE_TYPES:
        return None

    short_name = str(quote.get("shortName") or quote.get("shortname") or "").strip()
    long_name = str(quote.get("longName") or quote.get("longname") or "").strip()
    display_name = short_name or long_name or symbol
    sector = str(quote.get("sector") or quote.get("sectorDisp") or "").strip() or fallback_sector
    exchange = str(quote.get("exchDisp") or quote.get("exchange") or "").strip()
    raw_cap = positive_finite(quote.get("marketCap"))
    cap_tier = classify_market_cap_tier(raw_cap) if raw_cap is not None else fallback_cap_tier

    # Prioritize liquid larger companies slightly higher within the discovery wave.
    adjusted_priority = priority_score
    if cap_tier == "Mega":
        adjusted_priority += 6.0
    elif cap_tier == "Large":
        adjusted_priority += 3.0

    universe_row = (
        symbol,
        display_name,
        sector,
        cap_tier,
        "yahoo_screen",
        adjusted_priority,
        now_ts,
    )
    aliases = [long_name] if long_name and long_name != display_name else []
    dir_entry = StockSearchResult(
        symbol=symbol,
        name=display_name,
        aliases=aliases,
        exchange=exchange,
        sector=sector if sector != "Other" else "",
        source="yahoo_screen",
    )
    return universe_row, dir_entry


def _select_priority_batch(
    candidates: Sequence[QueuedScreenerCandidate],
    *,
    batch_size: int,
    now_ts: float,
    extra_symbols: set[str],
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    evaluated_count: int,
    refresh: bool,
    expand: bool,
) -> list[QueuedScreenerCandidate]:
    """Select up to K candidates using an explicit priority-queue ordering."""
    eligible: list[QueuedScreenerCandidate] = []
    lowered_sector = sector.lower() if sector else None

    for item in candidates:
        is_extra = item.symbol in extra_symbols
        matches_sector = lowered_sector is None or _candidate_sector(item).lower() == lowered_sector
        matches_cap = market_cap_tier is None or _candidate_cap_tier(item) == market_cap_tier
        matches_segment = matches_sector and matches_cap
        has_snapshot = item.snapshot_updated_at is not None
        is_unseen = item.last_refreshed_at is None
        is_stale = item.last_refreshed_at is not None and (
            now_ts - item.last_refreshed_at >= SCREENER_CACHE_TTL_SECONDS
        )

        if is_extra and (not has_snapshot or is_stale or refresh):
            eligible.append(item)
            continue
        if evaluated_count == 0 or expand:
            if is_unseen or is_stale or refresh:
                eligible.append(item)
            continue
        if (lowered_sector is not None or market_cap_tier is not None) and matches_segment and is_unseen:
            eligible.append(item)
            continue
        if refresh and (is_unseen or is_stale or has_snapshot):
            eligible.append(item)
            continue
        if is_stale and has_snapshot:
            eligible.append(item)

    if not eligible:
        return []

    def _priority_key(item: QueuedScreenerCandidate) -> tuple[int, int, int, float, float, str]:
        is_extra_missing = 0 if (item.symbol in extra_symbols and item.snapshot_updated_at is None) else 1
        matches_sector = lowered_sector is None or _candidate_sector(item).lower() == lowered_sector
        matches_cap = market_cap_tier is None or _candidate_cap_tier(item) == market_cap_tier
        segment_rank = 0 if (matches_sector and matches_cap) else 1

        if item.last_refreshed_at is None:
            freshness_bucket = 0
        elif now_ts - item.last_refreshed_at >= SCREENER_CACHE_TTL_SECONDS:
            freshness_bucket = 1
        else:
            freshness_bucket = 2

        oldest_ts = item.last_refreshed_at if item.last_refreshed_at is not None else 0.0
        return (
            is_extra_missing,
            segment_rank,
            freshness_bucket,
            -item.priority_score,
            oldest_ts,
            item.symbol,
        )

    return heapq.nsmallest(batch_size, eligible, key=_priority_key)


def _evaluate_batch_parallel(
    batch: Sequence[QueuedScreenerCandidate],
    *,
    ticker_factory: Callable[[str], Any],
    now_ts: float,
) -> list[tuple[QueuedScreenerCandidate, StockScreenerItem | None]]:
    results: list[tuple[QueuedScreenerCandidate, StockScreenerItem | None]] = []
    with ThreadPoolExecutor(max_workers=MAX_SCREENER_WORKERS) as executor:
        future_map = [
            (
                candidate,
                executor.submit(
                    _load_screener_item_from_yfinance,
                    candidate.symbol,
                    fallback_name=candidate.fallback_name,
                    fallback_sector=candidate.fallback_sector,
                    ticker_factory=ticker_factory,
                    now_ts=now_ts,
                ),
            )
            for candidate in batch
        ]
        for candidate, future in future_map:
            try:
                item = future.result(timeout=10.0)
            except (TimeoutError, *RECOVERABLE_YAHOO_ERRORS) as exc:
                logger.debug("Screener worker failed for %s: %s", candidate.symbol, exc)
                item = None
            results.append((candidate, item))
    return results


def _persist_batch_results_conn(
    conn: Any,
    batch_results: Sequence[tuple[QueuedScreenerCandidate, StockScreenerItem | None]],
    now_ts: float,
) -> None:
    snapshot_rows = []
    universe_success_rows = []
    universe_failure_rows = []

    for candidate, item in batch_results:
        if item is not None:
            snapshot_rows.append(
                (
                    item.symbol,
                    item.sector,
                    item.market_cap_tier,
                    item.upside_percent,
                    item.freshness_weight,
                    item.model_dump_json(),
                    now_ts,
                )
            )
            universe_success_rows.append(
                (
                    item.name,
                    item.sector,
                    item.market_cap_tier,
                    now_ts,
                    candidate.symbol,
                )
            )
        else:
            next_failures = candidate.consecutive_failures + 1
            backoff = min(
                FAILURE_BACKOFF_MAX_SECONDS,
                FAILURE_BACKOFF_BASE_SECONDS * (2 ** min(next_failures - 1, 5)),
            )
            universe_failure_rows.append(
                (
                    now_ts,
                    next_failures,
                    now_ts + backoff,
                    candidate.symbol,
                )
            )

    if snapshot_rows:
        conn.executemany(
            """
            INSERT INTO screener_snapshots (
                symbol, sector, market_cap_tier, upside_percent, freshness_weight, item_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                sector = excluded.sector,
                market_cap_tier = excluded.market_cap_tier,
                upside_percent = excluded.upside_percent,
                freshness_weight = excluded.freshness_weight,
                item_json = excluded.item_json,
                updated_at = excluded.updated_at
            """,
            snapshot_rows,
        )
    if universe_success_rows:
        conn.executemany(
            """
            UPDATE screener_universe
            SET fallback_name = ?,
                fallback_sector = ?,
                market_cap_tier = ?,
                last_refreshed_at = ?,
                consecutive_failures = 0,
                next_retry_at = 0.0
            WHERE symbol = ?
            """,
            universe_success_rows,
        )
    if universe_failure_rows:
        conn.executemany(
            """
            UPDATE screener_universe
            SET last_refreshed_at = ?,
                consecutive_failures = ?,
                next_retry_at = ?
            WHERE symbol = ?
            """,
            universe_failure_rows,
        )


def _upsert_universe_rows_conn(
    conn: Any,
    rows: Sequence[tuple[Any, ...]],
    *,
    boost_existing: bool,
    reset_retry: bool = False,
) -> int:
    if not rows:
        return 0
    before = conn.execute("SELECT COUNT(*) FROM screener_universe").fetchone()[0]
    if boost_existing:
        retry_clause = "next_retry_at = 0.0," if reset_retry else ""
        conn.executemany(
            f"""
            INSERT INTO screener_universe (
                symbol, fallback_name, fallback_sector, market_cap_tier, source, priority_score, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                fallback_name = CASE WHEN screener_universe.fallback_name IN ('', screener_universe.symbol) THEN excluded.fallback_name ELSE screener_universe.fallback_name END,
                fallback_sector = CASE WHEN screener_universe.fallback_sector IN ('', 'Other') THEN excluded.fallback_sector ELSE screener_universe.fallback_sector END,
                market_cap_tier = CASE WHEN screener_universe.market_cap_tier = 'Unknown' THEN excluded.market_cap_tier ELSE screener_universe.market_cap_tier END,
                {retry_clause}
                priority_score = MAX(screener_universe.priority_score, excluded.priority_score)
            """,
            rows,
        )
    else:
        conn.executemany(
            """
            INSERT INTO screener_universe (
                symbol, fallback_name, fallback_sector, market_cap_tier, source, priority_score, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO NOTHING
            """,
            rows,
        )
    after = conn.execute("SELECT COUNT(*) FROM screener_universe").fetchone()[0]
    return max(0, after - before)


def _sync_watchlist_and_portfolio_conn(conn: Any, now_ts: float) -> int:
    rows = conn.execute(
        """
        SELECT symbol FROM news_sync_state WHERE is_watched = 1
        UNION
        SELECT symbol FROM portfolio_transactions
        """
    ).fetchall()
    universe_rows = []
    for row in rows:
        sym = str(row["symbol"] or "").strip().upper()
        if not _VALID_SYMBOL_RE.fullmatch(sym):
            continue
        seed_info = _UNIVERSE_BY_SYMBOL.get(sym, UniverseEntry(sym, sym, "Other"))
        universe_rows.append(
            (
                sym,
                seed_info.fallback_name,
                seed_info.fallback_sector,
                "Unknown",
                "watchlist",
                94.0,
                now_ts,
            )
        )
    return _upsert_universe_rows_conn(conn, universe_rows, boost_existing=True)


def _load_queue_candidates_conn(
    conn: Any,
    now_ts: float,
    *,
    extra_set: set[str],
) -> list[QueuedScreenerCandidate]:
    rows = conn.execute(
        """
        SELECT u.symbol,
               u.fallback_name,
               u.fallback_sector,
               u.market_cap_tier,
               u.source,
               u.priority_score,
               u.last_refreshed_at,
               u.consecutive_failures,
               u.next_retry_at,
               s.updated_at AS snapshot_updated_at,
               s.sector AS snapshot_sector,
               s.market_cap_tier AS snapshot_cap_tier
        FROM screener_universe AS u
        LEFT JOIN screener_snapshots AS s ON s.symbol = u.symbol
        """
    ).fetchall()

    candidates: list[QueuedScreenerCandidate] = []
    for row in rows:
        sym = row["symbol"]
        next_retry = float(row["next_retry_at"] or 0.0)
        if sym not in extra_set and next_retry > now_ts:
            continue
        candidates.append(
            QueuedScreenerCandidate(
                symbol=sym,
                fallback_name=row["fallback_name"] or sym,
                fallback_sector=row["fallback_sector"] or "Other",
                market_cap_tier=row["market_cap_tier"] or "Unknown",
                source=row["source"] or "core",
                priority_score=float(row["priority_score"] or 50.0),
                last_refreshed_at=(
                    float(row["last_refreshed_at"])
                    if row["last_refreshed_at"] is not None
                    else None
                ),
                consecutive_failures=int(row["consecutive_failures"] or 0),
                next_retry_at=next_retry,
                snapshot_updated_at=(
                    float(row["snapshot_updated_at"])
                    if row["snapshot_updated_at"] is not None
                    else None
                ),
                snapshot_sector=row["snapshot_sector"],
                snapshot_cap_tier=row["snapshot_cap_tier"],
            )
        )
    return candidates


def _load_all_snapshots_conn(conn: Any) -> tuple[list[StockScreenerItem], float | None]:
    rows = conn.execute("SELECT item_json, updated_at FROM screener_snapshots").fetchall()
    items: list[StockScreenerItem] = []
    oldest_ts: float | None = None
    for row in rows:
        try:
            item = StockScreenerItem.model_validate(json.loads(row["item_json"]))
        except (ValueError, ValidationError):
            continue
        items.append(item)
        updated = float(row["updated_at"])
        if oldest_ts is None or updated < oldest_ts:
            oldest_ts = updated
    return items, oldest_ts


def _count_matching_snapshots_conn(
    conn: Any,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
) -> int:
    clauses = []
    params: list[Any] = []
    if sector:
        clauses.append("LOWER(sector) = LOWER(?)")
        params.append(sector)
    if market_cap_tier:
        clauses.append("market_cap_tier = ?")
        params.append(market_cap_tier)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(f"SELECT COUNT(*) FROM screener_snapshots {where_sql}", params).fetchone()[0]


def _get_screener_float_state(conn: Any, key: str) -> float | None:
    row = conn.execute("SELECT value FROM screener_state WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return float(row["value"])
    except (TypeError, ValueError):
        return None


def _set_screener_state(conn: Any, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO screener_state (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


def _candidate_sector(candidate: QueuedScreenerCandidate) -> str:
    return candidate.snapshot_sector or candidate.fallback_sector


def _candidate_cap_tier(candidate: QueuedScreenerCandidate) -> MarketCapTier:
    if candidate.snapshot_cap_tier and candidate.snapshot_cap_tier != "Unknown":
        return candidate.snapshot_cap_tier
    return candidate.market_cap_tier


def _normalize_symbol_list(symbols: Sequence[str] | None) -> list[str]:
    if not symbols:
        return []
    cleaned = []
    for raw in symbols:
        sym = str(raw or "").strip().upper()
        if sym and _VALID_SYMBOL_RE.fullmatch(sym):
            cleaned.append(sym)
    return list(dict.fromkeys(cleaned))


def _normalize_sector_filter(sector: str | None) -> str | None:
    cleaned = str(sector or "").strip()
    if not cleaned or cleaned.lower() == "all":
        return None
    return cleaned


def _normalize_cap_filter(market_cap_tier: MarketCapTier | None) -> MarketCapTier | None:
    if not market_cap_tier or market_cap_tier == "Unknown":
        return None
    return market_cap_tier


def _build_screener_response(
    all_items: list[StockScreenerItem],
    *,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    sort_by: str,
    cached: bool,
    generated_at: datetime | None = None,
) -> StockScreenerResponse:
    available_sectors = sorted({item.sector for item in all_items if item.sector})
    available_caps = [
        tier for tier in MARKET_CAP_TIER_ORDER if any(item.market_cap_tier == tier for item in all_items)
    ]
    if any(item.market_cap_tier == "Unknown" for item in all_items):
        available_caps.append("Unknown")

    filtered = _filter_screener_items(
        all_items,
        sector=sector,
        market_cap_tier=market_cap_tier,
    )
    extractor, reverse = SORT_KEY_EXTRACTORS.get(sort_by, SORT_KEY_EXTRACTORS["upside_desc"])
    sorted_items = sorted(filtered, key=extractor, reverse=reverse)

    return StockScreenerResponse(
        items=sorted_items,
        available_sectors=available_sectors,
        available_market_caps=available_caps,
        cached=cached,
        generated_at=generated_at or datetime.now(_UTC),
    )


def _resolve_universe_entries(
    symbols: Sequence[str] | None,
    extra_symbols: Sequence[str] | None,
) -> list[UniverseEntry]:
    if symbols:
        raw_symbols = symbols
    else:
        raw_symbols = [entry.symbol for entry in DEFAULT_SCREENER_UNIVERSE]
        if extra_symbols:
            raw_symbols = [*raw_symbols, *extra_symbols]

    deduped = list(dict.fromkeys(s.strip().upper() for s in raw_symbols if s and s.strip()))
    limited = deduped[:MAX_SCREENER_CUSTOM_SYMBOLS]
    return [
        _UNIVERSE_BY_SYMBOL.get(
            symbol,
            UniverseEntry(symbol=symbol, fallback_name=symbol, fallback_sector="Other"),
        )
        for symbol in limited
    ]


def _filter_screener_items(
    items: list[StockScreenerItem],
    *,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
) -> list[StockScreenerItem]:
    normalized_sector = sector.strip().lower() if sector else ""
    filter_sector = bool(normalized_sector and normalized_sector != "all")
    return [
        item
        for item in items
        if (not filter_sector or item.sector.lower() == normalized_sector)
        and (market_cap_tier is None or item.market_cap_tier == market_cap_tier)
    ]


def _load_screener_item_from_yfinance(
    symbol: str,
    *,
    fallback_name: str,
    fallback_sector: str,
    ticker_factory: Callable[[str], Any],
    now_ts: float,
) -> StockScreenerItem | None:
    try:
        ticker = ticker_factory(symbol)
    except RECOVERABLE_YAHOO_ERRORS as exc:
        logger.debug("Ticker initialization failed for %s: %s", symbol, exc)
        return None

    info = _safe_read_info(ticker, symbol)
    price_fields = _extract_price_and_targets(ticker, info)
    if price_fields is None:
        return None

    current_price, target_mean, target_median, target_low, target_high = price_fields
    reference_target = target_mean if target_mean is not None else target_median
    if reference_target is None:
        return None

    upside_percent = round(((reference_target - current_price) / current_price) * 100.0, 2)
    spread_percent: float | None = None
    if target_low is not None and target_high is not None and reference_target > 0:
        spread_percent = round(((target_high - target_low) / reference_target) * 100.0, 1)

    market_cap = _resolve_market_cap(ticker, info)
    market_cap_tier = classify_market_cap_tier(market_cap)
    sector = str(info.get("sector") or "").strip() or fallback_sector or "Other"
    name = (
        str(info.get("shortName") or info.get("longName") or "").strip()
        or fallback_name
        or symbol
    )
    analyst_count = _parse_analyst_count(info.get("numberOfAnalystOpinions"))
    latest_rating_date, rating_age_days = extract_latest_rating_info(ticker, now_ts)
    freshness_weight = compute_base_target_freshness(rating_age_days)
    signal, risk_note = assess_screener_signal(
        market_cap_tier=market_cap_tier,
        upside_percent=upside_percent,
        rating_age_days=rating_age_days,
        analyst_count=analyst_count,
    )

    return StockScreenerItem(
        symbol=symbol,
        name=name,
        sector=sector,
        market_cap=round(market_cap, 2) if market_cap is not None else None,
        market_cap_tier=market_cap_tier,
        current_price=round(current_price, 2),
        target_mean=round(target_mean, 2) if target_mean is not None else None,
        target_median=round(target_median, 2) if target_median is not None else None,
        target_low=round(target_low, 2) if target_low is not None else None,
        target_high=round(target_high, 2) if target_high is not None else None,
        upside_percent=upside_percent,
        target_spread_percent=spread_percent,
        analyst_count=analyst_count,
        latest_rating_date=latest_rating_date,
        rating_age_days=rating_age_days,
        freshness_weight=freshness_weight,
        signal=signal,
        risk_note=risk_note,
    )


def _safe_read_info(ticker: Any, symbol: str) -> Mapping[str, Any]:
    try:
        raw = getattr(ticker, "info", None)
        return raw if isinstance(raw, Mapping) else {}
    except RECOVERABLE_YAHOO_ERRORS as exc:
        logger.debug("Ticker.info unavailable for %s: %s", symbol, exc)
        return {}


def _extract_price_and_targets(
    ticker: Any,
    info: Mapping[str, Any],
) -> tuple[float, float | None, float | None, float | None, float | None] | None:
    current_price = positive_finite(
        info.get("currentPrice") or info.get("regularMarketPrice")
    )
    target_mean = positive_finite(info.get("targetMeanPrice"))
    target_median = positive_finite(info.get("targetMedianPrice"))
    target_low = positive_finite(info.get("targetLowPrice"))
    target_high = positive_finite(info.get("targetHighPrice"))

    if current_price is None or (target_mean is None and target_median is None):
        try:
            raw_targets = getattr(ticker, "analyst_price_targets", None)
        except RECOVERABLE_YAHOO_ERRORS:
            raw_targets = None
        if isinstance(raw_targets, Mapping):
            current_price = current_price or positive_finite(raw_targets.get("current"))
            target_mean = target_mean or positive_finite(raw_targets.get("mean"))
            target_median = target_median or positive_finite(raw_targets.get("median"))
            target_low = target_low or positive_finite(raw_targets.get("low"))
            target_high = target_high or positive_finite(raw_targets.get("high"))

    if current_price is None:
        try:
            fast_info = getattr(ticker, "fast_info", None)
            current_price = positive_finite(getattr(fast_info, "last_price", None))
        except RECOVERABLE_YAHOO_ERRORS:
            current_price = None

    if current_price is None or (target_mean is None and target_median is None):
        return None
    return current_price, target_mean, target_median, target_low, target_high


def _resolve_market_cap(ticker: Any, info: Mapping[str, Any]) -> float | None:
    market_cap = positive_finite(info.get("marketCap"))
    if market_cap is not None:
        return market_cap
    try:
        fast_info = getattr(ticker, "fast_info", None)
        return positive_finite(getattr(fast_info, "market_cap", None))
    except RECOVERABLE_YAHOO_ERRORS:
        return None


def _parse_analyst_count(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if count >= 0 else None
