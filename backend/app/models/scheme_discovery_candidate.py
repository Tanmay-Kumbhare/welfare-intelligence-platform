"""Reviewable scheme and document discoveries from registered government sources."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


class SchemeDiscoveryCandidate(Base):
    __tablename__ = "tbl_scheme_discovery_candidate"
    __table_args__ = (
        CheckConstraint("processing_status IN ('DISCOVERED','DOWNLOADING','READY_FOR_EXTRACTION','FAILED')", name="ck_discovery_candidate_processing"),
        CheckConstraint("review_status IN ('DISCOVERED','SELECTED','EXCLUDED')", name="ck_discovery_candidate_review"),
        CheckConstraint("match_status IN ('NEW','EXACT_MATCH','POTENTIAL_DUPLICATE','UNCERTAIN')", name="ck_discovery_candidate_match"),
        UniqueConstraint("source_id", "normalized_url", name="uq_discovery_candidate_source_url"),
        Index("ix_discovery_candidate_review", "review_status", "processing_status", "discovery_timestamp"),
        Index("ix_discovery_candidate_job", "discovery_job_id"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), nullable=False)
    discovery_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_background_job.job_id", ondelete="SET NULL"))
    source_resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL"))
    matched_scheme_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_master.scheme_id", ondelete="SET NULL"))
    scheme_name: Mapped[str] = mapped_column(String(255), nullable=False)
    department_name: Mapped[str | None] = mapped_column(String(255))
    scheme_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    discovery_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    processing_status: Mapped[str] = mapped_column(String(30), nullable=False, default="DISCOVERED")
    review_status: Mapped[str] = mapped_column(String(20), nullable=False, default="DISCOVERED")
    match_status: Mapped[str] = mapped_column(String(30), nullable=False, default="UNCERTAIN")
    match_confidence: Mapped[float | None] = mapped_column(Float)
    evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    documents: Mapped[list["SchemeDiscoveryDocument"]] = relationship(back_populates="candidate", cascade="all, delete-orphan")


class SchemeDiscoveryDocument(Base):
    __tablename__ = "tbl_scheme_discovery_document"
    __table_args__ = (
        CheckConstraint("status IN ('DISCOVERED','DOWNLOADING','DOWNLOADED','FAILED','EXCLUDED')", name="ck_discovery_document_status"),
        UniqueConstraint("candidate_id", "document_url", name="uq_discovery_document_candidate_url"),
        Index("ix_discovery_document_resource", "resource_id"),
    )

    discovery_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="CASCADE"), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL"))
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="SET NULL"))
    document_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    document_title: Mapped[str | None] = mapped_column(String(500))
    document_type: Mapped[str] = mapped_column(String(40), nullable=False, default="OTHER")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DISCOVERED")
    error_detail: Mapped[str | None] = mapped_column(Text)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    candidate: Mapped[SchemeDiscoveryCandidate] = relationship(back_populates="documents")
