"""
Strict Pydantic v2 schemas for Batch 3A: Scheme Metadata and Required-Document
Extraction, LLM JSON validation, provenance/evidence tracking, and review APIs.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.scheme_metadata_candidate import (
    APPLICATION_MODES,
    DOCUMENT_REQUIREMENT_LEVELS,
)
from app.services.document_admin_service import REQUIRED_DOCUMENT_TYPES
from app.services.scheme_admin_service import (
    APPLICATION_WINDOW_TYPES,
    SCHEME_CATEGORIES,
    SCHEME_PERSONAS,
)

FIELD_EVIDENCE_STATUSES = ("EXTRACTED", "MISSING", "CONFLICTING", "AMBIGUOUS")


def _clean_optional_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _clean_http_url(val: Any) -> str | None:
    s = _clean_optional_str(val)
    if s is None:
        return None
    if not s.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return s[:500]


# ----------------------------------------------------------------------
# Strict LLM Structured Output Schemas (extra="forbid")
# ----------------------------------------------------------------------


class ExtractedEvidenceRef(BaseModel):
    """Source grounding reference required for every extracted value."""

    model_config = ConfigDict(extra="forbid")

    page_number: int | None = Field(default=None, ge=1)
    section: str | None = Field(default=None, max_length=255)
    evidence_text: str = Field(..., min_length=1, max_length=2000)

    @field_validator("evidence_text", mode="before")
    @classmethod
    def _strip_evidence(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("evidence_text must not be empty")
        return s

    @field_validator("section", mode="before")
    @classmethod
    def _strip_section(cls, v: Any) -> str | None:
        return _clean_optional_str(v)


class ExtractedTextField(BaseModel):
    """Single scalar metadata value backed by explicit evidence."""

    model_config = ConfigDict(extra="forbid")

    value: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: ExtractedEvidenceRef | None = None

    @field_validator("value", mode="before")
    @classmethod
    def _strip_val(cls, v: Any) -> str | None:
        return _clean_optional_str(v)


class ExtractedDateField(BaseModel):
    """Single date metadata value backed by explicit evidence."""

    model_config = ConfigDict(extra="forbid")

    value: date | None = None
    raw_text: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: ExtractedEvidenceRef | None = None

    @field_validator("raw_text", mode="before")
    @classmethod
    def _strip_raw(cls, v: Any) -> str | None:
        return _clean_optional_str(v)


class ExtractedBenefitItem(BaseModel):
    """Single structured benefit item extracted from scheme source text."""

    model_config = ConfigDict(extra="forbid")

    benefit_type: str = Field(default="FINANCIAL_ASSISTANCE", max_length=80)
    description: str = Field(..., min_length=1, max_length=1000)
    amount_text: str | None = Field(default=None, max_length=120)
    amount_numeric: float | None = Field(default=None, ge=0.0)
    currency: str | None = Field(default=None, max_length=16)
    frequency: str | None = Field(default=None, max_length=64)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: ExtractedEvidenceRef

    @field_validator("description", mode="before")
    @classmethod
    def _strip_desc(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("benefit description must not be empty")
        return s


class ExtractedDeadlineItem(BaseModel):
    """Single deadline or application schedule item backed by evidence."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(..., min_length=1, max_length=120)
    date_iso: date | None = None
    raw_date_text: str | None = Field(default=None, max_length=160)
    deadline_type: str | None = Field(default=None, max_length=60)
    notes: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: ExtractedEvidenceRef


class ExtractedContactDetails(BaseModel):
    """Optional helpline/contact info when explicitly present."""

    model_config = ConfigDict(extra="forbid")

    helpline: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    office_address: str | None = Field(default=None, max_length=500)
    evidence: ExtractedEvidenceRef | None = None


class ExtractedDocumentItem(BaseModel):
    """Required/optional document item extracted strictly from source evidence."""

    model_config = ConfigDict(extra="forbid")

    document_name: str = Field(..., min_length=1, max_length=255)
    canonical_document_type: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    requirement_level: Literal[
        "MANDATORY", "OPTIONAL", "CONDITIONAL", "UNSPECIFIED"
    ] = "UNSPECIFIED"
    mandatory_flag: bool | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: ExtractedEvidenceRef

    @field_validator("document_name", mode="before")
    @classmethod
    def _strip_doc_name(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("document_name must not be empty")
        return s[:255]

    @field_validator("canonical_document_type", mode="before")
    @classmethod
    def _normalize_canonical_type(cls, v: Any) -> str | None:
        s = _clean_optional_str(v)
        if s is None:
            return None
        upper = s.upper()
        return upper if upper in REQUIRED_DOCUMENT_TYPES else None

    @model_validator(mode="after")
    def _align_mandatory_and_level(self) -> ExtractedDocumentItem:
        if self.requirement_level == "MANDATORY":
            self.mandatory_flag = True
        elif self.requirement_level == "OPTIONAL":
            self.mandatory_flag = False
        elif self.requirement_level == "CONDITIONAL":
            self.mandatory_flag = None
        else:
            # UNSPECIFIED: never assume mandatory=True without explicit wording
            self.mandatory_flag = None
        return self


class ExtractedConflictItem(BaseModel):
    """Explicit conflict or ambiguity identified in the document."""

    model_config = ConfigDict(extra="forbid")

    field_name: str = Field(..., min_length=1, max_length=100)
    conflict_type: Literal["CONFLICTING", "AMBIGUOUS"] = "CONFLICTING"
    reason: str = Field(..., min_length=1, max_length=500)
    competing_values: list[dict[str, Any]] = Field(default_factory=list)


class LLMSchemeMetadataBundle(BaseModel):
    """
    Strict JSON contract expected from Gemini/Groq scheme metadata extraction.
    Missing or conflicting fields MUST remain null and appear in `conflicts` /
    `missing_fields` rather than being guessed.
    """

    model_config = ConfigDict(extra="forbid")

    scheme_name: ExtractedTextField | None = None
    official_scheme_identifier: ExtractedTextField | None = None
    department_name: ExtractedTextField | None = None
    scheme_category: ExtractedTextField | None = None
    target_persona: ExtractedTextField | None = None
    description: ExtractedTextField | None = None
    objectives: ExtractedTextField | None = None
    plain_language_explanation: ExtractedTextField | None = None
    application_procedure: ExtractedTextField | None = None
    benefit_description: ExtractedTextField | None = None
    benefits: list[ExtractedBenefitItem] = Field(default_factory=list)
    application_mode: ExtractedTextField | None = None
    application_url: ExtractedTextField | None = None
    official_source_url: ExtractedTextField | None = None
    application_window_type: ExtractedTextField | None = None
    start_date: ExtractedDateField | None = None
    end_date: ExtractedDateField | None = None
    deadlines: list[ExtractedDeadlineItem] = Field(default_factory=list)
    contact_details: ExtractedContactDetails | None = None
    required_documents: list[ExtractedDocumentItem] = Field(default_factory=list)
    conflicts: list[ExtractedConflictItem] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_vocabularies(self) -> LLMSchemeMetadataBundle:
        if self.scheme_category and self.scheme_category.value:
            val = self.scheme_category.value.strip().upper()
            self.scheme_category.value = val if val in SCHEME_CATEGORIES else None
        if self.target_persona and self.target_persona.value:
            val = self.target_persona.value.strip().upper()
            self.target_persona.value = val if val in SCHEME_PERSONAS else None
        if self.application_mode and self.application_mode.value:
            val = self.application_mode.value.strip().upper()
            self.application_mode.value = val if val in APPLICATION_MODES else None
        if self.application_window_type and self.application_window_type.value:
            val = self.application_window_type.value.strip().upper()
            self.application_window_type.value = (
                val if val in APPLICATION_WINDOW_TYPES else None
            )
        if self.application_url and self.application_url.value:
            try:
                self.application_url.value = _clean_http_url(self.application_url.value)
            except ValueError:
                self.application_url.value = None
        if self.official_source_url and self.official_source_url.value:
            try:
                self.official_source_url.value = _clean_http_url(
                    self.official_source_url.value
                )
            except ValueError:
                self.official_source_url.value = None
        return self


# ----------------------------------------------------------------------
# Admin API Request / Response Schemas
# ----------------------------------------------------------------------


class MetadataExtractionRequest(BaseModel):
    """Trigger scheme metadata + required-document extraction on a snapshot."""

    scheme_id: uuid.UUID | None = None
    force_strategy: Literal["auto", "llm", "deterministic"] = "auto"
    preferred_provider: Literal["gemini", "groq"] | None = None
    force: bool = False
    auto_normalize: bool = False


class DocumentCandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    doc_candidate_id: uuid.UUID
    metadata_candidate_id: uuid.UUID
    source_document_id: uuid.UUID
    normalized_content_id: uuid.UUID | None = None
    extracted_content_id: uuid.UUID | None = None
    scheme_id: uuid.UUID | None = None

    canonical_document_type: str | None = None
    document_name: str
    description: str | None = None
    mandatory_flag: bool | None = None
    requirement_level: str

    source_page: int | None = None
    source_section: str | None = None
    evidence_text: str
    original_evidence_text: str | None = None
    confidence: float | None = None

    conflict_flag: bool = False
    conflict_detail: str | None = None

    status: str
    reviewed_by_user_id: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None
    created_at: datetime
    updated_at: datetime


class MetadataCandidateSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    candidate_id: uuid.UUID
    source_document_id: uuid.UUID
    normalized_content_id: uuid.UUID | None = None
    extracted_content_id: uuid.UUID | None = None
    scheme_id: uuid.UUID | None = None
    resource_id: uuid.UUID | None = None

    scheme_name: str | None = None
    official_scheme_identifier: str | None = None
    department_name: str | None = None
    scheme_category: str | None = None
    target_persona: str | None = None
    application_mode: str | None = None
    application_url: str | None = None
    application_window_type: str | None = None
    start_date: date | None = None
    end_date: date | None = None

    extraction_method: str
    model_provider: str | None = None
    model_version: str | None = None
    confidence: float | None = None
    status: str
    reviewed_by_user_id: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None
    extracted_at: datetime
    created_at: datetime
    updated_at: datetime

    document_count: int = 0
    conflict_count: int = 0
    missing_fields_count: int = 0
    document_name: str | None = None
    scheme_name_linked: str | None = None


class MetadataCandidateDetailOut(MetadataCandidateSummaryOut):
    description: str | None = None
    objectives: str | None = None
    plain_language_explanation: str | None = None
    application_procedure: str | None = None
    benefit_description: str | None = None
    benefits_json: list[dict[str, Any]] | None = None
    official_source_url: str | None = None
    deadlines_json: list[dict[str, Any]] | None = None
    contact_details_json: dict[str, Any] | None = None
    field_evidence_json: dict[str, Any] | None = None
    conflicts_json: list[dict[str, Any]] | None = None
    missing_fields_json: list[str] | None = None
    documents: list[DocumentCandidateOut] = Field(default_factory=list)


class MetadataExtractionResponse(BaseModel):
    candidate: MetadataCandidateDetailOut
    reused: bool = False


class MetadataCandidateUpdate(BaseModel):
    """Admin modifications to a metadata candidate before approval."""

    scheme_id: uuid.UUID | None = None
    scheme_name: str | None = Field(default=None, max_length=255)
    official_scheme_identifier: str | None = Field(default=None, max_length=100)
    department_name: str | None = Field(default=None, max_length=255)
    scheme_category: str | None = None
    target_persona: str | None = None
    description: str | None = None
    objectives: str | None = None
    plain_language_explanation: str | None = None
    application_procedure: str | None = None
    benefit_description: str | None = None
    application_mode: Literal["ONLINE", "OFFLINE", "BOTH"] | None = None
    application_url: str | None = Field(default=None, max_length=500)
    official_source_url: str | None = Field(default=None, max_length=500)
    application_window_type: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    review_notes: str | None = None

    @field_validator("scheme_category")
    @classmethod
    def _val_cat(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in SCHEME_CATEGORIES:
            raise ValueError(
                f"scheme_category must be one of: {', '.join(SCHEME_CATEGORIES)}"
            )
        return val

    @field_validator("target_persona")
    @classmethod
    def _val_persona(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in SCHEME_PERSONAS:
            raise ValueError(
                f"target_persona must be one of: {', '.join(SCHEME_PERSONAS)}"
            )
        return val

    @field_validator("application_window_type")
    @classmethod
    def _val_win(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in APPLICATION_WINDOW_TYPES:
            raise ValueError(
                f"application_window_type must be one of: {', '.join(APPLICATION_WINDOW_TYPES)}"
            )
        return val

    @field_validator("application_url", "official_source_url")
    @classmethod
    def _val_urls(cls, v: str | None) -> str | None:
        return _clean_http_url(v)


class DocumentCandidateUpdate(BaseModel):
    """Admin edits to an extracted required-document candidate prior to approval."""

    document_name: str | None = Field(default=None, min_length=1, max_length=255)
    canonical_document_type: str | None = None
    description: str | None = None
    mandatory_flag: bool | None = None
    requirement_level: Literal[
        "MANDATORY", "OPTIONAL", "CONDITIONAL", "UNSPECIFIED"
    ] | None = None
    review_notes: str | None = None

    @field_validator("canonical_document_type")
    @classmethod
    def _val_doc_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().upper()
        if not val:
            return None
        if val not in REQUIRED_DOCUMENT_TYPES:
            raise ValueError(
                f"canonical_document_type must be one of: {', '.join(REQUIRED_DOCUMENT_TYPES)}"
            )
        return val

    @model_validator(mode="after")
    def _sync_flags(self) -> DocumentCandidateUpdate:
        if self.requirement_level == "MANDATORY":
            self.mandatory_flag = True
        elif self.requirement_level == "OPTIONAL":
            self.mandatory_flag = False
        elif self.requirement_level in ("CONDITIONAL", "UNSPECIFIED"):
            self.mandatory_flag = None
        elif self.requirement_level is None and self.mandatory_flag is not None:
            self.requirement_level = "MANDATORY" if self.mandatory_flag else "OPTIONAL"
        return self


class CandidateReviewDecisionRequest(BaseModel):
    decision: Literal["IN_REVIEW", "APPROVED", "REJECTED", "CHANGES_REQUESTED"]
    review_notes: str | None = None


__all__ = [
    "APPLICATION_MODES",
    "CandidateReviewDecisionRequest",
    "DOCUMENT_REQUIREMENT_LEVELS",
    "DocumentCandidateOut",
    "DocumentCandidateUpdate",
    "ExtractedBenefitItem",
    "ExtractedConflictItem",
    "ExtractedContactDetails",
    "ExtractedDateField",
    "ExtractedDeadlineItem",
    "ExtractedDocumentItem",
    "ExtractedEvidenceRef",
    "ExtractedTextField",
    "FIELD_EVIDENCE_STATUSES",
    "LLMSchemeMetadataBundle",
    "MetadataCandidateDetailOut",
    "MetadataCandidateSummaryOut",
    "MetadataCandidateUpdate",
    "MetadataExtractionRequest",
    "MetadataExtractionResponse",
]
