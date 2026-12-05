"""
Shared pytest fixtures and strict database/Redis test-isolation guards.

All tests must execute against an isolated test PostgreSQL database
(TEST_DATABASE_URL) and isolated Redis DB (TEST_REDIS_URL). Pytest refuses
to start if TEST_DATABASE_URL is missing, non-local, or matches the shared
application DATABASE_URL.
"""

from __future__ import annotations

import asyncio
import os
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings

_ALLOWED_TEST_HOSTS = {
    "localhost",
    "127.0.0.1",
    "::1",
    "db",
    "host.docker.internal",  # Local Docker host gateway for the isolated test DB.
}


def _db_identity(url: str) -> tuple[str, int, str]:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    port = parsed.port or 5432
    dbname = parsed.path.lstrip("/")
    return host, port, dbname


def _redis_identity(url: str) -> tuple[str, int, str]:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    port = parsed.port or 6379
    db_index = parsed.path.lstrip("/") or "0"
    return host, port, db_index


def _enforce_test_isolation() -> tuple[str, str]:
    """Validate TEST_DATABASE_URL / TEST_REDIS_URL and bind process settings."""
    # Read fresh settings before any overrides to capture live app DATABASE_URL.
    get_settings.cache_clear()
    base_settings = get_settings()

    app_db_url = base_settings.DATABASE_URL
    test_db_url = os.environ.get("TEST_DATABASE_URL") or base_settings.TEST_DATABASE_URL

    if not test_db_url:
        pytest.exit(
            "REFUSING TO RUN TESTS: TEST_DATABASE_URL is not configured. "
            "Set TEST_DATABASE_URL to an isolated local test database.",
            returncode=2,
        )

    test_host, test_port, test_name = _db_identity(test_db_url)
    app_host, app_port, app_name = _db_identity(app_db_url)

    if "supabase" in test_host or test_host not in _ALLOWED_TEST_HOSTS:
        pytest.exit(
            f"REFUSING TO RUN TESTS: TEST_DATABASE_URL host '{test_host}' is not an isolated local test host.",
            returncode=2,
        )

    if (test_host, test_port, test_name) == (app_host, app_port, app_name):
        pytest.exit(
            f"REFUSING TO RUN TESTS: TEST_DATABASE_URL ({test_host}:{test_port}/{test_name}) "
            "matches the shared application DATABASE_URL.",
            returncode=2,
        )

    test_redis_url = os.environ.get("TEST_REDIS_URL") or base_settings.TEST_REDIS_URL
    if _redis_identity(test_redis_url) == _redis_identity(base_settings.REDIS_URL):
        pytest.exit(
            f"REFUSING TO RUN TESTS: TEST_REDIS_URL ({test_redis_url}) must use a separate Redis DB from REDIS_URL.",
            returncode=2,
        )

    # Normalize asyncpg scheme if caller passed postgresql://
    if test_db_url.startswith("postgresql://"):
        test_db_url = test_db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif test_db_url.startswith("postgres://"):
        test_db_url = test_db_url.replace("postgres://", "postgresql+asyncpg://", 1)

    os.environ["TESTING"] = "1"
    os.environ["DATABASE_URL"] = test_db_url
    os.environ["REDIS_URL"] = test_redis_url
    get_settings.cache_clear()

    # If app.database was already imported prior to conftest, rebind its engine to NullPool test DB.
    import sys

    if "app.database" in sys.modules:
        import app.database as app_db

        new_engine = create_async_engine(test_db_url, poolclass=NullPool, echo=False)
        app_db.engine = new_engine
        app_db.AsyncSessionLocal = async_sessionmaker(
            bind=new_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        app_db.settings = get_settings()

    return test_db_url, test_redis_url


_TEST_DB_URL, _TEST_REDIS_URL = _enforce_test_isolation()
_test_host, _test_port, _test_db_name = _db_identity(_TEST_DB_URL)
_redis_host, _redis_port, _redis_db = _redis_identity(_TEST_REDIS_URL)

_test_engine = create_async_engine(_TEST_DB_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def pytest_report_header(config):
    return (
        f"isolated test db: {_test_host}:{_test_port}/{_test_db_name} | "
        f"isolated test redis: {_redis_host}:{_redis_port}/{_redis_db}"
    )


def _run_private_loop(coro) -> None:
    """Run an async helper on a private event loop without altering MainThread state."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(scope="session", autouse=True)
def _isolated_resources_lifecycle():
    """Flush only the isolated test Redis DB and dispose test engines cleanly."""
    from app.services.cache_service import cache_service

    async def _clean_redis():
        await cache_service.clear_all()
        await cache_service.close()

    _run_private_loop(_clean_redis())
    yield
    _run_private_loop(_clean_redis())
    _run_private_loop(_test_engine.dispose())


@pytest_asyncio.fixture
async def db() -> AsyncSession:
    """Yield an async session whose transaction is always rolled back."""
    async with _TestSession() as session:
        try:
            yield session
        finally:
            await session.rollback()
