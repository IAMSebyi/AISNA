from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PortfolioAsset(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=12)
    shares: float = Field(..., gt=0)
    average_price: float = Field(..., ge=0)
    current_price: float = Field(..., ge=0)
    sector: str | None = None
    beta: float | None = None


class PortfolioReportRequest(BaseModel):
    assets: list[PortfolioAsset] = Field(..., min_length=1)
    risk_profile: Literal["Conservative", "Balanced", "Aggressive"] = "Balanced"
    cash_balance: float = Field(default=0.0, ge=0)


class PortfolioReportResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    diversification_score: int = Field(..., ge=0, le=100)
    sentiment_risk: str = Field(..., pattern="^(Low|Medium|High)$")
    advisory_notes: list[str]


class PortfolioAnalyticsRequest(BaseModel):
    assets: list[PortfolioAsset] = Field(..., min_length=1)
    period: Literal["1mo", "3mo", "6mo", "1y"] = "3mo"
    benchmark: Literal["SPY", "QQQ", "DIA"] = "SPY"
    cash_balance: float = Field(default=0.0, ge=0)


class AssetAnalytics(BaseModel):
    symbol: str
    name: str
    sector: str
    industry: str | None = None
    quote_type: str = "EQUITY"
    shares: float
    average_price: float
    current_price: float
    previous_close: float
    day_change: float
    day_change_percent: float
    market_value: float
    weight_percent: float
    beta: float | None = None
    pe_ratio: float | None = None
    dividend_yield_percent: float = 0.0
    annual_dividend_per_share: float = 0.0
    estimated_annual_income: float = 0.0
    fifty_two_week_low: float | None = None
    fifty_two_week_high: float | None = None
    period_return_percent: float | None = None
    volatility_percent: float | None = None


class SectorAllocationItem(BaseModel):
    sector: str
    market_value: float
    weight_percent: float
    symbols: list[str]


class PerformancePoint(BaseModel):
    date: str
    portfolio_value: float
    portfolio_return_percent: float
    benchmark_return_percent: float
    benchmark_close: float


class CorrelationMatrix(BaseModel):
    symbols: list[str]
    matrix: list[list[float]]


class PortfolioMetricsSummary(BaseModel):
    total_equity_value: float
    total_cost: float
    cash_balance: float
    total_account_value: float
    day_change: float
    day_change_percent: float
    portfolio_beta: float
    annualized_volatility_percent: float
    sharpe_ratio: float | None = None
    max_drawdown_percent: float
    portfolio_period_return_percent: float
    benchmark_period_return_percent: float
    alpha_percent: float
    estimated_annual_dividend: float
    portfolio_dividend_yield_percent: float
    diversification_score: int
    position_hhi_score: int
    sector_hhi_score: int
    avg_pairwise_correlation: float | None = None


class PortfolioAnalyticsResponse(BaseModel):
    period: str
    benchmark: str
    metrics: PortfolioMetricsSummary
    assets: list[AssetAnalytics]
    sector_allocation: list[SectorAllocationItem]
    performance_series: list[PerformancePoint]
    correlations: CorrelationMatrix
