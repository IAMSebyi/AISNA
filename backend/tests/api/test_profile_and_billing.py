import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import analysis
from app.core.config import settings
from app.db.database import init_database, reset_initialized_paths
from app.main import app
from app.schemas.news_report import NewsReportAgentResult
from app.schemas.news_sentiment import NewsSentimentResult
from app.schemas.news_summary import NewsSummaryResult
from app.services.persistence_repository import ProfileRepository

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_profile_db(tmp_path, monkeypatch):
    reset_initialized_paths()
    db_path = tmp_path / "profile_billing.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    init_database(str(db_path))
    yield db_path


@pytest.fixture(autouse=True)
def isolate_price_targets(monkeypatch):
    async def _no_targets(_symbol: str):
        return None

    monkeypatch.setattr(analysis, "get_analyst_price_targets", _no_targets)


class _ReportAgentStub:
    async def run(self, request):
        symbol = request.symbol.upper()
        return NewsReportAgentResult(
            summary=NewsSummaryResult(
                symbol=symbol,
                short_summary=f"{symbol} news summary.",
                detailed_summary=f"Detailed summary for {symbol}.",
                key_points=["Revenue growth"],
                risks=["Macro uncertainty"],
                source_count=1,
                citations=[
                    {
                        "article_index": 1,
                        "title": request.articles[0].title,
                        "url": request.articles[0].url,
                    }
                ],
            ),
            sentiment=NewsSentimentResult(
                symbol=symbol,
                overall_sentiment="positive",
                confidence=0.84,
                source_count=1,
                positive_count=1,
                negative_count=0,
                neutral_count=0,
                key_drivers=["Revenue beat"],
                article_sentiments=[
                    {
                        "article_index": 1,
                        "title": request.articles[0].title,
                        "sentiment": "positive",
                        "confidence": 0.84,
                        "reason": "Positive demand.",
                    }
                ],
            ),
        )


def test_subscription_plans_catalog_has_expected_tiers_and_limits():
    response = client.get("/api/v1/profile/plans")
    assert response.status_code == 200
    plans = response.json()
    assert [(p["id"], p["monthlyLimit"]) for p in plans] == [
        ("free", 1),
        ("normal", 5),
        ("pro", 50),
        ("ultra", 200),
    ]


def test_profile_crud_persists_extended_fields_in_sqlite(isolated_profile_db):
    initial = client.get("/api/v1/profile")
    assert initial.status_code == 200
    body = initial.json()
    assert body["name"] == "Stock Analyst"
    assert body["planTier"] == "free"
    assert body["monthlyLimit"] == 1
    assert body["analysesUsed"] == 0
    assert body["analysesRemaining"] == 1
    assert body["paymentBrand"] == "Demo card"
    assert body["paymentLast4"] == "0000"

    updated_resp = client.put(
        "/api/v1/profile",
        json={
            "name": "Alex Investor",
            "email": "alex@aisna.dev",
            "role": "Portfolio Strategist",
            "organization": "Alpha Desk",
            "bio": "Tech and semiconductor researcher.",
            "riskProfile": "Aggressive",
            "avatarColor": "emerald",
            "defaultSymbol": "nvda",
            "preferredSectors": ["Technology", "Healthcare"],
            "notificationsEnabled": False,
        },
    )
    assert updated_resp.status_code == 200
    updated = updated_resp.json()
    assert updated["name"] == "Alex Investor"
    assert updated["email"] == "alex@aisna.dev"
    assert updated["organization"] == "Alpha Desk"
    assert updated["riskProfile"] == "Aggressive"
    assert updated["avatarColor"] == "emerald"
    assert updated["defaultSymbol"] == "NVDA"
    assert updated["preferredSectors"] == ["Technology", "Healthcare"]
    assert updated["notificationsEnabled"] is False

    # Verify durability through fresh repository instance
    fresh = ProfileRepository(str(isolated_profile_db)).get_profile()
    assert fresh.name == "Alex Investor"
    assert fresh.defaultSymbol == "NVDA"
    assert fresh.riskProfile == "Aggressive"


def test_mock_subscription_checkout_updates_plan_limits_and_records_invoice():
    client.get("/api/v1/profile")

    checkout = client.post(
        "/api/v1/profile/subscription",
        json={
            "planTier": "pro",
            "billingCycle": "annual",
            "paymentBrand": "Mastercard",
            "paymentLast4": "8888",
            "billingEmail": "billing@aisna.dev",
        },
    )
    assert checkout.status_code == 200
    data = checkout.json()
    assert data["planTier"] == "pro"
    assert data["planName"] == "Pro"
    assert data["billingCycle"] == "annual"
    assert data["monthlyLimit"] == 50
    assert data["analysesRemaining"] == 50
    assert data["paymentBrand"] == "Mastercard"
    assert data["paymentLast4"] == "8888"
    assert data["email"] == "billing@aisna.dev"
    assert len(data["invoices"]) == 1
    assert data["invoices"][0]["planTier"] == "pro"
    assert data["invoices"][0]["amountUsd"] == 288.0

    # Upgrade to Ultra (200/month)
    ultra = client.post(
        "/api/v1/profile/subscription",
        json={
            "planTier": "ultra",
            "billingCycle": "monthly",
            "paymentBrand": "Visa",
            "paymentLast4": "4242",
        },
    )
    assert ultra.status_code == 200
    assert ultra.json()["monthlyLimit"] == 200

    invoices = client.get("/api/v1/profile/invoices")
    assert invoices.status_code == 200
    assert len(invoices.json()) == 2


def test_analysis_quota_enforcement_across_profile_and_news_report(monkeypatch, isolated_profile_db):
    monkeypatch.setattr(analysis, "get_news_report_agent", lambda: _ReportAgentStub())

    # Initialize default free profile (1 analysis / month)
    profile = client.get("/api/v1/profile").json()
    assert profile["monthlyLimit"] == 1

    sample_payload = {
        "symbol": "AAPL",
        "articles": [
            {
                "title": "Apple demand rises in Q3",
                "source": "Reuters",
                "url": "https://example.com/aapl-q3",
                "published_at": "2026-11-12",
                "description": "Demand exceeded expectations.",
                "content": "Apple reported resilient iPhone and services demand.",
            }
        ],
    }

    first_run = client.post("/api/v1/analysis/news-report", json=sample_payload)
    assert first_run.status_code == 200

    after_first = client.get("/api/v1/profile").json()
    assert after_first["analysesUsed"] == 1
    assert after_first["analysesRemaining"] == 0

    # Second run on Free plan is blocked with HTTP 429
    blocked_run = client.post("/api/v1/analysis/news-report", json=sample_payload)
    assert blocked_run.status_code == 429
    assert "Monthly analysis limit reached" in blocked_run.json()["detail"]

    blocked_consume = client.post("/api/v1/profile/usage/consume")
    assert blocked_consume.status_code == 429

    # Upgrade to Normal (5/month) and verify quota unblocks
    upgraded = client.post(
        "/api/v1/profile/subscription",
        json={"planTier": "normal", "billingCycle": "monthly"},
    )
    assert upgraded.status_code == 200
    assert upgraded.json()["monthlyLimit"] == 5
    assert upgraded.json()["analysesRemaining"] == 4

    second_run = client.post("/api/v1/analysis/news-report", json=sample_payload)
    assert second_run.status_code == 200
    assert client.get("/api/v1/profile").json()["analysesUsed"] == 2

    # Demo reset restores used count to 0
    reset_resp = client.post("/api/v1/profile/usage/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["analysesUsed"] == 0

    # Simulate previous billing period in SQLite -> auto rollover resets analyses_used
    client.post("/api/v1/profile/usage/consume")
    with sqlite3.connect(isolated_profile_db) as conn:
        conn.execute(
            "UPDATE user_profile SET billing_period = '2025-01', analyses_used = 5 WHERE id = 'default'"
        )
    rolled = client.get("/api/v1/profile").json()
    assert rolled["analysesUsed"] == 0
    assert rolled["analysesRemaining"] == 5
