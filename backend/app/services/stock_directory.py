import asyncio
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import yfinance as yf

from app.db.database import sqlite_connection
from app.schemas.stock import StockSearchResult
from app.services.market_valuation import RECOVERABLE_YAHOO_ERRORS

logger = logging.getLogger(__name__)

_VALID_SYMBOL_RE = re.compile(r"^[A-Z0-9.-]{1,12}$")
_ALIASES_SEPARATOR = " | "
_ALLOWED_QUOTE_TYPES = {"EQUITY", "ETF", ""}


@dataclass(frozen=True)
class SeedStockEntry:
    """Curated stock/ETF entry seeded into SQLite stock_directory."""

    symbol: str
    name: str
    aliases: tuple[str, ...] = ()
    exchange: str = "US"
    sector: str = ""


SEED_DIRECTORY_ENTRIES: tuple[SeedStockEntry, ...] = (
    # Mega & Large Tech / AI / Semiconductors / Software
    SeedStockEntry("AAPL", "Apple Inc.", ("Apple", "iPhone", "Mac", "iPad", "Tim Cook"), "NASDAQ", "Technology"),
    SeedStockEntry("MSFT", "Microsoft Corp.", ("Microsoft", "Azure", "Windows", "Copilot", "Office"), "NASDAQ", "Technology"),
    SeedStockEntry("NVDA", "NVIDIA Corp.", ("Nvidia", "GeForce", "CUDA", "Blackwell", "Jensen Huang"), "NASDAQ", "Technology"),
    SeedStockEntry("AVGO", "Broadcom Inc.", ("Broadcom", "VMware"), "NASDAQ", "Technology"),
    SeedStockEntry("AMD", "Advanced Micro Devices, Inc.", ("AMD", "Radeon", "Ryzen", "EPYC", "Lisa Su"), "NASDAQ", "Technology"),
    SeedStockEntry("INTC", "Intel Corp.", ("Intel", "Core", "Foundry"), "NASDAQ", "Technology"),
    SeedStockEntry("QCOM", "Qualcomm Inc.", ("Qualcomm", "Snapdragon"), "NASDAQ", "Technology"),
    SeedStockEntry("TSM", "Taiwan Semiconductor Manufacturing", ("TSMC", "Taiwan Semiconductor"), "NYSE", "Technology"),
    SeedStockEntry("ASML", "ASML Holding N.V.", ("ASML", "EUV Lithography"), "NASDAQ", "Technology"),
    SeedStockEntry("ARM", "Arm Holdings plc", ("Arm", "ARM Holdings"), "NASDAQ", "Technology"),
    SeedStockEntry("MU", "Micron Technology, Inc.", ("Micron", "HBM"), "NASDAQ", "Technology"),
    SeedStockEntry("ORCL", "Oracle Corp.", ("Oracle", "OCI"), "NYSE", "Technology"),
    SeedStockEntry("CRM", "Salesforce, Inc.", ("Salesforce", "Slack"), "NYSE", "Technology"),
    SeedStockEntry("ADBE", "Adobe Inc.", ("Adobe", "Photoshop", "Creative Cloud"), "NASDAQ", "Technology"),
    SeedStockEntry("SAP", "SAP SE", ("SAP",), "NYSE", "Technology"),
    SeedStockEntry("NOW", "ServiceNow, Inc.", ("ServiceNow",), "NYSE", "Technology"),
    SeedStockEntry("INTU", "Intuit Inc.", ("Intuit", "TurboTax", "QuickBooks"), "NASDAQ", "Technology"),
    SeedStockEntry("PLTR", "Palantir Technologies Inc.", ("Palantir", "AIP", "Gotham"), "NASDAQ", "Technology"),
    SeedStockEntry("SNOW", "Snowflake Inc.", ("Snowflake",), "NYSE", "Technology"),
    SeedStockEntry("CRWD", "CrowdStrike Holdings, Inc.", ("CrowdStrike", "Falcon"), "NASDAQ", "Technology"),
    SeedStockEntry("PANW", "Palo Alto Networks, Inc.", ("Palo Alto Networks",), "NASDAQ", "Technology"),
    SeedStockEntry("NET", "Cloudflare, Inc.", ("Cloudflare",), "NYSE", "Technology"),
    SeedStockEntry("MDB", "MongoDB, Inc.", ("MongoDB",), "NASDAQ", "Technology"),
    SeedStockEntry("DOCN", "DigitalOcean Holdings, Inc.", ("DigitalOcean",), "NYSE", "Technology"),
    SeedStockEntry("AI", "C3.ai, Inc.", ("C3ai", "C3 ai"), "NYSE", "Technology"),
    SeedStockEntry("IBM", "International Business Machines", ("IBM", "Red Hat"), "NYSE", "Technology"),
    SeedStockEntry("CSCO", "Cisco Systems, Inc.", ("Cisco",), "NASDAQ", "Technology"),
    # Communication Services & Media
    SeedStockEntry("GOOGL", "Alphabet Inc. (Class A)", ("Google", "Alphabet", "YouTube", "Gemini", "DeepMind", "Android"), "NASDAQ", "Communication Services"),
    SeedStockEntry("GOOG", "Alphabet Inc. (Class C)", ("Google", "Alphabet Class C"), "NASDAQ", "Communication Services"),
    SeedStockEntry("META", "Meta Platforms, Inc.", ("Meta", "Facebook", "Instagram", "WhatsApp", "Threads", "Mark Zuckerberg"), "NASDAQ", "Communication Services"),
    SeedStockEntry("NFLX", "Netflix, Inc.", ("Netflix",), "NASDAQ", "Communication Services"),
    SeedStockEntry("DIS", "The Walt Disney Company", ("Disney", "ESPN", "Marvel", "Pixar"), "NYSE", "Communication Services"),
    SeedStockEntry("SPOT", "Spotify Technology S.A.", ("Spotify",), "NYSE", "Communication Services"),
    SeedStockEntry("ROKU", "Roku, Inc.", ("Roku",), "NASDAQ", "Communication Services"),
    SeedStockEntry("SNAP", "Snap Inc.", ("Snapchat", "Snap"), "NYSE", "Communication Services"),
    SeedStockEntry("TMUS", "T-Mobile US, Inc.", ("T-Mobile", "TMobile"), "NASDAQ", "Communication Services"),
    SeedStockEntry("VZ", "Verizon Communications Inc.", ("Verizon",), "NYSE", "Communication Services"),
    SeedStockEntry("T", "AT&T Inc.", ("ATT", "AT and T"), "NYSE", "Communication Services"),
    # Consumer Cyclical & Auto & E-commerce
    SeedStockEntry("AMZN", "Amazon.com, Inc.", ("Amazon", "AWS", "Prime"), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("TSLA", "Tesla, Inc.", ("Tesla", "Elon Musk", "Model Y", "Cybertruck", "EV"), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("HD", "The Home Depot, Inc.", ("Home Depot",), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("MCD", "McDonald's Corp.", ("McDonalds", "McDonald's"), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("SBUX", "Starbucks Corp.", ("Starbucks",), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("NKE", "NIKE, Inc.", ("Nike",), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("BKNG", "Booking Holdings Inc.", ("Booking", "Booking.com", "Priceline"), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("ABNB", "Airbnb, Inc.", ("Airbnb",), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("UBER", "Uber Technologies, Inc.", ("Uber", "Uber Eats"), "NYSE", "Industrials"),
    SeedStockEntry("SHOP", "Shopify Inc.", ("Shopify",), "NYSE", "Technology"),
    SeedStockEntry("RACE", "Ferrari N.V.", ("Ferrari",), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("F", "Ford Motor Company", ("Ford",), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("GM", "General Motors Company", ("General Motors", "Chevrolet"), "NYSE", "Consumer Cyclical"),
    SeedStockEntry("RIVN", "Rivian Automotive, Inc.", ("Rivian",), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("ETSY", "Etsy, Inc.", ("Etsy",), "NASDAQ", "Consumer Cyclical"),
    SeedStockEntry("CHWY", "Chewy, Inc.", ("Chewy",), "NYSE", "Consumer Cyclical"),
    # Consumer Defensive
    SeedStockEntry("WMT", "Walmart Inc.", ("Walmart", "Sams Club"), "NYSE", "Consumer Defensive"),
    SeedStockEntry("COST", "Costco Wholesale Corp.", ("Costco",), "NASDAQ", "Consumer Defensive"),
    SeedStockEntry("PG", "The Procter & Gamble Company", ("Procter Gamble", "P&G"), "NYSE", "Consumer Defensive"),
    SeedStockEntry("KO", "The Coca-Cola Company", ("Coca-Cola", "Coca Cola", "Coke"), "NYSE", "Consumer Defensive"),
    SeedStockEntry("PEP", "PepsiCo, Inc.", ("Pepsi", "PepsiCo", "Frito-Lay"), "NASDAQ", "Consumer Defensive"),
    SeedStockEntry("TGT", "Target Corp.", ("Target",), "NYSE", "Consumer Defensive"),
    # Healthcare & Biotech
    SeedStockEntry("LLY", "Eli Lilly and Company", ("Eli Lilly", "Lilly", "Mounjaro", "Zepbound"), "NYSE", "Healthcare"),
    SeedStockEntry("NVO", "Novo Nordisk A/S", ("Novo Nordisk", "Ozempic", "Wegovy"), "NYSE", "Healthcare"),
    SeedStockEntry("UNH", "UnitedHealth Group Inc.", ("UnitedHealth", "Optum"), "NYSE", "Healthcare"),
    SeedStockEntry("JNJ", "Johnson & Johnson", ("Johnson and Johnson", "J&J"), "NYSE", "Healthcare"),
    SeedStockEntry("PFE", "Pfizer Inc.", ("Pfizer",), "NYSE", "Healthcare"),
    SeedStockEntry("MRK", "Merck & Co., Inc.", ("Merck", "Keytruda"), "NYSE", "Healthcare"),
    SeedStockEntry("ABBV", "AbbVie Inc.", ("AbbVie",), "NYSE", "Healthcare"),
    SeedStockEntry("TMO", "Thermo Fisher Scientific Inc.", ("Thermo Fisher",), "NYSE", "Healthcare"),
    SeedStockEntry("ISRG", "Intuitive Surgical, Inc.", ("Intuitive Surgical", "da Vinci"), "NASDAQ", "Healthcare"),
    SeedStockEntry("VRTX", "Vertex Pharmaceuticals Inc.", ("Vertex",), "NASDAQ", "Healthcare"),
    SeedStockEntry("MRNA", "Moderna, Inc.", ("Moderna",), "NASDAQ", "Healthcare"),
    SeedStockEntry("HIMS", "Hims & Hers Health, Inc.", ("Hims", "Hims and Hers"), "NYSE", "Healthcare"),
    SeedStockEntry("RXRX", "Recursion Pharmaceuticals, Inc.", ("Recursion", "Recursion Pharma"), "NASDAQ", "Healthcare"),
    SeedStockEntry("NVAX", "Novavax, Inc.", ("Novavax",), "NASDAQ", "Healthcare"),
    # Financial Services & FinTech
    SeedStockEntry("BRK-B", "Berkshire Hathaway Inc. (Class B)", ("Berkshire Hathaway", "Berkshire", "Warren Buffett"), "NYSE", "Financial Services"),
    SeedStockEntry("JPM", "JPMorgan Chase & Co.", ("JPMorgan", "JP Morgan", "Chase"), "NYSE", "Financial Services"),
    SeedStockEntry("V", "Visa Inc.", ("Visa",), "NYSE", "Financial Services"),
    SeedStockEntry("MA", "Mastercard Inc.", ("Mastercard",), "NYSE", "Financial Services"),
    SeedStockEntry("BAC", "Bank of America Corp.", ("Bank of America", "BofA"), "NYSE", "Financial Services"),
    SeedStockEntry("GS", "The Goldman Sachs Group, Inc.", ("Goldman Sachs", "Goldman"), "NYSE", "Financial Services"),
    SeedStockEntry("MS", "Morgan Stanley", ("Morgan Stanley",), "NYSE", "Financial Services"),
    SeedStockEntry("PYPL", "PayPal Holdings, Inc.", ("PayPal", "Venmo"), "NASDAQ", "Financial Services"),
    SeedStockEntry("XYZ", "Block, Inc.", ("Block", "Square", "Cash App"), "NYSE", "Financial Services"),
    SeedStockEntry("COIN", "Coinbase Global, Inc.", ("Coinbase", "Crypto Exchange"), "NASDAQ", "Financial Services"),
    SeedStockEntry("HOOD", "Robinhood Markets, Inc.", ("Robinhood",), "NASDAQ", "Financial Services"),
    SeedStockEntry("SOFI", "SoFi Technologies, Inc.", ("SoFi",), "NASDAQ", "Financial Services"),
    SeedStockEntry("UPST", "Upstart Holdings, Inc.", ("Upstart",), "NASDAQ", "Financial Services"),
    # Industrials & Aerospace & Defense
    SeedStockEntry("GE", "GE Aerospace", ("GE", "General Electric", "GE Aerospace"), "NYSE", "Industrials"),
    SeedStockEntry("CAT", "Caterpillar Inc.", ("Caterpillar",), "NYSE", "Industrials"),
    SeedStockEntry("BA", "The Boeing Company", ("Boeing",), "NYSE", "Industrials"),
    SeedStockEntry("LMT", "Lockheed Martin Corp.", ("Lockheed Martin", "Lockheed"), "NYSE", "Industrials"),
    SeedStockEntry("RTX", "RTX Corp.", ("Raytheon", "RTX"), "NYSE", "Industrials"),
    SeedStockEntry("DE", "Deere & Company", ("John Deere", "Deere"), "NYSE", "Industrials"),
    SeedStockEntry("SPCX", "Space Exploration Technologies Corp.", ("SpaceX", "Starlink", "Falcon 9", "Starship", "Elon Musk"), "NASDAQ", "Industrials"),
    SeedStockEntry("RKLB", "Rocket Lab USA, Inc.", ("Rocket Lab", "Space Launch"), "NASDAQ", "Industrials"),
    SeedStockEntry("ASTS", "AST SpaceMobile, Inc.", ("AST SpaceMobile", "SpaceMobile"), "NASDAQ", "Communication Services"),
    SeedStockEntry("LUNR", "Intuitive Machines, Inc.", ("Intuitive Machines", "Lunar"), "NASDAQ", "Industrials"),
    SeedStockEntry("PL", "Planet Labs PBC", ("Planet Labs", "Earth Observation"), "NYSE", "Technology"),
    SeedStockEntry("SATS", "EchoStar Corp.", ("EchoStar", "HughesNet", "Dish"), "NASDAQ", "Communication Services"),
    SeedStockEntry("DXYZ", "Destiny Tech100 Inc.", ("Destiny Tech100", "Pre-IPO Tech Fund"), "NYSE", "Financial Services"),
    SeedStockEntry("JOBY", "Joby Aviation, Inc.", ("Joby Aviation", "Joby"), "NYSE", "Industrials"),
    # Energy & Renewables
    SeedStockEntry("XOM", "Exxon Mobil Corp.", ("Exxon", "ExxonMobil", "Exxon Mobil"), "NYSE", "Energy"),
    SeedStockEntry("CVX", "Chevron Corp.", ("Chevron",), "NYSE", "Energy"),
    SeedStockEntry("SLB", "SLB (Schlumberger)", ("SLB", "Schlumberger"), "NYSE", "Energy"),
    SeedStockEntry("FSLR", "First Solar, Inc.", ("First Solar",), "NASDAQ", "Energy"),
    SeedStockEntry("ENPH", "Enphase Energy, Inc.", ("Enphase",), "NASDAQ", "Energy"),
    SeedStockEntry("PLUG", "Plug Power Inc.", ("Plug Power",), "NASDAQ", "Energy"),
    # Popular Index & Thematic ETFs
    SeedStockEntry("SPY", "SPDR S&P 500 ETF Trust", ("S&P 500", "SP500", "SPDR"), "NYSE", "ETF"),
    SeedStockEntry("QQQ", "Invesco QQQ Trust (Nasdaq-100)", ("Nasdaq 100", "QQQ", "Invesco"), "NASDAQ", "ETF"),
    SeedStockEntry("VOO", "Vanguard S&P 500 ETF", ("Vanguard S&P 500", "VOO"), "NYSE", "ETF"),
    SeedStockEntry("IWM", "iShares Russell 2000 ETF", ("Russell 2000", "Small Caps ETF"), "NYSE", "ETF"),
    SeedStockEntry("ARKX", "ARK Space Exploration & Innovation ETF", ("ARK Space", "Space ETF"), "BATS", "ETF"),
    SeedStockEntry("UFO", "Procure Space ETF", ("Space ETF", "Procure Space"), "NASDAQ", "ETF"),
)

_POPULAR_ORDER = {
    symbol: idx
    for idx, symbol in enumerate(
        ("AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "JPM", "LLY", "AMD")
    )
}


def normalize_search_text(text: str) -> str:
    """Normalize company names and aliases for accent/punctuation-insensitive matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = ascii_text.lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip()


def seed_stock_directory(db_path: str | None = None) -> int:
    """Idempotently populate SQLite stock_directory with curated companies and aliases."""
    now = time.time()
    rows = [
        (
            entry.symbol,
            entry.name,
            _ALIASES_SEPARATOR.join(entry.aliases),
            entry.exchange,
            entry.sector,
            "seed",
            now,
        )
        for entry in SEED_DIRECTORY_ENTRIES
    ]
    with sqlite_connection(db_path) as conn:
        existing_seed_count = conn.execute(
            "SELECT COUNT(*) FROM stock_directory WHERE source = 'seed'"
        ).fetchone()[0]
        if existing_seed_count == len(SEED_DIRECTORY_ENTRIES):
            return existing_seed_count

        conn.executemany(
            """
            INSERT INTO stock_directory (
                symbol, name, aliases_text, exchange, sector, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                name = excluded.name,
                aliases_text = excluded.aliases_text,
                exchange = excluded.exchange,
                sector = excluded.sector,
                updated_at = excluded.updated_at
            WHERE stock_directory.source = 'seed'
            """,
            rows,
        )
    return len(SEED_DIRECTORY_ENTRIES)


def upsert_directory_entries(
    entries: Sequence[StockSearchResult],
    *,
    db_path: str | None = None,
) -> int:
    """Persist discovered ticker/company entries into SQLite for future offline lookups."""
    valid_rows = []
    now = time.time()
    for item in entries:
        symbol = item.symbol.strip().upper()
        if not _VALID_SYMBOL_RE.fullmatch(symbol) or not item.name.strip():
            continue
        aliases_text = _ALIASES_SEPARATOR.join(
            alias.strip() for alias in item.aliases if alias and alias.strip()
        )
        valid_rows.append(
            (
                symbol,
                item.name.strip(),
                aliases_text,
                item.exchange.strip(),
                item.sector.strip(),
                item.source.strip() or "yfinance",
                now,
            )
        )

    if not valid_rows:
        return 0

    with sqlite_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO stock_directory (
                symbol, name, aliases_text, exchange, sector, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO NOTHING
            """,
            valid_rows,
        )
    return len(valid_rows)


def search_local_directory(
    query: str,
    *,
    limit: int = 8,
    db_path: str | None = None,
) -> list[StockSearchResult]:
    """Search the local SQLite stock directory by symbol, company name, or alias."""
    seed_stock_directory(db_path)
    safe_limit = max(1, min(int(limit), 25))
    raw_query = query.strip()

    with sqlite_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT symbol, name, aliases_text, exchange, sector, source FROM stock_directory"
        ).fetchall()

    if not raw_query:
        ordered = sorted(
            rows,
            key=lambda row: (_POPULAR_ORDER.get(row["symbol"], 999), row["symbol"]),
        )
        return [_row_to_search_result(row) for row in ordered[:safe_limit]]

    query_norm = normalize_search_text(raw_query)
    if not query_norm:
        return []
    query_tokens = query_norm.split()
    symbol_query = raw_query.upper()

    scored: list[tuple[int, int, str, StockSearchResult]] = []
    for row in rows:
        score = _score_directory_match(
            raw_symbol_query=symbol_query,
            query_norm=query_norm,
            query_tokens=query_tokens,
            symbol=row["symbol"],
            name=row["name"],
            aliases_text=row["aliases_text"],
        )
        if score > 0:
            popularity = _POPULAR_ORDER.get(row["symbol"], 999)
            scored.append((score, -popularity, row["symbol"], _row_to_search_result(row)))

    scored.sort(key=lambda entry: (-entry[0], -entry[1], len(entry[2]), entry[2]))
    return [entry[3] for entry in scored[:safe_limit]]


def search_live_yahoo(
    query: str,
    *,
    limit: int = 8,
    search_factory: Callable[..., Any] | None = None,
) -> list[StockSearchResult]:
    """Query Yahoo Finance Search for companies not yet present in SQLite."""
    cleaned = query.strip()
    if len(cleaned) < 2:
        return []

    factory = search_factory or yf.Search
    try:
        search_obj = factory(
            cleaned,
            max_results=limit,
            news_count=0,
            lists_count=0,
            timeout=5.0,
            raise_errors=False,
        )
        quotes = getattr(search_obj, "quotes", None) or []
    except RECOVERABLE_YAHOO_ERRORS as exc:
        logger.debug("Yahoo Search failed for %r: %s", cleaned, exc)
        return []

    results: list[StockSearchResult] = []
    seen_symbols: set[str] = set()
    for quote in quotes:
        parsed = _parse_yahoo_quote(quote)
        if parsed is None or parsed.symbol in seen_symbols:
            continue
        seen_symbols.add(parsed.symbol)
        results.append(parsed)
        if len(results) >= limit:
            break
    return results


async def search_stocks_async(
    query: str,
    *,
    limit: int = 8,
    include_live: bool = True,
    db_path: str | None = None,
    search_factory: Callable[..., Any] | None = None,
) -> list[StockSearchResult]:
    """Search SQLite directory first, falling back to Yahoo Search and learning new entries."""
    safe_limit = max(1, min(int(limit), 25))
    local_results = await asyncio.to_thread(
        search_local_directory,
        query,
        limit=safe_limit,
        db_path=db_path,
    )

    if not include_live or len(local_results) >= safe_limit or len(query.strip()) < 2:
        return local_results

    try:
        live_results = await asyncio.wait_for(
            asyncio.to_thread(
                search_live_yahoo,
                query,
                limit=safe_limit,
                search_factory=search_factory,
            ),
            timeout=5.0,
        )
    except (TimeoutError, *RECOVERABLE_YAHOO_ERRORS):
        return local_results

    if live_results:
        await asyncio.to_thread(upsert_directory_entries, live_results, db_path=db_path)

    merged: list[StockSearchResult] = list(local_results)
    seen = {item.symbol for item in merged}
    for item in live_results:
        if item.symbol in seen:
            continue
        seen.add(item.symbol)
        merged.append(item)
        if len(merged) >= safe_limit:
            break
    return merged


def _score_directory_match(
    *,
    raw_symbol_query: str,
    query_norm: str,
    query_tokens: Sequence[str],
    symbol: str,
    name: str,
    aliases_text: str,
) -> int:
    symbol_upper = symbol.upper()
    symbol_norm = normalize_search_text(symbol)
    name_norm = normalize_search_text(name)
    alias_norms = [normalize_search_text(part) for part in aliases_text.split(_ALIASES_SEPARATOR) if part]
    combined_norm = " ".join(part for part in (symbol_norm, name_norm, *alias_norms) if part)

    if raw_symbol_query == symbol_upper:
        return 1000
    if " " not in raw_symbol_query and symbol_upper.startswith(raw_symbol_query):
        return 920 - min(len(symbol_upper), 20)

    if any(alias == query_norm for alias in alias_norms) or name_norm == query_norm:
        return 880

    name_words = name_norm.split()
    alias_words = [word for alias in alias_norms for word in alias.split()]
    if name_norm.startswith(query_norm) or any(alias.startswith(query_norm) for alias in alias_norms):
        return 830

    if not all(token in combined_norm for token in query_tokens):
        return 0

    first_token = query_tokens[0]
    if any(word.startswith(first_token) for word in name_words):
        return 760
    if any(word.startswith(first_token) for word in alias_words):
        return 720
    if query_norm in name_norm:
        return 660
    if any(query_norm in alias for alias in alias_norms):
        return 620
    return 540


def _parse_yahoo_quote(quote: Any) -> StockSearchResult | None:
    if not isinstance(quote, dict):
        return None
    raw_symbol = str(quote.get("symbol") or "").strip().upper()
    if not _VALID_SYMBOL_RE.fullmatch(raw_symbol):
        return None
    quote_type = str(quote.get("quoteType") or "").strip().upper()
    if quote_type and quote_type not in _ALLOWED_QUOTE_TYPES:
        return None

    short_name = str(quote.get("shortname") or "").strip()
    long_name = str(quote.get("longname") or "").strip()
    display_name = short_name or long_name or raw_symbol
    aliases: Iterable[str] = (
        [long_name] if long_name and long_name != display_name else []
    )
    exchange = str(quote.get("exchDisp") or quote.get("exchange") or "").strip()
    sector = str(quote.get("sectorDisp") or quote.get("sector") or "").strip()

    return StockSearchResult(
        symbol=raw_symbol,
        name=display_name,
        aliases=list(aliases),
        exchange=exchange,
        sector=sector,
        source="yfinance",
    )


def _row_to_search_result(row: Any) -> StockSearchResult:
    raw_aliases = str(row["aliases_text"] or "")
    aliases = [part.strip() for part in raw_aliases.split(_ALIASES_SEPARATOR) if part.strip()]
    return StockSearchResult(
        symbol=row["symbol"],
        name=row["name"],
        aliases=aliases,
        exchange=row["exchange"] or "",
        sector=row["sector"] or "",
        source=row["source"] or "seed",
    )
