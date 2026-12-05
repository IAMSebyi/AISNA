import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

import yfinance as yf
from fastapi import APIRouter, HTTPException, Query

from app.agents.news_importance import NewsImportanceAgent
from app.core.config import settings
from app.schemas.stock import (
    MarketCapTier,
    MarketSnapshot,
    NewsArticle,
    NewsArticleWithImportance,
    StockHistory,
    StockQuote,
    StockScreenerResponse,
    StockSearchResult,
)
from app.services import news_cache
from app.services.news_collector import NewsCollectorService
from app.services.news_decay import score_and_sort_articles
from app.services.news_providers import (
    AlphaVantageNewsProvider,
    NewsProvider,
    YahooFinanceNewsProvider,
    fetch_news_with_fallback,
    filter_relevant_articles,
    map_alpha_vantage_article,
)
from app.services.stock_directory import search_stocks_async
from app.services.stock_screener import (
    DEFAULT_SCREENER_BATCH_SIZE,
    MAX_SCREENER_BATCH_SIZE,
    get_screener_stocks_async,
)

logger = logging.getLogger(__name__)

router = APIRouter()

SYMBOL_PATTERN = re.compile(r"^[A-Z0-9.-]{1,12}$")


def get_news_providers() -> list[NewsProvider]:
    """Return the ordered list of news providers (primary first, then fallbacks)."""
    return [
        AlphaVantageNewsProvider(api_key=settings.ALPHA_VANTAGE_API_KEY),
        YahooFinanceNewsProvider(),
    ]


def get_news_importance_agent() -> NewsImportanceAgent:
    """Return the importance classifier used when ingesting new on-demand articles."""
    return NewsImportanceAgent()

@router.get("/market/snapshot", response_model=list[MarketSnapshot])
def get_market_snapshot(symbols: str = "AAPL,MSFT,NVDA,GOOGL,AMZN,META,TSLA"):
    symbol_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    if not symbol_list:
        return []
    tickers = yf.Tickers(" ".join(symbol_list))

    snapshots = []
    for symbol in symbol_list:
        try:
            ticker = tickers.tickers.get(symbol)
            if ticker:
                info = ticker.fast_info
                raw_last_price = getattr(info, "last_price", None)
                if raw_last_price is None or not math.isfinite(float(raw_last_price)):
                    continue
                last_price = float(raw_last_price)
                raw_prev_close = getattr(info, "previous_close", None)
                if (
                    raw_prev_close is None
                    or not math.isfinite(float(raw_prev_close))
                    or float(raw_prev_close) == 0
                ):
                    prev_close = last_price
                else:
                    prev_close = float(raw_prev_close)

                change = last_price - prev_close
                change_percent = (change / prev_close) * 100 if prev_close else 0.0
                last_vol = getattr(info, "last_volume", None)
                day_high = getattr(info, "day_high", None)
                day_low = getattr(info, "day_low", None)

                snapshots.append({
                    "symbol": symbol,
                    "price": round(last_price, 2),
                    "change": round(change, 2),
                    "change_percent": round(change_percent, 2),
                    "volume": int(last_vol) if last_vol and math.isfinite(float(last_vol)) else 0,
                    "high": round(float(day_high), 2) if day_high and math.isfinite(float(day_high)) else 0.0,
                    "low": round(float(day_low), 2) if day_low and math.isfinite(float(day_low)) else 0.0,
                })
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as e:
            logger.error(f"Error fetching snapshot for {symbol}: {e}")
            continue

    return snapshots


async def get_screener_data(
    *,
    symbols: list[str] | None,
    extra_symbols: list[str] | None,
    sector: str | None,
    market_cap_tier: MarketCapTier | None,
    sort_by: str,
    refresh: bool,
    expand: bool = False,
    batch_size: int = DEFAULT_SCREENER_BATCH_SIZE,
    target_sector: str | None = None,
    target_market_cap: MarketCapTier | None = None,
) -> StockScreenerResponse:
    """Resolve analyst-upside screener data (isolated helper for testability)."""
    return await get_screener_stocks_async(
        symbols=symbols,
        extra_symbols=extra_symbols,
        sector=sector,
        market_cap_tier=market_cap_tier,
        target_sector=target_sector,
        target_market_cap=target_market_cap,
        sort_by=sort_by,
        refresh=refresh,
        expand=expand,
        batch_size=batch_size,
    )


def _parse_optional_symbol_csv(raw_symbols: str | None) -> list[str] | None:
    if not raw_symbols or not raw_symbols.strip():
        return None
    parts = [part for part in raw_symbols.split(",") if part and part.strip()]
    if not parts:
        return None
    return [_normalize_symbol(part) for part in parts]


@router.get("/screener", response_model=StockScreenerResponse)
async def get_stock_screener(
    sector: str | None = Query(default=None, max_length=64),
    market_cap: MarketCapTier | None = None,
    sort_by: Literal[
        "upside_desc",
        "upside_asc",
        "market_cap_desc",
        "freshness_desc",
        "symbol_asc",
    ] = "upside_desc",
    symbols: str | None = Query(default=None, max_length=500),
    extra_symbols: str | None = Query(default=None, max_length=200),
    refresh: bool = False,
    expand: bool = False,
    batch_size: int = Query(
        default=DEFAULT_SCREENER_BATCH_SIZE, ge=1, le=MAX_SCREENER_BATCH_SIZE
    ),
):
    parsed_symbols = _parse_optional_symbol_csv(symbols)
    parsed_extra = _parse_optional_symbol_csv(extra_symbols)
    return await get_screener_data(
        symbols=parsed_symbols,
        extra_symbols=parsed_extra,
        sector=sector,
        market_cap_tier=market_cap,
        sort_by=sort_by,
        refresh=refresh,
        expand=expand,
        batch_size=batch_size,
    )


@router.post("/screener/discover", response_model=StockScreenerResponse)
async def discover_more_screener_stocks(
    target_sector: str | None = Query(default=None, max_length=64),
    target_market_cap: MarketCapTier | None = None,
    sort_by: Literal[
        "upside_desc",
        "upside_asc",
        "market_cap_desc",
        "freshness_desc",
        "symbol_asc",
    ] = "upside_desc",
    extra_symbols: str | None = Query(default=None, max_length=200),
    batch_size: int = Query(
        default=DEFAULT_SCREENER_BATCH_SIZE, ge=1, le=MAX_SCREENER_BATCH_SIZE
    ),
):
    """Run Yahoo screener discovery and evaluate the next top-K priority-queue batch."""
    parsed_extra = _parse_optional_symbol_csv(extra_symbols)
    return await get_screener_data(
        symbols=None,
        extra_symbols=parsed_extra,
        sector=None,
        market_cap_tier=None,
        target_sector=target_sector,
        target_market_cap=target_market_cap,
        sort_by=sort_by,
        refresh=False,
        expand=True,
        batch_size=batch_size,
    )


async def search_stock_directory(
    query: str,
    *,
    limit: int = 8,
    include_live: bool = True,
) -> list[StockSearchResult]:
    """Search the SQLite stock directory with optional live Yahoo lookup."""
    return await search_stocks_async(query, limit=limit, include_live=include_live)


@router.get("/search", response_model=list[StockSearchResult])
async def search_stocks_endpoint(
    q: str = Query(default="", max_length=120),
    limit: int = Query(default=8, ge=1, le=20),
    live: bool = True,
):
    """Autocomplete stock tickers by symbol, company name, or alias."""
    return await search_stock_directory(q, limit=limit, include_live=live)


@router.get("/{symbol}/price-on-date")
def get_stock_price_on_date(symbol: str, date: str = Query(..., description="YYYY-MM-DD")):
    symbol = _normalize_symbol(symbol)
    try:
        target_dt = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date must be in YYYY-MM-DD format.") from exc

    start_dt = target_dt - timedelta(days=10)
    end_dt = target_dt + timedelta(days=1)

    try:
        hist = yf.Ticker(symbol).history(start=start_dt.isoformat(), end=end_dt.isoformat())
        if hist.empty:
            raise HTTPException(
                status_code=404,
                detail=f"No price data found for '{symbol}' on or near {date}.",
            )
        last_row = hist.iloc[-1]
        matched_idx = hist.index[-1]
        matched_date = (
            matched_idx.strftime("%Y-%m-%d")
            if hasattr(matched_idx, "strftime")
            else str(matched_idx)[:10]
        )
        close_price = float(last_row["Close"])
        if not math.isfinite(close_price):
            raise HTTPException(status_code=404, detail=f"Invalid price data for '{symbol}'.")
        return {
            "symbol": symbol,
            "requested_date": date,
            "matched_date": matched_date,
            "close": round(close_price, 2),
        }
    except HTTPException:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        logger.error("Error fetching price on date for %s: %s", symbol, exc)
        raise HTTPException(status_code=500, detail=f"Could not fetch price: {exc}") from exc


@router.get("/{symbol}", response_model=StockQuote)
def get_stock_quote(symbol: str):
    symbol = _normalize_symbol(symbol)

    try:
        ticker = yf.Ticker(symbol)
        info = ticker.fast_info
        raw_last_price = getattr(info, "last_price", None)
        if (
            raw_last_price is None
            or not math.isfinite(float(raw_last_price))
            or float(raw_last_price) <= 0
        ):
            raise HTTPException(
                status_code=404,
                detail=f"No quote data found for symbol '{symbol}'.",
            )

        last_price = float(raw_last_price)
        raw_prev_close = getattr(info, "previous_close", None)
        if (
            raw_prev_close is not None
            and math.isfinite(float(raw_prev_close))
            and float(raw_prev_close) > 0
        ):
            prev_close = float(raw_prev_close)
            change = last_price - prev_close
            change_percent = (change / prev_close) * 100
        else:
            change = 0.0
            change_percent = 0.0

        return {
            "symbol": symbol,
            "name": symbol,
            "price": round(last_price, 2),
            "change": round(change, 2),
            "change_percent": round(change_percent, 2),
            "signal": _derive_quote_signal(change_percent),
            "sentiment_score": _derive_quote_sentiment_score(change_percent),
            "last_updated": datetime.now(timezone(timedelta(0))),
        }
    except HTTPException:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as e:
        logger.error("Error fetching stock quote for %s: %s", symbol, e)
        raise HTTPException(
            status_code=502,
            detail=f"Could not fetch stock quote: {e!s}",
        ) from e


def _derive_quote_signal(change_percent: float) -> str:
    if change_percent > 1.0:
        return "BUY"
    if change_percent < -1.0:
        return "SELL"
    return "HOLD"


def _derive_quote_sentiment_score(change_percent: float) -> int:
    score = round(50 + change_percent * 5)
    return max(0, min(100, score))

@router.get("/{symbol}/history", response_model=StockHistory)
def get_stock_history(symbol: str, period: str = "1mo"):
    symbol = _normalize_symbol(symbol)
    allowed_periods = {"1mo", "3mo", "6mo", "1y"}
    if period not in allowed_periods:
        raise HTTPException(
            status_code=400,
            detail="Period must be one of: 1mo, 3mo, 6mo, 1y.",
        )
    
    try:
        ticker = yf.Ticker(symbol)
        hist = ticker.history(period=period)
        if hist.empty:
            raise HTTPException(
                status_code=404,
                detail=f"No historical price data found for symbol '{symbol}'.",
            )
        
        history_points = []
        for index, row in hist.iterrows():
            date_str = index.strftime("%Y-%m-%d") if hasattr(index, "strftime") else str(index)
            history_points.append({
                "date": date_str,
                "close": round(float(row["Close"]), 2),
                "volume": int(row["Volume"]),
            })
            
        return {
            "symbol": symbol,
            "period": period,
            "history": history_points,
        }
    except HTTPException:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as e:
        logger.error(f"Error fetching stock history for {symbol}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Could not fetch stock history: {e!s}",
        )

@router.get(
    "/{symbol}/news",
    response_model=list[NewsArticleWithImportance] | list[NewsArticle],
)
async def get_stock_news(
    symbol: str,
    limit: int = Query(default=5, ge=1, le=20),
    include_importance: bool = Query(default=False),
):
    symbol = _normalize_symbol(symbol)

    if settings.NEWS_CACHE_ENABLED:
        cached_articles, is_stale = news_cache.get(
            symbol, include_metadata=include_importance
        )
        if cached_articles is not None and not is_stale:
            return _format_news_response(
                _prepare_cached_articles(cached_articles, symbol)[:limit],
                include_importance=include_importance,
            )
    else:
        cached_articles, is_stale = None, False

    lock = await news_cache.lock(symbol)
    async with lock:
        # Re-check after acquiring lock (another coroutine may have fetched while we waited)
        if settings.NEWS_CACHE_ENABLED:
            cached_articles, is_stale = news_cache.get(
                symbol, include_metadata=include_importance
            )
            if cached_articles is not None and not is_stale:
                return _format_news_response(
                    _prepare_cached_articles(cached_articles, symbol)[:limit],
                    include_importance=include_importance,
                )

        fetch_result = await fetch_news_with_fallback(symbol, get_news_providers())
        if fetch_result.articles:
            if settings.NEWS_CACHE_ENABLED:
                collector = NewsCollectorService(
                    repository=news_cache.get_repository(),
                    importance_agent=get_news_importance_agent(),
                )
                await collector.ingest_fetched_articles(
                    symbol,
                    fetch_result.articles,
                    provider_name=fetch_result.provider_name,
                    saw_rate_limit=fetch_result.saw_rate_limit,
                    mark_cache_fresh=True,
                )
                persisted, _ = news_cache.get(
                    symbol, include_metadata=include_importance
                )
                if persisted:
                    return _format_news_response(
                        _prepare_cached_articles(persisted, symbol)[:limit],
                        include_importance=include_importance,
                    )
            scored_live = score_and_sort_articles(fetch_result.articles)
            if scored_live:
                return _format_news_response(
                    scored_live[:limit],
                    include_importance=include_importance,
                )

        if cached_articles is not None:
            logger.info("Serving stale cache for %s after providers returned no articles", symbol)
            return _format_news_response(
                _prepare_cached_articles(cached_articles, symbol)[:limit],
                include_importance=include_importance,
            )

        if fetch_result.all_failed_with_errors:
            raise HTTPException(
                status_code=502,
                detail="Stock news provider is currently unavailable. Please try again later.",
            )

        return _format_news_response(
            _fallback_news(symbol)[:limit],
            include_importance=include_importance,
        )


def _format_news_response(
    articles: list[dict], *, include_importance: bool
) -> list[NewsArticleWithImportance] | list[NewsArticle]:
    model_cls = NewsArticleWithImportance if include_importance else NewsArticle
    return [model_cls.model_validate(item) for item in articles]


def _prepare_cached_articles(cached_items: list, symbol: str) -> list[dict]:
    """Normalize legacy raw-feed cache entries or pass through already-normalized articles."""
    normalized: list[dict] = []
    for item in cached_items:
        if not isinstance(item, dict):
            continue
        if "time_published" in item and "published_at" not in item:
            normalized.append(map_alpha_vantage_article(item, symbol))
        else:
            normalized.append(item)
    return filter_relevant_articles(symbol, normalized)


def _normalize_symbol(symbol: str) -> str:
    normalized_symbol = symbol.strip().upper()
    if not SYMBOL_PATTERN.fullmatch(normalized_symbol):
        raise HTTPException(
            status_code=400,
            detail="Ticker symbol must be 1-12 characters and contain only letters, numbers, dots, or hyphens.",
        )
    return normalized_symbol


def _fallback_news(symbol: str) -> list[dict]:
    return [
        {
            "source": "Alpha Vantage Fallback",
            "time": "",
            "title": f"{symbol} news temporarily unavailable",
            "sentiment": "Neutral",
            "sentiment_score": None,
            "relevance_score": None,
            "overall_sentiment": "Neutral",
            "category": "Fallback",
            "published_at": "",
            "description": "No external news feed was returned for this ticker.",
            "content": "No external news feed was returned for this ticker.",
            "fallback": True,
        }
    ]
