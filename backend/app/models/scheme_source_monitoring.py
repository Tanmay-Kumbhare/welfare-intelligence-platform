"""Scheduled government source checks and reviewable document change records."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:
    from app.models.scheme_source import SchemeSource


class SchemeSourceMonitorState(Base):
    __tablename__ = "tbl_scheme_source_monitor_state"
    __table_args__ = (CheckConstraint("last_status IN ('NEVER','QUEUED','RUNNING','COMPLETED','FAILED')", name="ck_source_monitor_status"),)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), primary_key=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_status: Mapped[str] = mapped_column(String(20), nullable=False, default="NEVER")
    last_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_background_job.job_id", ondelete="SET NULL"))
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    source: Mapped["SchemeSource"] = relationship("SchemeSource")


class SchemeSourceChange(Base):
    __tablename__ = "tbl_scheme_source_change"
    __table_args__ = (
        CheckConstraint("change_type IN ('NEW_DOCUMENT','UPDATED_DOCUMENT')", name="ck_source_change_type"),
        CheckConstraint("materiality IN ('POTENTIAL','NON_MATERIAL','UNKNOWN')", name="ck_source_change_materiality"),
        CheckConstraint("review_status IN ('NEW','REVIEWED','IGNORED')", name="ck_source_change_review"),
        UniqueConstraint("source_id", "current_document_id", name="uq_source_change_current_doc"),
        Index("ix_source_change_reviewed_detected", "review_status", "detected_at"),
    )
    change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL"))
    previous_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="SET NULL"))
    current_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="CASCADE"), nullable=False)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="SET NULL"))
    change_type: Mapped[str] = mapped_column(String(30), nullable=False)
    materiality: Mapped[str] = mapped_column(String(20), nullable=False, default="UNKNOWN")
    review_status: Mapped[str] = mapped_column(String(20), nullable=False, default="NEW")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    comparison_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_user_account.user_id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
