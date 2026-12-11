"""
Scheme rule candidate ORM model.

Stores structured eligibility rule candidates extracted from ingested snapshots
(source documents) before human review and formal publication.

Tables:
  - tbl_scheme_rule_candidate    Extracted candidate eligibility rules + evidence
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:  # pragma: no cover
    from app.models.auth import UserAccount
    from app.models.scheme import SchemeMaster
    from app.models.scheme_candidate_bundle import SchemeCandidateBundle
    from app.models.scheme_metadata_candidate import SchemeMetadataCandidate
    from app.models.scheme_source import (
        SchemeSourceContent,
        SchemeSourceDocument,
        SchemeSourceResource,
    )

# Canonical candidate review statuses
CANDIDATE_STATUSES = (
    "EXTRACTED",
    "IN_REVIEW",
    "APPROVED",
    "REJECTED",
    "CHANGES_REQUESTED",
)

# Canonical extraction methods
EXTRACTION_METHODS = (
    "LLM",
    "NLP_RULE_BASED",
    "MANUAL",
)

VALIDATION_STATUSES = (
    "VALID",
    "NEEDS_REVIEW",
    "INVALID",
)


class SchemeRuleCandidate(Base):
    """
    Structured candidate eligibility rule extracted from an ingested snapshot.

    Answers:
      "What rule did the system extract?"
      "Why did the system extract this rule? (exact source span & evidence)"
      "Who reviewed/approved it?"

    Invariants:
      - Never directly mutates tbl_scheme_eligibility_rule.
      - Retains full provenance back to source snapshot document.
      - Disallows cross-scheme provenance.
    """

    __tablename__ = "tbl_scheme_rule_candidate"
    __table_args__ = (
        CheckConstraint(
            "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
            name="ck_rule_candidate_status",
        ),
        CheckConstraint(
            "operator IN ('<','<=','>','>=','==','!=','IN','NOT_IN','EXISTS','NOT_EXISTS',"
            "'DATE_BEFORE','DATE_ON_OR_BEFORE','DATE_AFTER','DATE_ON_OR_AFTER','AST_BUNDLE')",
            name="ck_rule_candidate_operator",
        ),
        CheckConstraint(
            "group_operator IN ('AND','OR','NOT')",
            name="ck_rule_candidate_group_op",
        ),
        CheckConstraint(
            "validation_status IS NULL OR validation_status IN ('VALID','NEEDS_REVIEW','INVALID')",
            name="ck_rule_candidate_validation_status",
        ),
        Index("ix_rule_candidate_document", "source_document_id"),
        Index("ix_rule_candidate_scheme", "scheme_id"),
        Index("ix_rule_candidate_bundle", "bundle_id"),
        Index("ix_rule_candidate_status", "status"),
        Index("ix_rule_candidate_metadata_cand", "metadata_candidate_id"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # The source snapshot document this rule was extracted from
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_document.source_document_id",
            ondelete="CASCADE",
            name="fk_rule_candidate_document",
        ),
        nullable=False,
    )
    # Target scheme (if already associated with the snapshot or specified)
    scheme_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_scheme",
        ),
        nullable=True,
    )
    # Optional resource reference from the snapshot
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_resource.resource_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_resource",
        ),
        nullable=True,
    )

    # Logical grouping: mirrors SchemeRuleGroup
    group_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default="Default Group"
    )
    group_operator: Mapped[str] = mapped_column(
        String(5), nullable=False, default="AND"
    )
    group_priority: Mapped[int | None] = mapped_column(
        Integer, default=1, nullable=True, server_default="1"
    )

    # Rule condition parameters: mirrors SchemeEligibilityRule
    parameter_name: Mapped[str] = mapped_column(String(100), nullable=False)
    operator: Mapped[str] = mapped_column(String(5), nullable=False)
    required_value: Mapped[str] = mapped_column(String(255), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(50))
    rule_description: Mapped[str | None] = mapped_column(Text)
    rule_priority: Mapped[int | None] = mapped_column(
        Integer, default=1, nullable=True, server_default="1"
    )
    failure_stage_code: Mapped[str | None] = mapped_column(String(50))
    remedy_template: Mapped[str | None] = mapped_column(Text)

    # Evidence and provenance
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_span: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_section: Mapped[str | None] = mapped_column(String(255))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    # Extraction metadata
    extraction_method: Mapped[str] = mapped_column(
        String(50), nullable=False, default="NLP_RULE_BASED"
    )
    model_provider: Mapped[str | None] = mapped_column(String(100))
    model_version: Mapped[str | None] = mapped_column(String(100))
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))

    # Candidate review workflow
    # EXTRACTED -> IN_REVIEW -> APPROVED | REJECTED | CHANGES_REQUESTED
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="EXTRACTED"
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_reviewer",
        ),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_notes: Mapped[str | None] = mapped_column(Text)

    # Raw extracted structure payload (retains full structured AST if nested)
    raw_extraction_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    # Batch 3B: Unified AST bundle linkage, provenance, validation & history
    normalized_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_norm_content",
        ),
        nullable=True,
    )
    extracted_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_ext_content",
        ),
        nullable=True,
    )
    metadata_candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_metadata_candidate.candidate_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_metadata_cand",
        ),
        nullable=True,
    )
    bundle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_candidate_bundle.bundle_id",
            ondelete="SET NULL",
            name="fk_rule_candidate_bundle",
        ),
        nullable=True,
    )
    source_content_hash: Mapped[str | None] = mapped_column(String(64))
    extraction_version: Mapped[str | None] = mapped_column(String(50))
    ast_schema_version: Mapped[str | None] = mapped_column(String(30))
    original_source_text: Mapped[str | None] = mapped_column(Text)
    validation_status: Mapped[str | None] = mapped_column(
        String(30), nullable=True, default="VALID"
    )
    validation_warnings: Mapped[list[Any] | None] = mapped_column(JSONB)
    condition_provenance_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    candidate_version: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=1, server_default="1"
    )
    ast_history_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)

    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    source_document: Mapped[SchemeSourceDocument] = relationship()
    normalized_content: Mapped[SchemeSourceContent | None] = relationship(
        foreign_keys=[normalized_content_id]
    )
    extracted_content: Mapped[SchemeSourceContent | None] = relationship(
        foreign_keys=[extracted_content_id]
    )
    metadata_candidate: Mapped[SchemeMetadataCandidate | None] = relationship()
    bundle: Mapped[SchemeCandidateBundle | None] = relationship(
        back_populates="eligibility_candidates"
    )
    scheme: Mapped[SchemeMaster | None] = relationship()
    resource: Mapped[SchemeSourceResource | None] = relationship()
    reviewer: Mapped[UserAccount | None] = relationship()

    def __repr__(self) -> str:
        return f"<SchemeRuleCandidate {self.candidate_id} {self.parameter_name} {self.operator} {self.required_value} ({self.status})>"
