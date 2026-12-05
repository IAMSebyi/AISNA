import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.api import api_router
from app.core.config import settings
from app.db.database import init_database
from app.services.news_collector import get_news_collector

logger = logging.getLogger(__name__)


async def _news_sync_loop() -> None:
    """Periodic background loop collecting news for due watched symbols."""
    while True:
        try:
            collector = get_news_collector()
            summary = await collector.run_cycle()
            logger.info(
                "News sync cycle completed: processed=%d new=%d classified=%d archived=%d",
                summary.symbols_processed,
                summary.new_articles_inserted,
                summary.articles_classified,
                summary.pruned_archived,
            )
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            logger.error("Background news sync cycle failed: %s", exc)

        await asyncio.sleep(max(1, settings.NEWS_SYNC_INTERVAL_SECONDS))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_database()
    task: asyncio.Task[None] | None = None
    if settings.NEWS_SYNC_ENABLED:
        task = asyncio.create_task(_news_sync_loop())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# Set all CORS enabled origins
if settings.BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.BACKEND_CORS_ORIGINS],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/health", tags=["health"])
def health_check():
    return {"status": "ok", "version": "1.0.0"}
