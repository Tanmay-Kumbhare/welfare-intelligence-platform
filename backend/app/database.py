"""
Async SQLAlchemy engine and session factory.
All database access flows through the get_db() dependency injected into routes.
"""

from __future__ import annotations

import time as _time
from typing import Any, AsyncGenerator
from urllib.parse import urlparse

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import NullPool

from app.config import get_settings

_UNCOMMITTED_WRITES_KEY = "_has_uncommitted_writes"


@event.listens_for(Session, "after_flush")
def _mark_uncommitted_writes_on_flush(session: Session, flush_context: Any) -> None:
    session.info[_UNCOMMITTED_WRITES_KEY] = True


@event.listens_for(Session, "do_orm_execute")
def _mark_uncommitted_writes_on_dml(execute_state: Any) -> None:
    if execute_state.is_insert or execute_state.is_update or execute_state.is_delete:
        execute_state.session.info[_UNCOMMITTED_WRITES_KEY] = True


@event.listens_for(Session, "after_commit")
def _clear_uncommitted_writes_on_commit(session: Session) -> None:
    session.info[_UNCOMMITTED_WRITES_KEY] = False


@event.listens_for(Session, "after_rollback")
@event.listens_for(Session, "after_soft_rollback")
def _clear_uncommitted_writes_on_rollback(session: Session, *args: Any) -> None:
    session.info[_UNCOMMITTED_WRITES_KEY] = False
    from app.services.cache_service import clear_post_commit_cache_invalidations

    clear_post_commit_cache_invalidations(session)


def session_has_uncommitted_writes(db: Any) -> bool:
    """Return True if the session has flushed/executed writes not yet committed."""
    info = getattr(db, "info", None)
    if isinstance(info, dict) and info.get(_UNCOMMITTED_WRITES_KEY):
        return True
    return bool(getattr(db, "new", None) or getattr(db, "dirty", None) or getattr(db, "deleted", None))

settings = get_settings()

_LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "host.docker.internal"}


def _build_connect_args(url: str) -> dict[str, Any]:
    """Require TLS when connecting asyncpg to non-local PostgreSQL (e.g. Supabase)."""
    if not getattr(settings, "DB_SSL_REQUIRE_REMOTE", True):
        return {}
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host or host in _LOCAL_DB_HOSTS:
        return {}
    if "ssl=" in url or "sslmode=" in url:
        return {}
    return {"ssl": "require"}


# ------------------------------------------------------------------
# Engine
# ------------------------------------------------------------------
# Under test mode (TESTING=1 / APP_ENV=test), NullPool prevents cross-loop
# asyncpg connection reuse across TestClient and pytest-asyncio event loops.
_connect_args = _build_connect_args(settings.DATABASE_URL)

if settings.is_testing:
    engine = create_async_engine(
        settings.DATABASE_URL,
        poolclass=NullPool,
        connect_args=_connect_args,
        echo=False,
    )
else:
    # pool_pre_ping=True: reconnect automatically after idle disconnects
    #   (common with Supabase which closes idle connections after ~5 min)
    engine = create_async_engine(
        settings.DATABASE_URL,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_pre_ping=True,
        connect_args=_connect_args,
        echo=settings.SQL_ECHO,
    )

# ------------------------------------------------------------------
# Session factory
# ------------------------------------------------------------------
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# ------------------------------------------------------------------
# Database pool & session lifecycle observability (non-blocking)
# ------------------------------------------------------------------
_READ_RELEASED_KEY = "_p2c3_read_released"
_MANAGED_BY_GET_DB_KEY = "_managed_by_get_db"
_WROTE_IN_REQUEST_KEY = "_p2c4b_wrote_in_request"

_db_metrics: dict[str, int | float] = {
    "checkouts": 0,
    "checkins": 0,
    "checkout_wait_ms_total": 0.0,
    "checkout_wait_max_ms": 0.0,
    "read_commits_skipped": 0,
    "write_commits": 0,
    "rollbacks": 0,
}


@event.listens_for(engine.pool, "checkout")
def _record_pool_checkout(dbapi_conn: Any, conn_record: Any, conn_proxy: Any) -> None:
    _db_metrics["checkouts"] = int(_db_metrics["checkouts"]) + 1


@event.listens_for(engine.pool, "checkin")
def _record_pool_checkin(dbapi_conn: Any, conn_record: Any) -> None:
    _db_metrics["checkins"] = int(_db_metrics["checkins"]) + 1


if hasattr(engine.pool, "_do_get"):
    _orig_pool_do_get = engine.pool._do_get

    def _instrumented_pool_do_get() -> Any:
        t0 = _time.perf_counter()
        try:
            return _orig_pool_do_get()
        finally:
            wait_ms = (_time.perf_counter() - t0) * 1000.0
            _db_metrics["checkout_wait_ms_total"] = float(_db_metrics["checkout_wait_ms_total"]) + wait_ms
            if wait_ms > float(_db_metrics["checkout_wait_max_ms"]):
                _db_metrics["checkout_wait_max_ms"] = wait_ms

    engine.pool._do_get = _instrumented_pool_do_get  # type: ignore[method-assign]


def get_db_pool_stats() -> dict[str, Any]:
    """Return safe, non-blocking SQLAlchemy pool and transaction metrics."""
    pool = engine.pool
    size_fn = getattr(pool, "size", None)
    checkedout_fn = getattr(pool, "checkedout", None)
    checkedin_fn = getattr(pool, "checkedin", None)
    overflow_fn = getattr(pool, "overflow", None)
    raw_overflow = overflow_fn() if callable(overflow_fn) else 0
    return {
        "pool_type": type(pool).__name__,
        "pool_size": size_fn() if callable(size_fn) else 0,
        "max_overflow": int(getattr(pool, "_max_overflow", 0) or 0),
        "checked_out": checkedout_fn() if callable(checkedout_fn) else 0,
        "checked_in": checkedin_fn() if callable(checkedin_fn) else 0,
        "overflow": max(0, int(raw_overflow)),
        "checkouts": int(_db_metrics["checkouts"]),
        "checkins": int(_db_metrics["checkins"]),
        "checkout_wait_ms_total": round(float(_db_metrics["checkout_wait_ms_total"]), 3),
        "checkout_wait_max_ms": round(float(_db_metrics["checkout_wait_max_ms"]), 3),
        "read_commits_skipped": int(_db_metrics["read_commits_skipped"]),
        "write_commits": int(_db_metrics["write_commits"]),
        "rollbacks": int(_db_metrics["rollbacks"]),
    }


def reset_db_pool_metrics() -> None:
    """Reset cumulative DB pool/session metrics (used by tests and benchmarks)."""
    for key, val in list(_db_metrics.items()):
        _db_metrics[key] = 0.0 if isinstance(val, float) else 0


# ------------------------------------------------------------------
# Declarative base shared by all models
# ------------------------------------------------------------------
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""
    pass


# ------------------------------------------------------------------
# FastAPI dependency
# ------------------------------------------------------------------
def is_managed_by_get_db(db: Any) -> bool:
    """Return True only when the session is owned by our request `get_db()` lifecycle."""
    if db is None or not isinstance(db, AsyncSession):
        return False
    info = getattr(db, "info", None)
    return isinstance(info, dict) and bool(info.get(_MANAGED_BY_GET_DB_KEY))


async def release_read_only_session(db: Any) -> bool:
    """
    End a clean read-only transaction and return its pooled connection early,
    before Redis I/O or response serialization. No-op when uncommitted writes exist.
    """
    if db is None or not isinstance(db, AsyncSession):
        return False
    info = getattr(db, "info", None)
    if isinstance(info, dict) and info.get(_READ_RELEASED_KEY):
        return True
    if session_has_uncommitted_writes(db):
        return False
    if db.in_transaction():
        await db.rollback()
    await db.close()
    if isinstance(info, dict):
        info[_READ_RELEASED_KEY] = True
    if not (isinstance(info, dict) and info.get(_WROTE_IN_REQUEST_KEY)):
        _db_metrics["read_commits_skipped"] = int(_db_metrics["read_commits_skipped"]) + 1
    return True


async def commit_and_release_session(db: Any) -> bool:
    """
    Commit pending writes, return the pooled DB connection immediately, and
    flush deferred post-commit cache invalidations after releasing the connection.
    """
    if db is None or not isinstance(db, AsyncSession):
        return False
    from app.services.cache_service import flush_post_commit_cache_invalidations

    info = getattr(db, "info", None)
    if isinstance(info, dict) and info.get(_READ_RELEASED_KEY):
        return True
    if session_has_uncommitted_writes(db):
        await db.commit()
        _db_metrics["write_commits"] = int(_db_metrics["write_commits"]) + 1
        if isinstance(info, dict):
            info[_WROTE_IN_REQUEST_KEY] = True
        await db.close()
        if isinstance(info, dict):
            info[_READ_RELEASED_KEY] = True
        await flush_post_commit_cache_invalidations(db)
        return True
    return await release_read_only_session(db)


async def checkpoint_managed_session(db: Any) -> bool:
    """
    Return the pooled DB connection before an external async wait without closing
    the session, preserving subsequent DB reads on the same request.

    Commits any pending implicit writes (e.g., auth session touch/hash upgrade)
    or rolls back a clean read transaction. Safely no-ops for externally owned
    sessions (such as pytest transaction fixtures).
    """
    if not is_managed_by_get_db(db):
        return False
    info = getattr(db, "info", None)
    if isinstance(info, dict) and info.get(_READ_RELEASED_KEY):
        return True
    if session_has_uncommitted_writes(db):
        from app.services.cache_service import flush_post_commit_cache_invalidations

        await db.commit()
        _db_metrics["write_commits"] = int(_db_metrics["write_commits"]) + 1
        if isinstance(info, dict):
            info[_WROTE_IN_REQUEST_KEY] = True
        await flush_post_commit_cache_invalidations(db)
        return True
    if db.in_transaction():
        await db.rollback()
    return True


async def release_managed_session(db: Any) -> bool:
    """
    Commit-and-release or cleanly release-read-only ONLY if the session is owned
    by `get_db()`. Safely no-ops for externally owned test fixture sessions.
    """
    if not is_managed_by_get_db(db):
        return False
    return await commit_and_release_session(db)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Yield an async database session for a single request.
    Commits only when actual writes/flushes occurred; clean read-only sessions
    end without an unnecessary PostgreSQL COMMIT round-trip. Post-commit cache
    invalidations run after the commit succeeds and the DB connection is returned.
    """
    from app.services.cache_service import (
        clear_post_commit_cache_invalidations,
        flush_post_commit_cache_invalidations,
    )

    async with AsyncSessionLocal() as session:
        session.info[_MANAGED_BY_GET_DB_KEY] = True
        committed = False
        try:
            yield session
            info = getattr(session, "info", None)
            already_released = isinstance(info, dict) and bool(info.get(_READ_RELEASED_KEY))
            if not already_released and session_has_uncommitted_writes(session):
                await session.commit()
                _db_metrics["write_commits"] = int(_db_metrics["write_commits"]) + 1
                if isinstance(info, dict):
                    info[_WROTE_IN_REQUEST_KEY] = True
                committed = True
            elif not already_released:
                if session.in_transaction():
                    await session.rollback()
                if isinstance(info, dict):
                    info[_READ_RELEASED_KEY] = True
                if not (isinstance(info, dict) and info.get(_WROTE_IN_REQUEST_KEY)):
                    _db_metrics["read_commits_skipped"] = int(_db_metrics["read_commits_skipped"]) + 1
        except Exception:
            clear_post_commit_cache_invalidations(session)
            info = getattr(session, "info", None)
            already_released = isinstance(info, dict) and bool(info.get(_READ_RELEASED_KEY))
            if session.in_transaction():
                await session.rollback()
            if not already_released:
                _db_metrics["rollbacks"] = int(_db_metrics["rollbacks"]) + 1
            raise
        finally:
            await session.close()

        if committed:
            await flush_post_commit_cache_invalidations(session)
