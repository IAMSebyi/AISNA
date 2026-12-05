import math
import re
from datetime import date as dt_date
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.news_report import NewsReportResult
from app.schemas.news_summary import validate_symbol

RiskProfileType = Literal["Conservative", "Balanced", "Aggressive"]
TransactionType = Literal["BUY", "SELL", "DIVIDEND", "DEPOSIT", "WITHDRAW"]
PlanTierType = Literal["free", "normal", "pro", "ultra"]
BillingCycleType = Literal["monthly", "annual"]
AvatarColorType = Literal["blue", "emerald", "violet", "amber"]
_UTC = timezone(timedelta(0))


def utc_now_iso() -> str:
    return datetime.now(_UTC).isoformat().replace("+00:00", "Z")


def current_billing_period() -> str:
    return datetime.now(_UTC).strftime("%Y-%m")


def default_renewal_iso(billing_cycle: str = "monthly") -> str:
    days = 365 if billing_cycle == "annual" else 30
    return (datetime.now(_UTC) + timedelta(days=days)).isoformat().replace("+00:00", "Z")


PLAN_CATALOG: dict[str, dict] = {
    "free": {
        "id": "free",
        "name": "Free",
        "monthlyLimit": 1,
        "priceMonthly": 0.0,
        "priceAnnual": 0.0,
        "badge": "Starter",
        "description": "Essential ticker lookup and 1 monthly AI deep-dive report.",
        "features": [
            "1 AI stock analysis / month",
            "Live quote & chart sentiment markers",
            "Basic portfolio paper ledger",
            "Standard watchlist favorites",
        ],
    },
    "normal": {
        "id": "normal",
        "name": "Normal",
        "monthlyLimit": 5,
        "priceMonthly": 9.0,
        "priceAnnual": 7.0,
        "badge": "Standard",
        "description": "For active retail investors tracking a core watchlist every week.",
        "features": [
            "5 AI stock analyses / month",
            "Risk-profile tuned news synthesis",
            "Wall Street analyst target blending",
            "Cloud-synced analysis archive",
        ],
    },
    "pro": {
        "id": "pro",
        "name": "Pro",
        "monthlyLimit": 50,
        "priceMonthly": 29.0,
        "priceAnnual": 24.0,
        "badge": "Most Popular",
        "description": "Full quant research terminal with portfolio simulation & AI advisory.",
        "features": [
            "50 AI stock analyses / month",
            "Full AI Portfolio Advisor & Beta stress test",
            "Time-decay importance weighting & sync",
            "Priority stock screener discovery",
        ],
    },
    "ultra": {
        "id": "ultra",
        "name": "Ultra",
        "monthlyLimit": 200,
        "priceMonthly": 79.0,
        "priceAnnual": 65.0,
        "badge": "Institutional",
        "description": "High-volume research desk quota with maximum monthly AI capacity.",
        "features": [
            "200 AI stock analyses / month",
            "Multi-sector coverage & custom desk profile",
            "Unlimited saved reports & CSV exports",
            "Priority news cache refresh",
        ],
    },
}


class PortfolioTransactionCreate(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=64)
    type: TransactionType = "BUY"
    symbol: str = Field(default="CASH", min_length=1, max_length=12)
    shares: float = Field(default=0.0, ge=0)
    price: float = Field(default=0.0, ge=0)
    amount: float | None = Field(default=None, ge=0)
    date: str = Field(..., min_length=8, max_length=32)
    notes: str = Field(default="", max_length=120)
    createdAt: str | None = Field(default=None, max_length=64)

    @field_validator("createdAt", mode="before")
    @classmethod
    def normalize_created_at(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if not math.isfinite(value):
                return utc_now_iso()
            seconds = value / 1000.0 if abs(value) > 1e11 else float(value)
            try:
                return datetime.fromtimestamp(seconds, tz=_UTC).isoformat().replace("+00:00", "Z")
            except (OverflowError, OSError, ValueError):
                return utc_now_iso()
        text = str(value).strip()
        return text or None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return validate_symbol(value)

    @field_validator("shares", "price", "amount")
    @classmethod
    def ensure_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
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

    @model_validator(mode="after")
    def validate_by_type(self):
        if self.type in {"BUY", "SELL"}:
            if self.shares <= 0:
                raise ValueError("Shares must be greater than 0 for BUY and SELL transactions.")
            if self.amount is None or self.amount <= 0:
                self.amount = round(self.shares * self.price, 4)
        elif self.type == "DIVIDEND":
            if self.symbol == "CASH":
                raise ValueError("Dividend transactions require an asset ticker symbol.")
            resolved_amount = self.amount if self.amount is not None and self.amount > 0 else self.price
            if resolved_amount <= 0:
                raise ValueError("Dividend amount must be greater than 0.")
            self.amount = round(resolved_amount, 4)
            self.shares = 0.0
            self.price = 0.0
        elif self.type in {"DEPOSIT", "WITHDRAW"}:
            resolved_amount = self.amount if self.amount is not None and self.amount > 0 else self.price
            if resolved_amount <= 0:
                raise ValueError("Cash transaction amount must be greater than 0.")
            self.symbol = "CASH"
            self.amount = round(resolved_amount, 4)
            self.shares = 0.0
            self.price = 0.0
        self.notes = self.notes.strip()[:120]
        return self


class PortfolioTransactionRecord(BaseModel):
    id: str
    type: TransactionType = "BUY"
    symbol: str
    shares: float
    price: float
    amount: float = 0.0
    date: str
    notes: str = ""
    createdAt: str


class PortfolioTransactionClearResponse(BaseModel):
    deleted: int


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


class SubscriptionPlanInfo(BaseModel):
    id: PlanTierType
    name: str
    monthlyLimit: int = Field(..., ge=1)
    priceMonthly: float = Field(..., ge=0)
    priceAnnual: float = Field(..., ge=0)
    badge: str
    description: str
    features: list[str]


class BillingInvoiceRecord(BaseModel):
    id: str
    planTier: PlanTierType
    planName: str
    billingCycle: BillingCycleType
    amountUsd: float
    status: str = "paid"
    paymentMethod: str
    issuedAt: str
    periodLabel: str


class UserProfileUpdate(BaseModel):
    name: str = Field(default="Stock Analyst", min_length=1, max_length=60)
    email: str = Field(default="analyst@aisna.io", max_length=120)
    role: str = Field(default="Research analyst", min_length=1, max_length=80)
    organization: str = Field(default="Independent Research", max_length=80)
    bio: str = Field(default="", max_length=320)
    riskProfile: RiskProfileType = "Balanced"
    avatarColor: AvatarColorType = "blue"
    defaultSymbol: str = Field(default="AAPL", min_length=1, max_length=12)
    preferredSectors: list[str] = Field(default_factory=list, max_length=12)
    notificationsEnabled: bool = True
    planTier: PlanTierType | None = None
    billingCycle: BillingCycleType | None = None
    paymentBrand: str | None = Field(default=None, max_length=32)
    paymentLast4: str | None = Field(default=None, max_length=4)

    @field_validator("name", "role", mode="before")
    @classmethod
    def normalize_required_text(cls, value: object, info) -> str:
        text = str(value or "").strip()
        if not text:
            return "Stock Analyst" if info.field_name == "name" else "Research analyst"
        return text

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> str:
        text = str(value or "").strip()
        if not text:
            return "analyst@aisna.io"
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", text):
            raise ValueError("Enter a valid email address.")
        return text

    @field_validator("organization", "bio", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: object) -> str:
        return str(value or "").strip()

    @field_validator("defaultSymbol", mode="before")
    @classmethod
    def normalize_default_symbol(cls, value: object) -> str:
        text = str(value or "AAPL").strip() or "AAPL"
        return validate_symbol(text)

    @field_validator("preferredSectors", mode="before")
    @classmethod
    def normalize_sectors(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in value:
            label = str(item or "").strip()[:48]
            if label and label not in seen:
                seen.add(label)
                cleaned.append(label)
        return cleaned[:12]

    @field_validator("paymentBrand", mode="before")
    @classmethod
    def normalize_payment_brand(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()[:32]
        return text or None

    @field_validator("paymentLast4", mode="before")
    @classmethod
    def normalize_payment_last4(cls, value: object) -> str | None:
        if value is None:
            return None
        digits = re.sub(r"\D", "", str(value))[-4:]
        if not digits:
            return None
        if len(digits) != 4:
            raise ValueError("Card last 4 digits must contain 4 numbers.")
        return digits


class SubscriptionCheckoutRequest(BaseModel):
    planTier: PlanTierType
    billingCycle: BillingCycleType = "monthly"
    paymentBrand: str = Field(default="Demo card", min_length=1, max_length=32)
    paymentLast4: str = Field(default="0000", min_length=4, max_length=4)
    billingEmail: str | None = Field(default=None, max_length=120)

    @field_validator("paymentBrand", mode="before")
    @classmethod
    def clean_brand(cls, value: object) -> str:
        text = str(value or "Demo card").strip()[:32]
        return text or "Demo card"

    @field_validator("paymentLast4", mode="before")
    @classmethod
    def clean_last4(cls, value: object) -> str:
        digits = re.sub(r"\D", "", str(value or ""))
        if len(digits) != 4:
            raise ValueError("Card last 4 digits must contain exactly 4 numbers.")
        return digits

    @field_validator("billingEmail", mode="before")
    @classmethod
    def clean_billing_email(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", text):
            raise ValueError("Enter a valid billing email address.")
        return text


class UserProfileRecord(BaseModel):
    id: str = "default"
    name: str
    email: str
    role: str
    organization: str
    bio: str
    riskProfile: RiskProfileType
    avatarColor: AvatarColorType
    defaultSymbol: str
    preferredSectors: list[str]
    notificationsEnabled: bool
    planTier: PlanTierType
    planName: str
    billingCycle: BillingCycleType
    monthlyLimit: int
    analysesUsed: int
    analysesRemaining: int
    billingPeriod: str
    paymentBrand: str
    paymentLast4: str
    renewsAt: str
    updatedAt: str
    invoices: list[BillingInvoiceRecord] = Field(default_factory=list)
