"""
Pydantic v2 schemas for Batch 4B: Controlled Scheme Publishing & Version Management.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BundlePublishSelectionRequest(BaseModel):
    """Explicit component-selection payload for preview and publication."""

    publish_metadata: bool = True
    publish_documents: bool = True
    publish_rules: bool = True
    metadata_candidate_id: uuid.UUID | None = None
    document_candidate_ids: list[uuid.UUID] | None = None
    eligibility_candidate_id: uuid.UUID | None = None
    document_merge_mode: Literal["PRESERVE_EXISTING", "UPDATE_EXISTING"] = (
        "PRESERVE_EXISTING"
    )
    retire_document_types: list[str] = Field(default_factory=list)
    expected_scheme_version: int | None = None
    expected_active_rule_version_id: uuid.UUID | None = None
    expected_active_publication_id: uuid.UUID | None = None


class BundlePublishPreviewRequest(BundlePublishSelectionRequest):
    """Read-only publication preview request."""

    change_summary: str | None = Field(default=None, max_length=1000)


class BundlePublishRequest(BundlePublishSelectionRequest):
    """Explicit controlled publication request."""

    change_summary: str = Field(..., min_length=3, max_length=1000)


class SchemePublicationRollbackRequest(BaseModel):
    """Explicit rollback request restoring a historical publication snapshot."""

    reason: str = Field(..., min_length=3, max_length=1000)
    expected_active_publication_id: uuid.UUID | None = None
    expected_scheme_version: int | None = None
    expected_active_rule_version_id: uuid.UUID | None = None


class PreviewFieldChange(BaseModel):
    field: str
    previous_value: Any = None
    new_value: Any = None
    action: Literal["CREATE", "UPDATE", "PRESERVE", "CONFLICT"]


class PreviewDocumentAction(BaseModel):
    doc_candidate_id: uuid.UUID | None = None
    document_type: str
    document_name: str | None = None
    mandatory_flag: bool | None = None
    description: str | None = None
    action: Literal[
        "ADD", "UPDATE", "PRESERVE_EXISTING", "RETIRE", "CONFLICT", "BLOCKED"
    ]
    reason: str | None = None


class SchemePublicationPreviewOut(BaseModel):
    """Read-only preview of what a publication call would apply."""

    bundle_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    will_create_scheme: bool = False
    publish_mode: str
    can_publish: bool = False
    blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    selected_metadata_candidate_id: uuid.UUID | None = None
    selected_document_candidate_ids: list[uuid.UUID] = Field(default_factory=list)
    selected_eligibility_candidate_id: uuid.UUID | None = None

    metadata_changes: list[PreviewFieldChange] = Field(default_factory=list)
    document_changes: list[PreviewDocumentAction] = Field(default_factory=list)
    rule_summary: dict[str, Any] | None = None
    source_signature_hash: str
    is_duplicate_of_active: bool = False


class SchemePublicationVersionOut(BaseModel):
    """Serialized immutable publication snapshot & version record."""

    model_config = ConfigDict(from_attributes=True)

    publication_id: uuid.UUID
    scheme_id: uuid.UUID
    bundle_id: uuid.UUID | None = None
    publication_number: int
    status: str
    publish_mode: str
    published_components_json: dict[str, Any] = Field(default_factory=dict)
    metadata_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    previous_metadata_snapshot_json: dict[str, Any] | None = None
    documents_snapshot_json: list[dict[str, Any]] = Field(default_factory=list)
    previous_documents_snapshot_json: list[dict[str, Any]] | None = None
    rule_version_id: uuid.UUID | None = None
    previous_rule_version_id: uuid.UUID | None = None
    source_signature_hash: str
    rolled_back_from_publication_id: uuid.UUID | None = None
    change_summary: str | None = None
    published_by_user_id: uuid.UUID | None = None
    publisher_email: str | None = None
    scheme_name: str | None = None
    published_at: datetime
    created_at: datetime


class SchemePublicationHistoryItemOut(BaseModel):
    """Publication audit trail + version entry for unified publication history."""

    publication: SchemePublicationVersionOut
    audit_events: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "BundlePublishPreviewRequest",
    "BundlePublishRequest",
    "BundlePublishSelectionRequest",
    "PreviewDocumentAction",
    "PreviewFieldChange",
    "SchemePublicationHistoryItemOut",
    "SchemePublicationPreviewOut",
    "SchemePublicationRollbackRequest",
    "SchemePublicationVersionOut",
]
