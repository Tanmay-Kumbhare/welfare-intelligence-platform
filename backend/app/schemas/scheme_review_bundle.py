"""
Pydantic v2 schemas for Batch 4A: Scheme Candidate Linking & Unified Review.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.rule_candidate import AstCandidateOut
from app.schemas.scheme_metadata_candidate import (
    DocumentCandidateOut,
    MetadataCandidateDetailOut,
)

UnifiedReviewStatusType = Literal[
    "AWAITING_REVIEW",
    "REQUIRES_HUMAN_REVIEW",
    "APPROVED",
    "REJECTED",
    "INVALID_OR_BLOCKED",
]

AggregateValidationStatusType = Literal[
    "VALID",
    "NEEDS_REVIEW",
    "INVALID",
]


class SchemeCandidateLinkRequest(BaseModel):
    """Request payload to associate metadata, document, and/or eligibility candidates."""

    bundle_id: uuid.UUID | None = None
    scheme_id: uuid.UUID | None = None
    canonical_scheme_name: str | None = Field(default=None, max_length=255)
    official_scheme_identifier: str | None = Field(default=None, max_length=100)
    department_name: str | None = Field(default=None, max_length=255)
    scheme_category: str | None = Field(default=None, max_length=50)
    metadata_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    document_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    eligibility_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    include_linked_children: bool = True
    link_notes: str | None = None


class SchemeCandidateUnlinkRequest(BaseModel):
    """Request payload to safely detach candidates from a review bundle."""

    metadata_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    document_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    eligibility_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    reason: str | None = None


class BundleReviewDecisionRequest(BaseModel):
    """Parent review workspace decision (never silently approves child candidates)."""

    decision: Literal["IN_REVIEW", "APPROVED", "REJECTED", "CHANGES_REQUESTED"]
    review_notes: str | None = None


class SourceContentProvenanceOut(BaseModel):
    content_id: uuid.UUID
    content_type: str
    language: str | None = None
    processing_status: str
    extraction_version: str | None = None
    ocr_engine: str | None = None
    confidence: float | None = None
    source_content_id: uuid.UUID | None = None
    source_text_hash: str | None = None
    translation_provider: str | None = None
    normalized_at: datetime | None = None


class BundleSourceDocumentOut(BaseModel):
    source_document_id: uuid.UUID
    source_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    document_name: str
    document_url: str
    document_type: str | None = None
    language: str | None = None
    detected_language: str | None = None
    translation_status: str | None = None
    processing_status: str
    ingestion_mode: str | None = None
    version: int
    content_hash: str | None = None
    contents: list[SourceContentProvenanceOut] = Field(default_factory=list)


class BundleMetadataCandidateOut(MetadataCandidateDetailOut):
    bundle_id: uuid.UUID | None = None
    effective_approved: bool = False


class BundleDocumentCandidateOut(DocumentCandidateOut):
    bundle_id: uuid.UUID | None = None
    effective_approved: bool = False


class BundleEligibilityCandidateOut(AstCandidateOut):
    bundle_id: uuid.UUID | None = None
    effective_approved: bool = False


class BundleAuditEntryOut(BaseModel):
    audit_id: uuid.UUID
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    actor_email: str | None = None
    outcome: str
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    context: dict[str, Any] | None = None
    created_at: datetime


class SchemeReviewBundleSummaryOut(BaseModel):
    bundle_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    scheme_name_linked: str | None = None
    canonical_scheme_name: str
    official_scheme_identifier: str | None = None
    department_name: str | None = None
    scheme_category: str | None = None
    bundle_review_status: str
    unified_review_status: UnifiedReviewStatusType
    overall_validation_status: AggregateValidationStatusType
    is_ready_to_publish: bool = False
    review_blockers: list[str] = Field(default_factory=list)

    metadata_count: int = 0
    document_count: int = 0
    eligibility_count: int = 0
    source_document_count: int = 0
    duplicate_count: int = 0
    conflict_count: int = 0
    invalid_eligibility_count: int = 0
    unapproved_child_count: int = 0
    avg_confidence: float | None = None

    reviewed_by_user_id: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None
    created_at: datetime
    updated_at: datetime


class SchemeReviewBundleDetailOut(SchemeReviewBundleSummaryOut):
    source_documents: list[BundleSourceDocumentOut] = Field(default_factory=list)
    metadata_candidates: list[BundleMetadataCandidateOut] = Field(default_factory=list)
    document_candidates: list[BundleDocumentCandidateOut] = Field(default_factory=list)
    eligibility_candidates: list[BundleEligibilityCandidateOut] = Field(
        default_factory=list
    )
    duplicate_warnings: list[dict[str, Any]] = Field(default_factory=list)
    conflict_warnings: list[dict[str, Any]] = Field(default_factory=list)
    link_history: list[dict[str, Any]] = Field(default_factory=list)
    audit_history: list[BundleAuditEntryOut] = Field(default_factory=list)


class SchemeCandidateLinkResponse(BaseModel):
    bundle: SchemeReviewBundleDetailOut
    reused: bool = False
    newly_linked: dict[str, int] = Field(default_factory=dict)
    already_linked: dict[str, int] = Field(default_factory=dict)


__all__ = [
    "AggregateValidationStatusType",
    "BundleAuditEntryOut",
    "BundleDocumentCandidateOut",
    "BundleEligibilityCandidateOut",
    "BundleMetadataCandidateOut",
    "BundleReviewDecisionRequest",
    "BundleSourceDocumentOut",
    "SchemeCandidateLinkRequest",
    "SchemeCandidateLinkResponse",
    "SchemeCandidateUnlinkRequest",
    "SchemeReviewBundleDetailOut",
    "SchemeReviewBundleSummaryOut",
    "SourceContentProvenanceOut",
    "UnifiedReviewStatusType",
]
