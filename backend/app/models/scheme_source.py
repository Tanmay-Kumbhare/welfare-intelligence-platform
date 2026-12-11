"""
Scheme source and ingestion ORM models.

Tables:
  - tbl_scheme_source             An external source schemes can be obtained from
  - tbl_scheme_source_document    A document retrieved from a source
  - tbl_scheme_source_content     Raw/processed content of a document
  - tbl_scheme_rule_provenance    Links an eligibility rule to its source text
  - tbl_scheme_ingestion_run      One ingestion run against a source

Phase 1 only creates the infrastructure — no actual ingestion runs happen yet.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:  # pragma: no cover
    from app.models.scheme import SchemeEligibilityRule, SchemeMaster

# Canonical source types.
SCHEME_SOURCE_TYPES = (
    "GOVERNMENT_API",
    "GOVERNMENT_WEBSITE",
    "GOVERNMENT_PORTAL",
    "GOVERNMENT_PDF",
    "OTHER_AUTHORIZED_SOURCE",
)

# Canonical content types for tbl_scheme_source_content.
CONTENT_TYPES = ("RAW", "NORMALIZED", "EXTRACTED_TEXT")

# Canonical processing statuses.
PROCESSING_STATUSES = ("PENDING", "PROCESSING", "PROCESSED", "FAILED")

# Canonical translation statuses (Batch 2B).
TRANSLATION_STATUSES = (
    "PENDING",
    "PROCESSING",
    "PROCESSED",
    "REVIEW_REQUIRED",
    "FAILED",
)

# Canonical resource types for tbl_scheme_source_resource (frozen Task 1E).
RESOURCE_TYPES = (
    "CATALOGUE_PAGE",
    "SCHEME_PAGE",
    "PDF",
    "APPLICATION_PORTAL",
    "API_ENDPOINT",
    "DOCUMENT_ARCHIVE",
    "OTHER",
)

# Canonical resource statuses (frozen Task 1E).
RESOURCE_STATUSES = ("ACTIVE", "INACTIVE", "RETIRED")

# Canonical snapshot document types.
SCHEME_DOCUMENT_TYPES = (
    "GUIDELINE",
    "NOTIFICATION",
    "RESOLUTION",
    "APPLICATION_FORM",
    "OTHER",
)

# Canonical snapshot ingestion modes (migration 0019).
DOCUMENT_INGESTION_MODES = (
    "URL_FETCH",
    "MANUAL_PDF_UPLOAD",
    "MANUAL_TEXT_SUBMISSION",
)

# Canonical ingestion-item statuses (frozen Task 1E).
INGESTION_ITEM_STATUSES = ("PENDING", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED")

# Canonical scheme source org types (migration 0011).
SCHEME_SOURCE_ORG_TYPES = (
    "DEPARTMENT",
    "COMMISSIONERATE",
    "DIRECTORATE",
    "BOARD",
    "CORPORATION",
    "MISSION",
    "COMMISSION",
    "PLATFORM",
)


class SchemeSource(Base):
    __tablename__ = "tbl_scheme_source"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('GOVERNMENT_API','GOVERNMENT_WEBSITE','GOVERNMENT_PORTAL',"
            "'GOVERNMENT_PDF','OTHER_AUTHORIZED_SOURCE')",
            name="ck_scheme_source_type",
        ),
        CheckConstraint(
            "org_type IS NULL OR org_type IN ('DEPARTMENT','COMMISSIONERATE',"
            "'DIRECTORATE','BOARD','CORPORATION','MISSION','COMMISSION','PLATFORM')",
            name="ck_scheme_source_org_type",
        ),
        CheckConstraint(
            "source_kind IN ('PORTAL','SCHEME_PAGE','GR_PDF','NOTIFICATION')",
            name="ck_scheme_source_kind",
        ),
        CheckConstraint(
            "monitor_interval_hours BETWEEN 1 AND 720 AND crawl_max_depth BETWEEN 0 AND 5 AND crawl_page_limit BETWEEN 1 AND 300",
            name="ck_scheme_source_discovery_limits",
        ),
        UniqueConstraint("source_name", name="uq_scheme_source_name"),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500))
    canonical_base_url: Mapped[str | None] = mapped_column(String(500))
    authority_name: Mapped[str | None] = mapped_column(String(255))
    precedence_rank: Mapped[int | None] = mapped_column(Integer)
    fetch_policy: Mapped[str | None] = mapped_column(String(50))
    org_type: Mapped[str | None] = mapped_column(String(50))
    source_kind: Mapped[str] = mapped_column(String(30), nullable=False, default="PORTAL")
    seed_scheme_name: Mapped[str | None] = mapped_column(String(255))
    allowed_domains: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    monitor_interval_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=168)
    crawl_max_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    crawl_page_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=250)
    # ACTIVE | INACTIVE | RETIRED
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )

    documents: Mapped[list["SchemeSourceDocument"]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )
    resources: Mapped[list["SchemeSourceResource"]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )
    ingestion_runs: Mapped[list["SchemeIngestionRun"]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<SchemeSource {self.source_name} ({self.source_type})>"


class SchemeSourceDocument(Base):
    __tablename__ = "tbl_scheme_source_document"
    __table_args__ = (
        # Same document (by URL) may be re-retrieved as new versions;
        # uniqueness is enforced on (source, name, version) instead of URL
        # so URL changes don't duplicate logical documents.
        CheckConstraint(
            "translation_status IS NULL OR translation_status IN "
            "('PENDING','PROCESSING','PROCESSED','REVIEW_REQUIRED','FAILED')",
            name="ck_source_document_translation_status",
        ),
        UniqueConstraint(
            "source_id", "document_name", "version", name="uq_source_document_version"
        ),
    )

    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Nullable: a document can be discovered before being linked to a scheme.
    scheme_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_master.scheme_id", ondelete="SET NULL"),
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_name: Mapped[str] = mapped_column(String(255), nullable=False)
    document_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # GUIDELINE | NOTIFICATION | RESOLUTION | APPLICATION_FORM | OTHER
    document_type: Mapped[str | None] = mapped_column(String(50))
    # e.g. en, hi, mr
    language: Mapped[str | None] = mapped_column(String(10), default="en")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[date | None] = mapped_column(Date)
    # SHA-256 of the retrieved bytes — change detection between retrievals.
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # PENDING | PROCESSING | PROCESSED | FAILED
    processing_status: Mapped[str] = mapped_column(String(20), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # --- Phase 3B (migration 0008): resource link + fetch evidence. All
    # nullable — pre-0008 snapshots keep resource_id = NULL and stay valid.
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_resource.resource_id", ondelete="SET NULL"
        ),
        index=True,
    )
    http_status: Mapped[int | None] = mapped_column(Integer)
    final_url: Mapped[str | None] = mapped_column(String(1000))
    content_type: Mapped[str | None] = mapped_column(String(200))
    content_length: Mapped[int | None] = mapped_column(BigInteger)
    error_detail: Mapped[str | None] = mapped_column(Text)
    # --- Batch 1B (migration 0019): persistent PDF storage & provenance mode.
    storage_path: Mapped[str | None] = mapped_column(String(500))
    source_filename: Mapped[str | None] = mapped_column(String(255))
    ingestion_mode: Mapped[str | None] = mapped_column(String(30))
    # --- Batch 2B (migration 0021): language detection & translation lifecycle.
    detected_language: Mapped[str | None] = mapped_column(String(20))
    language_detection_method: Mapped[str | None] = mapped_column(String(50))
    language_confidence: Mapped[float | None] = mapped_column(Float)
    language_overridden: Mapped[bool | None] = mapped_column(
        Boolean, server_default=false()
    )
    translation_status: Mapped[str | None] = mapped_column(String(30))
    translation_error: Mapped[str | None] = mapped_column(Text)

    source: Mapped[SchemeSource] = relationship(back_populates="documents")
    resource: Mapped["SchemeSourceResource"] = relationship(
        back_populates="snapshots"
    )
    scheme: Mapped["SchemeMaster"] = relationship()
    contents: Mapped[list["SchemeSourceContent"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )
    rule_provenances: Mapped[list["SchemeRuleProvenance"]] = relationship(
        back_populates="source_document"
    )

    def __repr__(self) -> str:
        return f"<SchemeSourceDocument {self.document_name} v{self.version}>"


class SchemeSourceContent(Base):
    """Preserves the original raw content alongside any processed variants."""

    __tablename__ = "tbl_scheme_source_content"
    __table_args__ = (
        CheckConstraint(
            "content_type IN ('RAW','NORMALIZED','EXTRACTED_TEXT')",
            name="ck_scheme_content_type",
        ),
        UniqueConstraint(
            "source_document_id",
            "content_type",
            "language",
            name="uq_source_content_variant",
        ),
    )

    content_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # RAW | NORMALIZED | EXTRACTED_TEXT
    content_type: Mapped[str] = mapped_column(String(30), nullable=False)
    raw_content: Mapped[str | None] = mapped_column(Text)
    normalized_content: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(10), default="en")
    # PENDING | PROCESSING | PROCESSED | FAILED
    processing_status: Mapped[str] = mapped_column(String(20), default="PENDING")
    # Version tag of the extraction pipeline that produced this content.
    extraction_version: Mapped[str | None] = mapped_column(String(50))
    # --- Batch 2A (migration 0020): OCR engine, confidence, page-level spans.
    ocr_engine: Mapped[str | None] = mapped_column(String(50))
    confidence: Mapped[float | None] = mapped_column(Float)
    page_map_json: Mapped[list | None] = mapped_column(JSONB)
    # --- Batch 2B (migration 0021): translation provenance & validation warnings.
    source_content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_source_content.content_id", ondelete="SET NULL"),
    )
    source_text_hash: Mapped[str | None] = mapped_column(String(64))
    translation_provider: Mapped[str | None] = mapped_column(String(50))
    translation_model: Mapped[str | None] = mapped_column(String(120))
    translation_warnings: Mapped[list | None] = mapped_column(JSONB)
    normalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )

    document: Mapped[SchemeSourceDocument] = relationship(back_populates="contents")

    def __repr__(self) -> str:
        return f"<SchemeSourceContent {self.content_id} {self.content_type}>"


class SchemeRuleProvenance(Base):
    """
    Answers: "Why does the platform believe this scheme has this eligibility rule?"

    Links a structured rule (tbl_scheme_eligibility_rule row) to the exact
    source text it was extracted from.
    """

    __tablename__ = "tbl_scheme_rule_provenance"

    rule_provenance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_eligibility_rule.rule_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_document.source_document_id", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    # Exact text the rule was derived from.
    source_text: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_section: Mapped[str | None] = mapped_column(String(255))
    source_reference: Mapped[str | None] = mapped_column(String(255))
    # MANUAL | NLP_RULE_BASED | LLM_ASSISTED | API_IMPORT (future values fine)
    extraction_method: Mapped[str | None] = mapped_column(String(50))
    # 0.0-1.0
    extraction_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    # PENDING | VERIFIED | REJECTED
    verification_status: Mapped[str] = mapped_column(String(20), default="PENDING")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )

    rule: Mapped["SchemeEligibilityRule"] = relationship()
    source_document: Mapped[SchemeSourceDocument] = relationship(
        back_populates="rule_provenances"
    )

    def __repr__(self) -> str:
        return f"<SchemeRuleProvenance {self.rule_id} <- {self.source_document_id}>"


class SchemeIngestionRun(Base):
    """One ingestion attempt against one source. Infrastructure only for Phase 1."""

    __tablename__ = "tbl_scheme_ingestion_run"

    ingestion_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # RUNNING | COMPLETED | FAILED | CANCELLED
    status: Mapped[str] = mapped_column(String(20), default="RUNNING")
    records_discovered: Mapped[int] = mapped_column(Integer, default=0)
    records_created: Mapped[int] = mapped_column(Integer, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, default=0)
    records_failed: Mapped[int] = mapped_column(Integer, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )

    source: Mapped[SchemeSource] = relationship(back_populates="ingestion_runs")

    def __repr__(self) -> str:
        return f"<SchemeIngestionRun {self.ingestion_run_id} {self.status}>"


class SchemeSourceResource(Base):
    """
    Phase 3B (migration 0008): a stable, logical discoverable endpoint or
    document belonging to a source.

    A Resource is the identity of "the department scheme catalogue page",
    "a specific GR PDF", "an application portal", etc. Snapshots
    (tbl_scheme_source_document rows) reference it via nullable resource_id.

    Identity: (source_id, resource_url) with URL normalization applied by
    the application layer (see services.resource_service.normalize_resource_url)
    per the frozen Task 1E design.
    """

    __tablename__ = "tbl_scheme_source_resource"
    __table_args__ = (
        CheckConstraint(
            "resource_type IN ('CATALOGUE_PAGE','SCHEME_PAGE','PDF',"
            "'APPLICATION_PORTAL','API_ENDPOINT','DOCUMENT_ARCHIVE','OTHER')",
            name="ck_source_resource_type",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','INACTIVE','RETIRED')",
            name="ck_source_resource_status",
        ),
        UniqueConstraint(
            "source_id", "resource_url", name="uq_source_resource_url"
        ),
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    resource_name: Mapped[str] = mapped_column(String(500), nullable=False)
    # Normalized by the application layer before persistence (Task 1E rules).
    resource_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    # Exact operator-submitted URL (nullable for pre-0019 rows); used when fetching.
    raw_resource_url: Mapped[str | None] = mapped_column(String(1000))
    # CATALOGUE_PAGE | SCHEME_PAGE | PDF | APPLICATION_PORTAL | API_ENDPOINT
    # | DOCUMENT_ARCHIVE | OTHER
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20), default="en")
    # ACTIVE | INACTIVE | RETIRED
    status: Mapped[str | None] = mapped_column(String(20), default="ACTIVE")
    # e.g. HTTP_GET (future: PDF_GET, API_GET)
    fetch_method: Mapped[str | None] = mapped_column(String(50), default="HTTP_GET")
    is_application_portal: Mapped[bool | None] = mapped_column(
        Boolean, server_default=false()
    )
    discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )

    source: Mapped[SchemeSource] = relationship(back_populates="resources")
    snapshots: Mapped[list["SchemeSourceDocument"]] = relationship(
        back_populates="resource"
    )

    def __repr__(self) -> str:
        return f"<SchemeSourceResource {self.resource_name} ({self.resource_type})>"


class SchemeIngestionItem(Base):
    """
    Phase 3B (migration 0008): per-resource attempt tracking within one
    ingestion run. A run has zero or more items; each item optionally links
    the attempted resource and the snapshot (document) it produced.
    """

    __tablename__ = "tbl_scheme_ingestion_item"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','RUNNING','SUCCEEDED','FAILED','SKIPPED')",
            name="ck_ingestion_item_status",
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ingestion_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_ingestion_run.ingestion_run_id", ondelete="CASCADE"
        ),
        nullable=False,
        index=True,
    )
    # SET NULL: run/snapshot history must survive resource or snapshot removal.
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_resource.resource_id", ondelete="SET NULL"
        ),
    )
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_source_document.source_document_id", ondelete="SET NULL"
        ),
    )
    # PENDING | RUNNING | SUCCEEDED | FAILED | SKIPPED
    status: Mapped[str | None] = mapped_column(String(20), default="PENDING")
    http_status: Mapped[int | None] = mapped_column(Integer)
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=func.now()
    )

    run: Mapped[SchemeIngestionRun] = relationship()
    resource: Mapped[SchemeSourceResource] = relationship()

    def __repr__(self) -> str:
        return f"<SchemeIngestionItem {self.item_id} {self.status}>"
