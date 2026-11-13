import pytest

from app.agents.news_importance import NewsImportanceAgent
from app.core.config import settings
from app.schemas.news_importance import NewsImportanceRequest
from app.services.llm import LLMServiceError


class SpyLLMClient:
    def __init__(self, payload: dict | None = None, error: Exception | None = None):
        self.payload = payload or {"classifications": []}
        self.error = error
        self.calls: list[dict] = []

    async def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.payload


@pytest.mark.anyio
async def test_news_importance_agent_classifies_batch_with_mock_llm():
    llm_client = SpyLLMClient(
        payload={
            "classifications": [
                {
                    "article_index": 1,
                    "importance_tier": "structural",
                    "importance_score": 0.92,
                    "reason": "Quarterly earnings results directly affect long-term valuation.",
                },
                {
                    "article_index": 2,
                    "importance_tier": "tactical",
                    "importance_score": 0.61,
                    "reason": "Analyst price target update is medium-term sentiment news.",
                },
            ]
        }
    )
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="aapl",
        articles=[
            {
                "title": "Apple reports record Q3 revenue and raises services guidance",
                "description": "Apple beat revenue estimates driven by services growth.",
                "content": "FULL_CONTENT_SHOULD_NOT_BE_SENT_TO_IMPORTANCE_LLM",
                "published_at": "2026-05-10",
                "category": "Earnings",
                "relevance_score": 0.95,
            },
            {
                "title": "Morgan Stanley lifts Apple price target ahead of WWDC",
                "description": "Analysts cited steady iPhone replacement demand.",
                "content": "ANOTHER_FULL_CONTENT_BODY",
                "published_at": "2026-05-11",
                "category": "Analyst Ratings",
                "relevance_score": 0.85,
            },
        ],
    )

    result = await agent.run(request)

    assert result.symbol == "AAPL"
    assert result.skipped_irrelevant_indexes == []
    assert len(llm_client.calls) == 1
    assert llm_client.calls[0]["schema_name"] == "news_importance_batch"
    assert "FULL_CONTENT_SHOULD_NOT_BE_SENT_TO_IMPORTANCE_LLM" not in llm_client.calls[0]["prompt"]

    first, second = result.classifications
    assert first.importance_tier == "structural"
    assert first.importance_score == 0.92
    assert first.half_life_hours == 720.0
    assert first.classified_by == "llm"

    assert second.importance_tier == "tactical"
    assert second.importance_score == 0.61
    assert second.half_life_hours == 120.0
    assert second.classified_by == "llm"


@pytest.mark.anyio
async def test_news_importance_agent_skips_llm_for_ephemeral_noise():
    llm_client = SpyLLMClient()
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="AAPL",
        articles=[
            {
                "title": "Why AAPL stock is trading higher today",
                "description": "Apple shares ticked up in morning trading.",
                "published_at": "2026-05-12",
                "category": "Markets",
            },
            {
                "title": "Pre-market movers: Apple and tech peers edge up",
                "description": "Apple shares rose 1% before the opening bell.",
                "published_at": "2026-05-12",
                "category": "Market Wrap",
            },
        ],
    )

    result = await agent.run(request)

    assert len(llm_client.calls) == 0
    assert len(result.classifications) == 2
    for item in result.classifications:
        assert item.importance_tier == "ephemeral"
        assert item.half_life_hours == 18.0
        assert item.classified_by == "heuristic"


@pytest.mark.anyio
async def test_news_importance_agent_mixed_batch_sends_only_non_noise_to_llm():
    llm_client = SpyLLMClient(
        payload={
            "classifications": [
                {
                    "article_index": 2,
                    "importance_tier": "structural",
                    "importance_score": 0.88,
                    "reason": "New silicon launch impacts multi-year product roadmap.",
                }
            ]
        }
    )
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="AAPL",
        articles=[
            {
                "title": "Why Apple stock moved 2% today",
                "description": "Intraday trading recap for Apple.",
                "published_at": "2026-05-12",
            },
            {
                "title": "Apple unveils next-generation M5 chip architecture",
                "description": "Major hardware update across Mac lineup.",
                "published_at": "2026-05-12",
            },
        ],
    )

    result = await agent.run(request)

    assert len(llm_client.calls) == 1
    assert "Why Apple stock moved 2% today" not in llm_client.calls[0]["prompt"]
    assert "Apple unveils next-generation M5 chip architecture" in llm_client.calls[0]["prompt"]
    assert [c.article_index for c in result.classifications] == [1, 2]
    assert result.classifications[0].importance_tier == "ephemeral"
    assert result.classifications[0].classified_by == "heuristic"
    assert result.classifications[1].importance_tier == "structural"
    assert result.classifications[1].half_life_hours == 720.0
    assert result.classifications[1].classified_by == "llm"


@pytest.mark.anyio
async def test_news_importance_agent_filters_irrelevant_articles():
    llm_client = SpyLLMClient(
        payload={
            "classifications": [
                {
                    "article_index": 2,
                    "importance_tier": "tactical",
                    "importance_score": 0.55,
                    "reason": "Product software update for Vision Pro.",
                }
            ]
        }
    )
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="AAPL",
        articles=[
            {
                "title": "Tesla deliveries decline in Europe",
                "description": "Tesla reported lower quarterly deliveries.",
                "published_at": "2026-05-12",
                "relevance_score": 0.02,
            },
            {
                "title": "Apple expands Vision Pro enterprise software partnerships",
                "description": "New enterprise tools launch for Vision Pro.",
                "published_at": "2026-05-12",
                "relevance_score": 0.8,
            },
        ],
    )

    result = await agent.run(request)

    assert result.skipped_irrelevant_indexes == [1]
    assert len(llm_client.calls) == 1
    assert "Tesla deliveries" not in llm_client.calls[0]["prompt"]
    assert len(result.classifications) == 1
    assert result.classifications[0].article_index == 2


@pytest.mark.anyio
async def test_news_importance_agent_falls_back_when_openai_key_missing(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    agent = NewsImportanceAgent()
    request = NewsImportanceRequest(
        symbol="MSFT",
        articles=[
            {
                "title": "Microsoft expands Azure AI capacity in Europe",
                "description": "New cloud datacenter investments announced.",
                "published_at": "2026-05-12",
            }
        ],
    )

    result = await agent.run(request)

    assert len(result.classifications) == 1
    item = result.classifications[0]
    assert item.importance_tier == "tactical"
    assert item.importance_score == 0.5
    assert item.half_life_hours == 120.0
    assert item.classified_by == "fallback"


@pytest.mark.anyio
async def test_news_importance_agent_falls_back_on_llm_service_error():
    llm_client = SpyLLMClient(error=LLMServiceError("OpenAI timeout"))
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="NVDA",
        articles=[
            {
                "title": "NVIDIA announces Blackwell Ultra production ramp",
                "description": "Datacenter GPU supply expands in H2.",
                "published_at": "2026-05-12",
            }
        ],
    )

    result = await agent.run(request)

    assert len(llm_client.calls) == 1
    assert len(result.classifications) == 1
    item = result.classifications[0]
    assert item.importance_tier == "tactical"
    assert item.importance_score == 0.5
    assert item.half_life_hours == 120.0
    assert item.classified_by == "fallback"


@pytest.mark.anyio
async def test_news_importance_agent_fills_missing_llm_item_with_fallback():
    llm_client = SpyLLMClient(
        payload={
            "classifications": [
                {
                    "article_index": 1,
                    "importance_tier": "structural",
                    "importance_score": 0.9,
                    "reason": "Antitrust ruling impacts core business model.",
                }
            ]
        }
    )
    agent = NewsImportanceAgent(llm_client=llm_client)
    request = NewsImportanceRequest(
        symbol="GOOGL",
        articles=[
            {
                "title": "DOJ issues major antitrust ruling against Google Search",
                "description": "Regulatory remedies could alter distribution deals.",
                "published_at": "2026-05-12",
            },
            {
                "title": "Google Cloud signs new retail partnership",
                "description": "Enterprise cloud adoption continues.",
                "published_at": "2026-05-12",
            },
        ],
    )

    result = await agent.run(request)

    assert len(result.classifications) == 2
    assert result.classifications[0].importance_tier == "structural"
    assert result.classifications[0].classified_by == "llm"
    assert result.classifications[1].importance_tier == "tactical"
    assert result.classifications[1].importance_score == 0.5
    assert result.classifications[1].half_life_hours == 120.0
    assert result.classifications[1].classified_by == "fallback"
