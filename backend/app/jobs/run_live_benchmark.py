import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.agents.news_importance import NewsImportanceAgent
from app.agents.news_report import NewsReportAgent
from app.evaluation.metrics import evaluate_real_news_benchmark
from app.evaluation.schemas import RealNewsBenchmarkArticle
from app.schemas.news_importance import ArticleImportanceInput, NewsImportanceRequest
from app.schemas.news_report import NewsReportRequest
from app.schemas.news_sentiment import SentimentLabel
from app.services.llm import LLMClient, LLMConfigurationError, OpenAIResponsesClient

DEFAULT_BENCHMARK_PATH = (
    Path(__file__).resolve().parents[2]
    / "tests"
    / "evaluation"
    / "fixtures"
    / "real_news_benchmark.json"
)


def load_benchmark_articles(fixture_path: Path = DEFAULT_BENCHMARK_PATH) -> list[RealNewsBenchmarkArticle]:
    """Load and validate benchmark articles from disk."""
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    return [RealNewsBenchmarkArticle.model_validate(item) for item in raw]


def _group_by_symbol(
    articles: Sequence[RealNewsBenchmarkArticle],
) -> dict[str, list[RealNewsBenchmarkArticle]]:
    grouped: dict[str, list[RealNewsBenchmarkArticle]] = defaultdict(list)
    for article in articles:
        grouped[article.symbol].append(article)
    return dict(grouped)


def _to_report_request(
    symbol: str,
    batch: Sequence[RealNewsBenchmarkArticle],
) -> NewsReportRequest:
    return NewsReportRequest(
        symbol=symbol,
        articles=[
            {
                "title": art.title,
                "source": art.source,
                "url": art.url,
                "published_at": art.published_at,
                "description": art.description,
                "content": art.content,
                "sentiment": art.provider_sentiment,
                "category": art.category,
                "relevance_score": art.relevance_score,
                "sentiment_score": art.sentiment_score,
                "importance_tier": art.expected_importance_tier,
            }
            for art in batch
        ],
    )


async def run_live_benchmark(
    *,
    fixture_path: Path = DEFAULT_BENCHMARK_PATH,
    min_accuracy: float = 0.80,
    include_importance: bool = True,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    """Evaluate NewsReportAgent and NewsImportanceAgent live against the annotated benchmark."""
    client = llm_client or OpenAIResponsesClient()
    articles = load_benchmark_articles(fixture_path)
    grouped = _group_by_symbol(articles)

    report_agent = NewsReportAgent(llm_client=client)
    importance_agent = NewsImportanceAgent(llm_client=client) if include_importance else None

    predictions_by_id: dict[str, SentimentLabel] = {}
    reports_with_articles = []
    latencies_seconds: list[float] = []

    importance_matches = 0
    importance_total = 0
    importance_mismatches: list[dict[str, str]] = []

    for symbol, batch in grouped.items():
        request = _to_report_request(symbol, batch)
        started = time.perf_counter()
        report = await report_agent.run(request)
        elapsed = time.perf_counter() - started
        latencies_seconds.append(elapsed)
        reports_with_articles.append((report, batch))

        for pred, src in zip(report.sentiment.article_sentiments, batch, strict=True):
            predictions_by_id[src.id] = pred.sentiment

        if importance_agent is not None:
            imp_request = NewsImportanceRequest(
                symbol=symbol,
                articles=[
                    ArticleImportanceInput(
                        title=art.title,
                        description=art.description,
                        content=art.content,
                        published_at=art.published_at,
                        category=art.category,
                        relevance_score=art.relevance_score,
                    )
                    for art in batch
                ],
            )
            imp_result = await importance_agent.run(imp_request)
            by_idx = {c.article_index: c for c in imp_result.classifications}
            for idx, art in enumerate(batch, start=1):
                importance_total += 1
                classification = by_idx.get(idx)
                predicted_tier = classification.importance_tier if classification else "missing"
                if predicted_tier == art.expected_importance_tier:
                    importance_matches += 1
                else:
                    importance_mismatches.append(
                        {
                            "id": art.id,
                            "symbol": art.symbol,
                            "title": art.title,
                            "expected_tier": art.expected_importance_tier,
                            "predicted_tier": predicted_tier,
                        }
                    )

    eval_report = evaluate_real_news_benchmark(
        articles,
        predictions_by_id,
        reports_with_articles,
        min_accuracy=min_accuracy,
    )

    sorted_latencies = sorted(latencies_seconds)
    p90_index = max(0, int(0.9 * len(sorted_latencies)) - 1) if sorted_latencies else 0
    p90_latency = round(sorted_latencies[p90_index], 3) if sorted_latencies else 0.0
    max_latency = round(max(sorted_latencies), 3) if sorted_latencies else 0.0

    sentiment_correct = sum(
        1 for art in articles if predictions_by_id.get(art.id) == art.expected_sentiment
    )
    sentiment_accuracy = round(sentiment_correct / len(articles), 4) if articles else 0.0
    importance_accuracy = (
        round(importance_matches / importance_total, 4) if importance_total > 0 else None
    )

    return {
        "passed": bool(eval_report.passed and p90_latency < 5.0),
        "article_count": len(articles),
        "symbol_batches": len(grouped),
        "sentiment_accuracy": sentiment_accuracy,
        "sentiment_correct": sentiment_correct,
        "min_accuracy_threshold": min_accuracy,
        "p90_latency_seconds": p90_latency,
        "max_latency_seconds": max_latency,
        "importance_accuracy": importance_accuracy,
        "importance_matches": importance_matches if include_importance else None,
        "importance_total": importance_total if include_importance else None,
        "importance_mismatches": importance_mismatches,
        "evaluation_reasons": eval_report.reasons,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run live OpenAI benchmark evaluation on real_news_benchmark.json."
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_BENCHMARK_PATH,
        help="Path to benchmark JSON fixture.",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=0.80,
        help="Minimum required sentiment accuracy threshold (C3).",
    )
    parser.add_argument(
        "--skip-importance",
        action="store_true",
        help="Skip NewsImportanceAgent evaluation and run only NewsReportAgent.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save the JSON benchmark report.",
    )
    args = parser.parse_args(argv)

    try:
        summary = asyncio.run(
            run_live_benchmark(
                fixture_path=args.fixture,
                min_accuracy=args.min_accuracy,
                include_importance=not args.skip_importance,
            )
        )
    except LLMConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    serialized = json.dumps(summary, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
