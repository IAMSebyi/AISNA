import hashlib
import json
import sqlite3
import uuid
from collections.abc import Sequence

from app.db.database import sqlite_connection
from app.schemas.news_report import NewsReportResult
from app.schemas.persistence import (
    PLAN_CATALOG,
    AnalysisArchiveCreate,
    AnalysisArchiveRecord,
    ArchivedArticleInput,
    BillingInvoiceRecord,
    PortfolioTransactionCreate,
    PortfolioTransactionRecord,
    SubscriptionCheckoutRequest,
    SubscriptionPlanInfo,
    UserProfileRecord,
    UserProfileUpdate,
    current_billing_period,
    default_renewal_iso,
    utc_now_iso,
)


def compute_archive_signature(
    *,
    symbol: str,
    articles: Sequence[ArchivedArticleInput],
    risk_profile: str,
) -> str:
    """Compute a deterministic fallback signature for an archived news report."""
    canonical = json.dumps(
        {
            "symbol": symbol.strip().upper(),
            "riskProfile": risk_profile,
            "articles": [article.model_dump() for article in articles],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"analysis-{digest}"


class PortfolioRepository:
    """SQLite-backed CRUD repository for simulated portfolio transactions."""

    def __init__(self, db_path: str | None = None):
        self._explicit_db_path = db_path

    def list_transactions(
        self,
        *,
        symbol: str | None = None,
    ) -> list[PortfolioTransactionRecord]:
        normalized_symbol = symbol.strip().upper() if symbol else None
        with sqlite_connection(self._explicit_db_path) as conn:
            if normalized_symbol:
                rows = conn.execute(
                    """
                    SELECT id, tx_type, symbol, shares, price, amount, trade_date, notes, created_at
                    FROM portfolio_transactions
                    WHERE symbol = ?
                    ORDER BY trade_date ASC, created_at ASC, id ASC
                    """,
                    (normalized_symbol,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, tx_type, symbol, shares, price, amount, trade_date, notes, created_at
                    FROM portfolio_transactions
                    ORDER BY trade_date ASC, created_at ASC, id ASC
                    """
                ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def create_transaction(
        self,
        payload: PortfolioTransactionCreate,
    ) -> PortfolioTransactionRecord:
        record = self._normalize_create_payload(payload)
        with sqlite_connection(self._explicit_db_path) as conn:
            conn.execute(
                """
                INSERT INTO portfolio_transactions (
                    id, tx_type, symbol, shares, price, amount, trade_date, notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    tx_type = excluded.tx_type,
                    symbol = excluded.symbol,
                    shares = excluded.shares,
                    price = excluded.price,
                    amount = excluded.amount,
                    trade_date = excluded.trade_date,
                    notes = excluded.notes
                """,
                (
                    record.id,
                    record.type,
                    record.symbol,
                    record.shares,
                    record.price,
                    record.amount,
                    record.date,
                    record.notes,
                    record.createdAt,
                ),
            )
        return record

    def bulk_upsert_transactions(
        self,
        items: Sequence[PortfolioTransactionCreate],
    ) -> tuple[int, int, list[PortfolioTransactionRecord]]:
        imported = 0
        skipped = 0
        with sqlite_connection(self._explicit_db_path) as conn:
            for item in items:
                record = self._normalize_create_payload(item)
                existing = conn.execute(
                    "SELECT id FROM portfolio_transactions WHERE id = ?",
                    (record.id,),
                ).fetchone()
                if existing is not None:
                    skipped += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO portfolio_transactions (
                        id, tx_type, symbol, shares, price, amount, trade_date, notes, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.id,
                        record.type,
                        record.symbol,
                        record.shares,
                        record.price,
                        record.amount,
                        record.date,
                        record.notes,
                        record.createdAt,
                    ),
                )
                imported += 1
        return imported, skipped, self.list_transactions()

    def delete_transaction(self, transaction_id: str) -> bool:
        with sqlite_connection(self._explicit_db_path) as conn:
            cursor = conn.execute(
                "DELETE FROM portfolio_transactions WHERE id = ?",
                (transaction_id,),
            )
            return cursor.rowcount > 0

    def clear_transactions(self) -> int:
        with sqlite_connection(self._explicit_db_path) as conn:
            cursor = conn.execute("DELETE FROM portfolio_transactions")
            return int(cursor.rowcount or 0)

    @staticmethod
    def _normalize_create_payload(
        payload: PortfolioTransactionCreate,
    ) -> PortfolioTransactionRecord:
        tx_id = payload.id or f"tx-{uuid.uuid4().hex[:16]}"
        created_at = payload.createdAt or utc_now_iso()
        resolved_amount = (
            float(payload.amount)
            if payload.amount is not None
            else round(float(payload.shares) * float(payload.price), 4)
        )
        return PortfolioTransactionRecord(
            id=tx_id,
            type=payload.type,
            symbol=payload.symbol,
            shares=float(payload.shares),
            price=float(payload.price),
            amount=resolved_amount,
            date=payload.date,
            notes=payload.notes,
            createdAt=created_at,
        )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> PortfolioTransactionRecord:
        tx_type = row["tx_type"] or "BUY"
        shares = float(row["shares"])
        price = float(row["price"])
        amount = float(row["amount"]) if row["amount"] is not None else round(shares * price, 4)
        notes = row["notes"] or ""
        return PortfolioTransactionRecord(
            id=row["id"],
            type=tx_type,
            symbol=row["symbol"],
            shares=shares,
            price=price,
            amount=amount,
            date=row["trade_date"],
            notes=notes,
            createdAt=row["created_at"],
        )


class AnalysisArchiveRepository:
    """SQLite-backed CRUD repository for saved NewsReportResult analysis archives."""

    def __init__(self, db_path: str | None = None):
        self._explicit_db_path = db_path

    def list_analyses(
        self,
        *,
        symbol: str | None = None,
        limit: int = 50,
    ) -> list[AnalysisArchiveRecord]:
        normalized_symbol = symbol.strip().upper() if symbol else None
        safe_limit = max(1, min(int(limit), 200))
        with sqlite_connection(self._explicit_db_path) as conn:
            if normalized_symbol:
                rows = conn.execute(
                    """
                    SELECT * FROM analysis_archive
                    WHERE symbol = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (normalized_symbol, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM analysis_archive
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def save_analysis(self, payload: AnalysisArchiveCreate) -> AnalysisArchiveRecord:
        record = self._normalize_create_payload(payload)
        with sqlite_connection(self._explicit_db_path) as conn:
            self._upsert_row(conn, record)
        return record

    def bulk_upsert_analyses(
        self,
        items: Sequence[AnalysisArchiveCreate],
    ) -> tuple[int, int, list[AnalysisArchiveRecord]]:
        imported = 0
        skipped = 0
        with sqlite_connection(self._explicit_db_path) as conn:
            for item in items:
                record = self._normalize_create_payload(item)
                existing = conn.execute(
                    "SELECT id FROM analysis_archive WHERE signature = ? OR id = ?",
                    (record.signature, record.id),
                ).fetchone()
                if existing is not None:
                    skipped += 1
                    continue
                self._upsert_row(conn, record)
                imported += 1
        return imported, skipped, self.list_analyses()

    def delete_analysis(self, record_id: str) -> bool:
        with sqlite_connection(self._explicit_db_path) as conn:
            cursor = conn.execute(
                "DELETE FROM analysis_archive WHERE id = ?",
                (record_id,),
            )
            return cursor.rowcount > 0

    def clear_analyses(self) -> int:
        with sqlite_connection(self._explicit_db_path) as conn:
            cursor = conn.execute("DELETE FROM analysis_archive")
            return cursor.rowcount

    @staticmethod
    def _normalize_create_payload(
        payload: AnalysisArchiveCreate,
    ) -> AnalysisArchiveRecord:
        signature = payload.signature or compute_archive_signature(
            symbol=payload.symbol,
            articles=payload.articles,
            risk_profile=payload.riskProfile,
        )
        record_id = payload.id or f"{payload.symbol}-{uuid.uuid4().hex[:12]}"
        created_at = payload.createdAt or utc_now_iso()
        headlines = (
            list(payload.headlines)
            if payload.headlines is not None
            else [article.title for article in payload.articles[:3]]
        )
        article_count = (
            payload.articleCount
            if payload.articleCount is not None
            else len(payload.articles)
        )
        return AnalysisArchiveRecord(
            id=record_id,
            signature=signature,
            symbol=payload.symbol,
            riskProfile=payload.riskProfile,
            createdAt=created_at,
            articleCount=article_count,
            headlines=headlines,
            articles=list(payload.articles),
            report=payload.report,
        )

    @staticmethod
    def _upsert_row(conn: sqlite3.Connection, record: AnalysisArchiveRecord) -> None:
        conn.execute(
            """
            INSERT INTO analysis_archive (
                id, signature, symbol, risk_profile, created_at,
                article_count, headlines_json, articles_json, report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(signature) DO UPDATE SET
                id = excluded.id,
                symbol = excluded.symbol,
                risk_profile = excluded.risk_profile,
                created_at = excluded.created_at,
                article_count = excluded.article_count,
                headlines_json = excluded.headlines_json,
                articles_json = excluded.articles_json,
                report_json = excluded.report_json
            """,
            (
                record.id,
                record.signature,
                record.symbol,
                record.riskProfile,
                record.createdAt,
                record.articleCount,
                json.dumps(record.headlines, ensure_ascii=False),
                json.dumps(
                    [article.model_dump() for article in record.articles],
                    ensure_ascii=False,
                ),
                json.dumps(record.report.model_dump(), ensure_ascii=False),
            ),
        )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> AnalysisArchiveRecord:
        headlines = json.loads(row["headlines_json"])
        raw_articles = json.loads(row["articles_json"])
        raw_report = json.loads(row["report_json"])
        return AnalysisArchiveRecord(
            id=row["id"],
            signature=row["signature"],
            symbol=row["symbol"],
            riskProfile=row["risk_profile"],
            createdAt=row["created_at"],
            articleCount=int(row["article_count"]),
            headlines=list(headlines),
            articles=[ArchivedArticleInput.model_validate(item) for item in raw_articles],
            report=NewsReportResult.model_validate(raw_report),
        )


class PlanQuotaExceededError(Exception):
    """Raised when the user's monthly AI analysis quota has been exhausted."""

    def __init__(
        self,
        *,
        plan_tier: str,
        plan_name: str,
        monthly_limit: int,
        analyses_used: int,
    ):
        self.plan_tier = plan_tier
        self.plan_name = plan_name
        self.monthly_limit = monthly_limit
        self.analyses_used = analyses_used
        super().__init__(
            f"Monthly analysis limit reached ({analyses_used}/{monthly_limit} on {plan_name} plan). "
            "Upgrade your plan in Billing to run more analyses."
        )


class ProfileRepository:
    """SQLite-backed repository for user profile preferences, subscription plans, and quotas."""

    PROFILE_ID = "default"

    def __init__(self, db_path: str | None = None):
        self._explicit_db_path = db_path

    @staticmethod
    def list_plans() -> list[SubscriptionPlanInfo]:
        return [
            SubscriptionPlanInfo.model_validate(PLAN_CATALOG[tier])
            for tier in ("free", "normal", "pro", "ultra")
        ]

    def get_profile(self) -> UserProfileRecord:
        with sqlite_connection(self._explicit_db_path) as conn:
            row = self._ensure_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(row, invoices=invoices)

    def update_profile(self, payload: UserProfileUpdate) -> UserProfileRecord:
        now = utc_now_iso()
        with sqlite_connection(self._explicit_db_path) as conn:
            current = self._ensure_profile_row(conn)
            plan_tier = payload.planTier or current["plan_tier"]
            billing_cycle = payload.billingCycle or current["billing_cycle"]
            payment_brand = payload.paymentBrand or current["payment_brand"]
            payment_last4 = payload.paymentLast4 or current["payment_last4"]
            conn.execute(
                """
                UPDATE user_profile
                SET name = ?,
                    email = ?,
                    role = ?,
                    organization = ?,
                    bio = ?,
                    risk_profile = ?,
                    avatar_color = ?,
                    default_symbol = ?,
                    preferred_sectors_json = ?,
                    notifications_enabled = ?,
                    plan_tier = ?,
                    billing_cycle = ?,
                    payment_brand = ?,
                    payment_last4 = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    payload.name,
                    payload.email,
                    payload.role,
                    payload.organization,
                    payload.bio,
                    payload.riskProfile,
                    payload.avatarColor,
                    payload.defaultSymbol,
                    json.dumps(payload.preferredSectors, ensure_ascii=False),
                    1 if payload.notificationsEnabled else 0,
                    plan_tier,
                    billing_cycle,
                    payment_brand,
                    payment_last4,
                    now,
                    self.PROFILE_ID,
                ),
            )
            row = self._fetch_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(row, invoices=invoices)

    def update_subscription(self, payload: SubscriptionCheckoutRequest) -> UserProfileRecord:
        now = utc_now_iso()
        period = current_billing_period()
        plan_meta = PLAN_CATALOG[payload.planTier]
        renews_at = "" if payload.planTier == "free" else default_renewal_iso(payload.billingCycle)
        amount_usd = (
            round(float(plan_meta["priceAnnual"]) * 12, 2)
            if payload.billingCycle == "annual"
            else round(float(plan_meta["priceMonthly"]), 2)
        )
        payment_method = f"{payload.paymentBrand} •••• {payload.paymentLast4}"
        invoice_id = f"inv-{uuid.uuid4().hex[:10].upper()}"
        period_label = f"{period} ({'Annual' if payload.billingCycle == 'annual' else 'Monthly'})"

        with sqlite_connection(self._explicit_db_path) as conn:
            current = self._ensure_profile_row(conn)
            next_email = payload.billingEmail or current["email"]
            conn.execute(
                """
                UPDATE user_profile
                SET email = ?,
                    plan_tier = ?,
                    billing_cycle = ?,
                    payment_brand = ?,
                    payment_last4 = ?,
                    renews_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    next_email,
                    payload.planTier,
                    payload.billingCycle,
                    payload.paymentBrand,
                    payload.paymentLast4,
                    renews_at,
                    now,
                    self.PROFILE_ID,
                ),
            )
            conn.execute(
                """
                INSERT INTO billing_invoices (
                    id, plan_tier, plan_name, billing_cycle, amount_usd,
                    status, payment_method, issued_at, period_label
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    payload.planTier,
                    plan_meta["name"],
                    payload.billingCycle,
                    amount_usd,
                    "paid",
                    payment_method,
                    now,
                    period_label,
                ),
            )
            row = self._fetch_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(row, invoices=invoices)

    def consume_analysis_quota(self) -> UserProfileRecord:
        now = utc_now_iso()
        with sqlite_connection(self._explicit_db_path) as conn:
            row = self._ensure_profile_row(conn)
            plan_meta = PLAN_CATALOG.get(row["plan_tier"], PLAN_CATALOG["free"])
            used = int(row["analyses_used"])
            limit = int(plan_meta["monthlyLimit"])
            if used >= limit:
                raise PlanQuotaExceededError(
                    plan_tier=row["plan_tier"],
                    plan_name=plan_meta["name"],
                    monthly_limit=limit,
                    analyses_used=used,
                )
            conn.execute(
                """
                UPDATE user_profile
                SET analyses_used = analyses_used + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, self.PROFILE_ID),
            )
            updated = self._fetch_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(updated, invoices=invoices)

    def check_quota_if_initialized(self) -> None:
        with sqlite_connection(self._explicit_db_path) as conn:
            row = self._fetch_profile_row(conn)
            if row is None:
                return
            row = self._rollover_period_if_needed(conn, row)
            plan_meta = PLAN_CATALOG.get(row["plan_tier"], PLAN_CATALOG["free"])
            used = int(row["analyses_used"])
            limit = int(plan_meta["monthlyLimit"])
            if used >= limit:
                raise PlanQuotaExceededError(
                    plan_tier=row["plan_tier"],
                    plan_name=plan_meta["name"],
                    monthly_limit=limit,
                    analyses_used=used,
                )

    def increment_usage_if_initialized(self) -> UserProfileRecord | None:
        now = utc_now_iso()
        with sqlite_connection(self._explicit_db_path) as conn:
            row = self._fetch_profile_row(conn)
            if row is None:
                return None
            row = self._rollover_period_if_needed(conn, row)
            conn.execute(
                """
                UPDATE user_profile
                SET analyses_used = analyses_used + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, self.PROFILE_ID),
            )
            updated = self._fetch_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(updated, invoices=invoices)

    def reset_usage(self) -> UserProfileRecord:
        now = utc_now_iso()
        period = current_billing_period()
        with sqlite_connection(self._explicit_db_path) as conn:
            self._ensure_profile_row(conn)
            conn.execute(
                """
                UPDATE user_profile
                SET analyses_used = 0,
                    billing_period = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (period, now, self.PROFILE_ID),
            )
            updated = self._fetch_profile_row(conn)
            invoices = self._fetch_invoices(conn, limit=20)
        return self._row_to_profile(updated, invoices=invoices)

    def list_invoices(self, limit: int = 20) -> list[BillingInvoiceRecord]:
        with sqlite_connection(self._explicit_db_path) as conn:
            return self._fetch_invoices(conn, limit=limit)

    def _fetch_profile_row(self, conn: sqlite3.Connection) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM user_profile WHERE id = ?",
            (self.PROFILE_ID,),
        ).fetchone()

    def _ensure_profile_row(self, conn: sqlite3.Connection) -> sqlite3.Row:
        row = self._fetch_profile_row(conn)
        if row is None:
            now = utc_now_iso()
            period = current_billing_period()
            conn.execute(
                """
                INSERT INTO user_profile (
                    id, name, email, role, organization, bio,
                    risk_profile, avatar_color, default_symbol, preferred_sectors_json,
                    notifications_enabled, plan_tier, billing_cycle, analyses_used,
                    billing_period, payment_brand, payment_last4, renews_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.PROFILE_ID,
                    "Stock Analyst",
                    "analyst@aisna.io",
                    "Research analyst",
                    "Independent Research",
                    "Retail equity researcher focusing on AI-driven sentiment & valuation signals.",
                    "Balanced",
                    "blue",
                    "AAPL",
                    json.dumps(["Technology", "Financial Services"]),
                    1,
                    "free",
                    "monthly",
                    0,
                    period,
                    "Demo card",
                    "0000",
                    "",
                    now,
                ),
            )
            row = self._fetch_profile_row(conn)
        assert row is not None
        return self._rollover_period_if_needed(conn, row)

    def _rollover_period_if_needed(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
    ) -> sqlite3.Row:
        period = current_billing_period()
        if row["billing_period"] != period:
            conn.execute(
                """
                UPDATE user_profile
                SET analyses_used = 0,
                    billing_period = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (period, utc_now_iso(), self.PROFILE_ID),
            )
            refreshed = self._fetch_profile_row(conn)
            assert refreshed is not None
            return refreshed
        return row

    @staticmethod
    def _fetch_invoices(conn: sqlite3.Connection, *, limit: int = 20) -> list[BillingInvoiceRecord]:
        safe_limit = max(1, min(int(limit), 100))
        rows = conn.execute(
            """
            SELECT * FROM billing_invoices
            ORDER BY issued_at DESC, rowid DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
        return [
            BillingInvoiceRecord(
                id=row["id"],
                planTier=row["plan_tier"],
                planName=row["plan_name"],
                billingCycle=row["billing_cycle"],
                amountUsd=float(row["amount_usd"]),
                status=row["status"],
                paymentMethod=row["payment_method"],
                issuedAt=row["issued_at"],
                periodLabel=row["period_label"],
            )
            for row in rows
        ]

    @staticmethod
    def _row_to_profile(
        row: sqlite3.Row,
        *,
        invoices: list[BillingInvoiceRecord],
    ) -> UserProfileRecord:
        plan_tier = row["plan_tier"] if row["plan_tier"] in PLAN_CATALOG else "free"
        plan_meta = PLAN_CATALOG[plan_tier]
        monthly_limit = int(plan_meta["monthlyLimit"])
        analyses_used = max(0, int(row["analyses_used"]))
        analyses_remaining = max(0, monthly_limit - analyses_used)
        try:
            raw_sectors = json.loads(row["preferred_sectors_json"] or "[]")
            preferred_sectors = [str(item) for item in raw_sectors if str(item).strip()]
        except (TypeError, ValueError):
            preferred_sectors = []

        avatar_color = row["avatar_color"] if row["avatar_color"] in {"blue", "emerald", "violet", "amber"} else "blue"

        return UserProfileRecord(
            id=row["id"],
            name=row["name"],
            email=row["email"],
            role=row["role"],
            organization=row["organization"],
            bio=row["bio"],
            riskProfile=row["risk_profile"],
            avatarColor=avatar_color,
            defaultSymbol=row["default_symbol"],
            preferredSectors=preferred_sectors,
            notificationsEnabled=bool(row["notifications_enabled"]),
            planTier=plan_tier,
            planName=plan_meta["name"],
            billingCycle=row["billing_cycle"] if row["billing_cycle"] in {"monthly", "annual"} else "monthly",
            monthlyLimit=monthly_limit,
            analysesUsed=analyses_used,
            analysesRemaining=analyses_remaining,
            billingPeriod=row["billing_period"] or current_billing_period(),
            paymentBrand=row["payment_brand"] or "Demo card",
            paymentLast4=row["payment_last4"] or "0000",
            renewsAt=row["renews_at"] or "",
            updatedAt=row["updated_at"],
            invoices=invoices,
        )
