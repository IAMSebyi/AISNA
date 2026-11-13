from fastapi import APIRouter, HTTPException, status

from app.agents.news_report import NewsReportAgent
from app.schemas.news_report import NewsReportRequest, NewsReportResult
from app.services.llm import (
    LLMConfigurationError,
    LLMServiceError,
    OpenAIResponsesClient,
)
from app.services.recommendations import generate_recommendation

router = APIRouter()


def get_news_report_agent() -> NewsReportAgent:
    return NewsReportAgent(llm_client=OpenAIResponsesClient())


@router.post("/news-report", response_model=NewsReportResult)
async def analyze_news_report(request: NewsReportRequest):
    try:
        agent = get_news_report_agent()
        report = await agent.run(request)
        extract_weights = getattr(agent, "extract_article_weights", None)
        article_weights = extract_weights(request) if callable(extract_weights) else None
        recommendation = generate_recommendation(
            report.sentiment,
            article_weights=article_weights,
        )
        return NewsReportResult(
            summary=report.summary,
            sentiment=report.sentiment,
            recommendation=recommendation,
        )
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
