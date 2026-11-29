"""
Assessment repository — async SQLAlchemy queries for eligibility assessments.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assessment import EligibilityAssessment
from app.models.scheme import SchemeMaster


class AssessmentRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def upsert_assessment(
        self,
        citizen_id: uuid.UUID,
        scheme_id: uuid.UUID,
        eligibility_result: bool,
        reason: str | None,
        evaluation_details: dict[str, Any],
        eligibility_status: str | None = None,
        missing_facts: list[str] | None = None,
        missing_documents: list[str] | None = None,
        confidence_score: float | None = None,
        rule_version_id: uuid.UUID | None = None,
        scheme_version_number: int | None = None,
    ) -> EligibilityAssessment:
        """
        Create or update an assessment for a citizen-scheme pair.
        Uses PostgreSQL ON CONFLICT DO UPDATE.
        """
        if eligibility_status is None:
            eligibility_status = evaluation_details.get(
                "eligibility_status", "ELIGIBLE" if eligibility_result else "NOT_ELIGIBLE"
            )
        if missing_facts is None:
            missing_facts = evaluation_details.get("missing_critical_facts", [])

        if rule_version_id is None:
            raw_rv = evaluation_details.get("rule_version_id")
            if raw_rv:
                try:
                    rule_version_id = uuid.UUID(str(raw_rv))
                except (ValueError, TypeError):
                    rule_version_id = None

        if scheme_version_number is None:
            raw_sv = evaluation_details.get("scheme_version") or evaluation_details.get("scheme_version_number")
            if raw_sv is not None:
                try:
                    scheme_version_number = int(raw_sv)
                except (ValueError, TypeError):
                    scheme_version_number = None

        stmt = insert(EligibilityAssessment).values(
            citizen_id=citizen_id,
            scheme_id=scheme_id,
            eligibility_result=eligibility_result,
            eligibility_status=eligibility_status,
            missing_facts=missing_facts,
            missing_documents=missing_documents or [],
            confidence_score=confidence_score,
            reason=reason,
            evaluation_details=evaluation_details,
            rule_version_id=rule_version_id,
            scheme_version_number=scheme_version_number,
        )

        # On conflict (citizen_id, scheme_id), update the result and details
        stmt = stmt.on_conflict_do_update(
            constraint="uq_citizen_scheme_assessment",
            set_={
                "eligibility_result": stmt.excluded.eligibility_result,
                "eligibility_status": stmt.excluded.eligibility_status,
                "missing_facts": stmt.excluded.missing_facts,
                "missing_documents": stmt.excluded.missing_documents,
                "confidence_score": stmt.excluded.confidence_score,
                "reason": stmt.excluded.reason,
                "evaluation_details": stmt.excluded.evaluation_details,
                "assessment_date": stmt.excluded.assessment_date,
                "rule_version_id": stmt.excluded.rule_version_id,
                "scheme_version_number": stmt.excluded.scheme_version_number,
                "updated_at": func.clock_timestamp(),
            },
        ).returning(EligibilityAssessment)

        result = await self.db.execute(
            stmt,
            execution_options={"populate_existing": True},
        )
        return result.scalar_one()

    async def upsert_assessments(
        self,
        assessments: list[dict[str, Any]],
    ) -> Sequence[EligibilityAssessment]:
        """Persist a citizen's evaluation results in one PostgreSQL upsert.

        Eligibility evaluates every active scheme together.  Sending one
        insert per scheme made the write path sequential even though all
        rows share the same conflict target and transaction.  This preserves
        the existing latest-assessment semantics and response shape while
        reducing those database round trips to one statement.
        """
        if not assessments:
            return []

        # Ensure all assessment dicts have consistent keys for multi-row INSERT
        normalized_assessments = []
        for a in assessments:
            row = dict(a)
            if "rule_version_id" not in row:
                raw_rv = row.get("evaluation_details", {}).get("rule_version_id") if isinstance(row.get("evaluation_details"), dict) else None
                if raw_rv:
                    try:
                        row["rule_version_id"] = uuid.UUID(str(raw_rv))
                    except (ValueError, TypeError):
                        row["rule_version_id"] = None
                else:
                    row["rule_version_id"] = None

            if "scheme_version_number" not in row:
                raw_sv = None
                if isinstance(row.get("evaluation_details"), dict):
                    raw_sv = row["evaluation_details"].get("scheme_version") or row["evaluation_details"].get("scheme_version_number")
                if raw_sv is not None:
                    try:
                        row["scheme_version_number"] = int(raw_sv)
                    except (ValueError, TypeError):
                        row["scheme_version_number"] = None
                else:
                    row["scheme_version_number"] = None

            normalized_assessments.append(row)

        stmt = insert(EligibilityAssessment).values(normalized_assessments)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_citizen_scheme_assessment",
            set_={
                "eligibility_result": stmt.excluded.eligibility_result,
                "eligibility_status": stmt.excluded.eligibility_status,
                "missing_facts": stmt.excluded.missing_facts,
                "missing_documents": stmt.excluded.missing_documents,
                "confidence_score": stmt.excluded.confidence_score,
                "reason": stmt.excluded.reason,
                "evaluation_details": stmt.excluded.evaluation_details,
                "assessment_date": stmt.excluded.assessment_date,
                "rule_version_id": stmt.excluded.rule_version_id,
                "scheme_version_number": stmt.excluded.scheme_version_number,
                "updated_at": func.clock_timestamp(),
            },
        ).returning(EligibilityAssessment)

        result = await self.db.execute(
            stmt,
            execution_options={"populate_existing": True},
        )
        return result.scalars().all()

    async def get_citizen_assessments(
        self,
        citizen_id: uuid.UUID,
        active_only: bool = False,
        as_of: date | None = None,
    ) -> Sequence[EligibilityAssessment]:
        """
        Fetch all assessments for a citizen, including the scheme and required documents.
        When active_only is True, filters to schemes that are ACTIVE and within validity dates.
        """
        query = (
            select(EligibilityAssessment)
            .where(EligibilityAssessment.citizen_id == citizen_id)
        )
        if active_only:
            from app.repositories.scheme_repository import SchemeRepository

            query = query.join(EligibilityAssessment.scheme).where(
                *SchemeRepository.active_and_valid_criterion(as_of)
            )

        query = query.options(
            selectinload(EligibilityAssessment.scheme).selectinload(
                SchemeMaster.documents
            )
        )
        result = await self.db.execute(query)
        return result.scalars().all()
