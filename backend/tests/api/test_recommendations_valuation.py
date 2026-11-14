from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from app.schemas.news_sentiment import NewsSentimentResult
from app.schemas.recommendation import AnalystPriceTargets
from app.services.market_valuation import (
    clear_price_target_cache,
    compute_base_target_freshness,
    fetch_analyst_price_targets,
)
from app.services.recommendations import generate_recommendation

_UTC = timezone(timedelta(0))


@pytest.fixture(autouse=True)
def _reset_cache():
    clear_price_target_cache()
    yield
    clear_price_target_cache()


def _make_sentiment(
    overall: str = "negative",
    *,
    confidence: float = 0.85,
    positive: int = 0,
    negative: int = 2,
    neutral: int = 0,
) -> NewsSentimentResult:
    articles = []
    idx = 1
    for label, count in (("positive", positive), ("negative", negative), ("neutral", neutral)):
        for _ in range(count):
            articles.append(
                {
                    "article_index": idx,
                    "title": f"Article {idx}",
                    "sentiment": label,
                    "confidence": confidence,
                    "reason": f"{label} signal",
                }
            )
            idx += 1

    return NewsSentimentResult(
        symbol="NVDA",
        overall_sentiment=overall,
        confidence=confidence,
        source_count=len(articles),
        positive_count=positive,
        negative_count=negative,
        neutral_count=neutral,
        key_drivers=["Margin outlook and competitive pressure"],
        article_sentiments=articles,
    )


def test_fetch_analyst_price_targets_parses_yfinance_and_rating_age():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    grades_df = pd.DataFrame(
        {"Firm": ["FirmA", "FirmB"], "ToGrade": ["Buy", "Hold"]},
        index=pd.to_datetime(["2026-10-08T10:00:00Z", "2026-11-11T10:00:00Z"]),
    )

    fake_ticker = SimpleNamespace(
        analyst_price_targets={
            "current": 100.0,
            "mean": 125.0,
            "median": 124.0,
            "low": 95.0,
            "high": 160.0,
        },
        upgrades_downgrades=grades_df,
    )

    result = fetch_analyst_price_targets(
        "nvda",
        ticker_factory=lambda _symbol: fake_ticker,
        now_ts=now_dt.timestamp(),
    )

    assert result is not None
    assert result.current_price == 100.0
    assert result.target_mean == 125.0
    assert result.upside_percent == 25.0
    assert result.latest_rating_date == "2026-11-11"
    assert result.rating_age_days is not None and 3.0 <= result.rating_age_days <= 3.2
    assert result.freshness_weight == 1.0
    assert result.is_stale_vs_news is False


def test_fetch_analyst_price_targets_falls_back_to_median_and_handles_missing_grades():
    fake_ticker = SimpleNamespace(
        analyst_price_targets={"median": 150.0},
        fast_info=SimpleNamespace(last_price=120.0),
        upgrades_downgrades=pd.DataFrame(),
    )

    result = fetch_analyst_price_targets(
        "AAPL",
        ticker_factory=lambda _symbol: fake_ticker,
        now_ts=datetime(2026, 11, 14, 12, 0, tzinfo=_UTC).timestamp(),
    )

    assert result is not None
    assert result.current_price == 120.0
    assert result.target_mean is None
    assert result.target_median == 150.0
    assert result.upside_percent == 25.0
    assert result.latest_rating_date is None
    assert result.freshness_weight == 0.65


def test_fetch_analyst_price_targets_returns_none_on_empty_or_yfinance_error():
    assert (
        fetch_analyst_price_targets(
            "SPY",
            ticker_factory=lambda _symbol: SimpleNamespace(analyst_price_targets={}),
        )
        is None
    )

    def _boom(_symbol):
        raise RuntimeError("Yahoo Finance unavailable")

    assert fetch_analyst_price_targets("NVDA", ticker_factory=_boom) is None


def test_compute_base_target_freshness_decays_after_grace_week():
    assert compute_base_target_freshness(2.0) == 1.0
    assert compute_base_target_freshness(7.0) == 1.0
    assert compute_base_target_freshness(37.0) == 0.5
    assert compute_base_target_freshness(365.0) == 0.15


def test_negative_news_with_fresh_upside_tempers_sell_to_hold():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    targets = AnalystPriceTargets(
        current_price=100.0,
        target_mean=122.0,
        upside_percent=22.0,
        latest_rating_date="2026-11-12",
        rating_age_days=2.0,
        freshness_weight=1.0,
    )
    sentiment = _make_sentiment("negative", confidence=0.80, negative=2)

    baseline = generate_recommendation(sentiment)
    combined = generate_recommendation(
        sentiment,
        price_targets=targets,
        articles=[
            {
                "title": "NVDA faces export delay concern",
                "published_at": "2026-11-10T10:00:00Z",
                "importance_tier": "tactical",
                "effective_weight": 0.55,
            }
        ],
        now_ts=now_dt.timestamp(),
    )

    assert baseline.action == "Sell"
    assert combined.action == "Hold"
    assert combined.price_target_context is not None
    assert combined.price_target_context.is_stale_vs_news is False
    assert combined.news_score == baseline.score
    assert combined.valuation_score == 0.733
    assert any("offsets negative news sentiment" in factor for factor in combined.factors)


def test_stale_target_predating_negative_structural_news_is_discounted_and_keeps_sell():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    stale_targets = AnalystPriceTargets(
        current_price=40.0,
        target_mean=65.0,
        upside_percent=62.5,
        latest_rating_date="2026-10-01",
        rating_age_days=44.5,
        freshness_weight=compute_base_target_freshness(44.5),
    )
    sentiment = _make_sentiment("negative", confidence=0.90, negative=2)

    combined = generate_recommendation(
        sentiment,
        price_targets=stale_targets,
        articles=[
            {
                "title": "Company files emergency restructuring after bankruptcy warning",
                "published_at": "2026-11-14T08:00:00Z",
                "importance_tier": "structural",
                "effective_weight": 0.95,
            }
        ],
        now_ts=now_dt.timestamp(),
    )

    assert combined.action == "Sell"
    assert combined.price_target_context is not None
    assert combined.price_target_context.is_stale_vs_news is True
    assert combined.price_target_context.freshness_weight == 0.15
    assert any("predate newer high-impact opposing news" in factor for factor in combined.factors)


def test_target_updated_after_negative_news_remains_credible():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    fresh_targets = AnalystPriceTargets(
        current_price=100.0,
        target_mean=125.0,
        upside_percent=25.0,
        latest_rating_date="2026-11-14",
        rating_age_days=0.2,
        freshness_weight=1.0,
    )
    sentiment = _make_sentiment("negative", confidence=0.80, negative=2)

    combined = generate_recommendation(
        sentiment,
        price_targets=fresh_targets,
        articles=[
            {
                "title": "Regulatory inquiry opens following quarterly guidance cut",
                "published_at": "2026-11-12T08:00:00Z",
                "importance_tier": "structural",
                "effective_weight": 0.90,
            }
        ],
        now_ts=now_dt.timestamp(),
    )

    assert combined.action == "Hold"
    assert combined.price_target_context is not None
    assert combined.price_target_context.is_stale_vs_news is False
    assert combined.price_target_context.freshness_weight == 1.0


def test_positive_news_with_negative_upside_tempers_buy_to_hold():
    targets = AnalystPriceTargets(
        current_price=130.0,
        target_mean=105.0,
        upside_percent=-19.23,
        latest_rating_date="2026-11-13",
        rating_age_days=1.0,
        freshness_weight=1.0,
    )
    sentiment = _make_sentiment("positive", confidence=0.72, positive=2, negative=0, neutral=1)

    baseline = generate_recommendation(sentiment)
    combined = generate_recommendation(sentiment, price_targets=targets)

    assert baseline.action == "Buy"
    assert combined.action == "Hold"
    assert combined.valuation_score == -0.641
    assert any("above analyst target" in factor for factor in combined.factors)


def test_negative_sentiment_never_upgrades_to_buy_even_with_extreme_upside():
    targets = AnalystPriceTargets(
        current_price=50.0,
        target_mean=120.0,
        upside_percent=140.0,
        latest_rating_date="2026-11-14",
        rating_age_days=0.1,
        freshness_weight=1.0,
    )
    sentiment = _make_sentiment("negative", confidence=0.70, positive=1, negative=1, neutral=1)

    combined = generate_recommendation(
        sentiment,
        price_targets=targets,
        risk_profile="Aggressive",
    )

    assert combined.action != "Buy"
    assert combined.action == "Hold"


def test_ephemeral_opposing_noise_does_not_mark_targets_stale():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    targets = AnalystPriceTargets(
        current_price=100.0,
        target_mean=125.0,
        upside_percent=25.0,
        latest_rating_date="2026-11-10",
        rating_age_days=4.0,
        freshness_weight=1.0,
    )
    sentiment = _make_sentiment("negative", confidence=0.80, negative=2)

    combined = generate_recommendation(
        sentiment,
        price_targets=targets,
        articles=[
            {
                "title": "Why stock dipped 1% in afternoon session",
                "published_at": "2026-11-14T11:00:00Z",
                "importance_tier": "ephemeral",
                "effective_weight": 0.25,
            }
        ],
        now_ts=now_dt.timestamp(),
    )

    assert combined.price_target_context is not None
    assert combined.price_target_context.is_stale_vs_news is False
    assert combined.price_target_context.freshness_weight == 1.0
