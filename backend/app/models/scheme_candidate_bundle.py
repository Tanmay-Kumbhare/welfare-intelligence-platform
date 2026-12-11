"""
Scheme candidate linking & unified review bundle ORM model (Batch 4A).

Tables:
  - tbl_scheme_candidate_bundle    Logical candidate scheme identity uniting
                                   extracted metadata, required-document, and
                                   eligibility AST candidates across documents
                                   before human review/publication.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:  # pragma: no cover
    from app.models.auth import UserAccount
    from app.models.scheme import SchemeMaster
    from app.models.scheme_metadata_candidate import (
        SchemeDocumentCandidate,
        SchemeMetadataCandidate,
    )
    from app.models.scheme_rule_candidate import SchemeRuleCandidate

UNIFIED_REVIEW_STATUSES = (
    "AWAITING_REVIEW",
    "REQUIRES_HUMAN_REVIEW",
    "APPROVED",
    "REJECTED",
    "INVALID_OR_BLOCKED",
)


class SchemeCandidateBundle(Base):
    """Logical candidate scheme workspace uniting related candidates across documents."""

    __tablename__ = "tbl_scheme_candidate_bundle"
    __table_args__ = (
        CheckConstraint(
            "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
            name="ck_candidate_bundle_status",
        ),
        Index("ix_candidate_bundle_scheme", "scheme_id"),
        Index("ix_candidate_bundle_name_key", "normalized_name_key"),
        Index("ix_candidate_bundle_ident_key", "normalized_identifier_key"),
        Index("ix_candidate_bundle_status", "status"),
    )

    bundle_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scheme_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="SET NULL",
            name="fk_candidate_bundle_scheme",
        ),
        nullable=True,
    )
    canonical_scheme_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name_key: Mapped[str] = mapped_column(String(255), nullable=False)
    official_scheme_identifier: Mapped[str | None] = mapped_column(String(100))
    normalized_identifier_key: Mapped[str | None] = mapped_column(String(100))
    department_name: Mapped[str | None] = mapped_column(String(255))
    scheme_category: Mapped[str | None] = mapped_column(String(50))

    # Parent workspace review status (never overrides or silently approves child candidates)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="EXTRACTED"
    )
    conflicts_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    link_history_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)

    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_candidate_bundle_reviewer",
        ),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_notes: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    scheme: Mapped[SchemeMaster | None] = relationship()
    reviewer: Mapped[UserAccount | None] = relationship()
    metadata_candidates: Mapped[list["SchemeMetadataCandidate"]] = relationship(
        back_populates="bundle",
        order_by="SchemeMetadataCandidate.created_at",
        passive_deletes=True,
    )
    document_candidates: Mapped[list["SchemeDocumentCandidate"]] = relationship(
        back_populates="bundle",
        order_by="SchemeDocumentCandidate.created_at",
        passive_deletes=True,
    )
    eligibility_candidates: Mapped[list["SchemeRuleCandidate"]] = relationship(
        back_populates="bundle",
        order_by="SchemeRuleCandidate.created_at",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<SchemeCandidateBundle {self.bundle_id} {self.canonical_scheme_name} ({self.status})>"


__all__ = [
    "SchemeCandidateBundle",
    "UNIFIED_REVIEW_STATUSES",
]
