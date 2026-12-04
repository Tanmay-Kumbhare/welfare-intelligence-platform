"""
Async SQLAlchemy engine and session factory.
All database access flows through the get_db() dependency injected into routes.
"""

from __future__ import annotations

from typing import Any, AsyncGenerator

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

# ------------------------------------------------------------------
# Engine
# ------------------------------------------------------------------
# Under test mode (TESTING=1 / APP_ENV=test), NullPool prevents cross-loop
# asyncpg connection reuse across TestClient and pytest-asyncio event loops.
if settings.is_testing:
    engine = create_async_engine(
        settings.DATABASE_URL,
        poolclass=NullPool,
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
# Declarative base shared by all models
# ------------------------------------------------------------------
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""
    pass


# ------------------------------------------------------------------
# FastAPI dependency
# ------------------------------------------------------------------
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Yield an async database session for a single request.
    The session is committed on success and rolled back on exception,
    then closed in all cases. Post-commit cache invalidations run strictly
    after the database commit succeeds.
    """
    from app.services.cache_service import (
        clear_post_commit_cache_invalidations,
        flush_post_commit_cache_invalidations,
    )

    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            clear_post_commit_cache_invalidations(session)
            await session.rollback()
            raise
        else:
            await flush_post_commit_cache_invalidations(session)
        finally:
            await session.close()
