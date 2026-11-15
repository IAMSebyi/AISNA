import asyncio
import json
import logging

import yfinance as yf

from app.agents.base import BaseAgent
from app.schemas.portfolio import (
    PortfolioAnalyticsRequest,
    PortfolioReportRequest,
    PortfolioReportResult,
)
from app.services.llm import LLMClient
from app.services.portfolio_analytics import compute_portfolio_analytics

logger = logging.getLogger(__name__)
_NEWS_FETCH_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError)


def _extract_headline(item: dict) -> str | None:
    title = item.get("title")
    if title:
        return str(title)
    content = item.get("content")
    if isinstance(content, dict) and content.get("title"):
        return str(content["title"])
    return None


def _fetch_headlines_sync(symbol: str, limit: int = 3) -> list[str]:
    headlines: list[str] = []
    try:
        ticker = yf.Ticker(symbol)
        news = ticker.news or []
        for item in news:
            if not isinstance(item, dict):
                continue
            title = _extract_headline(item)
            if title:
                headlines.append(title)
                if len(headlines) >= limit:
                    break
    except _NEWS_FETCH_ERRORS as exc:
        logger.warning("Failed to fetch yfinance news for %s: %s", symbol, exc)
    return headlines or [f"No recent news articles found for ticker {symbol}."]


async def _fetch_headlines_for_symbol(symbol: str) -> list[str]:
    return await asyncio.to_thread(_fetch_headlines_sync, symbol)


class PortfolioAdvisorAgent(BaseAgent[PortfolioReportRequest, PortfolioReportResult]):
    name = "portfolio_advisor"

    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    async def run(self, agent_input: PortfolioReportRequest) -> PortfolioReportResult:
        symbols = [asset.symbol.upper() for asset in agent_input.assets]

        analytics_task = compute_portfolio_analytics(
            PortfolioAnalyticsRequest(
                assets=agent_input.assets,
                period="3mo",
                benchmark="SPY",
                cash_balance=agent_input.cash_balance,
            )
        )
        headlines_task = asyncio.gather(
            *[_fetch_headlines_for_symbol(sym) for sym in symbols]
        )

        analytics, headlines_by_symbol = await asyncio.gather(analytics_task, headlines_task)
        analytics_by_symbol = {a.symbol: a for a in analytics.assets}

        equity_value = analytics.metrics.total_equity_value or sum(
            asset.shares * asset.current_price for asset in agent_input.assets
        )
        total_account_value = max(equity_value + agent_input.cash_balance, 1.0)
        equity_denom = max(equity_value, 1.0)

        assets_summary = []
        for asset, headlines in zip(agent_input.assets, headlines_by_symbol):
            symbol = asset.symbol.upper()
            enriched = analytics_by_symbol.get(symbol)
            live_price = enriched.current_price if enriched else asset.current_price
            pos_value = asset.shares * live_price
            weight = enriched.weight_percent if enriched else (pos_value / equity_denom) * 100
            gain_loss_percent = (
                ((live_price - asset.average_price) / asset.average_price * 100)
                if asset.average_price
                else 0.0
            )

            entry = {
                "symbol": symbol,
                "shares": asset.shares,
                "weight_percent": round(weight, 2),
                "gain_loss_percent": round(gain_loss_percent, 2),
                "sector": asset.sector or (enriched.sector if enriched else "Other"),
                "beta": asset.beta if asset.beta is not None else (enriched.beta if enriched else None),
                "recent_headlines": headlines,
            }
            assets_summary.append(entry)

        risk_guidance = {
            "Conservative": (
                "The investor is Conservative: prioritize capital preservation, concentration/drawdown warnings, "
                "dividend/defensive balance, and high-beta risks."
            ),
            "Balanced": (
                "The investor is Balanced: weigh growth potential equally against sector concentration, volatility, "
                "and valuation/sentiment headwinds."
            ),
            "Aggressive": (
                "The investor is Aggressive: tolerate higher beta/growth concentration if catalysts are strong, "
                "while still flagging severe single-stock or negative-news risks."
            ),
        }.get(agent_input.risk_profile, "")

        instructions = (
            "You are the Senior Portfolio Risk Officer and AI Advisor for AISNA. "
            "You will be given a list of stock assets in the user's portfolio, including their portfolio weight, "
            "investment gains/losses, sector/beta metadata, quantitative diversification/risk metrics, available cash, "
            "user risk profile, and recent news headlines. "
            f"{risk_guidance} "
            "Your task is to analyze the portfolio and return exactly one JSON response matching the requested schema. "
            "Analyze: "
            "1. Diversification: Use the provided Quant Diversification Score (0-100), Position/Sector HHI scores, "
            "and pairwise correlation to assess concentration risk. Set diversification_score equal to the provided Quant Diversification Score. "
            "2. Sentiment Risk: Analyze the collective news sentiment across all holdings. If the majority of news headlines are negative or indicate high risk, "
            "set sentiment_risk to 'High'. If positive or growth-focused, set to 'Low'. If mixed or neutral, set to 'Medium'. "
            "3. Summary: Provide a professional, concise summary (at most 100 words) summarizing the health of the portfolio, highlighting the primary risks or strengths. "
            "4. Advisory Notes: Provide a list of 3 to 5 actionable bullet points offering concrete recommendations tailored to the user's risk profile "
            "(e.g., rebalancing overweight positions, deploying excess cash, hedging high-beta exposure, or taking profits/cutting losses). "
            "Do not invent facts, and make recommendations based only on the provided asset weights, quant metrics, performance, cash, and headlines."
        )

        cash_pct = (agent_input.cash_balance / total_account_value) * 100
        quant_context = {
            "quant_diversification_score": analytics.metrics.diversification_score,
            "position_hhi_score": analytics.metrics.position_hhi_score,
            "sector_hhi_score": analytics.metrics.sector_hhi_score,
            "portfolio_beta": analytics.metrics.portfolio_beta,
            "avg_pairwise_correlation": analytics.metrics.avg_pairwise_correlation,
            "sector_allocation": [
                {"sector": s.sector, "weight_percent": s.weight_percent}
                for s in analytics.sector_allocation
            ],
        }
        prompt = (
            f"Investor Risk Profile: {agent_input.risk_profile}\n"
            f"Invested Equity Value: ${equity_value:,.2f}\n"
            f"Cash Balance: ${agent_input.cash_balance:,.2f} ({cash_pct:.1f}% of account)\n"
            f"Total Account Value: ${total_account_value:,.2f}\n"
            f"Quant Metrics:\n{json.dumps(quant_context, indent=2)}\n"
            f"Assets Details:\n{json.dumps(assets_summary, indent=2, ensure_ascii=False)}"
        )

        result = await self.llm_client.generate_json(
            instructions=instructions,
            prompt=prompt,
            schema=PortfolioReportResult.model_json_schema(),
            schema_name="portfolio_report_result",
        )

        report = PortfolioReportResult.model_validate(result)
        report.diversification_score = analytics.metrics.diversification_score
        return report
