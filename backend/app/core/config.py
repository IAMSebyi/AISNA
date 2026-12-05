
from pydantic import ConfigDict
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = ConfigDict(case_sensitive=True, env_file=".env")

    PROJECT_NAME: str = "AISNA - AI Stock News Analyzer"
    API_V1_STR: str = "/api/v1"
    
    # CORS
    BACKEND_CORS_ORIGINS: list[str] = ["http://localhost:5173"]
    ALPHA_VANTAGE_API_KEY: str = "demo"
    NEWS_CACHE_TTL_SECONDS: int = 3600
    NEWS_CACHE_DIR: str = ".cache/news"
    DATABASE_PATH: str | None = None
    NEWS_DB_PATH: str | None = None
    NEWS_CACHE_ENABLED: bool = True
    NEWS_SYNC_ENABLED: bool = False
    NEWS_SYNC_INTERVAL_SECONDS: int = 3600
    NEWS_SYNC_BATCH_SIZE: int = 5
    NEWS_SYNC_BACKOFF_SECONDS: int = 7200
    NEWS_SYNC_DEFAULT_WATCHLIST: str = "AAPL,MSFT,NVDA,GOOGL,AMZN,META,TSLA"
    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str = "gpt-5.4-mini"
    OPENAI_REASONING_EFFORT: str = "low"
    OPENAI_TIMEOUT_SECONDS: float = 30.0

settings = Settings()
