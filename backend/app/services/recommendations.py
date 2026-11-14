from collections.abc import Mapping, Sequence
from typing import Any

from app.schemas.news_sentiment import NewsSentimentResult
from app.schemas.recommendation import (
    AnalystPriceTargets,
    RecommendationLabel,
    RecommendationResult,
)
from app.services.market_valuation import apply_news_staleness_check

SENTIMENT_SCORES = {
    "positive": 1.0,
    "neutral": 0.0,
    "negative": -1.0,
}

VALUATION_SHARE_BY_PROFILE = {
    "Conservative": 0.30,
    "Balanced": 0.35,
    "Aggressive": 0.40,
}
DEFAULT_VALUATION_SHARE = 0.35
VALUATION_DEADBAND_PERCENT = 5.0
VALUATION_FULL_SCALE_PERCENT = 30.0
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
    """Compute a deterministic Buy/Hold/Sell recommendation from sentiment and optional target upside."""
    source_count = max(sentiment.source_count, 1)
    weighted_balance = _compute_weighted_article_balance(sentiment, article_weights)

    if weighted_balance is not None:
        article_balance = weighted_balance
    else:
        article_balance = (sentiment.positive_count - sentiment.negative_count) / source_count

    overall_score = SENTIMENT_SCORES[sentiment.overall_sentiment] * sentiment.confidence
    news_score = round((article_balance * 0.6) + (overall_score * 0.4), 3)

    adjusted_targets: AnalystPriceTargets | None = None
    valuation_score: float | None = None
    score = news_score

    if price_targets is not None:
        adjusted_targets = apply_news_staleness_check(
            price_targets,
            articles,
            overall_sentiment=sentiment.overall_sentiment,
            now_ts=now_ts,
        )
        valuation_score = _compute_valuation_score(adjusted_targets.upside_percent)
        score = _blend_scores(
            news_score,
            valuation_score,
            freshness_weight=adjusted_targets.freshness_weight,
            risk_profile=risk_profile,
        )

    action = _determine_action(
        score,
        sentiment,
        has_price_targets=adjusted_targets is not None,
    )
    confidence = _recommendation_confidence(score, sentiment.confidence, sentiment.source_count)
    factors = _build_factors(
        sentiment,
        weighted_balance=weighted_balance,
        price_targets=adjusted_targets,
        news_score=news_score,
    )
    reasoning = _build_reasoning(
        action,
        score,
        sentiment,
        factors,
        price_targets=adjusted_targets,
        news_score=news_score,
        valuation_score=valuation_score,
    )

    return RecommendationResult(
        action=action,
        confidence=confidence,
        score=score,
        reasoning=reasoning,
        factors=factors,
        news_score=news_score,
        valuation_score=valuation_score,
        price_target_context=adjusted_targets,
    )


def _compute_valuation_score(upside_percent: float) -> float:
    if abs(upside_percent) < VALUATION_DEADBAND_PERCENT:
        return 0.0
    normalized = upside_percent / VALUATION_FULL_SCALE_PERCENT
    return round(max(-1.0, min(1.0, normalized)), 3)


def _blend_scores(
    news_score: float,
    valuation_score: float,
    *,
    freshness_weight: float,
    risk_profile: str,
) -> float:
    base_share = VALUATION_SHARE_BY_PROFILE.get(risk_profile, DEFAULT_VALUATION_SHARE)
    effective_valuation_share = base_share * max(0.0, min(1.0, freshness_weight))
    news_share = 1.0 - effective_valuation_share
    blended = (news_score * news_share) + (valuation_score * effective_valuation_share)
    return round(max(-1.0, min(1.0, blended)), 3)


def _determine_action(
    score: float,
    sentiment: NewsSentimentResult,
    *,
    has_price_targets: bool,
) -> RecommendationLabel:
    if score >= 0.35 and sentiment.confidence >= 0.65:
        if has_price_targets and sentiment.overall_sentiment == "negative":
            return "Hold"
        return "Buy"
    if score <= -0.35 and sentiment.confidence >= 0.65:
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


def _recommendation_confidence(score: float, sentiment_confidence: float, source_count: int) -> float:
    evidence_strength = min(source_count / 3, 1.0)
    confidence = ((abs(score) * 0.55) + (sentiment_confidence * 0.45)) * evidence_strength
    return round(max(0.0, min(confidence, 1.0)), 3)


def _build_factors(
    sentiment: NewsSentimentResult,
    *,
    weighted_balance: float | None = None,
    price_targets: AnalystPriceTargets | None = None,
    news_score: float = 0.0,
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
        factors.extend(_build_valuation_factors(price_targets, news_score=news_score))

    factors.extend(sentiment.key_drivers[:3])
    return factors


def _build_valuation_factors(
    price_targets: AnalystPriceTargets,
    *,
    news_score: float,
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
        return (
            f"{base} Combined news score ({news_score}) with analyst target upside "
            f"({upside_str}, valuation score {valuation_score}){stale_note}. "
            f"Main factor: {factors[0]}"
        )
    return f"{base} Main factor: {factors[0]}"
