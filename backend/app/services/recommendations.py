import math
from collections.abc import Mapping, Sequence
from typing import Any

from app.schemas.news_sentiment import NewsSentimentResult
from app.schemas.recommendation import (
    AnalystPriceTargets,
    RecommendationLabel,
    RecommendationResult,
)
from app.services.market_valuation import (
    apply_news_staleness_check,
    parse_article_timestamp,
)

SENTIMENT_SCORES = {
    "positive": 1.0,
    "neutral": 0.0,
    "negative": -1.0,
}

PROFILE_VALUATION_STRENGTH = {
    "Conservative": 0.55,
    "Balanced": 0.75,
    "Aggressive": 0.95,
}
DEFAULT_PROFILE_STRENGTH = 0.75

HORIZON_NEWS_WEIGHT = {
    "ephemeral": 0.30,
    "tactical": 0.55,
    "structural": 0.95,
}
DEFAULT_NEWS_HORIZON = "tactical"

CAP_TIER_CREDIBILITY = {
    "Mega": 1.15,
    "Large": 1.00,
    "Mid": 0.85,
    "Small": 0.65,
    "Unknown": 0.90,
}

VALUATION_DEADBAND_PERCENT = 5.0
VALUATION_TANH_SCALE_PERCENT = 40.0
SIGNIFICANT_UPSIDE_PERCENT = 10.0


def generate_recommendation(
    sentiment: NewsSentimentResult,
    *,
    article_weights: Mapping[int, float] | None = None,
    price_targets: AnalystPriceTargets | None = None,
    articles: Sequence[Any] | None = None,
    risk_profile: str = "Balanced",
    now_ts: float | None = None,
) -> RecommendationResult:
    """Compute a Buy/Hold/Sell recommendation using horizon-weighted news and recency/cap-weighted targets."""
    source_count = max(sentiment.source_count, 1)
    weighted_balance = _compute_weighted_article_balance(sentiment, article_weights)

    if weighted_balance is not None:
        article_balance = weighted_balance
    else:
        article_balance = (sentiment.positive_count - sentiment.negative_count) / source_count

    overall_score = SENTIMENT_SCORES[sentiment.overall_sentiment] * sentiment.confidence
    news_score = round((article_balance * 0.6) + (overall_score * 0.4), 3)
    news_horizon = _resolve_news_horizon(articles, article_weights)

    adjusted_targets: AnalystPriceTargets | None = None
    valuation_score: float | None = None
    news_weight: float | None = None
    valuation_weight: float | None = None
    score = news_score
    decision_confidence = sentiment.confidence

    if price_targets is not None:
        adjusted_targets = apply_news_staleness_check(
            price_targets,
            articles,
            overall_sentiment=sentiment.overall_sentiment,
            now_ts=now_ts,
        )
        cap_credibility, upside_risk_mult = _compute_cap_credibility(adjusted_targets)
        valuation_score = _compute_valuation_score(
            adjusted_targets.upside_percent,
            upside_risk_mult=upside_risk_mult,
        )
        priced_in = _targets_postdate_articles(adjusted_targets, articles)
        news_weight, valuation_weight = _compute_blend_weights(
            news_score,
            valuation_score,
            freshness_weight=adjusted_targets.freshness_weight,
            risk_profile=risk_profile,
            news_horizon=news_horizon,
            cap_credibility=cap_credibility,
            targets_postdate_news=priced_in,
        )
        score = round(
            max(-1.0, min(1.0, (news_score * news_weight) + (valuation_score * valuation_weight))),
            3,
        )
        decision_confidence = _effective_decision_confidence(
            sentiment.confidence,
            adjusted_targets,
            news_weight=news_weight,
            valuation_weight=valuation_weight,
        )

    action = _determine_action(
        score,
        sentiment,
        decision_confidence=decision_confidence,
        price_targets=adjusted_targets,
        news_horizon=news_horizon,
        risk_profile=risk_profile,
    )
    confidence = _recommendation_confidence(
        score,
        decision_confidence,
        sentiment.source_count,
        price_targets=adjusted_targets,
    )
    factors = _build_factors(
        sentiment,
        weighted_balance=weighted_balance,
        price_targets=adjusted_targets,
        news_score=news_score,
        news_weight=news_weight,
        valuation_weight=valuation_weight,
        news_horizon=news_horizon,
        risk_profile=risk_profile,
    )
    reasoning = _build_reasoning(
        action,
        score,
        sentiment,
        factors,
        price_targets=adjusted_targets,
        news_score=news_score,
        valuation_score=valuation_score,
        news_weight=news_weight,
        valuation_weight=valuation_weight,
    )

    return RecommendationResult(
        action=action,
        confidence=confidence,
        score=score,
        reasoning=reasoning,
        factors=factors,
        news_score=news_score,
        valuation_score=valuation_score,
        news_weight=news_weight,
        valuation_weight=valuation_weight,
        price_target_context=adjusted_targets,
    )


def _read_article_field(article: Any, field: str) -> Any:
    if isinstance(article, Mapping):
        return article.get(field)
    return getattr(article, field, None)


def _resolve_news_horizon(
    articles: Sequence[Any] | None,
    article_weights: Mapping[int, float] | None,
) -> str:
    """Classify dominant news time horizon (ephemeral / tactical / structural)."""
    if not articles:
        return DEFAULT_NEWS_HORIZON

    tier_weights = {"ephemeral": 0.0, "tactical": 0.0, "structural": 0.0}
    has_active_structural = False

    for idx, article in enumerate(articles, start=1):
        tier = _read_article_field(article, "importance_tier")
        if tier not in tier_weights:
            continue

        raw_weight = None
        if article_weights and idx in article_weights:
            raw_weight = article_weights[idx]
        if raw_weight is None:
            raw_weight = _read_article_field(article, "effective_weight")
        if raw_weight is None:
            raw_weight = _read_article_field(article, "importance_score")

        try:
            weight = max(0.05, float(raw_weight)) if raw_weight is not None else 0.50
        except (TypeError, ValueError):
            weight = 0.50

        tier_weights[tier] += weight
        if tier == "structural" and weight >= 0.45:
            has_active_structural = True

    total = sum(tier_weights.values())
    if total <= 0.0:
        return DEFAULT_NEWS_HORIZON

    if has_active_structural or (tier_weights["structural"] / total) >= 0.35:
        return "structural"
    if (tier_weights["tactical"] / total) >= 0.30:
        return "tactical"
    return "ephemeral"


def _compute_cap_credibility(price_targets: AnalystPriceTargets) -> tuple[float, float]:
    """Return (weight_multiplier, upside_risk_multiplier) from cap tier, coverage, and dispersion."""
    cap_mult = CAP_TIER_CREDIBILITY.get(price_targets.market_cap_tier, 0.90)

    count = price_targets.analyst_count
    if count is not None:
        if count >= 15:
            cap_mult *= min(1.10, 1.0 + (count - 15) * 0.005)
        elif 0 < count < 5:
            cap_mult *= 0.75 + 0.05 * count

    ref = price_targets.target_mean or price_targets.target_median
    if (
        price_targets.target_low is not None
        and price_targets.target_high is not None
        and ref is not None
        and ref > 0.0
    ):
        spread = (price_targets.target_high - price_targets.target_low) / ref
        if spread > 1.0:
            cap_mult *= max(0.75, 1.0 - 0.15 * (spread - 1.0))

    upside_risk_mult = (
        0.75
        if price_targets.market_cap_tier == "Small" and price_targets.upside_percent > 25.0
        else 1.0
    )
    return round(max(0.45, min(1.25, cap_mult)), 4), upside_risk_mult


def _compute_valuation_score(
    upside_percent: float,
    *,
    upside_risk_mult: float = 1.0,
) -> float:
    if abs(upside_percent) < VALUATION_DEADBAND_PERCENT:
        return 0.0
    raw = math.tanh(upside_percent / VALUATION_TANH_SCALE_PERCENT)
    return round(max(-1.0, min(1.0, raw * upside_risk_mult)), 3)


def _targets_postdate_articles(
    price_targets: AnalystPriceTargets,
    articles: Sequence[Any] | None,
) -> bool:
    """Return True when analyst targets were issued on/after the newest key news article."""
    if not articles or price_targets.is_stale_vs_news or not price_targets.latest_rating_date:
        return False
    rating_ts = parse_article_timestamp(price_targets.latest_rating_date)
    if rating_ts is None:
        return False

    newest_article_ts: float | None = None
    for article in articles:
        if _read_article_field(article, "importance_tier") == "ephemeral":
            continue
        ts = parse_article_timestamp(_read_article_field(article, "published_at"))
        if ts is not None and (newest_article_ts is None or ts > newest_article_ts):
            newest_article_ts = ts

    return newest_article_ts is not None and rating_ts >= newest_article_ts


def _compute_blend_weights(
    news_score: float,
    valuation_score: float,
    *,
    freshness_weight: float,
    risk_profile: str,
    news_horizon: str,
    cap_credibility: float,
    targets_postdate_news: bool = False,
) -> tuple[float, float]:
    """Compute normalized precision weights (news_weight, valuation_weight)."""
    fresh = max(0.0, min(1.0, freshness_weight))
    if fresh <= 0.0:
        return 1.0, 0.0

    horizon_factor = HORIZON_NEWS_WEIGHT.get(news_horizon, 0.55)
    if targets_postdate_news:
        horizon_factor *= 0.75
    news_evidence = horizon_factor * max(0.20, 0.35 + 0.65 * abs(news_score))

    profile_strength = PROFILE_VALUATION_STRENGTH.get(risk_profile, DEFAULT_PROFILE_STRENGTH)
    valuation_evidence = (
        profile_strength
        * fresh
        * cap_credibility
        * (0.35 + 0.65 * abs(valuation_score))
    )

    total = news_evidence + valuation_evidence
    if total <= 0.0:
        return 0.5, 0.5

    valuation_weight = round(valuation_evidence / total, 3)
    news_weight = round(1.0 - valuation_weight, 3)
    return news_weight, valuation_weight


def _effective_decision_confidence(
    sentiment_confidence: float,
    price_targets: AnalystPriceTargets,
    *,
    news_weight: float,
    valuation_weight: float,
) -> float:
    valuation_conf = 0.70 + (0.25 * max(0.0, min(1.0, price_targets.freshness_weight)))
    if price_targets.market_cap_tier in {"Mega", "Large"}:
        valuation_conf += 0.05
    elif price_targets.market_cap_tier == "Small":
        valuation_conf -= 0.12
    if price_targets.analyst_count is not None and 0 < price_targets.analyst_count < 4:
        valuation_conf -= 0.10
    valuation_conf = max(0.40, min(0.95, valuation_conf))
    return round((news_weight * sentiment_confidence) + (valuation_weight * valuation_conf), 3)


def _determine_action(
    score: float,
    sentiment: NewsSentimentResult,
    *,
    decision_confidence: float,
    price_targets: AnalystPriceTargets | None,
    news_horizon: str,
    risk_profile: str,
) -> RecommendationLabel:
    if score >= 0.35 and decision_confidence >= 0.65:
        if price_targets is not None and sentiment.overall_sentiment == "negative":
            if news_horizon == "structural" or price_targets.is_stale_vs_news:
                return "Hold"
            if risk_profile == "Conservative" and news_horizon != "ephemeral":
                return "Hold"
            if (
                price_targets.market_cap_tier == "Small"
                and news_horizon == "tactical"
                and score < 0.50
            ):
                return "Hold"
        return "Buy"
    if score <= -0.35 and decision_confidence >= 0.65:
        return "Sell"
    return "Hold"


def _compute_weighted_article_balance(
    sentiment: NewsSentimentResult,
    article_weights: Mapping[int, float] | None,
) -> float | None:
    if not article_weights or not sentiment.article_sentiments:
        return None

    has_matching_weight = any(
        article.article_index in article_weights
        for article in sentiment.article_sentiments
    )
    if not has_matching_weight:
        return None

    weighted_sum = 0.0
    total_weight = 0.0
    for article in sentiment.article_sentiments:
        weight = max(0.0, float(article_weights.get(article.article_index, 0.5)))
        weighted_sum += SENTIMENT_SCORES[article.sentiment] * weight
        total_weight += weight

    if total_weight <= 0.0:
        return None

    return weighted_sum / total_weight


def _recommendation_confidence(
    score: float,
    decision_confidence: float,
    source_count: int,
    *,
    price_targets: AnalystPriceTargets | None = None,
) -> float:
    evidence_strength = min(source_count / 3, 1.0)
    if price_targets is not None and price_targets.freshness_weight >= 0.50:
        analyst_evidence = 0.80 if price_targets.market_cap_tier in {"Mega", "Large"} else 0.70
        evidence_strength = max(evidence_strength, analyst_evidence)
    confidence = ((abs(score) * 0.55) + (decision_confidence * 0.45)) * evidence_strength
    return round(max(0.0, min(confidence, 1.0)), 3)


def _build_factors(
    sentiment: NewsSentimentResult,
    *,
    weighted_balance: float | None = None,
    price_targets: AnalystPriceTargets | None = None,
    news_score: float = 0.0,
    news_weight: float | None = None,
    valuation_weight: float | None = None,
    news_horizon: str = DEFAULT_NEWS_HORIZON,
    risk_profile: str = "Balanced",
) -> list[str]:
    factors = [
        f"Overall news sentiment is {sentiment.overall_sentiment}.",
        (
            f"Article split: {sentiment.positive_count} positive, "
            f"{sentiment.neutral_count} neutral, {sentiment.negative_count} negative."
        ),
    ]
    if weighted_balance is not None:
        factors.append(
            f"Importance-weighted sentiment balance: {round(weighted_balance, 3)}."
        )

    if price_targets is not None:
        factors.extend(
            _build_valuation_factors(
                price_targets,
                news_score=news_score,
                news_weight=news_weight,
                valuation_weight=valuation_weight,
                news_horizon=news_horizon,
                risk_profile=risk_profile,
            )
        )

    factors.extend(sentiment.key_drivers[:3])
    return factors


def _build_valuation_factors(
    price_targets: AnalystPriceTargets,
    *,
    news_score: float,
    news_weight: float | None = None,
    valuation_weight: float | None = None,
    news_horizon: str = DEFAULT_NEWS_HORIZON,
    risk_profile: str = "Balanced",
) -> list[str]:
    target_label = "mean" if price_targets.target_mean is not None else "median"
    target_value = (
        price_targets.target_mean
        if price_targets.target_mean is not None
        else price_targets.target_median
    )
    upside = price_targets.upside_percent
    upside_str = f"+{upside:.1f}%" if upside >= 0 else f"{upside:.1f}%"
    valuation_factors = [
        (
            f"Analyst {target_label} target (${target_value:.2f}) implies {upside_str} "
            f"vs. current price (${price_targets.current_price:.2f})."
        )
    ]

    if price_targets.weighted_recent_target is not None:
        valuation_factors.append(
            f"Recency-weighted recent analyst targets average ${price_targets.weighted_recent_target:.2f} "
            f"across {price_targets.recent_rating_count} action(s) in 90d."
        )

    if news_weight is not None and valuation_weight is not None:
        cap_desc = (
            f"{price_targets.market_cap_tier}-cap"
            if price_targets.market_cap_tier != "Unknown"
            else "consensus"
        )
        analyst_desc = (
            f", {price_targets.analyst_count} analysts"
            if price_targets.analyst_count is not None
            else ""
        )
        valuation_factors.append(
            f"Blend weights ({risk_profile}, {cap_desc}{analyst_desc}): "
            f"{round(valuation_weight * 100)}% analyst targets vs "
            f"{round(news_weight * 100)}% news ({news_horizon} horizon)."
        )

    if price_targets.is_stale_vs_news:
        rating_ref = (
            f"from {price_targets.latest_rating_date}"
            if price_targets.latest_rating_date
            else "with an unverified revision date"
        )
        valuation_factors.append(
            f"Target weight discounted ({round(price_targets.freshness_weight * 100)}%) "
            f"because analyst targets ({rating_ref}) predate newer high-impact opposing news."
        )
    elif news_score < 0 and upside >= SIGNIFICANT_UPSIDE_PERCENT:
        valuation_factors.append(
            "Positive analyst upside offsets negative news sentiment (possible priced-in pullback)."
        )
    elif news_score > 0 and upside <= -SIGNIFICANT_UPSIDE_PERCENT:
        valuation_factors.append(
            "Current price already trades above analyst target, limiting near-term upside."
        )

    return valuation_factors


def _build_reasoning(
    action: str,
    score: float,
    sentiment: NewsSentimentResult,
    factors: list[str],
    *,
    price_targets: AnalystPriceTargets | None = None,
    news_score: float | None = None,
    valuation_score: float | None = None,
    news_weight: float | None = None,
    valuation_weight: float | None = None,
) -> str:
    if action == "Buy":
        decision = "Evidence is strong enough to support a Buy recommendation."
    elif action == "Sell":
        decision = "Negative evidence is strong enough to support a Sell recommendation."
    else:
        decision = "The evidence is mixed, weak, or tempered by valuation, so Hold is preferred."

    base = (
        f"{decision} The recommendation score is {score}, based on "
        f"{sentiment.source_count} article(s) and sentiment confidence {sentiment.confidence}."
    )
    if price_targets is not None and news_score is not None and valuation_score is not None:
        upside = price_targets.upside_percent
        upside_str = f"+{upside:.1f}%" if upside >= 0 else f"{upside:.1f}%"
        stale_note = " (target discounted due to newer opposing news)" if price_targets.is_stale_vs_news else ""
        weight_note = (
            f" Weighted {round(valuation_weight * 100)}% valuation / {round(news_weight * 100)}% news."
            if valuation_weight is not None and news_weight is not None
            else ""
        )
        return (
            f"{base} Combined news score ({news_score}) with analyst target upside "
            f"({upside_str}, valuation score {valuation_score}){stale_note}.{weight_note} "
            f"Main factor: {factors[0]}"
        )
    return f"{base} Main factor: {factors[0]}"
