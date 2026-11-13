import asyncio
import json
import logging
import os
import time
from typing import Any

from app.core.config import settings
from app.services.news_providers import map_alpha_vantage_article
from app.services.news_repository import NewsRepository

logger = logging.getLogger(__name__)

_store: dict[str, dict[str, Any]] = {}
_locks: dict[str, asyncio.Lock] = {}
_locks_meta = asyncio.Lock()
_migrated_dirs: set[str] = set()
_repository = NewsRepository()


def _migrate_legacy_json_cache() -> None:
    cache_dir = settings.NEWS_CACHE_DIR
    if not cache_dir or cache_dir in _migrated_dirs or not os.path.isdir(cache_dir):
        return
    _migrated_dirs.add(cache_dir)

    for filename in os.listdir(cache_dir):
        if not filename.endswith(".json"):
            continue
        symbol = filename[:-5].strip().upper()
        if not symbol:
            continue
        try:
            with open(os.path.join(cache_dir, filename)) as f:
                entry = json.load(f)
            raw_data = entry.get("data")
            fetched_at = entry.get("fetched_at")
            if (
                isinstance(raw_data, list)
                and isinstance(fetched_at, (int, float))
                and _repository.get_sync_state(symbol) is None
            ):
                normalized = _normalize_items(symbol, raw_data)
                _repository.upsert_articles(symbol, normalized, fetched_at=float(fetched_at))
                _repository.update_sync_state(
                    symbol,
                    last_fetched_at=float(fetched_at),
                    next_fetch_at=float(fetched_at) + settings.NEWS_CACHE_TTL_SECONDS,
                    last_status="ok",
                )
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
            logger.warning("Could not migrate legacy disk cache for %s: %s", symbol, e)


def _normalize_items(symbol: str, items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if "time_published" in item and "published_at" not in item:
            normalized.append(map_alpha_vantage_article(item, symbol))
        else:
            normalized.append(item)
    return normalized


async def _get_lock(symbol: str) -> asyncio.Lock:
    async with _locks_meta:
        if symbol not in _locks:
            _locks[symbol] = asyncio.Lock()
        return _locks[symbol]


def get_repository() -> NewsRepository:
    """Return the shared SQLite NewsRepository instance."""
    return _repository


def get(symbol: str) -> tuple[list[Any] | None, bool]:
    """Return (articles, is_stale). articles is None when not cached at all."""
    normalized_symbol = symbol.strip().upper()
    _migrate_legacy_json_cache()

    articles = _repository.get_articles(normalized_symbol)
    if not articles:
        return None, False

    if normalized_symbol in _store:
        fetched_at = float(_store[normalized_symbol]["fetched_at"])
    else:
        sync_state = _repository.get_sync_state(normalized_symbol)
        fetched_at = (
            float(sync_state["last_fetched_at"])
            if sync_state and sync_state.get("last_fetched_at") is not None
            else 0.0
        )
        _store[normalized_symbol] = {"fetched_at": fetched_at}

    age = time.time() - fetched_at
    is_stale = age >= settings.NEWS_CACHE_TTL_SECONDS
    return articles, is_stale


def set(symbol: str, feed: list[Any]) -> None:
    """Persist articles incrementally into SQLite and update sync metadata."""
    normalized_symbol = symbol.strip().upper()
    now = time.time()
    normalized_items = _normalize_items(normalized_symbol, feed)

    _repository.upsert_articles(normalized_symbol, normalized_items, fetched_at=now)
    _repository.update_sync_state(
        normalized_symbol,
        last_fetched_at=now,
        next_fetch_at=now + settings.NEWS_CACHE_TTL_SECONDS,
        last_status="ok",
    )
    _store[normalized_symbol] = {"fetched_at": now}


async def lock(symbol: str) -> asyncio.Lock:
    return await _get_lock(symbol.strip().upper())


def clear(symbol: str | None = None) -> None:
    """Clear in-memory TTL cache view (used in tests and restart simulations)."""
    if symbol is None:
        _store.clear()
        _migrated_dirs.clear()
    else:
        _store.pop(symbol.strip().upper(), None)
