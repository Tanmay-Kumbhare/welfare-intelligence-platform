"""
Scheme repository — async SQLAlchemy queries for scheme domain tables.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.models.scheme import SchemeMaster


class SchemeRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def active_and_valid_criterion(as_of: date | None = None):
        """Reusable SQL criterion for active schemes within their validity window."""
        ref_date = as_of if as_of is not None else datetime.now(timezone.utc).date()
        return (
            SchemeMaster.status == "ACTIVE",
            or_(SchemeMaster.start_date.is_(None), SchemeMaster.start_date <= ref_date),
            or_(SchemeMaster.end_date.is_(None), SchemeMaster.end_date >= ref_date),
        )

    async def get_all_active(self, as_of: date | None = None) -> Sequence[SchemeMaster]:
        """Fetch all active schemes with rules, documents, and active rule version eagerly loaded.

        Only schemes that are ACTIVE, have started (start_date is null or <= as_of),
        and have not expired (end_date is null or >= as_of) are returned.
        """
        result = await self.db.execute(
            select(SchemeMaster)
            .where(*self.active_and_valid_criterion(as_of))
            .options(
                selectinload(SchemeMaster.rule_groups).selectinload(
                    SchemeMaster.rule_groups.property.mapper.class_.rules
                ),
                selectinload(SchemeMaster.documents),
                selectinload(SchemeMaster.active_rule_version),
                selectinload(SchemeMaster.source_documents),
            )
        )
        return result.scalars().all()

    async def get_active_by_ids(
        self,
        scheme_ids: Sequence[uuid.UUID],
        as_of: date | None = None,
    ) -> Sequence[SchemeMaster]:
        """Fetch only the requested ACTIVE schemes within their validity window,
        preserving caller-specified ID order and ignoring missing/invalid IDs.
        """
        ordered_ids: list[uuid.UUID] = []
        seen: set[uuid.UUID] = set()
        for raw_id in scheme_ids:
            try:
                uid = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
            except (ValueError, TypeError, AttributeError):
                continue
            if uid not in seen:
                seen.add(uid)
                ordered_ids.append(uid)

        if not ordered_ids:
            return []

        result = await self.db.execute(
            select(SchemeMaster)
            .where(
                SchemeMaster.scheme_id.in_(ordered_ids),
                *self.active_and_valid_criterion(as_of),
            )
            .options(
                selectinload(SchemeMaster.rule_groups).selectinload(
                    SchemeMaster.rule_groups.property.mapper.class_.rules
                ),
                selectinload(SchemeMaster.documents),
                selectinload(SchemeMaster.active_rule_version),
                selectinload(SchemeMaster.source_documents),
            )
        )
        by_id = {scheme.scheme_id: scheme for scheme in result.scalars().all()}
        return [by_id[sid] for sid in ordered_ids if sid in by_id]

    async def get_by_id(self, scheme_id: uuid.UUID) -> SchemeMaster | None:
        """Fetch a specific scheme with rules, documents, and active rule version eagerly loaded."""
        result = await self.db.execute(
            select(SchemeMaster)
            .where(SchemeMaster.scheme_id == scheme_id)
            .options(
                selectinload(SchemeMaster.rule_groups).selectinload(
                    SchemeMaster.rule_groups.property.mapper.class_.rules
                ),
                selectinload(SchemeMaster.documents),
                selectinload(SchemeMaster.active_rule_version),
                selectinload(SchemeMaster.source_documents),
            )
        )
        return result.scalar_one_or_none()

    async def get_all_active_for_evaluation(
        self, as_of: date | None = None
    ) -> Sequence[SchemeMaster]:
        """Fetch only the rule graph and active rule version required by the eligibility engine.

        Documents are presentation/application requirements and are not read
        while evaluating a citizen.  Joining the small current rule graph
        avoids separate scheme, group, and rule round trips; ``unique``
        restores one ORM scheme object per joined result set.
        Only schemes that are ACTIVE, have started (start_date is null or <= as_of),
        and have not expired (end_date is null or >= as_of) are returned.
        """
        result = await self.db.execute(
            select(SchemeMaster)
            .where(*self.active_and_valid_criterion(as_of))
            .options(
                joinedload(SchemeMaster.rule_groups).joinedload(
                    SchemeMaster.rule_groups.property.mapper.class_.rules
                ),
                selectinload(SchemeMaster.documents),
                selectinload(SchemeMaster.active_rule_version),
            )
        )
        return result.unique().scalars().all()
