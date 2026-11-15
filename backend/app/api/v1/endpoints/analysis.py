import asyncio

from fastapi import APIRouter, HTTPException, status

from app.agents.news_report import NewsReportAgent
from app.schemas.news_report import NewsReportRequest, NewsReportResult
from app.schemas.recommendation import AnalystPriceTargets
from app.services import market_valuation
from app.services.llm import (
    LLMConfigurationError,
    LLMServiceError,
    OpenAIResponsesClient,
)
from app.services.persistence_repository import (
    PlanQuotaExceededError,
    ProfileRepository,
)
from app.services.recommendations import generate_recommendation

router = APIRouter()


def get_news_report_agent() -> NewsReportAgent:
    return NewsReportAgent(llm_client=OpenAIResponsesClient())


def get_profile_repository() -> ProfileRepository:
    return ProfileRepository()


async def get_analyst_price_targets(symbol: str) -> AnalystPriceTargets | None:
    """Resolve analyst price targets concurrently with LLM inference; returns None if unavailable."""
    return await market_valuation.get_analyst_price_targets(symbol)


async def _noop_price_targets() -> AnalystPriceTargets | None:
    return None


@router.post("/news-report", response_model=NewsReportResult)
async def analyze_news_report(request: NewsReportRequest):
    try:
        profile_repo = get_profile_repository()
        profile_repo.check_quota_if_initialized()

        agent = get_news_report_agent()
        target_task = (
            get_analyst_price_targets(request.symbol)
            if request.use_price_targets
            else _noop_price_targets()
        )
        report, price_targets = await asyncio.gather(
            agent.run(request),
            target_task,
        )

        extract_weights = getattr(agent, "extract_article_weights", None)
        article_weights = extract_weights(request) if callable(extract_weights) else None
        extract_relevant = getattr(agent, "extract_relevant_articles", None)
        relevant_articles = (
            extract_relevant(request) if callable(extract_relevant) else request.articles
        )

        recommendation = generate_recommendation(
            report.sentiment,
            article_weights=article_weights,
            price_targets=price_targets,
            articles=relevant_articles,
            risk_profile=request.risk_profile,
        )
        profile_repo.increment_usage_if_initialized()
        return NewsReportResult(
            summary=report.summary,
            sentiment=report.sentiment,
            recommendation=recommendation,
        )
    except PlanQuotaExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LLMConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except LLMServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
