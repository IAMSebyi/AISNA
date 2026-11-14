import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agents.news_report import NewsReportAgent
from app.api.v1.endpoints import analysis
from app.main import app
from app.schemas.news_report import NewsReportAgentResult, NewsReportRequest
from app.schemas.news_sentiment import NewsSentimentResult
from app.schemas.news_summary import NewsSummaryResult
from app.services.recommendations import generate_recommendation

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_price_targets(monkeypatch):
    async def _no_targets(_symbol: str):
        return None

    monkeypatch.setattr(analysis, "get_analyst_price_targets", _no_targets)


def _make_sentiment_result(
    *,
    overall_sentiment: str = "neutral",
    confidence: float = 0.78,
    article_sentiments: list[dict],
) -> NewsSentimentResult:
    positive_count = sum(1 for item in article_sentiments if item["sentiment"] == "positive")
    negative_count = sum(1 for item in article_sentiments if item["sentiment"] == "negative")
    neutral_count = sum(1 for item in article_sentiments if item["sentiment"] == "neutral")
    return NewsSentimentResult(
        symbol="AAPL",
        overall_sentiment=overall_sentiment,
        confidence=confidence,
        source_count=len(article_sentiments),
        positive_count=positive_count,
        negative_count=negative_count,
        neutral_count=neutral_count,
        key_drivers=["Weighted sentiment test"],
        article_sentiments=article_sentiments,
    )


def test_weighted_recommendation_buy_when_high_weight_structural_positive_outweighs_noise():
    sentiment = _make_sentiment_result(
        overall_sentiment="neutral",
        confidence=0.80,
        article_sentiments=[
            {
                "article_index": 1,
                "title": "Apple reports record structural services earnings",
                "sentiment": "positive",
                "confidence": 0.90,
                "reason": "Strong quarterly growth.",
            },
            {
                "article_index": 2,
                "title": "Why Apple slipped 1% intraday",
                "sentiment": "negative",
                "confidence": 0.85,
                "reason": "Short-term pullback.",
            },
            {
                "article_index": 3,
                "title": "Pre-market movers: Apple ticks lower",
                "sentiment": "negative",
                "confidence": 0.80,
                "reason": "Intraday fluctuation.",
            },
        ],
    )

    unweighted = generate_recommendation(sentiment)
    weighted = generate_recommendation(
        sentiment,
        article_weights={1: 0.95, 2: 0.10, 3: 0.10},
    )

    assert unweighted.action == "Hold"
    assert unweighted.score < 0
    assert weighted.action == "Buy"
    assert weighted.score >= 0.35
    assert weighted.confidence > 0.5
    assert any("Importance-weighted sentiment balance:" in f for f in weighted.factors)


def test_weighted_recommendation_sell_when_high_weight_structural_negative_outweighs_noise():
    sentiment = _make_sentiment_result(
        overall_sentiment="neutral",
        confidence=0.80,
        article_sentiments=[
            {
                "article_index": 1,
                "title": "DOJ files major antitrust lawsuit against Apple",
                "sentiment": "negative",
                "confidence": 0.92,
                "reason": "Major regulatory threat.",
            },
            {
                "article_index": 2,
                "title": "Apple edges higher in early trading",
                "sentiment": "positive",
                "confidence": 0.75,
                "reason": "Minor intraday bounce.",
            },
            {
                "article_index": 3,
                "title": "Why Apple stock is up 0.5% today",
                "sentiment": "positive",
                "confidence": 0.70,
                "reason": "Market noise.",
            },
        ],
    )

    unweighted = generate_recommendation(sentiment)
    weighted = generate_recommendation(
        sentiment,
        article_weights={1: 0.95, 2: 0.08, 3: 0.08},
    )

    assert unweighted.action == "Hold"
    assert unweighted.score > 0
    assert weighted.action == "Sell"
    assert weighted.score <= -0.35
    assert any("Importance-weighted sentiment balance:" in f for f in weighted.factors)


def test_weighted_recommendation_hold_on_balanced_weights():
    sentiment = _make_sentiment_result(
        overall_sentiment="positive",
        confidence=0.72,
        article_sentiments=[
            {
                "article_index": 1,
                "title": "Apple launches new hardware line",
                "sentiment": "positive",
                "confidence": 0.85,
                "reason": "Product catalyst.",
            },
            {
                "article_index": 2,
                "title": "Apple faces supply chain probe",
                "sentiment": "negative",
                "confidence": 0.85,
                "reason": "Supply risk.",
            },
        ],
    )

    weighted = generate_recommendation(sentiment, article_weights={1: 0.50, 2: 0.50})
    assert weighted.action == "Hold"
    assert any("Importance-weighted sentiment balance:" in f for f in weighted.factors)


def test_weighted_recommendation_handles_zero_weights_and_unmatched_indices_safely():
    sentiment = _make_sentiment_result(
        overall_sentiment="positive",
        confidence=0.80,
        article_sentiments=[
            {
                "article_index": 1,
                "title": "Apple beats expectations",
                "sentiment": "positive",
                "confidence": 0.85,
                "reason": "Positive beat.",
            }
        ],
    )

    zero_weighted = generate_recommendation(sentiment, article_weights={1: 0.0})
    assert zero_weighted.action == "Buy"
    assert not any("Importance-weighted sentiment balance:" in f for f in zero_weighted.factors)

    unmatched_weighted = generate_recommendation(sentiment, article_weights={99: 0.9})
    assert unmatched_weighted.action == "Buy"
    assert not any("Importance-weighted sentiment balance:" in f for f in unmatched_weighted.factors)


def test_weighted_recommendation_uses_default_fallback_for_partially_weighted_articles():
    sentiment = _make_sentiment_result(
        overall_sentiment="negative",
        confidence=0.70,
        article_sentiments=[
            {
                "article_index": 1,
                "title": "Apple antitrust ruling",
                "sentiment": "negative",
                "confidence": 0.90,
                "reason": "Regulatory setback.",
            },
            {
                "article_index": 2,
                "title": "Apple minor supplier note",
                "sentiment": "positive",
                "confidence": 0.60,
                "reason": "Small positive.",
            },
        ],
    )

    unweighted = generate_recommendation(sentiment)
    # Article 1 has weight 0.95; article 2 has no explicit weight and defaults to 0.5
    weighted = generate_recommendation(sentiment, article_weights={1: 0.95})

    assert unweighted.action == "Hold"
    assert weighted.action == "Sell"
    assert weighted.score == -0.466


def test_news_report_endpoint_propagates_effective_weights_into_recommendation(monkeypatch):
    class FakeWeightedReportAgent:
        async def run(self, request: NewsReportRequest) -> NewsReportAgentResult:
            return NewsReportAgentResult(
                summary=NewsSummaryResult(
                    symbol="AAPL",
                    short_summary="Major Apple catalyst outweighs intraday dips.",
                    detailed_summary="Structural growth offset two minor intraday dips.",
                    key_points=["Structural growth catalyst"],
                    risks=["Intraday volatility"],
                    source_count=3,
                    citations=[
                        {
                            "article_index": 1,
                            "title": request.articles[0].title,
                            "url": request.articles[0].url,
                        }
                    ],
                ),
                sentiment=NewsSentimentResult(
                    symbol="AAPL",
                    overall_sentiment="neutral",
                    confidence=0.80,
                    source_count=3,
                    positive_count=1,
                    negative_count=2,
                    neutral_count=0,
                    key_drivers=["Structural growth", "Intraday dips"],
                    article_sentiments=[
                        {
                            "article_index": 1,
                            "title": request.articles[0].title,
                            "sentiment": "positive",
                            "confidence": 0.90,
                            "reason": "Major structural catalyst.",
                        },
                        {
                            "article_index": 2,
                            "title": request.articles[1].title,
                            "sentiment": "negative",
                            "confidence": 0.85,
                            "reason": "Intraday drop.",
                        },
                        {
                            "article_index": 3,
                            "title": request.articles[2].title,
                            "sentiment": "negative",
                            "confidence": 0.80,
                            "reason": "Intraday noise.",
                        },
                    ],
                ),
            )

        @staticmethod
        def extract_article_weights(agent_input: NewsReportRequest) -> dict[int, float]:
            return NewsReportAgent(llm_client=object()).extract_article_weights(agent_input)

    monkeypatch.setattr(analysis, "get_news_report_agent", lambda: FakeWeightedReportAgent())
    response = client.post(
        "/api/v1/analysis/news-report",
        json={
            "symbol": "AAPL",
            "articles": [
                {
                    "title": "Apple signs multi-year AI platform deal",
                    "source": "Reuters",
                    "url": "https://example.com/1",
                    "description": "Apple announced a structural AI partnership.",
                    "effective_weight": 0.94,
                    "importance_tier": "structural",
                    "importance_score": 0.95,
                },
                {
                    "title": "Why Apple stock slipped today",
                    "source": "Yahoo",
                    "url": "https://example.com/2",
                    "description": "Apple traded lower in morning action.",
                    "effective_weight": 0.12,
                    "importance_tier": "ephemeral",
                    "importance_score": 0.20,
                },
                {
                    "title": "Apple midday movers recap",
                    "source": "MarketWatch",
                    "url": "https://example.com/3",
                    "description": "Apple moved 0.4% down at midday.",
                    "effective_weight": 0.10,
                    "importance_tier": "ephemeral",
                    "importance_score": 0.15,
                },
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["recommendation"]["action"] == "Buy"
    assert any(
        "Importance-weighted sentiment balance:" in factor
        for factor in body["recommendation"]["factors"]
    )


@pytest.mark.parametrize("bad_weight", [-0.1, 1.2])
def test_news_article_for_summary_rejects_out_of_range_effective_weight(bad_weight: float):
    with pytest.raises(ValidationError):
        NewsReportRequest(
            symbol="AAPL",
            articles=[
                {
                    "title": "Apple news",
                    "description": "Apple description",
                    "effective_weight": bad_weight,
                }
            ],
        )
