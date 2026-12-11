"""Durable orchestration records for admin scheme ingestion jobs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


class BackgroundJob(Base):
    __tablename__ = "tbl_background_job"
    __table_args__ = (
        CheckConstraint("job_type IN ('SOURCE_FETCH','RESOURCE_FETCH','SOURCE_DISCOVERY','SCHEME_INTELLIGENCE')", name="ck_background_job_type"),
        CheckConstraint("status IN ('QUEUED','RUNNING','CRAWLING','DISCOVERING_LINKS','DOWNLOADING_DOCUMENTS','IDENTIFYING_SCHEMES','EXTRACTING','VALIDATING','RETRY_WAIT','SUCCEEDED','FAILED')", name="ck_background_job_status"),
        CheckConstraint("attempt_count >= 0 AND max_attempts > 0", name="ck_background_job_attempts"),
        Index("ix_background_job_claim", "status", "available_at", "created_at"),
        Index("ix_background_job_requester", "requested_by_user_id", "created_at"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="QUEUED")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_user_account.user_id", ondelete="SET NULL"))
    retry_parent_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_background_job.job_id", ondelete="SET NULL"))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    progress_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    attempts: Mapped[list["BackgroundJobAttempt"]] = relationship(back_populates="job", cascade="all, delete-orphan", order_by="BackgroundJobAttempt.attempt_number")


class BackgroundJobAttempt(Base):
    __tablename__ = "tbl_background_job_attempt"
    __table_args__ = (
        CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED')", name="ck_background_job_attempt_status"),
        UniqueConstraint("job_id", "attempt_number", name="uq_background_job_attempt_number"),
    )

    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tbl_background_job.job_id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_detail: Mapped[str | None] = mapped_column(Text)

    job: Mapped[BackgroundJob] = relationship(back_populates="attempts")
