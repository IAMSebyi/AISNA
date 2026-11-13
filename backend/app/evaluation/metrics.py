from collections.abc import Mapping, Sequence
from typing import Any

from app.evaluation.schemas import (
    EvaluationReport,
    ImportanceDecayEvaluationCase,
    RealNewsBenchmarkArticle,
    RecommendationEvaluationCase,
    RiskProfileEvaluationCase,
    SentimentEvaluationCase,
    SummaryEvaluationCase,
)
from app.schemas.news_report import NewsReportAgentResult
from app.schemas.news_sentiment import (
    NewsSentimentRecommendationResult,
    NewsSentimentResult,
    SentimentLabel,
)
from app.schemas.news_summary import NewsSummaryResult
from app.schemas.recommendation import RecommendationResult


def evaluate_summary(
    output: NewsSummaryResult,
    expected: SummaryEvaluationCase,
) -> EvaluationReport:
    checks = [
        _check(
            _contains_all_keywords(output, expected.required_keywords),
            "summary contains required keywords",
        ),
        _check(
            _contains_no_keywords(output, expected.forbidden_keywords),
            "summary does not contain forbidden keywords",
        ),
        _check(
            len(output.key_points) >= expected.min_key_points,
            f"summary has at least {expected.min_key_points} key point(s)",
        ),
        _check(
            len(output.citations) >= expected.min_citations,
            f"summary has at least {expected.min_citations} citation(s)",
        ),
        _check(
            _word_count(output.short_summary) <= expected.max_short_summary_words,
            f"short summary has at most {expected.max_short_summary_words} words",
        ),
        _check(
            output.source_count >= len(output.citations),
            "source count covers returned citations",
        ),
    ]

    return _build_report(checks)


def evaluate_sentiment(
    output: NewsSentimentResult | NewsSentimentRecommendationResult,
    expected: SentimentEvaluationCase,
) -> EvaluationReport:
    checks = [
        _check(
            output.overall_sentiment == expected.expected_sentiment,
            f"overall sentiment is {expected.expected_sentiment}",
        ),
        _check(
            output.confidence >= expected.min_confidence,
            f"sentiment confidence is at least {expected.min_confidence}",
        ),
        _check(
            output.positive_count + output.negative_count + output.neutral_count
            == output.source_count,
            "sentiment counts match source count",
        ),
        _check(
            len(output.article_sentiments) == output.source_count,
            "article-level sentiment exists for each source",
        ),
    ]

    if expected.expected_article_sentiments is not None:
        actual = [article.sentiment for article in output.article_sentiments]
        checks.append(
            _check(
                actual == expected.expected_article_sentiments,
                "article-level sentiments match expected labels",
            )
        )

    return _build_report(checks)


def evaluate_recommendation(
    output: RecommendationResult,
    expected: RecommendationEvaluationCase,
) -> EvaluationReport:
    checks = [
        _check(
            output.action == expected.expected_action,
            f"recommendation action is {expected.expected_action}",
        ),
        _check(
            output.confidence >= expected.min_confidence,
            f"recommendation confidence is at least {expected.min_confidence}",
        ),
        _check(
            output.reasoning.strip() != "",
            "recommendation includes reasoning",
        ),
        _check(
            len(output.factors) > 0,
            "recommendation includes factors",
        ),
    ]

    return _build_report(checks)


def evaluate_risk_profile_focus(
    output: NewsSummaryResult,
    expected: RiskProfileEvaluationCase,
) -> EvaluationReport:
    checks = [
        _check(
            _contains_all_keywords(output, expected.required_focus_keywords),
            f"summary reflects {expected.risk_profile} risk profile focus keywords",
        ),
        _check(
            _contains_no_keywords(output, expected.forbidden_focus_keywords),
            "summary does not contain focus-mismatched keywords",
        ),
        _check(
            len(output.risks) >= expected.min_risks_listed,
            f"summary lists at least {expected.min_risks_listed} risk(s)",
        ),
        _check(
            len(output.key_points) >= expected.min_key_points,
            f"summary has at least {expected.min_key_points} key point(s)",
        ),
    ]

    return _build_report(checks)


def _contains_all_keywords(output: NewsSummaryResult, keywords: list[str]) -> bool:
    text = _summary_text(output)
    return all(keyword.lower() in text for keyword in keywords)


def _contains_no_keywords(output: NewsSummaryResult, keywords: list[str]) -> bool:
    text = _summary_text(output)
    return all(keyword.lower() not in text for keyword in keywords)


def _summary_text(output: NewsSummaryResult) -> str:
    return " ".join(
        [
            output.short_summary,
            output.detailed_summary,
            " ".join(output.key_points),
            " ".join(output.risks),
        ]
    ).lower()


def evaluate_importance_and_decay(
    *,
    classifications_by_title: Mapping[str, Mapping[str, Any]],
    active_articles: Sequence[Mapping[str, Any]],
    pruned_titles: Sequence[str],
    skipped_irrelevant_titles: Sequence[str],
    llm_call_count: int,
    expected: ImportanceDecayEvaluationCase,
    weighted_action: str | None = None,
) -> EvaluationReport:
    """Evaluate classification accuracy, time-decay lifecycle, LLM budget efficiency, and weighting."""
    active_titles = [str(article.get("title", "")) for article in active_articles]
    active_title_set = set(active_titles)
    pruned_title_set = set(pruned_titles)
    skipped_title_set = set(skipped_irrelevant_titles)

    checks = [
        _check(
            llm_call_count == expected.expected_llm_call_count,
            (
                f"expected llm_call_count={expected.expected_llm_call_count}, "
                f"got {llm_call_count}"
            ),
        ),
        _check(
            active_title_set == set(expected.expected_active_titles),
            (
                f"active titles match {expected.expected_active_titles} "
                f"(got {active_titles})"
            ),
        ),
        _check(
            active_titles[: len(expected.expected_top_active_titles)]
            == expected.expected_top_active_titles,
            (
                f"top ranked active order matches {expected.expected_top_active_titles} "
                f"(got {active_titles})"
            ),
        ),
        _check(
            pruned_title_set == set(expected.expected_pruned_titles),
            (
                f"pruned titles match {expected.expected_pruned_titles} "
                f"(got {sorted(pruned_title_set)})"
            ),
        ),
        _check(
            skipped_title_set == set(expected.expected_skipped_irrelevant_titles),
            (
                f"skipped irrelevant titles match {expected.expected_skipped_irrelevant_titles} "
                f"(got {sorted(skipped_title_set)})"
            ),
        ),
    ]

    if expected.expected_weighted_action is not None:
        checks.append(
            _check(
                weighted_action == expected.expected_weighted_action,
                (
                    f"weighted recommendation action matches "
                    f"{expected.expected_weighted_action} (got {weighted_action})"
                ),
            )
        )

    for expectation in expected.article_expectations:
        actual = classifications_by_title.get(expectation.title)
        checks.append(
            _check(
                actual is not None,
                f"classification exists for '{expectation.title}'",
            )
        )
        if actual is None:
            continue

        tier = actual.get("importance_tier")
        score = float(actual.get("importance_score", -1.0))
        checks.append(
            _check(
                tier == expectation.expected_tier,
                f"'{expectation.title}' tier == {expectation.expected_tier} (got {tier})",
            )
        )
        checks.append(
            _check(
                expectation.min_score <= score <= expectation.max_score,
                (
                    f"'{expectation.title}' score {score} in "
                    f"[{expectation.min_score}, {expectation.max_score}]"
                ),
            )
        )
        if expectation.expected_classified_by is not None:
            classified_by = actual.get("classified_by")
            checks.append(
                _check(
                    classified_by == expectation.expected_classified_by,
                    (
                        f"'{expectation.title}' classified_by == "
                        f"{expectation.expected_classified_by} (got {classified_by})"
                    ),
                )
            )
        checks.append(
            _check(
                (expectation.title in active_title_set) == expectation.should_remain_active,
                (
                    f"'{expectation.title}' active == {expectation.should_remain_active} "
                    f"(active={expectation.title in active_title_set})"
                ),
            )
        )
        checks.append(
            _check(
                (expectation.title in pruned_title_set) == expectation.should_be_pruned,
                (
                    f"'{expectation.title}' pruned == {expectation.should_be_pruned} "
                    f"(pruned={expectation.title in pruned_title_set})"
                ),
            )
        )

    return _build_report(checks)


def evaluate_real_news_benchmark(
    ground_truth: Sequence[RealNewsBenchmarkArticle],
    predictions_by_id: Mapping[str, SentimentLabel],
    reports_with_articles: Sequence[
        tuple[NewsReportAgentResult, Sequence[RealNewsBenchmarkArticle]]
    ] = (),
    *,
    min_accuracy: float = 0.80,
) -> EvaluationReport:
    """Enforce C3 aggregate sentiment accuracy (>=80%) and R2 zero invalid citations."""
    total = len(ground_truth)
    predicted_count = sum(1 for item in ground_truth if item.id in predictions_by_id)
    correct_count = sum(
        1
        for item in ground_truth
        if predictions_by_id.get(item.id) == item.expected_sentiment
    )
    accuracy = (correct_count / total) if total > 0 else 0.0

    invalid_citations = 0
    invalid_article_indexes = 0
    ungrounded_reports = 0

    for report, batch_articles in reports_with_articles:
        expected_count = len(batch_articles)
        sentiment_indexes = [item.article_index for item in report.sentiment.article_sentiments]
        if (
            len(sentiment_indexes) != expected_count
            or set(sentiment_indexes) != set(range(1, expected_count + 1))
        ):
            invalid_article_indexes += 1

        if expected_count > 0 and not report.summary.citations:
            invalid_citations += 1

        cited_keywords: list[str] = []
        for citation in report.summary.citations:
            if citation.article_index < 1 or citation.article_index > expected_count:
                invalid_citations += 1
                continue
            source_article = batch_articles[citation.article_index - 1]
            if citation.url != source_article.url:
                invalid_citations += 1
            cited_keywords.extend(source_article.expected_citation_keywords)

        if cited_keywords:
            summary_blob = " ".join(
                [
                    report.summary.short_summary,
                    report.summary.detailed_summary,
                    *report.summary.key_points,
                ]
            ).lower()
            if not any(keyword.lower() in summary_blob for keyword in cited_keywords):
                ungrounded_reports += 1

    checks = [
        _check(
            total >= 40 and predicted_count == total,
            f"all {total} benchmark articles evaluated (predicted={predicted_count})",
        ),
        _check(
            accuracy >= min_accuracy,
            (
                f"aggregate sentiment accuracy {accuracy:.3f} ({correct_count}/{total}) "
                f">= C3 threshold {min_accuracy:.2f}"
            ),
        ),
        _check(
            invalid_citations == 0,
            f"zero invalid citations (found {invalid_citations})",
        ),
        _check(
            invalid_article_indexes == 0,
            f"zero invalid article_sentiment indexes (found {invalid_article_indexes})",
        ),
        _check(
            ungrounded_reports == 0,
            f"all reports grounded in cited facts (ungrounded={ungrounded_reports})",
        ),
    ]
    return _build_report(checks)


def _word_count(text: str) -> int:
    return len(text.split())


def _check(passed: bool, reason: str) -> tuple[bool, str]:
    return passed, reason


def _build_report(checks: list[tuple[bool, str]]) -> EvaluationReport:
    passed_checks = [reason for passed, reason in checks if passed]
    failed_checks = [reason for passed, reason in checks if not passed]
    score = len(passed_checks) / len(checks) if checks else 1.0

    return EvaluationReport(
        passed=len(failed_checks) == 0,
        score=round(score, 3),
        reasons=[f"PASS: {reason}" for reason in passed_checks]
        + [f"FAIL: {reason}" for reason in failed_checks],
    )
