import hashlib
import json
import sqlite3
import uuid
from collections.abc import Sequence

from app.db.database import sqlite_connection
from app.schemas.news_report import NewsReportResult
from app.schemas.persistence import (
    AnalysisArchiveCreate,
    AnalysisArchiveRecord,
    ArchivedArticleInput,
    PortfolioTransactionCreate,
    PortfolioTransactionRecord,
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
