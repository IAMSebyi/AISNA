import math
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.news_repository import (
    DEFAULT_HALF_LIFE_HOURS,
    DEFAULT_IMPORTANCE_SCORE,
    NewsRepository,
)

MIN_ACTIVE_WEIGHT = 0.20
PRUNE_THRESHOLD = 0.15
ARCHIVE_RETENTION_DAYS = 14
_UTC = timezone(timedelta(0))


def get_current_timestamp() -> float:
    """Return current UTC epoch seconds (isolated helper for deterministic testing)."""
    return time.time()


def compute_effective_weight(
    importance_score: float,
    half_life_hours: float,
    age_hours: float,
) -> float:
    """Compute exponential half-life decay weight: score * 0.5^(age / half_life)."""
    score = float(importance_score)
    half_life = float(half_life_hours)
    age = float(age_hours)

    if not math.isfinite(half_life) or half_life <= 0:
        raise ValueError("half_life_hours must be finite and positive.")
    if not math.isfinite(score):
        raise ValueError("importance_score must be finite.")
    if not math.isfinite(age):
        raise ValueError("age_hours must be finite.")

    clamped_score = max(0.0, min(1.0, score))
    non_negative_age = max(0.0, age)
    weight = clamped_score * (0.5 ** (non_negative_age / half_life))
    return round(weight, 6)


def parse_article_timestamp(
    published_at: str | None,
    *,
    time_raw: str | None = None,
    fallback_timestamp: float | None = None,
) -> float | None:
    """Parse an article's publication date/time into UTC epoch seconds."""
    for candidate in (time_raw, published_at):
        if not isinstance(candidate, str):
            continue
        text = candidate.strip()
        if not text:
            continue

        # Alpha Vantage compact format: YYYYMMDDTHHMMSS
        if len(text) == 15 and "T" in text and "-" not in text:
            try:
                dt = datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=_UTC)
                return dt.timestamp()
            except ValueError:
                pass

        normalized = f"{text[:-1]}+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(normalized)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_UTC)
            return dt.timestamp()
        except ValueError:
            continue

    return fallback_timestamp


def compute_article_age_hours(
    article: dict[str, Any],
    *,
    now: float | None = None,
) -> float:
    """Calculate article age in hours relative to `now`."""
    current_time = now if now is not None else get_current_timestamp()
    fallback_ts = article.get("fetched_at")
    fallback_float = float(fallback_ts) if isinstance(fallback_ts, (int, float)) else current_time
    article_ts = parse_article_timestamp(
        article.get("published_at"),
        time_raw=article.get("time"),
        fallback_timestamp=fallback_float,
    )
    if article_ts is None:
        return 0.0
    return max(0.0, (current_time - article_ts) / 3600.0)


def compute_article_effective_weight(
    article: dict[str, Any],
    *,
    now: float | None = None,
) -> float:
    """Calculate effective_weight for an article dictionary."""
    importance_score = _safe_finite_float(
        article.get("importance_score"), default=DEFAULT_IMPORTANCE_SCORE
    )
    raw_half_life = _safe_finite_float(
        article.get("half_life_hours"), default=DEFAULT_HALF_LIFE_HOURS
    )
    half_life_hours = (
        raw_half_life if raw_half_life > 0 else DEFAULT_HALF_LIFE_HOURS
    )
    age_hours = compute_article_age_hours(article, now=now)
    return compute_effective_weight(importance_score, half_life_hours, age_hours)


def _safe_finite_float(value: Any, *, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def score_and_sort_articles(
    articles: Sequence[dict[str, Any]],
    *,
    now: float | None = None,
    min_active_weight: float = MIN_ACTIVE_WEIGHT,
) -> list[dict[str, Any]]:
    """Filter active articles by effective_weight and sort descending by weight + recency."""
    current_time = now if now is not None else get_current_timestamp()
    scored: list[dict[str, Any]] = []

    for article in articles:
        if not isinstance(article, dict):
            continue
        weight = compute_article_effective_weight(article, now=current_time)
        if weight < min_active_weight:
            continue
        enriched = dict(article)
        enriched.setdefault("importance_tier", "tactical")
        if enriched.get("importance_score") is None:
            enriched["importance_score"] = DEFAULT_IMPORTANCE_SCORE
        if enriched.get("half_life_hours") is None:
            enriched["half_life_hours"] = DEFAULT_HALF_LIFE_HOURS
        enriched["effective_weight"] = weight
        scored.append(enriched)

    scored.sort(
        key=lambda item: (
            float(item.get("effective_weight") or 0.0),
            str(item.get("published_at") or ""),
            float(item.get("fetched_at") or 0.0),
        ),
        reverse=True,
    )
    return scored


def prune_expired_articles(
    repository: NewsRepository,
    *,
    now: float | None = None,
    prune_threshold: float = PRUNE_THRESHOLD,
    archive_retention_days: int = ARCHIVE_RETENTION_DAYS,
    symbol: str | None = None,
) -> dict[str, int]:
    """Archive articles decayed below prune_threshold and purge expired archives."""
    current_time = now if now is not None else get_current_timestamp()
    active_articles = repository.list_active_articles(symbol=symbol)

    to_archive_ids = [
        int(article["id"])
        for article in active_articles
        if article.get("id") is not None
        and compute_article_effective_weight(article, now=current_time) < prune_threshold
    ]
    expires_at = current_time + max(0, archive_retention_days) * 86400.0
    archived_count = repository.archive_articles(to_archive_ids, expires_at=expires_at)
    deleted_count = repository.delete_expired_archived(now=current_time, symbol=symbol)
    return {"archived": archived_count, "deleted": deleted_count}
