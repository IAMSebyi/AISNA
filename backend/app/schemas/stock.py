from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field

MarketCapTier = Literal["Mega", "Large", "Mid", "Small", "Unknown"]
ScreenerSignal = Literal[
    "high_conviction",
    "speculative_upside",
    "balanced",
    "overextended",
    "stale_target",
]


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
    fallback: bool = False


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


class StockScreenerItem(BaseModel):
    symbol: str
    name: str
    sector: str
    market_cap: float | None = Field(default=None, ge=0.0)
    market_cap_tier: MarketCapTier
    current_price: float = Field(..., gt=0.0)
    target_mean: float | None = Field(default=None, gt=0.0)
    target_median: float | None = Field(default=None, gt=0.0)
    target_low: float | None = Field(default=None, gt=0.0)
    target_high: float | None = Field(default=None, gt=0.0)
    upside_percent: float
    target_spread_percent: float | None = None
    analyst_count: int | None = Field(default=None, ge=0)
    latest_rating_date: str | None = None
    rating_age_days: float | None = Field(default=None, ge=0.0)
    freshness_weight: float = Field(default=1.0, ge=0.0, le=1.0)
    signal: ScreenerSignal
    risk_note: str


class StockScreenerResponse(BaseModel):
    items: list[StockScreenerItem]
    available_sectors: list[str]
    available_market_caps: list[MarketCapTier]
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone(timedelta(0)))
    )
    cached: bool = False
    universe_total: int = 0
    evaluated_count: int = 0
    pending_in_queue: int = 0
    batch_processed: int = 0
    discovered_count: int = 0


class StockSearchResult(BaseModel):
    symbol: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    exchange: str = ""
    sector: str = ""
    source: str = "seed"



