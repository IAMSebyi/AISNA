import hashlib
import logging
import math
import os
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_IMPORTANCE_TIER = "tactical"
DEFAULT_IMPORTANCE_SCORE = 0.5
DEFAULT_HALF_LIFE_HOURS = 120.0
_VALID_IMPORTANCE_TIERS = frozenset({"structural", "tactical", "ephemeral"})
_SQLITE_IN_CHUNK_SIZE = 500

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS news_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    article_hash TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    time_raw TEXT NOT NULL DEFAULT '',
    fetched_at REAL NOT NULL,
    description TEXT,
    content TEXT,
    category TEXT,
    provider_sentiment_label TEXT,
    provider_sentiment_score REAL,
    provider_relevance_score REAL,
    overall_sentiment TEXT,
    importance_tier TEXT NOT NULL DEFAULT 'tactical'
        CHECK (importance_tier IN ('structural', 'tactical', 'ephemeral')),
    importance_score REAL NOT NULL DEFAULT 0.5,
    half_life_hours REAL NOT NULL DEFAULT 120.0,
    importance_reason TEXT NOT NULL DEFAULT '',
    is_archived INTEGER NOT NULL DEFAULT 0,
    expires_at REAL,
    UNIQUE(symbol, article_hash)
);

CREATE INDEX IF NOT EXISTS idx_news_articles_symbol_active
    ON news_articles (symbol, is_archived, published_at DESC, fetched_at DESC);

CREATE TABLE IF NOT EXISTS news_sync_state (
    symbol TEXT PRIMARY KEY,
    is_watched INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    last_fetched_at REAL,
    next_fetch_at REAL,
    last_status TEXT NOT NULL DEFAULT 'pending'
);
"""


def resolve_news_db_path(db_path: str | None = None) -> str:
    """Resolve the active SQLite database path from explicit argument or settings."""
    if db_path:
        return db_path
    if settings.NEWS_DB_PATH:
        return settings.NEWS_DB_PATH
    return os.path.join(settings.NEWS_CACHE_DIR, "news.db")


def compute_article_hash(article: dict[str, Any]) -> str:
    """Compute a deterministic deduplication hash from URL or title + published_at."""
    url = str(article.get("url") or "").strip()
    if url:
        key = f"url:{url}"
    else:
        title = str(article.get("title") or "").strip().lower()
        published_at = str(article.get("published_at") or "").strip()
        key = f"title:{title}|published_at:{published_at}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class NewsRepository:
    """SQLite-backed repository for accumulated stock news articles and sync state."""

    def __init__(self, db_path: str | None = None):
        self._explicit_db_path = db_path
        self._initialized_paths: set[str] = set()

    @property
    def db_path(self) -> str:
        return resolve_news_db_path(self._explicit_db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        path = self.db_path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            if path not in self._initialized_paths:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(_SCHEMA_SQL)
                self._initialized_paths.add(path)
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        """Initialize SQLite tables and indexes if they do not exist."""
        with self._connect():
            pass

    def get_existing_hashes(self, symbol: str, hashes: Sequence[str]) -> set[str]:
        """Return the subset of article_hash values already persisted for a symbol."""
        normalized_symbol = symbol.strip().upper()
        unique_hashes = [h for h in dict.fromkeys(hashes) if h]
        if not unique_hashes:
            return set()

        existing_hashes: set[str] = set()
        with self._connect() as conn:
            for start in range(0, len(unique_hashes), _SQLITE_IN_CHUNK_SIZE):
                chunk = unique_hashes[start : start + _SQLITE_IN_CHUNK_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                query = (
                    f"SELECT article_hash FROM news_articles "
                    f"WHERE symbol = ? AND article_hash IN ({placeholders})"
                )
                rows = conn.execute(query, [normalized_symbol, *chunk]).fetchall()
                existing_hashes.update(row["article_hash"] for row in rows)
        return existing_hashes

    def upsert_articles(
        self,
        symbol: str,
        articles: Sequence[dict[str, Any]],
        *,
        fetched_at: float | None = None,
    ) -> int:
        """Insert new articles or refresh fetch timestamps/signals for existing ones.

        Returns the number of newly inserted rows.
        """
        normalized_symbol = symbol.strip().upper()
        now = fetched_at if fetched_at is not None else time.time()
        inserted = 0

        with self._connect() as conn:
            for item in articles:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue

                article_hash = str(
                    item.get("article_hash") or compute_article_hash(item)
                )
                raw_tier = str(
                    item.get("importance_tier") or DEFAULT_IMPORTANCE_TIER
                ).strip().lower()
                importance_tier = (
                    raw_tier
                    if raw_tier in _VALID_IMPORTANCE_TIERS
                    else DEFAULT_IMPORTANCE_TIER
                )
                importance_score = _normalize_score(item.get("importance_score"))
                half_life_hours = _normalize_half_life(item.get("half_life_hours"))
                importance_reason = str(item.get("importance_reason") or "")
                is_archived = 1 if item.get("is_archived") else 0
                expires_at = item.get("expires_at")

                existing = conn.execute(
                    "SELECT id FROM news_articles WHERE symbol = ? AND article_hash = ?",
                    (normalized_symbol, article_hash),
                ).fetchone()
                if existing is None:
                    inserted += 1

                conn.execute(
                    """
                    INSERT INTO news_articles (
                        symbol, article_hash, title, source, url, published_at, time_raw,
                        fetched_at, description, content, category,
                        provider_sentiment_label, provider_sentiment_score,
                        provider_relevance_score, overall_sentiment,
                        importance_tier, importance_score, half_life_hours,
                        importance_reason, is_archived, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, article_hash) DO UPDATE SET
                        fetched_at = excluded.fetched_at,
                        source = CASE
                            WHEN excluded.source != '' THEN excluded.source
                            ELSE news_articles.source
                        END,
                        description = COALESCE(NULLIF(excluded.description, ''), news_articles.description),
                        content = COALESCE(NULLIF(excluded.content, ''), news_articles.content),
                        category = COALESCE(NULLIF(excluded.category, ''), news_articles.category),
                        provider_sentiment_label = COALESCE(
                            NULLIF(excluded.provider_sentiment_label, ''),
                            news_articles.provider_sentiment_label
                        ),
                        provider_sentiment_score = COALESCE(
                            excluded.provider_sentiment_score,
                            news_articles.provider_sentiment_score
                        ),
                        provider_relevance_score = COALESCE(
                            excluded.provider_relevance_score,
                            news_articles.provider_relevance_score
                        ),
                        overall_sentiment = COALESCE(
                            NULLIF(excluded.overall_sentiment, ''),
                            news_articles.overall_sentiment
                        )
                    """,
                    (
                        normalized_symbol,
                        article_hash,
                        title,
                        str(item.get("source") or ""),
                        str(item.get("url") or ""),
                        str(item.get("published_at") or ""),
                        str(item.get("time") or ""),
                        now,
                        item.get("description"),
                        item.get("content"),
                        item.get("category"),
                        item.get("sentiment"),
                        item.get("sentiment_score"),
                        item.get("relevance_score"),
                        item.get("overall_sentiment"),
                        importance_tier,
                        importance_score,
                        half_life_hours,
                        importance_reason,
                        is_archived,
                        expires_at,
                    ),
                )
        return inserted

    def get_articles(
        self,
        symbol: str,
        *,
        include_archived: bool = False,
        include_metadata: bool = False,
    ) -> list[dict[str, Any]]:
        """Retrieve persisted articles for a symbol ordered from newest to oldest."""
        normalized_symbol = symbol.strip().upper()
        where_clause = "WHERE symbol = ?"
        if not include_archived:
            where_clause += " AND is_archived = 0"

        query = f"""
            SELECT *
            FROM news_articles
            {where_clause}
            ORDER BY published_at DESC, fetched_at DESC, id ASC
        """
        with self._connect() as conn:
            rows = conn.execute(query, (normalized_symbol,)).fetchall()

        return [self._row_to_dict(row, include_metadata=include_metadata) for row in rows]

    def list_active_articles(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """Retrieve all non-archived articles (with metadata) for one or all symbols."""
        if symbol is not None:
            return self.get_articles(symbol, include_archived=False, include_metadata=True)

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM news_articles
                WHERE is_archived = 0
                ORDER BY published_at DESC, fetched_at DESC, id ASC
                """
            ).fetchall()
        return [self._row_to_dict(row, include_metadata=True) for row in rows]

    def archive_articles(self, article_ids: Sequence[int], *, expires_at: float) -> int:
        """Mark articles as archived and set their hard-deletion timestamp."""
        unique_ids = [int(article_id) for article_id in dict.fromkeys(article_ids)]
        if not unique_ids:
            return 0

        archived_count = 0
        with self._connect() as conn:
            for start in range(0, len(unique_ids), _SQLITE_IN_CHUNK_SIZE):
                chunk = unique_ids[start : start + _SQLITE_IN_CHUNK_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                query = (
                    f"UPDATE news_articles SET is_archived = 1, expires_at = ? "
                    f"WHERE id IN ({placeholders}) AND is_archived = 0"
                )
                cursor = conn.execute(query, [expires_at, *chunk])
                archived_count += cursor.rowcount
        return archived_count

    def delete_expired_archived(self, *, now: float, symbol: str | None = None) -> int:
        """Permanently delete archived articles whose retention period has elapsed."""
        with self._connect() as conn:
            if symbol is not None:
                normalized_symbol = symbol.strip().upper()
                cursor = conn.execute(
                    """
                    DELETE FROM news_articles
                    WHERE symbol = ? AND is_archived = 1
                      AND expires_at IS NOT NULL AND expires_at <= ?
                    """,
                    (normalized_symbol, now),
                )
            else:
                cursor = conn.execute(
                    """
                    DELETE FROM news_articles
                    WHERE is_archived = 1
                      AND expires_at IS NOT NULL AND expires_at <= ?
                    """,
                    (now,),
                )
            return cursor.rowcount

    def get_sync_state(self, symbol: str) -> dict[str, Any] | None:
        """Fetch sync metadata for a symbol, or None if never synced."""
        normalized_symbol = symbol.strip().upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM news_sync_state WHERE symbol = ?",
                (normalized_symbol,),
            ).fetchone()
        if row is None:
            return None
        return {
            "symbol": row["symbol"],
            "is_watched": bool(row["is_watched"]),
            "priority": row["priority"],
            "last_fetched_at": row["last_fetched_at"],
            "next_fetch_at": row["next_fetch_at"],
            "last_status": row["last_status"],
        }

    def update_sync_state(
        self,
        symbol: str,
        *,
        is_watched: bool | None = None,
        priority: int | None = None,
        last_fetched_at: float | None = None,
        next_fetch_at: float | None = None,
        last_status: str | None = None,
    ) -> None:
        """Create or update sync state for a symbol without erasing omitted fields."""
        normalized_symbol = symbol.strip().upper()
        existing = self.get_sync_state(normalized_symbol) or {}

        resolved_watched = (
            1
            if (is_watched if is_watched is not None else existing.get("is_watched", False))
            else 0
        )
        resolved_priority = (
            priority if priority is not None else existing.get("priority", 0)
        )
        resolved_last_fetched = (
            last_fetched_at
            if last_fetched_at is not None
            else existing.get("last_fetched_at")
        )
        resolved_next_fetch = (
            next_fetch_at if next_fetch_at is not None else existing.get("next_fetch_at")
        )
        resolved_status = (
            last_status if last_status is not None else existing.get("last_status", "pending")
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO news_sync_state (
                    symbol, is_watched, priority, last_fetched_at, next_fetch_at, last_status
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    is_watched = excluded.is_watched,
                    priority = excluded.priority,
                    last_fetched_at = excluded.last_fetched_at,
                    next_fetch_at = excluded.next_fetch_at,
                    last_status = excluded.last_status
                """,
                (
                    normalized_symbol,
                    resolved_watched,
                    resolved_priority,
                    resolved_last_fetched,
                    resolved_next_fetch,
                    resolved_status,
                ),
            )

    def list_due_symbols(
        self,
        *,
        now: float | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return watched symbols due for synchronization ordered by priority."""
        current_time = now if now is not None else time.time()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT symbol, is_watched, priority, last_fetched_at, next_fetch_at, last_status
                FROM news_sync_state
                WHERE is_watched = 1
                  AND (next_fetch_at IS NULL OR next_fetch_at <= ?)
                ORDER BY priority DESC, COALESCE(next_fetch_at, 0) ASC, symbol ASC
                LIMIT ?
                """,
                (current_time, limit),
            ).fetchall()
        return [
            {
                "symbol": row["symbol"],
                "is_watched": bool(row["is_watched"]),
                "priority": row["priority"],
                "last_fetched_at": row["last_fetched_at"],
                "next_fetch_at": row["next_fetch_at"],
                "last_status": row["last_status"],
            }
            for row in rows
        ]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row, *, include_metadata: bool = False) -> dict[str, Any]:
        article: dict[str, Any] = {
            "source": row["source"],
            "time": row["time_raw"],
            "title": row["title"],
            "sentiment": row["provider_sentiment_label"],
            "sentiment_score": row["provider_sentiment_score"],
            "relevance_score": row["provider_relevance_score"],
            "overall_sentiment": row["overall_sentiment"],
            "category": row["category"],
            "url": row["url"],
            "published_at": row["published_at"],
            "description": row["description"],
            "content": row["content"],
        }
        if include_metadata:
            article.update(
                {
                    "id": row["id"],
                    "symbol": row["symbol"],
                    "article_hash": row["article_hash"],
                    "fetched_at": row["fetched_at"],
                    "importance_tier": row["importance_tier"],
                    "importance_score": row["importance_score"],
                    "half_life_hours": row["half_life_hours"],
                    "importance_reason": row["importance_reason"],
                    "is_archived": bool(row["is_archived"]),
                    "expires_at": row["expires_at"],
                }
            )
        return article


def _normalize_score(value: Any) -> float:
    if value is None:
        return DEFAULT_IMPORTANCE_SCORE
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return DEFAULT_IMPORTANCE_SCORE
    if not math.isfinite(parsed):
        return DEFAULT_IMPORTANCE_SCORE
    return max(0.0, min(1.0, parsed))


def _normalize_half_life(value: Any) -> float:
    if value is None:
        return DEFAULT_HALF_LIFE_HOURS
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return DEFAULT_HALF_LIFE_HOURS
    if not math.isfinite(parsed) or parsed <= 0:
        return DEFAULT_HALF_LIFE_HOURS
    return parsed
