import asyncio
import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFException

from app.schemas.recommendation import AnalystPriceTargets
from app.schemas.stock import MarketCapTier
from app.services.news_decay import get_current_timestamp, parse_article_timestamp

logger = logging.getLogger(__name__)

PRICE_TARGET_CACHE_TTL_SECONDS = 900.0
TARGET_GRACE_DAYS = 7.0
TARGET_HALF_LIFE_DAYS = 30.0
MIN_TARGET_FRESHNESS = 0.15
UNVERIFIED_DATE_FRESHNESS = 0.65
BREAKING_NEWS_WINDOW_SECONDS = 72.0 * 3600.0
SAME_DAY_TOLERANCE_SECONDS = 86400.0
CONTRADICTION_UPSIDE_THRESHOLD = 5.0
HIGH_WEIGHT_THRESHOLD = 0.65
MEGA_CAP_MIN = 200_000_000_000.0
LARGE_CAP_MIN = 10_000_000_000.0
MID_CAP_MIN = 2_000_000_000.0
RECENT_RATING_WINDOW_DAYS = 90.0
WEIGHTED_TARGET_WINDOW_DAYS = 180.0
_PRICE_TARGET_COLUMNS = ("currentPriceTarget", "priceTarget", "target")

_UTC = timezone(timedelta(0))
RECOVERABLE_YAHOO_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    RuntimeError,
    YFException,
    httpx.HTTPError,
)
_TARGET_CACHE: dict[str, tuple[float, AnalystPriceTargets | None]] = {}


def clear_price_target_cache() -> None:
    """Clear the in-memory analyst price target TTL cache."""
    _TARGET_CACHE.clear()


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


def parse_analyst_count(value: Any) -> int | None:
    """Parse an integer analyst opinion count cleanly, returning None if invalid."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if count >= 0 else None


def compute_base_target_freshness(rating_age_days: float | None) -> float:
    """Compute a decay weight in [0.15, 1.0] from the age of the latest analyst rating."""
    if rating_age_days is None:
        return UNVERIFIED_DATE_FRESHNESS
    age = float(rating_age_days)
    if not math.isfinite(age):
        return UNVERIFIED_DATE_FRESHNESS
    if age <= TARGET_GRACE_DAYS:
        return 1.0
    decayed = 0.5 ** ((age - TARGET_GRACE_DAYS) / TARGET_HALF_LIFE_DAYS)
    return round(max(MIN_TARGET_FRESHNESS, min(1.0, decayed)), 4)


def fetch_analyst_price_targets(
    symbol: str,
    *,
    ticker_factory: Callable[[str], Any] | None = None,
    now_ts: float | None = None,
) -> AnalystPriceTargets | None:
    """Fetch analyst target prices and latest rating recency from Yahoo Finance."""
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        return None

    current_time = now_ts if now_ts is not None else get_current_timestamp()
    use_cache = ticker_factory is None and now_ts is None
    if use_cache:
        cached = _TARGET_CACHE.get(normalized_symbol)
        if cached is not None and (current_time - cached[0]) < PRICE_TARGET_CACHE_TTL_SECONDS:
            return cached[1]

    targets = _load_targets_from_yfinance(
        normalized_symbol,
        ticker_factory=ticker_factory or yf.Ticker,
        now_ts=current_time,
    )
    if use_cache:
        _TARGET_CACHE[normalized_symbol] = (current_time, targets)
    return targets


async def get_analyst_price_targets(
    symbol: str,
    *,
    timeout_seconds: float = 3.5,
) -> AnalystPriceTargets | None:
    """Asynchronously fetch analyst price targets with a strict timeout and safe None fallback."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(fetch_analyst_price_targets, symbol),
            timeout=timeout_seconds,
        )
    except (TimeoutError, *RECOVERABLE_YAHOO_ERRORS) as exc:
        logger.debug("Skipping analyst price targets for %s: %s", symbol, exc)
        return None


def apply_news_staleness_check(
    targets: AnalystPriceTargets,
    articles: Sequence[Any] | None,
    *,
    overall_sentiment: str,
    now_ts: float | None = None,
) -> AnalystPriceTargets:
    """Discount analyst target freshness when high-impact news contradicts and postdates ratings."""
    if not articles:
        return targets

    upside = targets.upside_percent
    contradicts = (
        (overall_sentiment == "negative" and upside > CONTRADICTION_UPSIDE_THRESHOLD)
        or (overall_sentiment == "positive" and upside < -CONTRADICTION_UPSIDE_THRESHOLD)
    )
    if not contradicts:
        return targets

    current_time = now_ts if now_ts is not None else time.time()
    rating_day_ts = parse_article_timestamp(targets.latest_rating_date)
    newest_breaking_ts = _newest_contradicting_impact_ts(articles, current_time)
    if newest_breaking_ts is None:
        return targets

    is_stale = False
    if rating_day_ts is not None:
        is_stale = newest_breaking_ts > (rating_day_ts + SAME_DAY_TOLERANCE_SECONDS)
    elif (current_time - newest_breaking_ts) <= BREAKING_NEWS_WINDOW_SECONDS:
        is_stale = True

    if not is_stale:
        return targets

    cap = MIN_TARGET_FRESHNESS if (targets.rating_age_days or 0.0) >= 14.0 else 0.20
    if rating_day_ts is None:
        cap = 0.25
    discounted_freshness = round(min(targets.freshness_weight, cap), 4)
    return targets.model_copy(
        update={
            "freshness_weight": discounted_freshness,
            "is_stale_vs_news": True,
        }
    )


def _load_targets_from_yfinance(
    symbol: str,
    *,
    ticker_factory: Callable[[str], Any],
    now_ts: float,
) -> AnalystPriceTargets | None:
    try:
        ticker = ticker_factory(symbol)
        raw_targets = getattr(ticker, "analyst_price_targets", None)
    except RECOVERABLE_YAHOO_ERRORS as exc:
        logger.debug("Analyst price targets unavailable for %s: %s", symbol, exc)
        return None

    if not isinstance(raw_targets, Mapping) or not raw_targets:
        return None

    target_mean = positive_finite(raw_targets.get("mean"))
    target_median = positive_finite(raw_targets.get("median"))
    target_low = positive_finite(raw_targets.get("low"))
    target_high = positive_finite(raw_targets.get("high"))
    reference_target = target_mean if target_mean is not None else target_median
    current_price = _resolve_current_price(ticker, raw_targets)
    if reference_target is None or current_price is None:
        return None

    (
        latest_rating_date,
        rating_age_days,
        weighted_recent_target,
        recent_rating_count,
        freshness_weight,
        weighted_target_count,
    ) = extract_weighted_rating_info(ticker, now_ts)
    market_cap, analyst_count = _resolve_market_context(ticker, raw_targets)
    market_cap_tier = classify_market_cap_tier(market_cap)

    effective_target = reference_target
    if weighted_recent_target is not None and weighted_target_count > 0:
        recent_share = min(0.65, 0.25 + 0.15 * weighted_target_count)
        effective_target = (weighted_recent_target * recent_share) + (reference_target * (1.0 - recent_share))

    upside_percent = round(((effective_target - current_price) / current_price) * 100.0, 2)

    return AnalystPriceTargets(
        current_price=round(current_price, 2),
        target_mean=round(target_mean, 2) if target_mean is not None else None,
        target_median=round(target_median, 2) if target_median is not None else None,
        target_low=round(target_low, 2) if target_low is not None else None,
        target_high=round(target_high, 2) if target_high is not None else None,
        upside_percent=upside_percent,
        latest_rating_date=latest_rating_date,
        rating_age_days=rating_age_days,
        freshness_weight=freshness_weight,
        is_stale_vs_news=False,
        market_cap=round(market_cap, 2) if market_cap is not None else None,
        market_cap_tier=market_cap_tier,
        analyst_count=analyst_count,
        weighted_recent_target=weighted_recent_target,
        recent_rating_count=recent_rating_count,
    )


def _resolve_market_context(
    ticker: Any,
    raw_targets: Mapping[str, Any],
) -> tuple[float | None, int | None]:
    market_cap: float | None = None
    try:
        fast_info = getattr(ticker, "fast_info", None)
        market_cap = positive_finite(getattr(fast_info, "market_cap", None))
    except RECOVERABLE_YAHOO_ERRORS:
        market_cap = None

    analyst_count = parse_analyst_count(raw_targets.get("numberOfAnalystOpinions"))

    if market_cap is None or analyst_count is None:
        try:
            raw_info = getattr(ticker, "info", None)
            if isinstance(raw_info, Mapping):
                market_cap = market_cap or positive_finite(raw_info.get("marketCap"))
                if analyst_count is None:
                    analyst_count = parse_analyst_count(raw_info.get("numberOfAnalystOpinions"))
        except RECOVERABLE_YAHOO_ERRORS:
            pass

    return market_cap, analyst_count


def _resolve_current_price(ticker: Any, raw_targets: Mapping[str, Any]) -> float | None:
    direct = positive_finite(raw_targets.get("current"))
    if direct is not None:
        return direct
    try:
        fast_info = getattr(ticker, "fast_info", None)
        return positive_finite(getattr(fast_info, "last_price", None))
    except RECOVERABLE_YAHOO_ERRORS:
        return None


def extract_weighted_rating_info(
    ticker: Any,
    now_ts: float,
) -> tuple[str | None, float | None, float | None, int, float, int]:
    """Compute latest rating age, exponential-decay weighted recent targets, and recency breadth."""
    try:
        grades = getattr(ticker, "upgrades_downgrades", None)
        if grades is None or getattr(grades, "empty", True):
            return None, None, None, 0, UNVERIFIED_DATE_FRESHNESS, 0

        target_col = next(
            (
                col
                for col in getattr(grades, "columns", [])
                if str(col).lower() in {name.lower() for name in _PRICE_TARGET_COLUMNS}
            ),
            None,
        )

        latest_dt: datetime | None = None
        min_age_days: float | None = None
        recent_rating_count = 0
        recent_weight_sum = 0.0
        weighted_target_num = 0.0
        weighted_target_den = 0.0
        weighted_target_count = 0

        for idx, row in grades.iterrows():
            if idx is None or pd.isna(idx):
                continue
            dt = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
            if not isinstance(dt, datetime) or pd.isna(dt):
                continue
            dt = dt.replace(tzinfo=_UTC) if dt.tzinfo is None else dt.astimezone(_UTC)
            age_days = max(0.0, now_ts - dt.timestamp()) / 86400.0

            if min_age_days is None or age_days < min_age_days:
                min_age_days = age_days
                latest_dt = dt

            decay = 0.5 ** (max(0.0, age_days - TARGET_GRACE_DAYS) / TARGET_HALF_LIFE_DAYS)
            if age_days <= RECENT_RATING_WINDOW_DAYS:
                recent_rating_count += 1
                recent_weight_sum += decay

            if target_col is not None and age_days <= WEIGHTED_TARGET_WINDOW_DAYS:
                firm_target = positive_finite(row.get(target_col))
                if firm_target is not None:
                    weighted_target_num += decay * firm_target
                    weighted_target_den += decay
                    weighted_target_count += 1

        if latest_dt is None or min_age_days is None:
            return None, None, None, 0, UNVERIFIED_DATE_FRESHNESS, 0

        rounded_age = round(min_age_days, 2)
        base_freshness = compute_base_target_freshness(rounded_age)
        if min_age_days > TARGET_GRACE_DAYS and recent_rating_count >= 3:
            breadth_boost = 0.10 * min(1.0, recent_weight_sum / 4.0)
            freshness = round(min(1.0, base_freshness + breadth_boost), 4)
        else:
            freshness = base_freshness

        weighted_recent_target = (
            round(weighted_target_num / weighted_target_den, 2)
            if weighted_target_den > 0.0
            else None
        )
        return (
            latest_dt.date().isoformat(),
            rounded_age,
            weighted_recent_target,
            recent_rating_count,
            freshness,
            weighted_target_count,
        )
    except RECOVERABLE_YAHOO_ERRORS:
        return None, None, None, 0, UNVERIFIED_DATE_FRESHNESS, 0


def extract_latest_rating_info(
    ticker: Any,
    now_ts: float,
) -> tuple[str | None, float | None]:
    """Extract the most recent analyst rating date (ISO YYYY-MM-DD) and age in days."""
    latest_date, age_days, *_ = extract_weighted_rating_info(ticker, now_ts)
    return latest_date, age_days


def _newest_contradicting_impact_ts(
    articles: Sequence[Any],
    current_time: float,
) -> float | None:
    newest_ts: float | None = None
    for article in articles:
        published_at = _read_field(article, "published_at")
        article_ts = parse_article_timestamp(published_at)
        if article_ts is None:
            continue
        if not _is_high_impact_article(article, article_ts, current_time):
            continue
        if newest_ts is None or article_ts > newest_ts:
            newest_ts = article_ts
    return newest_ts


def _is_high_impact_article(
    article: Any,
    article_ts: float,
    current_time: float,
) -> bool:
    tier = _read_field(article, "importance_tier")
    weight = _read_field(article, "effective_weight")
    if tier == "ephemeral":
        return False
    if tier == "structural":
        return True
    if (
        not isinstance(weight, bool)
        and isinstance(weight, int | float)
        and math.isfinite(float(weight))
        and float(weight) >= HIGH_WEIGHT_THRESHOLD
    ):
        return True
    if tier is None and weight is None:
        return 0.0 <= (current_time - article_ts) <= BREAKING_NEWS_WINDOW_SECONDS
    return False


def _read_field(item: Any, field: str) -> Any:
    if isinstance(item, Mapping):
        return item.get(field)
    return getattr(item, field, None)


def positive_finite(value: Any) -> float | None:
    """Return value as float when finite and strictly positive, else None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0.0:
        return None
    return num
