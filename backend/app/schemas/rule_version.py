"""
Pydantic v2 schemas for Scheme Rule Versioning, AST Diff Preview, and Publishing Governance (Phase 3D.3).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class ConditionDiffItem(BaseModel):
    """Detailed difference for a single rule condition."""

    parameter_name: str
    change_type: Literal["ADDED", "REMOVED", "MODIFIED", "UNCHANGED"]
    old_operator: Optional[str] = None
    new_operator: Optional[str] = None
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    old_unit: Optional[str] = None
    new_unit: Optional[str] = None
    old_description: Optional[str] = None
    new_description: Optional[str] = None
    explanation: str


class RuleTreeDiffOut(BaseModel):
    """Response payload for candidate rule tree vs active rule version diff."""

    candidate_id: uuid.UUID
    scheme_id: uuid.UUID
    current_active_version_id: Optional[uuid.UUID] = None
    current_version_number: Optional[int] = None
    target_version_number: int
    is_initial_version: bool
    has_changes: bool
    candidate_hash: str
    current_hash: Optional[str] = None
    logic_changes: list[str] = Field(default_factory=list)
    condition_changes: list[ConditionDiffItem] = Field(default_factory=list)
    candidate_tree_explanation: str = ""
    current_tree_explanation: Optional[str] = None
    summary: str


class RuleCandidatePublishRequest(BaseModel):
    """Request payload for publishing an approved candidate rule into an immutable version."""

    change_summary: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Human-readable summary of policy changes in this version",
    )
    expected_active_version_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Expected active version ID for optimistic concurrency verification",
    )


class RuleVersionOut(BaseModel):
    """Full representation of a published immutable SchemeRuleVersion."""

    model_config = ConfigDict(from_attributes=True)

    version_id: uuid.UUID
    scheme_id: uuid.UUID
    version_number: int
    status: str
    rule_tree: dict[str, Any]
    tree_hash: str
    change_summary: Optional[str] = None
    candidate_id: Optional[uuid.UUID] = None
    published_by_user_id: Optional[uuid.UUID] = None
    approved_by_user_id: Optional[uuid.UUID] = None
    published_at: datetime
    created_at: datetime

    publisher_email: Optional[str] = None
    approver_email: Optional[str] = None
    scheme_name: Optional[str] = None
    human_explanation: Optional[str] = None


class RuleVersionListItem(BaseModel):
    """Summary item for version history listings."""

    model_config = ConfigDict(from_attributes=True)

    version_id: uuid.UUID
    scheme_id: uuid.UUID
    version_number: int
    status: str
    tree_hash: str
    change_summary: Optional[str] = None
    candidate_id: Optional[uuid.UUID] = None
    published_by_user_id: Optional[uuid.UUID] = None
    approved_by_user_id: Optional[uuid.UUID] = None
    published_at: datetime
    publisher_email: Optional[str] = None
    approver_email: Optional[str] = None
    criteria_count: int = 0


class RuleVersionRollbackRequest(BaseModel):
    """Request payload to safely roll back a scheme to an immutable historical rule version."""

    reason: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Human-readable reason for rolling back to the target version",
    )
    expected_active_version_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Expected currently active version ID for optimistic concurrency protection",
    )
