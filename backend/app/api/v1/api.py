from fastapi import APIRouter

from app.api.v1.endpoints import (
    analysis,
    analysis_archive,
    news_sync,
    portfolio,
    portfolio_crud,
    profile,
    stocks,
)

api_router = APIRouter()
api_router.include_router(news_sync.router, prefix="/stocks", tags=["stocks"])
api_router.include_router(stocks.router, prefix="/stocks", tags=["stocks"])
api_router.include_router(analysis.router, prefix="/analysis", tags=["analysis"])
api_router.include_router(analysis_archive.router, prefix="/analysis", tags=["analysis"])
api_router.include_router(portfolio.router, prefix="/analysis", tags=["portfolio"])
api_router.include_router(portfolio_crud.router, prefix="/portfolio", tags=["portfolio"])
api_router.include_router(profile.router, prefix="/profile", tags=["profile"])
