"""
Scheme metadata and required-document candidate ORM models (Batch 3A).

Stores structured scheme metadata (name, department, category, benefits,
application mode/URL, deadlines) and required-document candidates extracted
from NORMALIZED English content before human review or publication.

Tables:
  - tbl_scheme_metadata_candidate    Reviewable scheme metadata + per-field evidence
  - tbl_scheme_document_candidate    Reviewable required/optional document candidates
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base
from app.models.scheme_rule_candidate import CANDIDATE_STATUSES

if TYPE_CHECKING:  # pragma: no cover
    from app.models.auth import UserAccount
    from app.models.scheme import SchemeMaster
    from app.models.scheme_candidate_bundle import SchemeCandidateBundle
    from app.models.scheme_source import (
        SchemeSourceContent,
        SchemeSourceDocument,
        SchemeSourceResource,
    )

METADATA_EXTRACTION_METHODS = (
    "LLM",
    "DETERMINISTIC_FALLBACK",
    "HYBRID",
    "MANUAL",
)

APPLICATION_MODES = (
    "ONLINE",
    "OFFLINE",
    "BOTH",
)

DOCUMENT_REQUIREMENT_LEVELS = (
    "MANDATORY",
    "OPTIONAL",
    "CONDITIONAL",
    "UNSPECIFIED",
)


class SchemeMetadataCandidate(Base):
    """Reviewable structured scheme metadata extracted from NORMALIZED snapshot content."""

    __tablename__ = "tbl_scheme_metadata_candidate"
    __table_args__ = (
        CheckConstraint(
            "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
            name="ck_metadata_candidate_status",
        ),
        CheckConstraint(
            "extraction_method IN ('LLM','DETERMINISTIC_FALLBACK','HYBRID','MANUAL')",
            name="ck_metadata_candidate_method",
        ),
        CheckConstraint(
            "application_mode IS NULL OR application_mode IN ('ONLINE','OFFLINE','BOTH')",
            name="ck_metadata_candidate_app_mode",
        ),
        Index("ix_metadata_candidate_document", "source_document_id"),
        Index("ix_metadata_candidate_scheme", "scheme_id"),
        Index("ix_metadata_candidate_bundle", "bundle_id"),
        Index("ix_metadata_candidate_status", "status"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_document.source_document_id",
            ondelete="CASCADE",
            name="fk_metadata_candidate_document",
        ),
        nullable=False,
    )
    normalized_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_norm_content",
        ),
        nullable=True,
    )
    extracted_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_ext_content",
        ),
        nullable=True,
    )
    source_content_hash: Mapped[str | None] = mapped_column(String(64))
    scheme_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_scheme",
        ),
        nullable=True,
    )
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_resource.resource_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_resource",
        ),
        nullable=True,
    )
    bundle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_candidate_bundle.bundle_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_bundle",
        ),
        nullable=True,
    )

    scheme_name: Mapped[str | None] = mapped_column(String(255))
    official_scheme_identifier: Mapped[str | None] = mapped_column(String(100))
    department_name: Mapped[str | None] = mapped_column(String(255))
    scheme_category: Mapped[str | None] = mapped_column(String(50))
    target_persona: Mapped[str | None] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(Text)
    objectives: Mapped[str | None] = mapped_column(Text)
    plain_language_explanation: Mapped[str | None] = mapped_column(Text)
    application_procedure: Mapped[str | None] = mapped_column(Text)
    benefit_description: Mapped[str | None] = mapped_column(Text)
    benefits_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    application_mode: Mapped[str | None] = mapped_column(String(30))
    application_url: Mapped[str | None] = mapped_column(String(500))
    official_source_url: Mapped[str | None] = mapped_column(String(500))
    application_window_type: Mapped[str | None] = mapped_column(String(30))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    deadlines_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    contact_details_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    # Evidence & uncertainty audit
    field_evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    conflicts_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    missing_fields_json: Mapped[list[str] | None] = mapped_column(JSONB)

    extraction_method: Mapped[str] = mapped_column(
        String(50), nullable=False, default="DETERMINISTIC_FALLBACK"
    )
    model_provider: Mapped[str | None] = mapped_column(String(100))
    model_version: Mapped[str | None] = mapped_column(String(100))
    confidence: Mapped[float | None] = mapped_column(Float)
    raw_extraction_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="EXTRACTED"
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_metadata_candidate_reviewer",
        ),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_notes: Mapped[str | None] = mapped_column(Text)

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

    source_document: Mapped[SchemeSourceDocument] = relationship()
    normalized_content: Mapped[SchemeSourceContent | None] = relationship(
        foreign_keys=[normalized_content_id]
    )
    extracted_content: Mapped[SchemeSourceContent | None] = relationship(
        foreign_keys=[extracted_content_id]
    )
    scheme: Mapped[SchemeMaster | None] = relationship()
    bundle: Mapped[SchemeCandidateBundle | None] = relationship(
        back_populates="metadata_candidates"
    )
    resource: Mapped[SchemeSourceResource | None] = relationship()
    reviewer: Mapped[UserAccount | None] = relationship()
    documents: Mapped[list["SchemeDocumentCandidate"]] = relationship(
        back_populates="metadata_candidate",
        cascade="all, delete-orphan",
        order_by="SchemeDocumentCandidate.created_at",
    )

    def __repr__(self) -> str:
        return f"<SchemeMetadataCandidate {self.candidate_id} {self.scheme_name} ({self.status})>"


class SchemeDocumentCandidate(Base):
    """Reviewable required/optional document candidate linked to evidence."""

    __tablename__ = "tbl_scheme_document_candidate"
    __table_args__ = (
        CheckConstraint(
            "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
            name="ck_doc_candidate_status",
        ),
        CheckConstraint(
            "requirement_level IN ('MANDATORY','OPTIONAL','CONDITIONAL','UNSPECIFIED')",
            name="ck_doc_candidate_requirement_level",
        ),
        Index("ix_doc_candidate_metadata", "metadata_candidate_id"),
        Index("ix_doc_candidate_document", "source_document_id"),
        Index("ix_doc_candidate_scheme", "scheme_id"),
        Index("ix_doc_candidate_bundle", "bundle_id"),
        Index("ix_doc_candidate_status", "status"),
    )

    doc_candidate_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    metadata_candidate_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_metadata_candidate.candidate_id",
            ondelete="CASCADE",
            name="fk_doc_candidate_metadata",
        ),
        nullable=False,
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_document.source_document_id",
            ondelete="CASCADE",
            name="fk_doc_candidate_source_doc",
        ),
        nullable=False,
    )
    normalized_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_doc_candidate_norm_content",
        ),
        nullable=True,
    )
    extracted_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_content.content_id",
            ondelete="SET NULL",
            name="fk_doc_candidate_ext_content",
        ),
        nullable=True,
    )
    scheme_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="SET NULL",
            name="fk_doc_candidate_scheme",
        ),
        nullable=True,
    )
    bundle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_candidate_bundle.bundle_id",
            ondelete="SET NULL",
            name="fk_doc_candidate_bundle",
        ),
        nullable=True,
    )

    canonical_document_type: Mapped[str | None] = mapped_column(String(100))
    document_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    mandatory_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    requirement_level: Mapped[str] = mapped_column(
        String(20), nullable=False, default="UNSPECIFIED"
    )

    source_page: Mapped[int | None] = mapped_column(Integer)
    source_section: Mapped[str | None] = mapped_column(String(255))
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    original_evidence_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)

    conflict_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    conflict_detail: Mapped[str | None] = mapped_column(Text)

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="EXTRACTED"
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_doc_candidate_reviewer",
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

    metadata_candidate: Mapped[SchemeMetadataCandidate] = relationship(
        back_populates="documents"
    )
    source_document: Mapped[SchemeSourceDocument] = relationship()
    scheme: Mapped[SchemeMaster | None] = relationship()
    bundle: Mapped[SchemeCandidateBundle | None] = relationship(
        back_populates="document_candidates"
    )
    reviewer: Mapped[UserAccount | None] = relationship()

    def __repr__(self) -> str:
        return f"<SchemeDocumentCandidate {self.doc_candidate_id} {self.document_name}>"


__all__ = [
    "APPLICATION_MODES",
    "CANDIDATE_STATUSES",
    "DOCUMENT_REQUIREMENT_LEVELS",
    "METADATA_EXTRACTION_METHODS",
    "SchemeDocumentCandidate",
    "SchemeMetadataCandidate",
]
