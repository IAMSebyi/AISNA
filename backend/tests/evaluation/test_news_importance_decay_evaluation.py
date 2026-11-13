import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.news_importance import NewsImportanceAgent
from app.evaluation.metrics import evaluate_importance_and_decay
from app.evaluation.schemas import ImportanceDecayEvaluationCase
from app.schemas.news_importance import ArticleImportanceInput, NewsImportanceRequest
from app.schemas.news_sentiment import NewsSentimentResult
from app.services.llm import LLMConfigurationError
from app.services.news_decay import (
    MIN_ACTIVE_WEIGHT,
    PRUNE_THRESHOLD,
    prune_expired_articles,
    score_and_sort_articles,
)
from app.services.news_repository import NewsRepository
from app.services.recommendations import generate_recommendation

FIXTURES_PATH = (
    Path(__file__).parent / "fixtures" / "news_importance_decay_cases.json"
)
_UTC = timezone(timedelta(0))


def _load_cases() -> list[dict]:
    return json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))


def _parse_iso_epoch(value: str) -> float:
    normalized = f"{value[:-1]}+00:00" if value.endswith("Z") else value
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    return dt.timestamp()


class ScenarioLLMClient:
    """Deterministic LLM stub keyed by article titles extracted from the batch prompt."""

    def __init__(self, *, mode: str, mock_classifications: dict[str, dict]):
        self.mode = mode
        self.mock_classifications = mock_classifications
        self.call_count = 0

    async def generate_json(self, *, prompt: str, **kwargs):
        if self.mode == "unavailable":
            raise LLMConfigurationError("OPENAI_API_KEY is missing in evaluation mode.")

        self.call_count += 1
        marker = "Articles JSON:\n"
        payload_start = prompt.index(marker) + len(marker)
        batch_items = json.loads(prompt[payload_start:])

        classifications = []
        for item in batch_items:
            title = item["title"]
            expected = self.mock_classifications[title]
            classifications.append(
                {
                    "article_index": item["article_index"],
                    "importance_tier": expected["importance_tier"],
                    "importance_score": expected["importance_score"],
                    "reason": expected["reason"],
                }
            )
        return {"classifications": classifications}


async def _run_scenario_pipeline(scenario: dict, tmp_path: Path) -> tuple[dict, float]:
    case = ImportanceDecayEvaluationCase.model_validate(scenario["case"])
    eval_now = _parse_iso_epoch(case.evaluation_now_iso)

    articles = scenario["articles"]
    request = NewsImportanceRequest(
        symbol=case.symbol,
        articles=[
            ArticleImportanceInput(
                title=article["title"],
                description=article.get("description"),
                content=article.get("content"),
                published_at=article.get("published_at", ""),
                category=article.get("category"),
                relevance_score=article.get("relevance_score"),
            )
            for article in articles
        ],
    )

    llm_client = ScenarioLLMClient(
        mode=scenario.get("llm_mode", "ok"),
        mock_classifications=scenario.get("mock_llm_classifications", {}),
    )
    agent = NewsImportanceAgent(llm_client=llm_client)
    importance_result = await agent.run(request)

    skipped_indexes = set(importance_result.skipped_irrelevant_indexes)
    skipped_titles = [
        articles[idx - 1]["title"]
        for idx in importance_result.skipped_irrelevant_indexes
    ]

    classifications_by_title: dict[str, dict] = {}
    persisted_payloads: list[dict] = []
    class_by_idx = {
        item.article_index: item for item in importance_result.classifications
    }

    for idx, raw_article in enumerate(articles, start=1):
        if idx in skipped_indexes:
            continue
        classification = class_by_idx[idx]
        classifications_by_title[raw_article["title"]] = {
            "importance_tier": classification.importance_tier,
            "importance_score": classification.importance_score,
            "half_life_hours": classification.half_life_hours,
            "classified_by": classification.classified_by,
        }
        persisted_payloads.append(
            {
                **raw_article,
                "importance_tier": classification.importance_tier,
                "importance_score": classification.importance_score,
                "half_life_hours": classification.half_life_hours,
                "importance_reason": classification.reason,
            }
        )

    repo = NewsRepository(db_path=tmp_path / f"{case.id}.db")
    repo.upsert_articles(
        case.symbol,
        persisted_payloads,
        fetched_at=eval_now,
    )

    stored_before_prune = repo.list_active_articles(symbol=case.symbol)
    active_articles = score_and_sort_articles(
        stored_before_prune,
        now=eval_now,
        min_active_weight=MIN_ACTIVE_WEIGHT,
    )

    prune_stats = prune_expired_articles(
        repo,
        now=eval_now,
        prune_threshold=PRUNE_THRESHOLD,
        symbol=case.symbol,
    )
    remaining_active_titles = {
        article["title"] for article in repo.list_active_articles(symbol=case.symbol)
    }
    pruned_titles = [
        article["title"]
        for article in stored_before_prune
        if article["title"] not in remaining_active_titles
    ]
    assert prune_stats["archived"] == len(pruned_titles)

    weighted_action: str | None = None
    sentiment_probe = scenario.get("sentiment_probe")
    if sentiment_probe is not None:
        sentiment_by_title = sentiment_probe["sentiment_by_title"]
        active_sentiments = [
            {
                "article_index": idx,
                "title": article["title"],
                "sentiment": sentiment_by_title[article["title"]],
                "confidence": sentiment_probe["confidence"],
                "reason": "Evaluation ground truth sentiment.",
            }
            for idx, article in enumerate(active_articles, start=1)
        ]
        active_sentiment_result = NewsSentimentResult(
            symbol=case.symbol,
            overall_sentiment=sentiment_probe["overall_sentiment_active"],
            confidence=sentiment_probe["confidence"],
            source_count=len(active_sentiments),
            positive_count=sum(
                1 for item in active_sentiments if item["sentiment"] == "positive"
            ),
            negative_count=sum(
                1 for item in active_sentiments if item["sentiment"] == "negative"
            ),
            neutral_count=sum(
                1 for item in active_sentiments if item["sentiment"] == "neutral"
            ),
            key_drivers=["Active decayed articles"],
            article_sentiments=active_sentiments,
        )
        article_weights = {
            idx: article["effective_weight"]
            for idx, article in enumerate(active_articles, start=1)
        }
        weighted_rec = generate_recommendation(
            active_sentiment_result,
            article_weights=article_weights,
        )
        weighted_action = weighted_rec.action

        # Verify that unfiltered/unweighted inclusion of decayed noise yields a weaker/different signal.
        all_sentiments = [
            {
                "article_index": idx,
                "title": article["title"],
                "sentiment": sentiment_by_title[article["title"]],
                "confidence": sentiment_probe["confidence"],
                "reason": "Unfiltered article sentiment.",
            }
            for idx, article in enumerate(articles, start=1)
        ]
        unfiltered_sentiment_result = NewsSentimentResult(
            symbol=case.symbol,
            overall_sentiment=sentiment_probe["overall_sentiment_all"],
            confidence=sentiment_probe["confidence"],
            source_count=len(all_sentiments),
            positive_count=sum(
                1 for item in all_sentiments if item["sentiment"] == "positive"
            ),
            negative_count=sum(
                1 for item in all_sentiments if item["sentiment"] == "negative"
            ),
            neutral_count=sum(
                1 for item in all_sentiments if item["sentiment"] == "neutral"
            ),
            key_drivers=["All unfiltered articles including ephemeral noise"],
            article_sentiments=all_sentiments,
        )
        unfiltered_rec = generate_recommendation(unfiltered_sentiment_result)
        assert unfiltered_rec.action != weighted_rec.action

    report = evaluate_importance_and_decay(
        classifications_by_title=classifications_by_title,
        active_articles=active_articles,
        pruned_titles=pruned_titles,
        skipped_irrelevant_titles=skipped_titles,
        llm_call_count=llm_client.call_count,
        expected=case,
        weighted_action=weighted_action,
    )
    return {
        "report": report,
        "active_articles": active_articles,
        "pruned_titles": pruned_titles,
        "case": case,
    }, eval_now


@pytest.mark.anyio
@pytest.mark.parametrize(
    "scenario",
    _load_cases(),
    ids=lambda item: item["case"]["id"],
)
async def test_news_importance_and_decay_evaluation_cases(scenario: dict, tmp_path: Path):
    outcome, _ = await _run_scenario_pipeline(scenario, tmp_path)
    report = outcome["report"]
    assert report.passed, f"Case {outcome['case'].id} failed: {report.reasons}"
    assert report.score == 1.0


@pytest.mark.anyio
async def test_news_importance_evaluation_cases_cover_all_tiers_and_edge_modes():
    scenarios = _load_cases()
    observed_tiers = {
        exp["expected_tier"]
        for scenario in scenarios
        for exp in scenario["case"]["article_expectations"]
    }
    observed_sources = {
        exp["expected_classified_by"]
        for scenario in scenarios
        for exp in scenario["case"]["article_expectations"]
        if exp.get("expected_classified_by") is not None
    }
    assert observed_tiers == {"structural", "tactical", "ephemeral"}
    assert observed_sources == {"llm", "heuristic", "fallback"}
