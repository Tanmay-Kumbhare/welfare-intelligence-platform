"""
Rule publishing service — governance, pre-flight checks, and atomic activation
of immutable SchemeRuleVersion snapshots (Phase 3D.3).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.auth import UserAccount
from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.services.admin_audit_service import AdminAuditService
from app.services.rule_extraction_service import ExtractionError, RuleExtractionService
from app.utils.rule_hash import canonicalize_tree, hash_rule_tree


class RulePublishingError(Exception):
    """Raised when rule version publishing or governance check fails."""

    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class RulePublishingService:
    """Manages the atomic candidate -> SchemeRuleVersion publication lifecycle."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.extraction_service = RuleExtractionService(db)
        self.audit_service = AdminAuditService(db)

    async def publish_candidate(
        self,
        candidate_id: uuid.UUID,
        publisher: UserAccount,
        change_summary: str,
        expected_active_version_id: Optional[uuid.UUID] = None,
    ) -> SchemeRuleVersion:
        """
        Atomically publish an APPROVED candidate into an immutable SchemeRuleVersion.
        Holds a row-level lock on SchemeMaster throughout the transaction.
        Supersedes any existing active version and records an audit event.
        """
        # 1. Candidate existence
        candidate = await self.db.get(SchemeRuleCandidate, candidate_id)
        if candidate is None:
            raise RulePublishingError("Rule candidate not found", status_code=404)

        # 2. Associated scheme check
        if not candidate.scheme_id:
            raise RulePublishingError("Candidate is not associated with any scheme", status_code=400)

        # 3. Candidate review & validation status checks: ONLY valid APPROVED candidates can publish
        if getattr(candidate, "validation_status", None) == "INVALID":
            raise RulePublishingError(
                "Cannot publish an INVALID candidate rule tree. Resolve evidence or contradiction errors first.",
                status_code=400,
            )
        if candidate.status != "APPROVED":
            raise RulePublishingError(
                f"Only APPROVED candidates can be published. Current candidate status is '{candidate.status}'.",
                status_code=400,
            )

        # 4. Approver metadata check
        if not candidate.reviewed_by_user_id:
            raise RulePublishingError(
                "Candidate lacks reviewer approval metadata. A valid reviewer must be recorded before publication.",
                status_code=400,
            )

        # 5. Duplicate publication check for the same candidate
        existing_version_for_cand = (
            await self.db.execute(
                select(SchemeRuleVersion).where(SchemeRuleVersion.candidate_id == candidate_id)
            )
        ).scalars().first()
        if existing_version_for_cand:
            raise RulePublishingError(
                f"Candidate has already been published as version v{existing_version_for_cand.version_number}.",
                status_code=409,
            )

        # 6. Candidate tree existence & validation
        candidate_tree = self.extraction_service.build_candidate_tree(candidate)
        if not candidate_tree or not candidate_tree.children:
            raise RulePublishingError("Candidate rule tree is empty or missing.", status_code=400)

        try:
            validated_tree = self.extraction_service.validate_rule_tree(candidate_tree)
        except ExtractionError as exc:
            raise RulePublishingError(f"Candidate tree validation failed: {exc.message}", status_code=400) from exc

        tree_dict = canonicalize_tree(validated_tree)
        cand_hash = hash_rule_tree(tree_dict)

        # 7. Row-level lock on target SchemeMaster (SELECT ... FOR UPDATE)
        scheme_stmt = (
            select(SchemeMaster)
            .where(SchemeMaster.scheme_id == candidate.scheme_id)
            .with_for_update()
        )
        scheme = (await self.db.execute(scheme_stmt)).scalar_one_or_none()
        if scheme is None:
            raise RulePublishingError("Target scheme not found", status_code=404)

        current_active_id = scheme.active_rule_version_id

        # 8. Optimistic Concurrency Check: verify expected_active_version_id
        if expected_active_version_id is not None and expected_active_version_id != current_active_id:
            raise RulePublishingError(
                "The scheme's active rule version has changed since preview. Please refresh the diff before publishing.",
                status_code=409,
            )

        # 9. No-op / identical duplicate tree check against current active version
        if current_active_id:
            active_version = await self.db.get(SchemeRuleVersion, current_active_id)
            if active_version and active_version.tree_hash == cand_hash:
                raise RulePublishingError(
                    f"Candidate rule tree is identical to currently active version v{active_version.version_number}. "
                    "No-op publication rejected.",
                    status_code=409,
                )

        # 10. Monotonic version numbering (under scheme row lock)
        ver_stmt = select(func.coalesce(func.max(SchemeRuleVersion.version_number), 0)).where(
            SchemeRuleVersion.scheme_id == scheme.scheme_id
        )
        max_ver = (await self.db.execute(ver_stmt)).scalar_one()
        next_version_number = max_ver + 1

        # 11. Create immutable SchemeRuleVersion (status=ACTIVE)
        now_ts = datetime.now(timezone.utc)
        new_version = SchemeRuleVersion(
            scheme_id=scheme.scheme_id,
            version_number=next_version_number,
            status="ACTIVE",
            rule_tree=tree_dict,
            tree_hash=cand_hash,
            change_summary=change_summary,
            candidate_id=candidate.candidate_id,
            published_by_user_id=publisher.user_id,
            approved_by_user_id=candidate.reviewed_by_user_id,
            published_at=now_ts,
            created_at=now_ts,
        )
        self.db.add(new_version)
        await self.db.flush()

        # 12. Supersede previously active versions
        if current_active_id:
            await self.db.execute(
                update(SchemeRuleVersion)
                .where(
                    SchemeRuleVersion.scheme_id == scheme.scheme_id,
                    SchemeRuleVersion.version_id != new_version.version_id,
                    SchemeRuleVersion.status == "ACTIVE",
                )
                .values(status="SUPERSEDED")
            )

        # 13. Activate new version on SchemeMaster
        scheme.active_rule_version_id = new_version.version_id
        scheme.last_updated_at = now_ts
        await self.db.flush()

        # 14. Record append-only admin audit log inside the same transaction
        await self.audit_service.record(
            actor=publisher,
            action="SCHEME_RULE_VERSION_PUBLISHED",
            entity_type="SCHEME_RULE_VERSION",
            entity_id=new_version.version_id,
            before={"active_rule_version_id": str(current_active_id) if current_active_id else None},
            after={
                "version_id": str(new_version.version_id),
                "version_number": new_version.version_number,
                "status": "ACTIVE",
                "tree_hash": new_version.tree_hash,
                "change_summary": change_summary,
            },
            context={
                "scheme_id": str(scheme.scheme_id),
                "candidate_id": str(candidate.candidate_id),
                "previous_version_id": str(current_active_id) if current_active_id else None,
                "publisher_user_id": str(publisher.user_id),
                "approved_by_user_id": str(candidate.reviewed_by_user_id),
                "maker_checker_separated": publisher.user_id != candidate.reviewed_by_user_id,
                "version_number": new_version.version_number,
                "tree_hash": new_version.tree_hash,
                "change_summary": change_summary,
            },
        )

        return new_version

    async def get_version_by_id(
        self, scheme_id: uuid.UUID, version_id: uuid.UUID
    ) -> SchemeRuleVersion | None:
        """Fetch a specific scheme rule version with publisher and approver loaded."""
        stmt = (
            select(SchemeRuleVersion)
            .where(
                SchemeRuleVersion.scheme_id == scheme_id,
                SchemeRuleVersion.version_id == version_id,
            )
            .options(
                selectinload(SchemeRuleVersion.published_by),
                selectinload(SchemeRuleVersion.approved_by),
                selectinload(SchemeRuleVersion.scheme),
            )
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_scheme_versions(
        self, scheme_id: uuid.UUID, page: int = 1, page_size: int = 20
    ) -> tuple[Sequence[SchemeRuleVersion], int]:
        """Fetch paged history of published rule versions for a scheme."""
        total_stmt = select(func.count()).select_from(SchemeRuleVersion).where(
            SchemeRuleVersion.scheme_id == scheme_id
        )
        total = (await self.db.execute(total_stmt)).scalar_one()

        stmt = (
            select(SchemeRuleVersion)
            .where(SchemeRuleVersion.scheme_id == scheme_id)
            .options(
                selectinload(SchemeRuleVersion.published_by),
                selectinload(SchemeRuleVersion.approved_by),
            )
            .order_by(SchemeRuleVersion.version_number.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = (await self.db.execute(stmt)).scalars().all()
        return items, total

    async def rollback_to_version(
        self,
        scheme_id: uuid.UUID,
        target_version_id: uuid.UUID,
        actor: UserAccount,
        reason: str,
        expected_active_version_id: Optional[uuid.UUID] = None,
    ) -> SchemeRuleVersion:
        """
        Safely roll back a scheme to a previous immutable SchemeRuleVersion.

        Invariants:
          - Holds a row-level lock on SchemeMaster throughout the transaction.
          - Never deletes or mutates historical version payloads; instead marks the
            outgoing active version as ROLLED_BACK and appends a new monotonic
            ACTIVE version carrying the restored rule_tree & hash.
          - Records an append-only audit log entry within the same transaction.
        """
        scheme_stmt = (
            select(SchemeMaster)
            .where(SchemeMaster.scheme_id == scheme_id)
            .with_for_update()
        )
        scheme = (await self.db.execute(scheme_stmt)).scalar_one_or_none()
        if scheme is None:
            raise RulePublishingError("Scheme not found", status_code=404)

        target_version = (
            await self.db.execute(
                select(SchemeRuleVersion).where(
                    SchemeRuleVersion.scheme_id == scheme_id,
                    SchemeRuleVersion.version_id == target_version_id,
                )
            )
        ).scalar_one_or_none()
        if target_version is None:
            raise RulePublishingError("Target rule version not found for this scheme", status_code=404)

        current_active_id = scheme.active_rule_version_id
        if expected_active_version_id is not None and expected_active_version_id != current_active_id:
            raise RulePublishingError(
                "The scheme's active rule version has changed since preview. Refresh before rolling back.",
                status_code=409,
            )

        if target_version.version_id == current_active_id or target_version.status == "ACTIVE":
            raise RulePublishingError(
                f"Version v{target_version.version_number} is already the active rule version.",
                status_code=409,
            )

        try:
            validated_tree = self.extraction_service.validate_rule_tree(target_version.rule_tree)
        except ExtractionError as exc:
            raise RulePublishingError(
                f"Target version rule tree cannot be restored: {exc.message}", status_code=400
            ) from exc

        tree_dict = canonicalize_tree(validated_tree)
        restored_hash = hash_rule_tree(tree_dict)

        max_ver = (
            await self.db.execute(
                select(func.coalesce(func.max(SchemeRuleVersion.version_number), 0)).where(
                    SchemeRuleVersion.scheme_id == scheme_id
                )
            )
        ).scalar_one()
        next_version_number = max_ver + 1

        previous_active_number = None
        if current_active_id:
            prev_ver = await self.db.get(SchemeRuleVersion, current_active_id)
            if prev_ver:
                previous_active_number = prev_ver.version_number
            await self.db.execute(
                update(SchemeRuleVersion)
                .where(
                    SchemeRuleVersion.scheme_id == scheme_id,
                    SchemeRuleVersion.status == "ACTIVE",
                )
                .values(status="ROLLED_BACK")
            )

        now_ts = datetime.now(timezone.utc)
        summary_text = f"Rollback to v{target_version.version_number}: {reason.strip()}"
        rollback_version = SchemeRuleVersion(
            scheme_id=scheme.scheme_id,
            version_number=next_version_number,
            status="ACTIVE",
            rule_tree=tree_dict,
            tree_hash=restored_hash,
            change_summary=summary_text,
            candidate_id=target_version.candidate_id,
            published_by_user_id=actor.user_id,
            approved_by_user_id=target_version.approved_by_user_id,
            published_at=now_ts,
            created_at=now_ts,
        )
        self.db.add(rollback_version)
        await self.db.flush()

        scheme.active_rule_version_id = rollback_version.version_id
        scheme.last_updated_at = now_ts
        await self.db.flush()

        await self.audit_service.record(
            actor=actor,
            action="SCHEME_RULE_VERSION_ROLLED_BACK",
            entity_type="SCHEME_RULE_VERSION",
            entity_id=rollback_version.version_id,
            before={
                "active_rule_version_id": str(current_active_id) if current_active_id else None,
                "active_version_number": previous_active_number,
            },
            after={
                "version_id": str(rollback_version.version_id),
                "version_number": rollback_version.version_number,
                "status": "ACTIVE",
                "restored_from_version_id": str(target_version.version_id),
                "restored_from_version_number": target_version.version_number,
                "tree_hash": rollback_version.tree_hash,
                "change_summary": summary_text,
            },
            context={
                "scheme_id": str(scheme.scheme_id),
                "reason": reason.strip(),
                "previous_version_id": str(current_active_id) if current_active_id else None,
                "restored_from_version_id": str(target_version.version_id),
                "restored_from_version_number": target_version.version_number,
            },
        )

        return rollback_version
