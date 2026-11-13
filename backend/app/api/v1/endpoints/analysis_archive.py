from fastapi import APIRouter, HTTPException, Query, status

from app.schemas.news_summary import validate_symbol
from app.schemas.persistence import (
    AnalysisArchiveBulkRequest,
    AnalysisArchiveBulkResponse,
    AnalysisArchiveClearResponse,
    AnalysisArchiveCreate,
    AnalysisArchiveRecord,
    DeleteItemResponse,
)
from app.services.persistence_repository import AnalysisArchiveRepository

router = APIRouter()


def get_analysis_archive_repository() -> AnalysisArchiveRepository:
    return AnalysisArchiveRepository()


@router.get("/archive", response_model=list[AnalysisArchiveRecord])
def list_analysis_archive(
    symbol: str | None = Query(default=None, max_length=12),
    limit: int = Query(default=12, ge=1, le=100),
):
    normalized_symbol: str | None = None
    if symbol is not None and symbol.strip():
        try:
            normalized_symbol = validate_symbol(symbol)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    repo = get_analysis_archive_repository()
    return repo.list_analyses(symbol=normalized_symbol, limit=limit)


@router.post(
    "/archive",
    response_model=AnalysisArchiveRecord,
    status_code=status.HTTP_201_CREATED,
)
def save_analysis_archive_record(payload: AnalysisArchiveCreate):
    repo = get_analysis_archive_repository()
    return repo.save_analysis(payload)


@router.post("/archive/bulk", response_model=AnalysisArchiveBulkResponse)
def bulk_import_analysis_archive(payload: AnalysisArchiveBulkRequest):
    repo = get_analysis_archive_repository()
    imported, skipped, records = repo.bulk_upsert_analyses(payload.records)
    return AnalysisArchiveBulkResponse(
        imported=imported,
        skipped=skipped,
        records=records,
    )


@router.delete("/archive/{record_id}", response_model=DeleteItemResponse)
def delete_analysis_archive_record(record_id: str):
    repo = get_analysis_archive_repository()
    deleted = repo.delete_analysis(record_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Saved analysis record '{record_id}' was not found.",
        )
    return DeleteItemResponse(deleted=True, id=record_id)


@router.delete("/archive", response_model=AnalysisArchiveClearResponse)
def clear_analysis_archive():
    repo = get_analysis_archive_repository()
    deleted = repo.clear_analyses()
    return AnalysisArchiveClearResponse(deleted=deleted)
