from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.news_summary import validate_symbol

ImportanceTier = Literal["structural", "tactical", "ephemeral"]
ClassificationSource = Literal["heuristic", "llm", "fallback"]

HALF_LIFE_HOURS_BY_TIER: dict[str, float] = {
    "ephemeral": 18.0,
    "tactical": 120.0,
    "structural": 720.0,
}

DEFAULT_FALLBACK_TIER: ImportanceTier = "tactical"
DEFAULT_FALLBACK_SCORE = 0.5
DEFAULT_FALLBACK_HALF_LIFE_HOURS = HALF_LIFE_HOURS_BY_TIER[DEFAULT_FALLBACK_TIER]


class ArticleImportanceInput(BaseModel):
    """Lightweight article payload submitted for importance classification."""

    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=1200)
    content: str | None = Field(default=None, max_length=8000)
    published_at: str = Field(default="", max_length=40)
    category: str | None = Field(default=None, max_length=120)
    relevance_score: float | None = Field(default=None, ge=0.0, le=1.0)


class NewsImportanceRequest(BaseModel):
    """Batch request to classify new articles for a single stock ticker."""

    symbol: str = Field(..., min_length=1, max_length=12)
    articles: list[ArticleImportanceInput] = Field(..., min_length=1)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return validate_symbol(value)


class NewsImportanceLLMItem(BaseModel):
    """Single article classification returned by the LLM JSON schema."""

    model_config = ConfigDict(extra="forbid")

    article_index: int = Field(..., ge=1)
    importance_tier: ImportanceTier
    importance_score: float = Field(..., ge=0.0, le=1.0)
    reason: str = Field(..., min_length=1, max_length=300)


class NewsImportanceLLMBatch(BaseModel):
    """Strict batch response schema expected from the LLM."""

    model_config = ConfigDict(extra="forbid")

    classifications: list[NewsImportanceLLMItem]


class ArticleImportanceClassification(BaseModel):
    """Final normalized importance classification including half-life metadata."""

    article_index: int = Field(..., ge=1)
    importance_tier: ImportanceTier
    importance_score: float = Field(..., ge=0.0, le=1.0)
    half_life_hours: float = Field(..., gt=0.0)
    reason: str = Field(..., min_length=1, max_length=300)
    classified_by: ClassificationSource


class NewsImportanceResult(BaseModel):
    """Batch classification output preserving relevance filtering decisions."""

    symbol: str
    classifications: list[ArticleImportanceClassification]
    skipped_irrelevant_indexes: list[int] = Field(default_factory=list)
