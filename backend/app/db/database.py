import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from app.core.config import settings

DEFAULT_DATABASE_PATH = ".cache/aisna.db"

NEWS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS news_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    article_hash TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    time_raw TEXT NOT NULL DEFAULT '',
    fetched_at REAL NOT NULL,
    description TEXT,
    content TEXT,
    category TEXT,
    provider_sentiment_label TEXT,
    provider_sentiment_score REAL,
    provider_relevance_score REAL,
    overall_sentiment TEXT,
    importance_tier TEXT NOT NULL DEFAULT 'tactical'
        CHECK (importance_tier IN ('structural', 'tactical', 'ephemeral')),
    importance_score REAL NOT NULL DEFAULT 0.5,
    half_life_hours REAL NOT NULL DEFAULT 120.0,
    importance_reason TEXT NOT NULL DEFAULT '',
    is_archived INTEGER NOT NULL DEFAULT 0,
    expires_at REAL,
    UNIQUE(symbol, article_hash)
);

CREATE INDEX IF NOT EXISTS idx_news_articles_symbol_active
    ON news_articles (symbol, is_archived, published_at DESC, fetched_at DESC);

CREATE TABLE IF NOT EXISTS news_sync_state (
    symbol TEXT PRIMARY KEY,
    is_watched INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    last_fetched_at REAL,
    next_fetch_at REAL,
    last_status TEXT NOT NULL DEFAULT 'pending'
);
"""

PERSISTENCE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS portfolio_transactions (
    id TEXT PRIMARY KEY,
    tx_type TEXT NOT NULL DEFAULT 'BUY'
        CHECK (tx_type IN ('BUY', 'SELL', 'DIVIDEND', 'DEPOSIT', 'WITHDRAW')),
    symbol TEXT NOT NULL,
    shares REAL NOT NULL CHECK (shares >= 0),
    price REAL NOT NULL CHECK (price >= 0),
    amount REAL NOT NULL DEFAULT 0.0 CHECK (amount >= 0),
    trade_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_portfolio_transactions_symbol
    ON portfolio_transactions (symbol, trade_date DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS analysis_archive (
    id TEXT PRIMARY KEY,
    signature TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL,
    risk_profile TEXT NOT NULL DEFAULT 'Balanced'
        CHECK (risk_profile IN ('Conservative', 'Balanced', 'Aggressive')),
    created_at TEXT NOT NULL,
    article_count INTEGER NOT NULL DEFAULT 0,
    headlines_json TEXT NOT NULL,
    articles_json TEXT NOT NULL,
    report_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_analysis_archive_symbol_created
    ON analysis_archive (symbol, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_analysis_archive_created
    ON analysis_archive (created_at DESC);

CREATE TABLE IF NOT EXISTS stock_directory (
    symbol TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases_text TEXT NOT NULL DEFAULT '',
    exchange TEXT NOT NULL DEFAULT '',
    sector TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'seed',
    updated_at REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_stock_directory_name
    ON stock_directory (name);

CREATE TABLE IF NOT EXISTS screener_universe (
    symbol TEXT PRIMARY KEY,
    fallback_name TEXT NOT NULL DEFAULT '',
    fallback_sector TEXT NOT NULL DEFAULT 'Other',
    market_cap_tier TEXT NOT NULL DEFAULT 'Unknown',
    source TEXT NOT NULL DEFAULT 'core',
    priority_score REAL NOT NULL DEFAULT 50.0,
    last_refreshed_at REAL,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL DEFAULT 0.0
);

CREATE INDEX IF NOT EXISTS idx_screener_universe_queue
    ON screener_universe (next_retry_at, last_refreshed_at, priority_score DESC);

CREATE TABLE IF NOT EXISTS screener_snapshots (
    symbol TEXT PRIMARY KEY,
    sector TEXT NOT NULL DEFAULT 'Other',
    market_cap_tier TEXT NOT NULL DEFAULT 'Unknown',
    upside_percent REAL NOT NULL DEFAULT 0.0,
    freshness_weight REAL NOT NULL DEFAULT 1.0,
    item_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_screener_snapshots_filters
    ON screener_snapshots (sector, market_cap_tier, upside_percent DESC);

CREATE TABLE IF NOT EXISTS screener_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    id TEXT PRIMARY KEY DEFAULT 'default',
    name TEXT NOT NULL DEFAULT 'Stock Analyst',
    email TEXT NOT NULL DEFAULT 'analyst@aisna.io',
    role TEXT NOT NULL DEFAULT 'Research analyst',
    organization TEXT NOT NULL DEFAULT 'Independent Research',
    bio TEXT NOT NULL DEFAULT '',
    risk_profile TEXT NOT NULL DEFAULT 'Balanced'
        CHECK (risk_profile IN ('Conservative', 'Balanced', 'Aggressive')),
    avatar_color TEXT NOT NULL DEFAULT 'blue',
    default_symbol TEXT NOT NULL DEFAULT 'AAPL',
    preferred_sectors_json TEXT NOT NULL DEFAULT '[]',
    notifications_enabled INTEGER NOT NULL DEFAULT 1,
    plan_tier TEXT NOT NULL DEFAULT 'free'
        CHECK (plan_tier IN ('free', 'normal', 'pro', 'ultra')),
    billing_cycle TEXT NOT NULL DEFAULT 'monthly'
        CHECK (billing_cycle IN ('monthly', 'annual')),
    analyses_used INTEGER NOT NULL DEFAULT 0 CHECK (analyses_used >= 0),
    billing_period TEXT NOT NULL DEFAULT '',
    payment_brand TEXT NOT NULL DEFAULT 'Demo card',
    payment_last4 TEXT NOT NULL DEFAULT '0000',
    renews_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS billing_invoices (
    id TEXT PRIMARY KEY,
    plan_tier TEXT NOT NULL CHECK (plan_tier IN ('free', 'normal', 'pro', 'ultra')),
    plan_name TEXT NOT NULL,
    billing_cycle TEXT NOT NULL CHECK (billing_cycle IN ('monthly', 'annual')),
    amount_usd REAL NOT NULL CHECK (amount_usd >= 0),
    status TEXT NOT NULL DEFAULT 'paid',
    payment_method TEXT NOT NULL DEFAULT 'Demo card •••• 0000',
    issued_at TEXT NOT NULL,
    period_label TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_billing_invoices_issued
    ON billing_invoices (issued_at DESC);
"""

COMMON_SCHEMA_SQL = f"{NEWS_SCHEMA_SQL}\n{PERSISTENCE_SCHEMA_SQL}"

_INIT_LOCK = threading.Lock()
_initialized_paths: set[str] = set()


def resolve_database_path(db_path: str | None = None) -> str:
    """Resolve the shared SQLite database path from explicit argument or settings."""
    if db_path:
        return db_path
    if settings.DATABASE_PATH:
        return settings.DATABASE_PATH
    return DEFAULT_DATABASE_PATH


def reset_initialized_paths() -> None:
    """Clear tracked schema-initialization paths (primarily used in tests)."""
    with _INIT_LOCK:
        _initialized_paths.clear()


def _migrate_legacy_tables(conn: sqlite3.Connection) -> None:
    """Upgrade legacy tables in existing SQLite files without losing rows."""
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(portfolio_transactions)").fetchall()
    }
    if cols and "tx_type" not in cols:
        conn.executescript(
            """
            CREATE TABLE portfolio_transactions_v2 (
                id TEXT PRIMARY KEY,
                tx_type TEXT NOT NULL DEFAULT 'BUY'
                    CHECK (tx_type IN ('BUY', 'SELL', 'DIVIDEND', 'DEPOSIT', 'WITHDRAW')),
                symbol TEXT NOT NULL,
                shares REAL NOT NULL CHECK (shares >= 0),
                price REAL NOT NULL CHECK (price >= 0),
                amount REAL NOT NULL DEFAULT 0.0 CHECK (amount >= 0),
                trade_date TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            INSERT INTO portfolio_transactions_v2 (
                id, tx_type, symbol, shares, price, amount, trade_date, notes, created_at
            )
            SELECT
                id, 'BUY', symbol, shares, price, shares * price, trade_date, '', created_at
            FROM portfolio_transactions;

            DROP TABLE portfolio_transactions;
            ALTER TABLE portfolio_transactions_v2 RENAME TO portfolio_transactions;

            CREATE INDEX IF NOT EXISTS idx_portfolio_transactions_symbol
                ON portfolio_transactions (symbol, trade_date DESC, created_at DESC);
            """
        )


@contextmanager
def sqlite_connection(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Open a configured SQLite connection, ensuring the common schema is initialized."""
    path = resolve_database_path(db_path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    needs_init = False
    with _INIT_LOCK:
        if path not in _initialized_paths or not os.path.exists(path):
            needs_init = True

    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        if needs_init:
            with _INIT_LOCK:
                if path not in _initialized_paths or not os.path.exists(path):
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.executescript(COMMON_SCHEMA_SQL)
                    _migrate_legacy_tables(conn)
                    _initialized_paths.add(path)
                else:
                    # Verify schema presence if a previously tracked path was recreated externally.
                    conn.executescript(COMMON_SCHEMA_SQL)
                    _migrate_legacy_tables(conn)
        yield conn
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_database(db_path: str | None = None) -> str:
    """Ensure the shared SQLite database and all tables exist, returning the DB path."""
    path = resolve_database_path(db_path)
    with _INIT_LOCK:
        _initialized_paths.discard(path)
    with sqlite_connection(path):
        pass
    return path
