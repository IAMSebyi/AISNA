import re

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.services.news_collector import get_news_collector

router = APIRouter()

SYMBOL_PATTERN = re.compile(r"^[A-Z0-9.-]{1,12}$")


class NewsSyncRequest(BaseModel):
    symbols: list[str] | None = None


class SymbolSyncOutcomeResponse(BaseModel):
    symbol: str
    status: str
    provider: str | None = None
    fetched_count: int
    new_articles_inserted: int
    articles_classified: int
    skipped_irrelevant: int


class NewsSyncResponse(BaseModel):
    symbols_processed: int
    new_articles_inserted: int
    articles_classified: int
    pruned_archived: int
    pruned_deleted: int
    outcomes: list[SymbolSyncOutcomeResponse]


@router.post("/sync", response_model=NewsSyncResponse)
async def trigger_news_sync(
    request: NewsSyncRequest | None = None,
    limit: int = Query(default=5, ge=1, le=20),
):
    normalized_symbols: list[str] | None = None
    if request and request.symbols is not None:
        normalized_symbols = []
        for raw_symbol in request.symbols:
            candidate = raw_symbol.strip().upper()
            if not SYMBOL_PATTERN.fullmatch(candidate):
                raise HTTPException(
                    status_code=400,
                    detail="Ticker symbol must be 1-12 characters and contain only letters, numbers, dots, or hyphens.",
                )
            normalized_symbols.append(candidate)

    collector = get_news_collector()
    summary = await collector.run_cycle(batch_size=limit, symbols=normalized_symbols)
    return summary.to_dict()
