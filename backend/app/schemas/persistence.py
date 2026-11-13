import math
from datetime import date as dt_date
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.news_report import NewsReportResult
from app.schemas.news_summary import validate_symbol

RiskProfileType = Literal["Conservative", "Balanced", "Aggressive"]
_UTC = timezone(timedelta(0))


def utc_now_iso() -> str:
    return datetime.now(_UTC).isoformat().replace("+00:00", "Z")


class PortfolioTransactionCreate(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=64)
    symbol: str = Field(..., min_length=1, max_length=12)
    shares: float = Field(..., gt=0)
    price: float = Field(..., ge=0)
    date: str = Field(..., min_length=8, max_length=32)
    createdAt: str | None = Field(default=None, max_length=64)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return validate_symbol(value)

    @field_validator("shares", "price")
    @classmethod
    def ensure_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Numeric value must be finite.")
        return value

    @field_validator("date")
    @classmethod
    def validate_trade_date(cls, value: str) -> str:
        normalized = value.strip()
        try:
            parsed = dt_date.fromisoformat(normalized[:10])
        except ValueError as exc:
            raise ValueError("Transaction date must use YYYY-MM-DD format.") from exc
        return parsed.isoformat()


class PortfolioTransactionRecord(BaseModel):
    id: str
    symbol: str
    shares: float
    price: float
    date: str
    createdAt: str


class PortfolioTransactionBulkRequest(BaseModel):
    transactions: list[PortfolioTransactionCreate] = Field(default_factory=list, max_length=500)


class PortfolioTransactionBulkResponse(BaseModel):
    imported: int
    skipped: int
    transactions: list[PortfolioTransactionRecord]


class ArchivedArticleInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)
    source: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=2048)
    published_at: str = Field(default="", max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    content: str | None = Field(default=None, max_length=16000)
    sentiment: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, max_length=200)
    relevance_score: float | None = None
    sentiment_score: float | None = None
    effective_weight: float | None = None
    importance_tier: Literal["structural", "tactical", "ephemeral"] | None = None
    importance_score: float | None = None


class AnalysisArchiveCreate(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=96)
    signature: str | None = Field(default=None, min_length=1, max_length=128)
    symbol: str = Field(..., min_length=1, max_length=12)
    riskProfile: RiskProfileType = "Balanced"
    createdAt: str | None = Field(default=None, max_length=64)
    articles: list[ArchivedArticleInput] = Field(default_factory=list)
    headlines: list[str] | None = Field(default=None, max_length=10)
    articleCount: int | None = Field(default=None, ge=0)
    report: NewsReportResult

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return validate_symbol(value)


class AnalysisArchiveRecord(BaseModel):
    id: str
    signature: str
    symbol: str
    riskProfile: RiskProfileType
    createdAt: str
    articleCount: int
    headlines: list[str]
    articles: list[ArchivedArticleInput]
    report: NewsReportResult


class AnalysisArchiveBulkRequest(BaseModel):
    records: list[AnalysisArchiveCreate] = Field(default_factory=list, max_length=100)


class AnalysisArchiveBulkResponse(BaseModel):
    imported: int
    skipped: int
    records: list[AnalysisArchiveRecord]


class DeleteItemResponse(BaseModel):
    deleted: bool
    id: str


class AnalysisArchiveClearResponse(BaseModel):
    deleted: int
