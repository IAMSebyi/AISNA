from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field


class NewsArticle(BaseModel):
    source: str
    time: str | None = None
    title: str
    sentiment: str | None = None
    sentiment_score: float | None = None
    relevance_score: float | None = None
    overall_sentiment: str | None = None
    category: str | None = None
    url: str | None = None
    published_at: str | None = None
    description: str | None = None
    content: str | None = None


class NewsArticleWithImportance(NewsArticle):
    importance_tier: str | None = None
    importance_score: float | None = None
    effective_weight: float | None = None
    half_life_hours: float | None = None
    importance_reason: str | None = None

class StockQuote(BaseModel):
    symbol: str
    name: str
    price: float
    change: float
    change_percent: float
    signal: str
    sentiment_score: int
    last_updated: datetime = Field(
        default_factory=lambda: datetime.now(timezone(timedelta(0)))
    )

class MarketSnapshot(BaseModel):
    symbol: str
    price: float
    change: float
    change_percent: float
    volume: int
    high: float
    low: float


class StockHistoryPoint(BaseModel):
    date: str
    close: float
    volume: int


class StockHistory(BaseModel):
    symbol: str
    period: str
    history: list[StockHistoryPoint]

