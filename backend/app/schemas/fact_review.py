"""Schemas for admin profile fact verification, review queues, and conflict resolution."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class FactProvenanceRecordOut(BaseModel):
    provenance_id: str
    source_type: str
    source_reference: Optional[str] = None
    source_text: Optional[str] = None
    document_id: Optional[str] = None
    document_filename: Optional[str] = None
    form_answer_id: Optional[str] = None
    verification_status: str
    verification_date: Optional[str] = None
    previous_value: Optional[str] = None
    new_value: Optional[str] = None
    action_performed: Optional[str] = None
    acting_user_id: Optional[str] = None
    reason: Optional[str] = None
    created_at: Optional[str] = None


class CompetingFactValueOut(BaseModel):
    provenance_id: str
    value: Optional[str] = None
    source_type: str
    document_id: Optional[str] = None
    document_filename: Optional[str] = None
    source_reference: Optional[str] = None
    source_text: Optional[str] = None
    action_performed: Optional[str] = None
    verification_status: str
    created_at: Optional[str] = None


class AdminFactReviewItemOut(BaseModel):
    fact_id: str
    citizen_id: str
    fact_code: str
    fact_label: str
    fact_value: Optional[str] = None
    data_type: str
    source: str
    verified: bool
    verification_status: str
    confidence: Optional[float] = None
    source_document_id: Optional[str] = None
    source_document_filename: Optional[str] = None
    evidence_reference: Optional[str] = None
    evidence_text: Optional[str] = None
    has_conflict: bool
    conflicting_value: Optional[str] = None
    conflicting_document_id: Optional[str] = None
    conflicting_document_name: Optional[str] = None
    competing_values: list[CompetingFactValueOut] = Field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    latest_document_id: Optional[str] = None
    latest_document_name: Optional[str] = None
    provenance_count: int
    provenance_records: list[FactProvenanceRecordOut] = Field(default_factory=list)


class CanonicalSyncResultOut(BaseModel):
    synced: bool
    domain: Optional[str] = None
    column: Optional[str] = None
    previous_value: Any = None
    new_value: Any = None
    reason: Optional[str] = None


class AdminFactVerifyRequest(BaseModel):
    approved_value: Optional[str] = Field(default=None, max_length=1000)
    reason: Optional[str] = Field(default=None, max_length=1000)
    sync_to_profile: bool = True
    expected_citizen_id: Optional[uuid.UUID] = None


class AdminFactRejectRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    expected_citizen_id: Optional[uuid.UUID] = None

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Rejection reason must contain at least 3 non-whitespace characters")
        return cleaned


class AdminFactConflictResolveRequest(BaseModel):
    decision: Literal["KEEP_EXISTING", "ACCEPT_DOCUMENT", "REJECT_CANDIDATE"]
    reason: str = Field(..., min_length=3, max_length=1000)
    document_id: Optional[uuid.UUID] = None
    provenance_id: Optional[uuid.UUID] = None
    sync_to_profile: bool = True
    expected_citizen_id: Optional[uuid.UUID] = None

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Resolution reason must contain at least 3 non-whitespace characters")
        return cleaned


class AdminFactActionResponse(BaseModel):
    fact: AdminFactReviewItemOut
    canonical_sync: Optional[CanonicalSyncResultOut] = None
