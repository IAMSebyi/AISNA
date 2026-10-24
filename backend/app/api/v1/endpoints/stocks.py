import logging
import random
import re
from datetime import datetime

import httpx
import yfinance as yf
from fastapi import APIRouter, HTTPException, Query

from app.core.config import settings
from app.schemas.stock import MarketSnapshot, NewsArticle, StockHistory, StockQuote
from app.services import news_cache

logger = logging.getLogger(__name__)

router = APIRouter()

ALPHA_VANTAGE_NEWS_URL = "https://www.alphavantage.co/query"
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9.-]{1,12}$")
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

@router.get("/market/snapshot", response_model=list[MarketSnapshot])
def get_market_snapshot(symbols: str = "AAPL,MSFT,NVDA,GOOGL,AMZN,META,TSLA"):
    symbol_list = [s.strip().upper() for s in symbols.split(",")]
    tickers = yf.Tickers(" ".join(symbol_list))
    
    snapshots = []
    for symbol in symbol_list:
        try:
            ticker = tickers.tickers.get(symbol)
            if ticker:
                info = ticker.fast_info
                # Calculate change
                prev_close = info.previous_close
                last_price = info.last_price
                change = last_price - prev_close
                change_percent = (change / prev_close) * 100 if prev_close else 0.0
                
                snapshots.append({
                    "symbol": symbol,
                    "price": round(last_price, 2),
                    "change": round(change, 2),
                    "change_percent": round(change_percent, 2),
                    "volume": int(info.last_volume) if info.last_volume else 0,
                    "high": round(info.day_high, 2) if info.day_high else 0.0,
                    "low": round(info.day_low, 2) if info.day_low else 0.0
                })
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as e:
            logger.error(f"Error fetching snapshot for {symbol}: {e}")
            continue
            
    return snapshots

@router.get("/{symbol}", response_model=StockQuote)
def get_stock_quote(symbol: str):
    symbol = symbol.upper()
    # Mock data
    base_prices = {"AAPL": 189.43, "TSLA": 240.50, "MSFT": 370.20, "GOOGL": 140.10}
    base_price = base_prices.get(symbol, 150.0)
    
    current_price = base_price + random.uniform(-5, 5)
    return {
        "symbol": symbol,
        "name": f"{symbol} Inc.",
        "price": round(current_price, 2),
        "change": round(current_price - base_price, 2),
        "change_percent": round(((current_price - base_price) / base_price) * 100, 2),
        "signal": "BUY" if current_price > base_price else "HOLD",
        "sentiment_score": random.randint(60, 95)
    }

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

@router.get("/{symbol}/news", response_model=list[NewsArticle])
async def get_stock_news(symbol: str, limit: int = Query(default=5, ge=1, le=20)):
    symbol = _normalize_symbol(symbol)

    if settings.NEWS_CACHE_ENABLED:
        cached_feed, is_stale = news_cache.get(symbol)
        if cached_feed is not None and not is_stale:
            return _process_feed(cached_feed, symbol)[:limit]
    else:
        cached_feed, is_stale = None, False

    lock = await news_cache.lock(symbol)
    async with lock:
        # Re-check after acquiring lock (another coroutine may have fetched while we waited)
        if settings.NEWS_CACHE_ENABLED:
            cached_feed, is_stale = news_cache.get(symbol)
            if cached_feed is not None and not is_stale:
                return _process_feed(cached_feed, symbol)[:limit]

        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    ALPHA_VANTAGE_NEWS_URL,
                    params={
                        "function": "NEWS_SENTIMENT",
                        "tickers": symbol,
                        "apikey": settings.ALPHA_VANTAGE_API_KEY,
                    },
                    timeout=10.0,
                )
                response.raise_for_status()
                data = response.json()

            if _is_rate_limited(data):
                logger.warning("Alpha Vantage rate limit hit for %s", symbol)
                if cached_feed is not None:
                    return _process_feed(cached_feed, symbol)[:limit]
                return _fallback_news(symbol)[:limit]

            feed = data.get("feed") or []
            if not feed:
                logger.warning("Alpha Vantage returned no feed for %s: %s", symbol, data)
                if cached_feed is not None:
                    return _process_feed(cached_feed, symbol)[:limit]
                return _fallback_news(symbol)[:limit]

            if settings.NEWS_CACHE_ENABLED:
                news_cache.set(symbol, feed)

            result = _process_feed(feed, symbol)
            if not result:
                logger.warning("Alpha Vantage returned no text-relevant articles for %s.", symbol)
                return _fallback_news(symbol)[:limit]
            return result[:limit]

        except httpx.HTTPError as e:
            logger.error("Error fetching news for %s: %s", symbol, e)
            if cached_feed is not None:
                logger.info("Serving stale cache for %s after fetch error", symbol)
                return _process_feed(cached_feed, symbol)[:limit]
            raise HTTPException(
                status_code=502,
                detail="Stock news provider is currently unavailable. Please try again later.",
            )


def _is_rate_limited(data: dict) -> bool:
    return bool(data.get("Note") or data.get("Information"))


def _process_feed(feed: list, symbol: str) -> list[dict]:
    mapped = [_map_alpha_vantage_article(item, symbol) for item in feed]
    return [a for a in mapped if _has_requested_symbol_context(symbol, a)]


def _normalize_symbol(symbol: str) -> str:
    normalized_symbol = symbol.strip().upper()
    if not SYMBOL_PATTERN.fullmatch(normalized_symbol):
        raise HTTPException(
            status_code=400,
            detail="Ticker symbol must be 1-12 characters and contain only letters, numbers, dots, or hyphens.",
        )
    return normalized_symbol


def _map_alpha_vantage_article(item: dict, symbol: str) -> dict:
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


def _format_alpha_vantage_date(time_published: str) -> str:
    try:
        return datetime.strptime(time_published, "%Y%m%dT%H%M%S").date().isoformat()
    except (TypeError, ValueError):
        return ""


def _find_ticker_sentiment(item: dict, symbol: str) -> dict:
    ticker_sentiments = item.get("ticker_sentiment") or []
    for ticker_item in ticker_sentiments:
        if str(ticker_item.get("ticker", "")).upper() == symbol:
            return ticker_item
    return {}


def _optional_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _has_requested_symbol_context(symbol: str, article: dict) -> bool:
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
        }
    ]
