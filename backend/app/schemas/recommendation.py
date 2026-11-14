from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.stock import MarketCapTier

RecommendationLabel = Literal["Buy", "Hold", "Sell"]


class AnalystPriceTargets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_price: float = Field(..., gt=0)
    target_mean: float | None = Field(default=None, gt=0)
    target_median: float | None = Field(default=None, gt=0)
    target_low: float | None = Field(default=None, gt=0)
    target_high: float | None = Field(default=None, gt=0)
    upside_percent: float
    latest_rating_date: str | None = None
    rating_age_days: float | None = Field(default=None, ge=0.0)
    freshness_weight: float = Field(default=1.0, ge=0.0, le=1.0)
    is_stale_vs_news: bool = False
    market_cap: float | None = Field(default=None, gt=0)
    market_cap_tier: MarketCapTier = "Unknown"
    analyst_count: int | None = Field(default=None, ge=0)
    weighted_recent_target: float | None = Field(default=None, gt=0)
    recent_rating_count: int = Field(default=0, ge=0)


class RecommendationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: RecommendationLabel
    confidence: float = Field(..., ge=0.0, le=1.0)
    score: float = Field(..., ge=-1.0, le=1.0)
    reasoning: str
    factors: list[str]
    news_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    valuation_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    news_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    valuation_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    price_target_context: AnalystPriceTargets | None = None
