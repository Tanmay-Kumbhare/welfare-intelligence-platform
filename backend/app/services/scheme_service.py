"""
Scheme service — orchestrates scheme operations.

Read paths are served through the reference-data TTL cache: the scheme
catalogue and scheme details are fully eager-loaded (groups + rules +
documents) and change only via reviewed admin mutations, so caching them
removes the largest repeated cost of the remote database on every page
view. Cached values are serialized Pydantic DTOs — never session-bound
ORM objects.

Cache discipline:
  - Written by: GET /schemes/, GET /schemes/{id}
  - Invalidated by: admin scheme PATCH (metadata edit) and the admin
    cache-clear endpoint. Ingestion never mutates scheme rows, so the
    fetch path needs no invalidation hook by design.
  - Any cache failure degrades silently to the database.
"""

from __future__ import annotations

import uuid
from typing import Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import (
    KEY_SCHEMES_EPOCH,
    cache,
    scheme_detail_key,
    schemes_all_key,
    schemes_filter_key,
)
from app.models.scheme import SchemeMaster
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.scheme import SchemeDetailResponse, SchemeResponse


class SchemeService:
    def __init__(self, db: AsyncSession) -> None:
        self.repo = SchemeRepository(db)

    async def get_all_schemes(
        self,
        q: Optional[str] = None,
        persona: Optional[str] = None,
        income: Optional[float] = None,
        state: Optional[str] = None,
        age: Optional[int] = None,
        category: Optional[str] = None,
        skip: int = 0,
        limit: Optional[int] = None,
    ) -> Sequence[SchemeMaster | SchemeResponse]:
        has_filters = any([
            q,
            persona,
            income is not None,
            state,
            age is not None,
            category,
            skip > 0,
            limit is not None,
        ])

        c_key = (
            schemes_filter_key(
                q=q,
                persona=persona,
                income=income,
                state=state,
                age=age,
                category=category,
                skip=skip,
                limit=limit,
            )
            if has_filters
            else schemes_all_key()
        )

        cached = await cache.get(c_key)
        if cached is not None:
            return cached

        scheme_epoch = await cache.get_epoch(KEY_SCHEMES_EPOCH)
        schemes = await self.repo.get_all_active()

        if has_filters:
            from app.services.scheme_filter_service import SchemeFilterService

            schemes = SchemeFilterService.filter_schemes(
                schemes=schemes,
                q=q,
                persona=persona,
                income=income,
                state=state,
                age=age,
                category=category,
            )
            if skip > 0:
                schemes = schemes[skip:]
            if limit is not None and limit > 0:
                schemes = schemes[:limit]

        serialized = [SchemeResponse.model_validate(s).model_dump(mode="json") for s in schemes]
        if scheme_epoch is not None:
            await cache.set_if_epoch(
                c_key,
                serialized,
                ttl=300,
                expected_epochs=[(KEY_SCHEMES_EPOCH, scheme_epoch)],
            )
        else:
            await cache.set(c_key, serialized, ttl=300)
        return serialized

    async def get_scheme(
        self, scheme_id: uuid.UUID
    ) -> SchemeMaster | SchemeDetailResponse | None:
        cached = await cache.get(scheme_detail_key(scheme_id))
        if cached is not None:
            return cached

        scheme_epoch = await cache.get_epoch(KEY_SCHEMES_EPOCH)
        scheme = await self.repo.get_by_id(scheme_id)
        if scheme is not None:
            serialized = SchemeDetailResponse.model_validate(scheme).model_dump(mode="json")
            detail_key = scheme_detail_key(scheme_id)
            if scheme_epoch is not None:
                await cache.set_if_epoch(
                    detail_key,
                    serialized,
                    ttl=300,
                    expected_epochs=[(KEY_SCHEMES_EPOCH, scheme_epoch)],
                )
            else:
                await cache.set(detail_key, serialized, ttl=300)
            return serialized
        return None
