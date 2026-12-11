"""Auditable orchestration runs for scheme intelligence extraction."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


class SchemeIntelligenceRun(Base):
    __tablename__ = "tbl_scheme_intelligence_run"
    __table_args__ = (
        CheckConstraint("status IN ('QUEUED','EXTRACTING','VALIDATING','REVIEW_REQUIRED','FAILED')", name="ck_scheme_intelligence_run_status"),
        Index("ix_intelligence_run_candidate", "discovery_candidate_id", "created_at"),
        Index("ix_intelligence_run_status", "status", "created_at"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    discovery_candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="CASCADE"), nullable=False)
    background_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_background_job.job_id", ondelete="CASCADE"), nullable=False, unique=True)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_user_account.user_id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="QUEUED")
    schema_version: Mapped[str] = mapped_column(String(40), nullable=False, default="scheme-intelligence-v1")
    provider_preference: Mapped[str | None] = mapped_column(String(40))
    progress_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
