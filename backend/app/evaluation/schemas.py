
from pydantic import BaseModel, Field

from app.schemas.news_importance import ClassificationSource, ImportanceTier
from app.schemas.news_sentiment import SentimentLabel
from app.schemas.recommendation import RecommendationLabel


class EvaluationReport(BaseModel):
    passed: bool
    score: float = Field(..., ge=0.0, le=1.0)
    reasons: list[str]


class SummaryEvaluationCase(BaseModel):
    id: str
    required_keywords: list[str] = Field(default_factory=list)
    forbidden_keywords: list[str] = Field(default_factory=list)
    min_key_points: int = 1
    min_citations: int = 1
    max_short_summary_words: int = 80


class SentimentEvaluationCase(BaseModel):
    id: str
    expected_sentiment: SentimentLabel
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    expected_article_sentiments: list[SentimentLabel] | None = None


class RecommendationEvaluationCase(BaseModel):
    id: str
    expected_action: RecommendationLabel
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class RiskProfileEvaluationCase(BaseModel):
    id: str
    risk_profile: str = Field(..., pattern="^(Conservative|Balanced|Aggressive)$")
    required_focus_keywords: list[str] = Field(default_factory=list)
    forbidden_focus_keywords: list[str] = Field(default_factory=list)
    min_risks_listed: int = Field(default=0, ge=0)
    min_key_points: int = Field(default=1, ge=1)


class ImportanceDecayArticleExpectation(BaseModel):
    title: str
    expected_tier: ImportanceTier
    expected_classified_by: ClassificationSource | None = None
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)
    max_score: float = Field(default=1.0, ge=0.0, le=1.0)
    should_remain_active: bool
    should_be_pruned: bool


class ImportanceDecayEvaluationCase(BaseModel):
    id: str
    symbol: str
    evaluation_now_iso: str
    expected_top_active_titles: list[str] = Field(default_factory=list)
    expected_active_titles: list[str] = Field(default_factory=list)
    expected_pruned_titles: list[str] = Field(default_factory=list)
    expected_skipped_irrelevant_titles: list[str] = Field(default_factory=list)
    expected_llm_call_count: int = Field(..., ge=0)
    expected_weighted_action: RecommendationLabel | None = None
    article_expectations: list[ImportanceDecayArticleExpectation] = Field(default_factory=list)


class RealNewsBenchmarkArticle(BaseModel):
    id: str
    symbol: str = Field(..., min_length=1, max_length=12)
    title: str = Field(..., min_length=1, max_length=240)
    source: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=1, max_length=2048)
    published_at: str = Field(..., min_length=1, max_length=40)
    description: str = Field(..., min_length=1, max_length=1200)
    content: str = Field(..., min_length=1, max_length=8000)
    category: str = Field(..., min_length=1, max_length=120)
    provider_sentiment: str
    relevance_score: float = Field(..., ge=0.0, le=1.0)
    sentiment_score: float = Field(..., ge=-1.0, le=1.0)
    expected_sentiment: SentimentLabel
    expected_importance_tier: ImportanceTier
    expected_citation_keywords: list[str] = Field(..., min_length=1)
    annotation_notes: str = Field(..., min_length=1)
