from fastapi import APIRouter, HTTPException, Query, status

from app.schemas.news_summary import validate_symbol
from app.schemas.persistence import (
    DeleteItemResponse,
    PortfolioTransactionBulkRequest,
    PortfolioTransactionBulkResponse,
    PortfolioTransactionClearResponse,
    PortfolioTransactionCreate,
    PortfolioTransactionRecord,
)
from app.services.persistence_repository import PortfolioRepository

router = APIRouter()


def get_portfolio_repository() -> PortfolioRepository:
    return PortfolioRepository()


@router.get("/transactions", response_model=list[PortfolioTransactionRecord])
def list_portfolio_transactions(symbol: str | None = Query(default=None, max_length=12)):
    normalized_symbol: str | None = None
    if symbol is not None and symbol.strip():
        try:
            normalized_symbol = validate_symbol(symbol)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    repo = get_portfolio_repository()
    return repo.list_transactions(symbol=normalized_symbol)


@router.post(
    "/transactions",
    response_model=PortfolioTransactionRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_portfolio_transaction(payload: PortfolioTransactionCreate):
    repo = get_portfolio_repository()
    return repo.create_transaction(payload)


@router.post("/transactions/bulk", response_model=PortfolioTransactionBulkResponse)
def bulk_import_portfolio_transactions(payload: PortfolioTransactionBulkRequest):
    repo = get_portfolio_repository()
    imported, skipped, transactions = repo.bulk_upsert_transactions(payload.transactions)
    return PortfolioTransactionBulkResponse(
        imported=imported,
        skipped=skipped,
        transactions=transactions,
    )


@router.delete("/transactions", response_model=PortfolioTransactionClearResponse)
def clear_portfolio_transactions():
    repo = get_portfolio_repository()
    deleted = repo.clear_transactions()
    return PortfolioTransactionClearResponse(deleted=deleted)


@router.delete("/transactions/{transaction_id}", response_model=DeleteItemResponse)
def delete_portfolio_transaction(transaction_id: str):
    repo = get_portfolio_repository()
    deleted = repo.delete_transaction(transaction_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Portfolio transaction '{transaction_id}' was not found.",
        )
    return DeleteItemResponse(deleted=True, id=transaction_id)
