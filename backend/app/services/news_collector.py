import logging
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from app.agents.news_importance import NewsImportanceAgent
from app.core.config import settings
from app.schemas.news_importance import ArticleImportanceInput, NewsImportanceRequest
from app.services import news_cache
from app.services.news_decay import prune_expired_articles
from app.services.news_providers import (
    AlphaVantageNewsProvider,
    NewsProvider,
    YahooFinanceNewsProvider,
    fetch_news_with_fallback,
)
from app.services.news_repository import NewsRepository, compute_article_hash

logger = logging.getLogger(__name__)


@dataclass
class SymbolSyncOutcome:
    """Result of synchronizing news for a single ticker."""

    symbol: str
    status: str
    provider: str | None = None
    fetched_count: int = 0
    new_articles_inserted: int = 0
    articles_classified: int = 0
    skipped_irrelevant: int = 0


@dataclass
class SyncCycleSummary:
    """Aggregated outcome for a periodic or manual collection cycle."""

    symbols_processed: int = 0
    new_articles_inserted: int = 0
    articles_classified: int = 0
    pruned_archived: int = 0
    pruned_deleted: int = 0
    outcomes: list[SymbolSyncOutcome] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbols_processed": self.symbols_processed,
            "new_articles_inserted": self.new_articles_inserted,
            "articles_classified": self.articles_classified,
            "pruned_archived": self.pruned_archived,
            "pruned_deleted": self.pruned_deleted,
            "outcomes": [asdict(outcome) for outcome in self.outcomes],
        }


def _default_providers() -> list[NewsProvider]:
    return [
        AlphaVantageNewsProvider(api_key=settings.ALPHA_VANTAGE_API_KEY),
        YahooFinanceNewsProvider(),
    ]


class NewsCollectorService:
    """Incremental, budget-aware news collector with deduplication and LLM classification."""

    def __init__(
        self,
        *,
        repository: NewsRepository | None = None,
        providers_factory: Callable[[], Sequence[NewsProvider]] | None = None,
        importance_agent: NewsImportanceAgent | None = None,
        sync_interval_seconds: int | None = None,
        backoff_seconds: int | None = None,
    ):
        self.repository = repository or news_cache.get_repository()
        self.providers_factory = providers_factory or _default_providers
        self.importance_agent = importance_agent or NewsImportanceAgent()
        self.sync_interval_seconds = sync_interval_seconds
        self.backoff_seconds = backoff_seconds

    def _interval(self) -> int:
        return (
            self.sync_interval_seconds
            if self.sync_interval_seconds is not None
            else settings.NEWS_SYNC_INTERVAL_SECONDS
        )

    def _backoff(self) -> int:
        return (
            self.backoff_seconds
            if self.backoff_seconds is not None
            else settings.NEWS_SYNC_BACKOFF_SECONDS
        )

    def seed_watchlist(
        self,
        symbols: Sequence[str] | None = None,
        *,
        priority: int = 1,
    ) -> int:
        """Ensure watched symbols exist in news_sync_state without resetting schedules."""
        raw_symbols = (
            list(symbols)
            if symbols is not None
            else [
                item.strip().upper()
                for item in settings.NEWS_SYNC_DEFAULT_WATCHLIST.split(",")
                if item.strip()
            ]
        )
        added_or_updated = 0
        for raw in raw_symbols:
            symbol = raw.strip().upper()
            if not symbol:
                continue
            existing = self.repository.get_sync_state(symbol)
            effective_priority = max(int(existing["priority"]), priority) if existing else priority
            self.repository.update_sync_state(
                symbol,
                is_watched=True,
                priority=effective_priority,
            )
            added_or_updated += 1
        return added_or_updated

    def register_watched_symbol(self, symbol: str, *, priority: int = 1) -> None:
        """Mark a symbol as watched in news_sync_state."""
        self.seed_watchlist([symbol], priority=priority)

    async def ingest_fetched_articles(
        self,
        symbol: str,
        articles: Sequence[dict[str, Any]],
        *,
        provider_name: str | None = None,
        saw_rate_limit: bool = False,
        now: float | None = None,
        mark_cache_fresh: bool = False,
    ) -> SymbolSyncOutcome:
        """Deduplicate, classify only new articles, persist, and register symbol as watched."""
        normalized_symbol = symbol.strip().upper()
        current_time = now if now is not None else time.time()

        articles_with_hashes: list[tuple[str, dict[str, Any]]] = []
        for article in articles:
            if not isinstance(article, dict):
                continue
            article_hash = str(article.get("article_hash") or compute_article_hash(article))
            enriched = dict(article)
            enriched["article_hash"] = article_hash
            articles_with_hashes.append((article_hash, enriched))

        existing_hashes = self.repository.get_existing_hashes(
            normalized_symbol,
            [h for h, _ in articles_with_hashes],
        )

        existing_articles: list[dict[str, Any]] = []
        new_articles: list[dict[str, Any]] = []
        for article_hash, article in articles_with_hashes:
            if article_hash in existing_hashes:
                existing_articles.append(article)
            else:
                new_articles.append(article)

        classified_new_articles: list[dict[str, Any]] = []
        classified_count = 0
        skipped_irrelevant = 0

        if new_articles:
            request = NewsImportanceRequest(
                symbol=normalized_symbol,
                articles=[
                    _build_importance_input(item)
                    for item in new_articles
                ],
            )
            importance_result = await self.importance_agent.run(request)
            skipped_irrelevant = len(importance_result.skipped_irrelevant_indexes)
            by_index = {
                c.article_index: c for c in importance_result.classifications
            }

            for idx, item in enumerate(new_articles, start=1):
                classification = by_index.get(idx)
                if classification is None:
                    # Dropped as irrelevant by NewsImportanceAgent
                    continue
                item_with_importance = dict(item)
                item_with_importance.update(
                    {
                        "importance_tier": classification.importance_tier,
                        "importance_score": classification.importance_score,
                        "half_life_hours": classification.half_life_hours,
                        "importance_reason": classification.reason,
                    }
                )
                classified_new_articles.append(item_with_importance)
                classified_count += 1

        to_persist = [*existing_articles, *classified_new_articles]
        inserted_count = 0
        if to_persist:
            inserted_count = self.repository.upsert_articles(
                normalized_symbol,
                to_persist,
                fetched_at=current_time,
            )
            if mark_cache_fresh:
                news_cache.mark_fetched(normalized_symbol, fetched_at=current_time)
            else:
                news_cache.clear(normalized_symbol)

        status = "rate_limited" if saw_rate_limit else "ok"
        next_fetch = current_time + (
            self._backoff() if saw_rate_limit else self._interval()
        )
        self.repository.update_sync_state(
            normalized_symbol,
            is_watched=True,
            last_fetched_at=current_time,
            next_fetch_at=next_fetch,
            last_status=status,
        )

        return SymbolSyncOutcome(
            symbol=normalized_symbol,
            status=status,
            provider=provider_name,
            fetched_count=len(articles_with_hashes),
            new_articles_inserted=inserted_count,
            articles_classified=classified_count,
            skipped_irrelevant=skipped_irrelevant,
        )

    async def sync_symbol(
        self,
        symbol: str,
        *,
        now: float | None = None,
    ) -> SymbolSyncOutcome:
        """Fetch, deduplicate, classify only new articles, and persist for one symbol."""
        normalized_symbol = symbol.strip().upper()
        current_time = now if now is not None else time.time()
        providers = self.providers_factory()

        fetch_result = await fetch_news_with_fallback(normalized_symbol, providers)
        if not fetch_result.articles:
            if fetch_result.saw_rate_limit:
                status = "rate_limited"
                next_fetch = current_time + self._backoff()
            elif fetch_result.saw_error:
                status = "error"
                next_fetch = current_time + self._backoff()
            else:
                status = "ok"
                next_fetch = current_time + self._interval()

            self.repository.update_sync_state(
                normalized_symbol,
                is_watched=True,
                last_fetched_at=current_time,
                next_fetch_at=next_fetch,
                last_status=status,
            )
            return SymbolSyncOutcome(
                symbol=normalized_symbol,
                status=status,
                provider=fetch_result.provider_name,
            )

        return await self.ingest_fetched_articles(
            normalized_symbol,
            fetch_result.articles,
            provider_name=fetch_result.provider_name,
            saw_rate_limit=fetch_result.saw_rate_limit,
            now=current_time,
        )

    async def run_cycle(
        self,
        *,
        batch_size: int | None = None,
        symbols: Sequence[str] | None = None,
        now: float | None = None,
    ) -> SyncCycleSummary:
        """Run one budget-bounded collection cycle plus cache pruning."""
        current_time = now if now is not None else time.time()
        raw_limit = batch_size if batch_size is not None else settings.NEWS_SYNC_BATCH_SIZE
        limit = max(1, int(raw_limit))

        if symbols is not None:
            deduped = list(
                dict.fromkeys(s.strip().upper() for s in symbols if s and s.strip())
            )
            target_symbols = deduped[:limit]
        else:
            self.seed_watchlist()
            due = self.repository.list_due_symbols(now=current_time, limit=limit)
            target_symbols = [item["symbol"] for item in due]

        summary = SyncCycleSummary()
        for symbol in target_symbols:
            try:
                outcome = await self.sync_symbol(symbol, now=current_time)
            except Exception:
                logger.exception("Unexpected error syncing %s", symbol)
                outcome = SymbolSyncOutcome(symbol=symbol, status="error")
            summary.outcomes.append(outcome)
            summary.symbols_processed += 1
            summary.new_articles_inserted += outcome.new_articles_inserted
            summary.articles_classified += outcome.articles_classified

        prune_counts = prune_expired_articles(self.repository, now=current_time)
        summary.pruned_archived = prune_counts["archived"]
        summary.pruned_deleted = prune_counts["deleted"]
        return summary


def _build_importance_input(item: dict[str, Any]) -> ArticleImportanceInput:
    """Sanitize and truncate provider fields to ArticleImportanceInput constraints."""
    title = (str(item.get("title") or "").strip() or "Untitled")[:240]
    raw_desc = item.get("description")
    description = str(raw_desc)[:1200] if raw_desc is not None else None
    raw_content = item.get("content")
    content = str(raw_content)[:8000] if raw_content is not None else None
    published_at = str(item.get("published_at") or "")[:40]
    raw_cat = item.get("category")
    category = str(raw_cat)[:120] if raw_cat is not None else None

    raw_rel = item.get("relevance_score")
    relevance_score: float | None = None
    if raw_rel is not None:
        try:
            parsed = float(raw_rel)
            if math.isfinite(parsed):
                relevance_score = max(0.0, min(1.0, parsed))
        except (TypeError, ValueError):
            relevance_score = None

    return ArticleImportanceInput(
        title=title,
        description=description,
        content=content,
        published_at=published_at,
        category=category,
        relevance_score=relevance_score,
    )


def get_news_collector() -> NewsCollectorService:
    """Factory returning a configured NewsCollectorService."""
    return NewsCollectorService()
