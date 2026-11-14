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
    assert combined.valuation_score == 0.501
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
    assert combined.valuation_score == -0.447
    assert any("above analyst target" in factor for factor in combined.factors)


def test_structural_negative_news_blocks_buy_even_with_extreme_upside():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    targets = AnalystPriceTargets(
        current_price=50.0,
        target_mean=120.0,
        upside_percent=140.0,
        latest_rating_date="2026-11-14",
        rating_age_days=0.1,
        freshness_weight=1.0,
        market_cap_tier="Mega",
        analyst_count=30,
    )
    sentiment = _make_sentiment("negative", confidence=0.75, positive=0, negative=2, neutral=1)

    combined = generate_recommendation(
        sentiment,
        price_targets=targets,
        articles=[
            {
                "title": "SEC opens major accounting probe ahead of earnings",
                "published_at": "2026-11-13T10:00:00Z",
                "importance_tier": "structural",
                "effective_weight": 0.90,
            }
        ],
        risk_profile="Aggressive",
        now_ts=now_dt.timestamp(),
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


def test_mega_cap_100pct_upside_with_neutral_or_ambiguous_news_yields_buy_across_profiles():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    targets = AnalystPriceTargets(
        current_price=100.0,
        target_mean=200.0,
        target_low=170.0,
        target_high=230.0,
        upside_percent=100.0,
        latest_rating_date="2026-11-12",
        rating_age_days=2.0,
        freshness_weight=1.0,
        market_cap=850_000_000_000.0,
        market_cap_tier="Mega",
        analyst_count=38,
    )
    # Even ambiguous low-confidence neutral medium-term news must yield Buy when fresh Mega-Cap upside is +100%
    neutral_sentiment = _make_sentiment("neutral", confidence=0.55, positive=0, negative=0, neutral=3)
    articles = [
        {
            "title": "Mid-quarter sector rotation check",
            "published_at": "2026-11-11T10:00:00Z",
            "importance_tier": "tactical",
            "effective_weight": 0.50,
        }
    ]

    for profile in ("Conservative", "Balanced", "Aggressive"):
        res = generate_recommendation(
            neutral_sentiment,
            price_targets=targets,
            articles=articles,
            risk_profile=profile,
            now_ts=now_dt.timestamp(),
        )
        assert res.action == "Buy", f"{profile} should Buy on Mega-Cap +100% neutral news"
        assert res.valuation_weight is not None and res.valuation_weight > 0.70
        assert res.news_weight is not None and res.news_weight < 0.30
        assert round(res.valuation_weight + res.news_weight, 3) == 1.0


def test_risk_profile_mix_rule_under_short_vs_medium_term_negative_news():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    mega_targets = AnalystPriceTargets(
        current_price=100.0,
        target_mean=200.0,
        upside_percent=100.0,
        latest_rating_date="2026-11-13",
        rating_age_days=1.0,
        freshness_weight=1.0,
        market_cap=500_000_000_000.0,
        market_cap_tier="Mega",
        analyst_count=32,
    )
    mild_negative = _make_sentiment("negative", confidence=0.72, positive=1, negative=1, neutral=1)
    ephemeral_articles = [
        {
            "title": "Intraday profit-taking dips stock 0.8%",
            "published_at": "2026-11-14T10:00:00Z",
            "importance_tier": "ephemeral",
            "effective_weight": 0.25,
        }
    ]
    tactical_articles = [
        {
            "title": "Near-term component lead times slightly tighter next quarter",
            "published_at": "2026-11-11T10:00:00Z",
            "importance_tier": "tactical",
            "effective_weight": 0.55,
        }
    ]

    # Short-term ephemeral negative noise: even Conservative buys with +100% fresh Mega-Cap upside
    cons_ephemeral = generate_recommendation(
        mild_negative,
        price_targets=mega_targets,
        articles=ephemeral_articles,
        risk_profile="Conservative",
        now_ts=now_dt.timestamp(),
    )
    assert cons_ephemeral.action == "Buy"

    # Medium-term tactical negative headwinds: Conservative stays cautious (Hold), Balanced & Aggressive Buy
    cons_tactical = generate_recommendation(
        mild_negative,
        price_targets=mega_targets,
        articles=tactical_articles,
        risk_profile="Conservative",
        now_ts=now_dt.timestamp(),
    )
    bal_tactical = generate_recommendation(
        mild_negative,
        price_targets=mega_targets,
        articles=tactical_articles,
        risk_profile="Balanced",
        now_ts=now_dt.timestamp(),
    )
    agg_tactical = generate_recommendation(
        mild_negative,
        price_targets=mega_targets,
        articles=tactical_articles,
        risk_profile="Aggressive",
        now_ts=now_dt.timestamp(),
    )
    assert cons_tactical.action == "Hold"
    assert bal_tactical.action == "Buy"
    assert agg_tactical.action == "Buy"


def test_mega_cap_broad_coverage_outranks_small_cap_thin_dispersion_and_upside_does_not_saturate_at_30pct():
    sentiment = _make_sentiment("neutral", confidence=0.70, positive=0, negative=0, neutral=3)

    mega_100 = AnalystPriceTargets(
        current_price=100.0,
        target_mean=200.0,
        target_low=180.0,
        target_high=225.0,
        upside_percent=100.0,
        latest_rating_date="2026-11-12",
        rating_age_days=2.0,
        freshness_weight=1.0,
        market_cap=900_000_000_000.0,
        market_cap_tier="Mega",
        analyst_count=35,
    )
    mega_25 = mega_100.model_copy(update={"target_mean": 125.0, "upside_percent": 25.0})
    small_dispersed_100 = AnalystPriceTargets(
        current_price=10.0,
        target_mean=20.0,
        target_low=6.0,
        target_high=40.0,
        upside_percent=100.0,
        latest_rating_date="2026-11-12",
        rating_age_days=2.0,
        freshness_weight=1.0,
        market_cap=600_000_000.0,
        market_cap_tier="Small",
        analyst_count=2,
    )

    res_mega_100 = generate_recommendation(sentiment, price_targets=mega_100)
    res_mega_25 = generate_recommendation(sentiment, price_targets=mega_25)
    res_small_100 = generate_recommendation(sentiment, price_targets=small_dispersed_100)

    assert res_mega_100.valuation_score > res_mega_25.valuation_score
    assert res_mega_100.score > res_mega_25.score
    assert res_mega_100.valuation_weight > res_small_100.valuation_weight
    assert res_mega_100.valuation_score > res_small_100.valuation_score
    assert res_mega_100.score > res_small_100.score


def test_fetch_analyst_price_targets_weights_recent_firm_targets_and_extracts_cap_context():
    now_dt = datetime(2026, 11, 14, 12, 0, tzinfo=_UTC)
    grades_df = pd.DataFrame(
        {
            "Firm": ["OldBank", "RecentA", "RecentB", "RecentC"],
            "ToGrade": ["Hold", "Buy", "Outperform", "Buy"],
            "currentPriceTarget": [80.0, 210.0, 200.0, 195.0],
        },
        index=pd.to_datetime(
            [
                "2026-06-15T10:00:00Z",  # 152 days old -> tiny weight (~0.035)
                "2026-11-12T10:00:00Z",  # 2 days old -> weight 1.0
                "2026-11-10T10:00:00Z",  # 4 days old -> weight 1.0
                "2026-11-08T10:00:00Z",  # 6 days old -> weight 1.0
            ]
        ),
    )
    fake_ticker = SimpleNamespace(
        analyst_price_targets={"current": 100.0, "mean": 145.0, "median": 140.0, "low": 80.0, "high": 220.0},
        fast_info=SimpleNamespace(last_price=100.0, market_cap=550_000_000_000.0),
        info={"marketCap": 550_000_000_000.0, "numberOfAnalystOpinions": 34},
        upgrades_downgrades=grades_df,
    )

    result = fetch_analyst_price_targets(
        "NVDA",
        ticker_factory=lambda _s: fake_ticker,
        now_ts=now_dt.timestamp(),
    )

    assert result is not None
    assert result.market_cap_tier == "Mega"
    assert result.analyst_count == 34
    assert result.recent_rating_count == 3
    # Recency-weighted target is pulled close to recent ~$201 rather than stale $80
    assert result.weighted_recent_target is not None
    assert result.weighted_recent_target > 195.0
    # Effective upside reflects the recency-weighted uplift over raw mean (+45%)
    assert result.upside_percent > 65.0
