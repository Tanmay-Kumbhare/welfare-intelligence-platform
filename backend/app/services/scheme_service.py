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
from app.models.scheme_publication_version import SchemePublicationVersion
from app.models.scheme_source import SchemeSourceDocument
from app.models.scheme_metadata_candidate import SchemeDocumentCandidate, SchemeMetadataCandidate
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from sqlalchemy import select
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
            active_publication = (await self.repo.db.execute(select(SchemePublicationVersion).where(
                SchemePublicationVersion.scheme_id == scheme_id,
                SchemePublicationVersion.status == "ACTIVE",
            ))).scalar_one_or_none()
            components = active_publication.published_components_json or {} if active_publication else {}
            published_ids = list(components.get("source_document_ids", []))
            if active_publication and "source_document_ids" not in components:
                # Compatibility for immutable publications created before Phase 4 added explicit snapshot references.
                metadata_id = components.get("metadata_candidate_id")
                rule_id = components.get("eligibility_candidate_id")
                if metadata_id:
                    row = await self.repo.db.get(SchemeMetadataCandidate, uuid.UUID(str(metadata_id)))
                    if row:
                        published_ids.append(str(row.source_document_id))
                if rule_id:
                    row = await self.repo.db.get(SchemeRuleCandidate, uuid.UUID(str(rule_id)))
                    if row:
                        published_ids.append(str(row.source_document_id))
                document_ids = components.get("document_candidate_ids", [])
                if document_ids:
                    rows = (await self.repo.db.execute(select(SchemeDocumentCandidate.source_document_id).where(
                        SchemeDocumentCandidate.doc_candidate_id.in_([uuid.UUID(str(item)) for item in document_ids])
                    ))).scalars().all()
                    published_ids.extend(str(item) for item in rows if item)
            if published_ids:
                source_docs = (await self.repo.db.execute(select(SchemeSourceDocument).where(
                    SchemeSourceDocument.source_document_id.in_(published_ids)
                ).order_by(SchemeSourceDocument.document_name, SchemeSourceDocument.version.desc()))).scalars().all()
                serialized["source_documents"] = [{
                    "source_document_id": str(doc.source_document_id), "document_name": doc.document_name,
                    "document_url": doc.document_url, "document_type": doc.document_type,
                    "language": doc.language, "version": doc.version,
                    "published_at": doc.published_at.isoformat() if doc.published_at else None,
                    "retrieved_at": doc.retrieved_at.isoformat() if doc.retrieved_at else None,
                    "content_hash": doc.content_hash,
                } for doc in source_docs]
            else:
                serialized["source_documents"] = []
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
