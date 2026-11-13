import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

import httpx
import yfinance as yf

from app.core.config import settings

logger = logging.getLogger(__name__)

ALPHA_VANTAGE_NEWS_URL = "https://www.alphavantage.co/query"
MIN_PROVIDER_RELEVANCE_SCORE = 0.05
KNOWN_COMPANY_TERMS = {
    "AAPL": ["apple", "iphone", "ipad", "mac", "vision pro", "app store"],
    "MSFT": ["microsoft", "azure", "windows", "xbox", "copilot", "linkedin"],
    "GOOGL": ["alphabet", "google", "youtube", "gemini"],
    "GOOG": ["alphabet", "google", "youtube", "gemini"],
    "AMZN": ["amazon", "aws", "prime video"],
    "META": ["meta", "facebook", "instagram", "whatsapp", "threads"],
    "TSLA": ["tesla", "model y", "model 3", "cybertruck"],
    "NVDA": ["nvidia", "gpu", "cuda", "blackwell"],
}


class NewsProviderError(RuntimeError):
    """Raised when a news provider fails to retrieve news."""


class NewsRateLimitError(NewsProviderError):
    """Raised when a news provider indicates that its rate limit has been reached."""


class NewsProvider(Protocol):
    """Common interface implemented by stock news providers."""

    name: str

    async def fetch_news(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch and normalize news articles for the given stock symbol."""
        ...


@dataclass
class NewsFetchResult:
    """Outcome of running news retrieval across a sequence of providers."""

    articles: list[dict[str, Any]]
    provider_name: str | None = None
    saw_rate_limit: bool = False
    saw_error: bool = False
    all_failed_with_errors: bool = False


def has_requested_symbol_context(symbol: str, article: dict[str, Any]) -> bool:
    """Return True when an article meets minimum relevance and ticker context checks."""
    relevance_score = article.get("relevance_score")
    if relevance_score is not None and relevance_score < MIN_PROVIDER_RELEVANCE_SCORE:
        return False

    company_terms = KNOWN_COMPANY_TERMS.get(symbol)
    if not company_terms:
        return True

    searchable_text = " ".join(
        str(article.get(field) or "")
        for field in ["title", "description", "content", "category"]
    ).lower()
    if re.search(rf"\b{re.escape(symbol.lower())}\b", searchable_text):
        return True

    return any(term in searchable_text for term in company_terms)


def filter_relevant_articles(symbol: str, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter normalized articles for relevance to the requested stock symbol."""
    return [article for article in articles if has_requested_symbol_context(symbol, article)]


def map_alpha_vantage_article(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    """Map a raw Alpha Vantage feed item to the normalized NewsArticle dictionary shape."""
    time_published = item.get("time_published", "")
    summary = item.get("summary", "")
    ticker_sentiment = _find_ticker_sentiment(item, symbol)

    return {
        "title": item.get("title", ""),
        "source": item.get("source", ""),
        "url": item.get("url", ""),
        "published_at": _format_alpha_vantage_date(time_published),
        "description": summary,
        "content": summary,
        "time": time_published,
        "sentiment": ticker_sentiment.get("ticker_sentiment_label")
        or item.get("overall_sentiment_label", ""),
        "sentiment_score": _optional_float(ticker_sentiment.get("ticker_sentiment_score")),
        "relevance_score": _optional_float(ticker_sentiment.get("relevance_score")),
        "overall_sentiment": item.get("overall_sentiment_label", ""),
        "category": item.get("category_within_source", ""),
    }


def _find_ticker_sentiment(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    ticker_sentiments = item.get("ticker_sentiment") or []
    for ticker_item in ticker_sentiments:
        if str(ticker_item.get("ticker", "")).upper() == symbol:
            return ticker_item
    return {}


def _format_alpha_vantage_date(time_published: str) -> str:
    try:
        return datetime.strptime(time_published, "%Y%m%dT%H%M%S").date().isoformat()
    except (TypeError, ValueError):
        return ""


def _optional_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sanitize_url(value: Any) -> str:
    if isinstance(value, str):
        url = value.strip()
        if url.startswith(("http://", "https://")):
            return url
    return ""


def _format_yfinance_timestamp(value: Any) -> tuple[str, str]:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            dt = datetime.fromtimestamp(value, tz=timezone(timedelta(0)))
            return dt.date().isoformat(), dt.strftime("%Y%m%dT%H%M%S")
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return "", ""
            if text.endswith("Z"):
                text = f"{text[:-1]}+00:00"
            dt = datetime.fromisoformat(text)
            return dt.date().isoformat(), dt.strftime("%Y%m%dT%H%M%S")
    except (OSError, OverflowError, ValueError, TypeError):
        return "", ""
    return "", ""


def map_yfinance_article(item: dict[str, Any]) -> dict[str, Any] | None:
    """Map either nested (>=0.2.50) or legacy flat yfinance news items to NewsArticle shape."""
    if not isinstance(item, dict):
        return None

    content_obj = item.get("content")
    if isinstance(content_obj, dict):
        title = str(content_obj.get("title") or "").strip()
        summary = str(content_obj.get("summary") or content_obj.get("description") or "").strip()
        provider = content_obj.get("provider")
        source = (
            str(provider.get("displayName") or "").strip() if isinstance(provider, dict) else ""
        ) or "Yahoo Finance"
        canonical = content_obj.get("canonicalUrl")
        click_through = content_obj.get("clickThroughUrl")
        raw_url = (
            (canonical.get("url") if isinstance(canonical, dict) else None)
            or (click_through.get("url") if isinstance(click_through, dict) else None)
            or ""
        )
        url = _sanitize_url(raw_url)
        published_at, time_str = _format_yfinance_timestamp(
            content_obj.get("pubDate") or content_obj.get("displayTime")
        )
        category = str(content_obj.get("contentType") or "Market News").strip()
    else:
        title = str(item.get("title") or "").strip()
        summary = str(item.get("summary") or item.get("description") or "").strip()
        source = str(item.get("publisher") or item.get("source") or "").strip() or "Yahoo Finance"
        url = _sanitize_url(item.get("link") or item.get("url"))
        published_at, time_str = _format_yfinance_timestamp(
            item.get("providerPublishTime") or item.get("pubDate")
        )
        category = str(item.get("type") or "Market News").strip()

    if not title:
        return None

    return {
        "title": title,
        "source": source,
        "url": url,
        "published_at": published_at,
        "description": summary,
        "content": summary,
        "time": time_str,
        "sentiment": None,
        "sentiment_score": None,
        "relevance_score": None,
        "overall_sentiment": None,
        "category": category,
    }


class AlphaVantageNewsProvider:
    """Primary news provider backed by the Alpha Vantage NEWS_SENTIMENT endpoint."""

    name = "alpha_vantage"

    def __init__(
        self,
        api_key: str | None = None,
        timeout: float = 10.0,
        base_url: str = ALPHA_VANTAGE_NEWS_URL,
    ):
        self.api_key = api_key
        self.timeout = timeout
        self.base_url = base_url

    async def fetch_news(self, symbol: str) -> list[dict[str, Any]]:
        api_key = self.api_key if self.api_key is not None else settings.ALPHA_VANTAGE_API_KEY
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    self.base_url,
                    params={
                        "function": "NEWS_SENTIMENT",
                        "tickers": symbol,
                        "apikey": api_key,
                    },
                    timeout=self.timeout,
                )
                if getattr(response, "status_code", None) == 429:
                    raise NewsRateLimitError(
                        f"Alpha Vantage returned HTTP 429 rate limit for {symbol}."
                    )
                response.raise_for_status()
                data = response.json()
        except NewsRateLimitError:
            raise
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                raise NewsRateLimitError(
                    f"Alpha Vantage returned HTTP 429 rate limit for {symbol}."
                ) from exc
            raise NewsProviderError(f"Alpha Vantage HTTP error for {symbol}: {exc}") from exc
        except httpx.HTTPError as exc:
            raise NewsProviderError(f"Alpha Vantage network error for {symbol}: {exc}") from exc
        except ValueError as exc:
            raise NewsProviderError(
                f"Alpha Vantage returned invalid JSON for {symbol}: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise NewsProviderError(f"Alpha Vantage returned unexpected payload for {symbol}.")

        if data.get("Note") or data.get("Information"):
            raise NewsRateLimitError(f"Alpha Vantage rate limit hit for {symbol}.")

        feed = data.get("feed") or []
        if not feed:
            return []

        mapped = [map_alpha_vantage_article(item, symbol) for item in feed]
        return filter_relevant_articles(symbol, mapped)


class YahooFinanceNewsProvider:
    """Secondary fallback news provider backed by yfinance Ticker.news."""

    name = "yahoo_finance"

    def __init__(self, ticker_factory: Callable[[str], Any] | None = None):
        self._ticker_factory = ticker_factory

    def _fetch_raw_news(self, symbol: str) -> list[dict[str, Any]]:
        try:
            factory = self._ticker_factory or yf.Ticker
            ticker = factory(symbol)
            raw_news = ticker.news
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RuntimeError,
            httpx.HTTPError,
        ) as exc:
            message = str(exc)
            if "429" in message or "Too Many Requests" in message:
                raise NewsRateLimitError(
                    f"Yahoo Finance rate limit hit for {symbol}: {message}"
                ) from exc
            raise NewsProviderError(f"Yahoo Finance error for {symbol}: {message}") from exc

        if raw_news is None:
            return []
        if not isinstance(raw_news, list):
            raise NewsProviderError(
                f"Yahoo Finance returned unexpected news payload type for {symbol}."
            )
        return raw_news

    async def fetch_news(self, symbol: str) -> list[dict[str, Any]]:
        raw_items = await asyncio.to_thread(self._fetch_raw_news, symbol)
        mapped = [
            article
            for item in raw_items
            if (article := map_yfinance_article(item)) is not None
        ]
        return filter_relevant_articles(symbol, mapped)


async def fetch_news_with_fallback(
    symbol: str,
    providers: Sequence[NewsProvider],
) -> NewsFetchResult:
    """Try each provider in order until one yields relevant articles."""
    error_count = 0
    rate_limit_count = 0

    for provider in providers:
        try:
            articles = await provider.fetch_news(symbol)
            if articles:
                return NewsFetchResult(
                    articles=articles,
                    provider_name=provider.name,
                    saw_rate_limit=rate_limit_count > 0,
                    saw_error=error_count > 0,
                )
            logger.warning(
                "News provider '%s' returned no relevant articles for %s",
                provider.name,
                symbol,
            )
        except NewsRateLimitError as exc:
            rate_limit_count += 1
            logger.warning(
                "News provider '%s' rate limited for %s: %s",
                provider.name,
                symbol,
                exc,
            )
        except NewsProviderError as exc:
            error_count += 1
            logger.error(
                "News provider '%s' failed for %s: %s",
                provider.name,
                symbol,
                exc,
            )

    all_failed_with_errors = bool(providers) and error_count == len(providers)
    return NewsFetchResult(
        articles=[],
        provider_name=None,
        saw_rate_limit=rate_limit_count > 0,
        saw_error=error_count > 0,
        all_failed_with_errors=all_failed_with_errors,
    )
