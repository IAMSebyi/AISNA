from types import SimpleNamespace

import pandas as pd
from fastapi.testclient import TestClient

from app.agents.portfolio_advisor import PortfolioAdvisorAgent
from app.api.v1.endpoints import portfolio, stocks
from app.main import app
from app.schemas.portfolio import (
    PortfolioAsset,
    PortfolioReportRequest,
    PortfolioReportResult,
)
from app.services import portfolio_analytics

client = TestClient(app)


def build_portfolio_report_result() -> PortfolioReportResult:
    return PortfolioReportResult(
        summary="Your portfolio is well diversified with moderate risk.",
        diversification_score=85,
        sentiment_risk="Medium",
        advisory_notes=["Consider adding some bonds.", "Keep tracking NVDA earnings."]
    )


class PortfolioAdvisorAgentStub:
    async def run(self, request):
        return build_portfolio_report_result()


def test_portfolio_report_endpoint_returns_report(monkeypatch):
    monkeypatch.setattr(
        portfolio,
        "get_portfolio_advisor_agent",
        lambda: PortfolioAdvisorAgentStub()
    )

    response = client.post(
        "/api/v1/analysis/portfolio-report",
        json={
            "assets": [
                {
                    "symbol": "AAPL",
                    "shares": 10.0,
                    "average_price": 180.0,
                    "current_price": 190.0
                }
            ]
        }
    )

    assert response.status_code == 200
    data = response.json()
    assert data["diversification_score"] == 85
    assert data["sentiment_risk"] == "Medium"
    assert len(data["advisory_notes"]) == 2


def test_portfolio_report_endpoint_rejects_empty_assets():
    response = client.post(
        "/api/v1/analysis/portfolio-report",
        json={"assets": []}
    )
    assert response.status_code == 422


def test_portfolio_report_endpoint_rejects_invalid_risk_assets():
    response = client.post(
        "/api/v1/analysis/portfolio-report",
        json={
            "assets": [
                {
                    "symbol": "",
                    "shares": -5.0,
                    "average_price": -10.0,
                    "current_price": 10.0
                }
            ]
        }
    )
    assert response.status_code == 422


class _FakeTicker:
    def __init__(self, symbol: str):
        self.symbol = symbol
        if symbol == "AAPL":
            self.fast_info = SimpleNamespace(
                last_price=220.0,
                previous_close=216.0,
                year_low=165.0,
                year_high=237.0,
            )
            self.info = {
                "quoteType": "EQUITY",
                "shortName": "Apple Inc.",
                "sector": "Technology",
                "industry": "Consumer Electronics",
                "beta": 1.24,
                "trailingPE": 31.5,
                "dividendRate": 1.0,
            }
            closes = [190.0, 194.0, 198.0, 204.0, 210.0, 220.0]
        elif symbol == "JNJ":
            self.fast_info = SimpleNamespace(
                last_price=160.0,
                previous_close=159.0,
                year_low=140.0,
                year_high=169.0,
            )
            self.info = {
                "quoteType": "EQUITY",
                "shortName": "Johnson & Johnson",
                "sector": "Healthcare",
                "industry": "Drug Manufacturers",
                "beta": 0.55,
                "trailingPE": 16.2,
                "dividendRate": 4.96,
            }
            closes = [150.0, 152.0, 151.0, 155.0, 157.0, 160.0]
        else:
            self.fast_info = SimpleNamespace(
                last_price=550.0,
                previous_close=546.0,
                year_low=480.0,
                year_high=565.0,
            )
            self.info = {"quoteType": "ETF", "shortName": "SPDR S&P 500"}
            closes = [510.0, 515.0, 522.0, 530.0, 540.0, 550.0]

        dates = pd.date_range("2026-06-01", periods=len(closes), freq="D")
        self._hist = pd.DataFrame({"Close": closes}, index=dates)
        self.news = [{"content": {"title": f"{symbol} posts strong quarterly results"}}]

    def history(self, **_kwargs):
        return self._hist


def test_portfolio_analytics_endpoint_computes_quant_metrics(monkeypatch):
    portfolio_analytics._metadata_cache.clear()
    portfolio_analytics._history_cache.clear()
    monkeypatch.setattr(portfolio_analytics.yf, "Ticker", _FakeTicker)

    response = client.post(
        "/api/v1/analysis/portfolio-analytics",
        json={
            "assets": [
                {"symbol": "AAPL", "shares": 10, "average_price": 195.0, "current_price": 220.0},
                {"symbol": "JNJ", "shares": 15, "average_price": 152.0, "current_price": 160.0},
            ],
            "period": "3mo",
            "benchmark": "SPY",
            "cash_balance": 5000.0,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "3mo"
    assert body["benchmark"] == "SPY"
    metrics = body["metrics"]
    assert metrics["total_equity_value"] == 4600.0
    assert metrics["total_account_value"] == 9600.0
    assert 0 <= metrics["diversification_score"] <= 100
    assert metrics["estimated_annual_dividend"] == 84.4
    assert len(body["sector_allocation"]) == 2
    assert len(body["performance_series"]) == 6
    assert body["correlations"]["symbols"] == ["AAPL", "JNJ"]


def test_portfolio_advisor_anchors_quant_diversification_and_nested_news(monkeypatch):
    portfolio_analytics._metadata_cache.clear()
    portfolio_analytics._history_cache.clear()
    monkeypatch.setattr(portfolio_analytics.yf, "Ticker", _FakeTicker)
    monkeypatch.setattr("app.agents.portfolio_advisor.yf.Ticker", _FakeTicker)

    captured = {}

    class _FakeLLMClient:
        async def generate_json(self, *, instructions, prompt, schema, schema_name):
            captured["instructions"] = instructions
            captured["prompt"] = prompt
            return {
                "summary": "Balanced technology and healthcare allocation.",
                "diversification_score": 99,  # intentionally different; must be anchored to quant score
                "sentiment_risk": "Low",
                "advisory_notes": ["Maintain sector diversification across Tech and Healthcare."],
            }

    agent = PortfolioAdvisorAgent(llm_client=_FakeLLMClient())
    import asyncio

    result = asyncio.run(
        agent.run(
            PortfolioReportRequest(
                assets=[
                    PortfolioAsset(symbol="AAPL", shares=10, average_price=195.0, current_price=220.0),
                    PortfolioAsset(symbol="JNJ", shares=15, average_price=152.0, current_price=160.0),
                ],
                risk_profile="Conservative",
                cash_balance=5000.0,
            )
        )
    )

    analytics = asyncio.run(
        portfolio_analytics.compute_portfolio_analytics(
            portfolio_analytics.PortfolioAnalyticsRequest(
                assets=[
                    PortfolioAsset(symbol="AAPL", shares=10, average_price=195.0, current_price=220.0),
                    PortfolioAsset(symbol="JNJ", shares=15, average_price=152.0, current_price=160.0),
                ],
                cash_balance=5000.0,
            )
        )
    )

    assert result.diversification_score == analytics.metrics.diversification_score
    assert result.diversification_score != 99
    assert "AAPL posts strong quarterly results" in captured["prompt"]
    assert "Conservative" in captured["prompt"]


def test_stock_price_on_date_endpoint(monkeypatch):
    monkeypatch.setattr(stocks.yf, "Ticker", _FakeTicker)

    resp = client.get("/api/v1/stocks/aapl/price-on-date?date=2026-06-06")
    assert resp.status_code == 200
    data = resp.json()
    assert data["symbol"] == "AAPL"
    assert data["requested_date"] == "2026-06-06"
    assert data["matched_date"] == "2026-06-06"
    assert data["close"] == 220.0

    bad_date = client.get("/api/v1/stocks/AAPL/price-on-date?date=not-a-date")
    assert bad_date.status_code == 400
