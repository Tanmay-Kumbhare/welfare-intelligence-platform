"""
Application configuration.
All settings are read from environment variables (or backend/.env).
No configuration values are hardcoded here.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_ENV_FILE = _BACKEND_DIR / ".env"


def _normalize_asyncpg_url(url: str) -> str:
    """Ensure asyncpg driver scheme is present for async SQLAlchemy engines."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


class Settings(BaseSettings):
    """
    Central settings class.  Values are loaded from environment variables
    or from backend/.env (via dotenv_path in model_config).
    """

    model_config = SettingsConfigDict(
        env_file=(str(_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        # backend/.env carries keys for adjacent subsystems (supabase, redis,
        # llm routing) that Settings itself does not declare — ignore them
        # instead of failing startup with extra_forbidden errors.
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------
    # Accepts both direct (port 5432) and pooler (port 6543) connection strings.
    # Changing connection mode requires only a DATABASE_URL change in .env.
    DATABASE_URL: str
    TEST_DATABASE_URL: str | None = None
    BACKGROUND_JOBS_ENABLED: bool = True
    BACKGROUND_JOB_POLL_SECONDS: float = 2.0
    # Monitoring runs opportunistically in the API lifespan. On platforms that
    # sleep the web service, this is best-effort; manual checks still enqueue
    # durable jobs when the scheduler is disabled.
    SOURCE_MONITORING_SCHEDULER_ENABLED: bool = True

    @field_validator("DATABASE_URL", mode="after")
    @classmethod
    def assemble_db_url(cls, v: str) -> str:
        """Ensure asyncpg driver scheme is present for async SQLAlchemy engine."""
        return _normalize_asyncpg_url(v)

    @field_validator("TEST_DATABASE_URL", mode="after")
    @classmethod
    def assemble_test_db_url(cls, v: str | None) -> str | None:
        """Normalize optional isolated test database URL."""
        if v is None or not v.strip():
            return None
        return _normalize_asyncpg_url(v.strip())

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------
    APP_ENV: str = "development"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    TESTING: bool = False
    SQL_ECHO: bool = False

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    # Stored as a comma-separated string in .env, parsed to a list here.
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    # ------------------------------------------------------------------
    # Connection pool
    # ------------------------------------------------------------------
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10

    # ------------------------------------------------------------------
    # Reference Data Cache & Redis
    # ------------------------------------------------------------------
    CACHE_ENABLED: bool = True
    CACHE_TTL_SECONDS: int = 300
    REDIS_URL: str = "redis://localhost:6379/0"
    TEST_REDIS_URL: str = "redis://localhost:6379/15"
    REDIS_CACHE_ENABLED: bool = True
    # Sized per worker at ~2x DB capacity (DB_POOL_SIZE + DB_MAX_OVERFLOW = 30
    # in .env) and above the P2-B 50-concurrent-request single-worker ceiling.
    # For 4-8 workers, total sockets (256-512) stay <6% of Redis maxclients=10000.
    REDIS_POOL_MAX_CONNECTIONS: int = 64
    REDIS_POOL_BLOCKING: bool = True
    REDIS_POOL_TIMEOUT_SECONDS: float = 0.25
    REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS: float = 0.5
    REDIS_SOCKET_TIMEOUT_SECONDS: float = 1.5

    # ------------------------------------------------------------------
    # Google OAuth (configured via environment variables)
    # ------------------------------------------------------------------
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:5173/auth/callback"

    # ------------------------------------------------------------------
    # DigiLocker OAuth (configured via environment variables)
    # ------------------------------------------------------------------
    DIGILOCKER_CLIENT_ID: str = ""
    DIGILOCKER_CLIENT_SECRET: str = ""
    DIGILOCKER_REDIRECT_URI: str = "http://localhost:5173/auth/callback"
    DIGILOCKER_BASE_URL: str = "https://digilocker.meripehchaan.gov.in"

    # ------------------------------------------------------------------
    # Multilingual Translation (server-side only — never expose keys)
    # ------------------------------------------------------------------
    TRANSLATION_ENABLED: bool = True
    TRANSLATION_PROVIDER: str = "indictrans2"
    INDICTRANS2_MODEL_ID: str = "ai4bharat/indictrans2-en-indic-dist-200M"
    INDICTRANS2_MODEL_DIR: str = ""
    INDICTRANS2_INDIC_EN_MODEL_ID: str = "ai4bharat/indictrans2-indic-en-dist-200M"
    INDICTRANS2_INDIC_EN_MODEL_DIR: str = ""
    HF_TOKEN: str = ""
    INDICTRANS2_DEVICE: str = "cpu"
    INDICTRANS2_QUANTIZE_INT8: bool = True
    INDICTRANS2_CPU_THREADS: int = 4
    INDICTRANS2_NUM_BEAMS: int = 1
    INDICTRANS2_MAX_BATCH_SIZE: int = 8
    INDICTRANS2_MAX_LENGTH: int = 256
    INDICTRANS2_MIN_FREE_RAM_MB: int = 1200
    TRANSLATION_SQLITE_CACHE_PATH: str = ".cache/indictrans2_cache.sqlite3"
    GOOGLE_TRANSLATE_API_KEY: str = ""
    GOOGLE_TRANSLATE_ENDPOINT: str = (
        "https://translation.googleapis.com/language/translate/v2"
    )
    TRANSLATION_TIMEOUT_SECONDS: float = 15.0
    TRANSLATION_CACHE_TTL_SECONDS: int = 86400
    TRANSLATION_MAX_BATCH_SIZE: int = 100
    TRANSLATION_MAX_KEYS_PER_REQUEST: int = 1500
    TRANSLATION_MAX_CHARS_PER_REQUEST: int = 50000
    TRANSLATION_DAILY_CHAR_LIMIT: int = 100000
    TRANSLATION_MONTHLY_CHAR_LIMIT: int = 450000
    TRANSLATION_RATE_LIMIT_REQUESTS: int = 60
    TRANSLATION_RATE_LIMIT_WINDOW_SECONDS: int = 60
    # Document File Storage (Phase 1A: Person 2)
    # ------------------------------------------------------------------
    DOCUMENT_STORAGE_DIR: str = str(_BACKEND_DIR / "storage" / "documents")
    MAX_DOCUMENT_FILE_SIZE_BYTES: int = 10 * 1024 * 1024  # 10 MB default

    # ------------------------------------------------------------------
    # Document OCR Settings (Phase 2: Person 2)
    # ------------------------------------------------------------------
    TESSERACT_CMD: str | None = None
    OCR_MAX_PAGES: int = 10
    OCR_TIMEOUT_SECONDS: int = 30
    OCR_MIN_DIGITAL_TEXT_CHARS: int = 50
    CPU_EXECUTOR_MAX_WORKERS: int = 4
    OCR_MAX_CONCURRENCY: int = 2
    OCR_MAX_QUEUE_WAITERS: int = 8
    OCR_QUEUE_WAIT_TIMEOUT_SECONDS: float = 30.0
    OCR_PREVIEW_RATE_LIMIT_REQUESTS: int = 15
    OCR_PREVIEW_RATE_LIMIT_WINDOW_SECONDS: int = 60

    # ------------------------------------------------------------------
    # Security, Cryptography, Session Cookies & Auth Rate Limiting
    # ------------------------------------------------------------------
    AUTH_SECRET_KEY: str = ""
    DOCUMENT_ENCRYPTION_KEY: str = ""
    DATA_ENCRYPTION_KEY: str = ""

    AUTH_COOKIE_NAME: str = "vidyasetu_session"
    AUTH_COOKIE_SECURE: bool | None = None
    AUTH_COOKIE_SAMESITE: str = "lax"

    AUTH_RATE_LIMIT_REQUESTS: int = 15
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 60

    DB_SSL_REQUIRE_REMOTE: bool = True

    # ------------------------------------------------------------------
    # RAG Chatbot & LLM Settings
    # ------------------------------------------------------------------
    GOOGLE_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-flash-latest"
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    RAG_EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    RAG_EMBEDDING_DIM: int = 384
    EMBED_MAX_CONCURRENCY: int = 4
    EMBED_MAX_QUEUE_WAITERS: int = 16

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------
    @property
    def cors_origins_list(self) -> List[str]:
        """Return CORS_ORIGINS as a Python list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    @property
    def is_development(self) -> bool:
        return self.APP_ENV.lower() == "development"

    @property
    def is_testing(self) -> bool:
        return self.TESTING or self.APP_ENV.lower() == "test"

    @property
    def document_storage_path(self) -> Path:
        """Return resolved Path for DOCUMENT_STORAGE_DIR and ensure it exists."""
        p = Path(self.DOCUMENT_STORAGE_DIR).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return a cached Settings instance.
    The cache is invalidated only on process restart, which is correct
    behaviour for a long-running FastAPI application.
    """
    return Settings()
