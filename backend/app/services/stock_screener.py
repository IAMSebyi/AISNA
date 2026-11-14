import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import yfinance as yf

from app.schemas.stock import (
    MarketCapTier,
    ScreenerSignal,
    StockScreenerItem,
    StockScreenerResponse,
)
from app.services.market_valuation import (
    RECOVERABLE_YAHOO_ERRORS,
    compute_base_target_freshness,
    extract_latest_rating_info,
    positive_finite,
)
from app.services.news_decay import get_current_timestamp

logger = logging.getLogger(__name__)

SCREENER_CACHE_TTL_SECONDS = 900.0
MAX_SCREENER_WORKERS = 12
MAX_SCREENER_CUSTOM_SYMBOLS = 40
MEGA_CAP_MIN = 200_000_000_000.0
LARGE_CAP_MIN = 10_000_000_000.0
MID_CAP_MIN = 2_000_000_000.0
STALE_TARGET_AGE_DAYS = 45.0
MARKET_CAP_TIER_ORDER: tuple[MarketCapTier, ...] = ("Mega", "Large", "Mid", "Small")

_UTC = timezone(timedelta(0))


@dataclass(frozen=True)
class UniverseEntry:
    """Default screener ticker entry with fallback company name and sector."""

    symbol: str
    fallback_name: str
    fallback_sector: str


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
    sort_by: str = "upside_desc",
    refresh: bool = False,
    ticker_factory: Callable[[str], Any] | None = None,
    now_ts: float | None = None,
) -> StockScreenerResponse:
    """Async wrapper running screener collection in a worker thread pool."""
    return await asyncio.to_thread(
        get_screener_stocks,
        symbols=symbols,
        extra_symbols=extra_symbols,
        sector=sector,
        market_cap_tier=market_cap_tier,
        sort_by=sort_by,
        refresh=refresh,
        ticker_factory=ticker_factory,
        now_ts=now_ts,
    )


def get_screener_stocks(
    *,
    symbols: Sequence[str] | None = None,
    extra_symbols: Sequence[str] | None = None,
    sector: str | None = None,
    market_cap_tier: MarketCapTier | None = None,
    sort_by: str = "upside_desc",
    refresh: bool = False,
    ticker_factory: Callable[[str], Any] | None = None,
    now_ts: float | None = None,
) -> StockScreenerResponse:
    """Collect, classify, filter, and sort stocks by current price vs. analyst target upside."""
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
    key_fn, reverse = SORT_KEY_EXTRACTORS.get(sort_by, SORT_KEY_EXTRACTORS["upside_desc"])
    filtered.sort(key=key_fn, reverse=reverse)

    current_time = now_ts if now_ts is not None else get_current_timestamp()
    return StockScreenerResponse(
        items=filtered,
        available_sectors=available_sectors,
        available_market_caps=available_caps,
        generated_at=datetime.fromtimestamp(current_time, tz=_UTC),
        cached=any_cached and not refresh,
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
