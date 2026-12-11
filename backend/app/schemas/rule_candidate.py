"""
Pydantic schemas for rule candidate extraction, representation, and review.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CandidateCondition(BaseModel):
    """Structured rule condition extracted from source text or edited by admin."""

    type: Literal["condition"] = "condition"
    node_id: str | None = Field(default=None, description="Unique node ID in the decision tree")
    parameter_name: str = Field(..., description="Canonical parameter code e.g. age, annual_income")
    operator: str = Field(..., description="Comparison operator <, <=, >, >=, ==, !=, IN, NOT_IN, EXISTS, NOT_EXISTS, DATE_*")
    required_value: str = Field(default="", description="Normalized comparison threshold value")
    unit: str | None = Field(default=None, description="Optional unit e.g. years, INR/year, acres")
    rule_description: str | None = Field(default=None, description="Human-readable rule explanation")
    source_span: str | None = Field(default=None, description="Exact supporting sentence or text span")
    source_text: str | None = Field(default=None, description="Original source text snippet")
    original_source_text: str | None = Field(default=None, description="Original-language snippet from EXTRACTED_TEXT")
    source_page: int | None = Field(default=None, description="Page number if available")
    source_section: str | None = Field(default=None, description="Section heading or sentence index")
    confidence: float | None = Field(default=0.9, ge=0.0, le=1.0, description="Extraction confidence score")
    failure_stage_code: str | None = Field(default="S0_ELIGIBILITY")
    is_modified: bool = Field(default=False, description="Whether this condition was modified or added by admin")
    extraction_method: str | None = Field(default=None, description="Extraction method e.g. LLM, NLP_RULE_BASED, MANUAL")
    validation_status: Literal["VALID", "NEEDS_REVIEW", "INVALID"] | None = Field(
        default=None, description="Deterministic AST validation result"
    )
    validation_warnings: list[str] = Field(
        default_factory=list, description="Condition-level validation/ambiguity warnings"
    )


CandidateNode = Annotated[
    Union[CandidateCondition, "CandidateGroup"], Field(discriminator="type")
]


class CandidateGroup(BaseModel):
    """Logical grouping of extracted candidate conditions and child groups (decision tree)."""

    type: Literal["group"] = "group"
    node_id: str | None = Field(default=None, description="Unique node ID in the decision tree")
    group_name: str = Field(default="Default Group")
    operator: Literal["AND", "OR", "NOT"] = "AND"
    logical_operator: Literal["AND", "OR", "NOT"] | None = None
    requirement_type: Literal["ELIGIBILITY", "EXCLUSION"] = "ELIGIBILITY"
    conditions: list[CandidateCondition] = Field(default_factory=list)
    children: list[CandidateNode] = Field(default_factory=list)

    @model_validator(mode="after")
    def sync_children_and_conditions(self) -> CandidateGroup:
        """Keep legacy conditions list and recursive children list + logical_operator synchronized."""
        if not self.children and self.conditions:
            self.children = list(self.conditions)
        if self.logical_operator is None:
            self.logical_operator = self.operator
        return self


CandidateGroup.model_rebuild()


class RuleExtractionAST(BaseModel):
    """Structured extraction tree produced by extractor."""

    groups: list[CandidateGroup] = Field(default_factory=list)


class RuleExtractionRequest(BaseModel):
    """Request payload to trigger rule extraction on a snapshot."""

    force_strategy: Literal["llm", "nlp", "auto"] | None = "auto"
    scheme_id: uuid.UUID | None = None
    language: str | None = "en"


class RuleCandidateOut(BaseModel):
    """Full candidate representation with provenance and review details."""

    model_config = ConfigDict(from_attributes=True)

    candidate_id: uuid.UUID
    source_document_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    source_discovery_candidate_id: uuid.UUID | None = None
    resource_id: uuid.UUID | None = None

    group_name: str
    group_operator: str
    group_priority: int

    parameter_name: str
    operator: str
    required_value: str
    unit: str | None = None
    rule_description: str | None = None
    rule_priority: int = 1
    failure_stage_code: str | None = None
    remedy_template: str | None = None

    source_text: str
    source_span: str | None = None
    source_page: int | None = None
    source_section: str | None = None
    source_reference: str | None = None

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

    # Associated metadata for UI convenience
    document_name: str | None = None
    document_url: str | None = None
    scheme_name: str | None = None
    resource_name: str | None = None

    # Decision tree representation and natural explanation
    rule_tree: CandidateGroup | None = None
    human_explanation: str | None = None


class RuleCandidateUpdate(BaseModel):
    """Admin updates to a candidate rule before approval."""

    scheme_id: uuid.UUID | None = None
    parameter_name: str | None = None
    operator: str | None = None
    required_value: str | None = None
    unit: str | None = None
    rule_description: str | None = None
    group_name: str | None = None
    group_operator: Literal["AND", "OR"] | None = None
    failure_stage_code: str | None = None
    # Visual decision tree update
    rule_tree: CandidateGroup | None = None


class RuleCandidateReviewDecision(BaseModel):
    """Decision submitted during candidate review."""

    decision: Literal["IN_REVIEW", "APPROVED", "REJECTED", "CHANGES_REQUESTED"]
    review_notes: str | None = None


class RuleExtractionSummary(BaseModel):
    """Summary of extraction result."""

    source_document_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    extraction_method: str
    model_provider: str | None = None
    model_version: str | None = None
    extracted_count: int
    sentence_count: int = 0
    diagnostic_message: str | None = None
    extracted_at: datetime
    candidates: list[RuleCandidateOut] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Batch 3B: Strict LLM AST Extraction Contract & Admin AST API Schemas
# ----------------------------------------------------------------------


class LLMAstConditionInput(BaseModel):
    """Strict leaf condition schema expected from structured LLM AST extraction."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["condition"] = "condition"
    parameter_name: str = Field(..., min_length=1, max_length=100)
    operator: str = Field(..., min_length=1, max_length=30)
    required_value: Any = ""
    unit: str | None = Field(default=None, max_length=50)
    rule_description: str | None = Field(default=None, max_length=1000)
    source_page: int | None = Field(default=None, ge=1)
    source_section: str | None = Field(default=None, max_length=255)
    evidence_text: str = Field(..., min_length=1, max_length=2000)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    failure_stage_code: str | None = Field(default="S0_ELIGIBILITY")


LLMAstNode = Annotated[
    Union[LLMAstConditionInput, "LLMAstGroupInput"], Field(discriminator="type")
]


class LLMAstGroupInput(BaseModel):
    """Strict logical group schema expected from structured LLM AST extraction."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["group"] = "group"
    group_name: str = Field(default="Eligibility Criteria", max_length=120)
    operator: Literal["AND", "OR", "NOT"] = "AND"
    requirement_type: Literal["ELIGIBILITY", "EXCLUSION"] = "ELIGIBILITY"
    source_page: int | None = Field(default=None, ge=1)
    evidence_text: str | None = Field(default=None, max_length=2000)
    children: list[LLMAstNode] = Field(default_factory=list)


LLMAstGroupInput.model_rebuild()


class LLMEligibilityASTBundle(BaseModel):
    """Strict top-level JSON contract from Gemini/Groq AST eligibility extraction."""

    model_config = ConfigDict(extra="forbid")

    rule_tree: LLMAstGroupInput
    ambiguities: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    unmapped_clauses: list[dict[str, Any]] = Field(default_factory=list)


class AstExtractionRequest(BaseModel):
    """Request payload for Batch 3B eligibility AST extraction."""

    scheme_id: uuid.UUID | None = None
    metadata_candidate_id: uuid.UUID | None = None
    force_strategy: Literal["auto", "llm", "deterministic"] = "auto"
    preferred_provider: Literal["gemini", "groq"] | None = None
    force: bool = False
    auto_normalize: bool = False


class AstCandidateUpdateRequest(BaseModel):
    """Admin modification payload for a draft eligibility AST candidate."""

    scheme_id: uuid.UUID | None = None
    rule_tree: dict[str, Any]
    review_notes: str | None = None


class AstCandidateOut(BaseModel):
    """Complete unified eligibility AST candidate view with provenance & warnings."""

    model_config = ConfigDict(from_attributes=True)

    candidate_id: uuid.UUID
    source_document_id: uuid.UUID
    normalized_content_id: uuid.UUID | None = None
    extracted_content_id: uuid.UUID | None = None
    metadata_candidate_id: uuid.UUID | None = None
    scheme_id: uuid.UUID | None = None
    resource_id: uuid.UUID | None = None

    group_name: str
    group_operator: str
    parameter_name: str
    operator: str
    required_value: str
    rule_description: str | None = None

    extraction_method: str
    extraction_version: str | None = None
    ast_schema_version: str | None = None
    model_provider: str | None = None
    model_version: str | None = None
    confidence: float | None = None

    status: str
    validation_status: str | None = None
    review_readiness: Literal[
        "READY_FOR_REVIEW", "REQUIRES_HUMAN_REVIEW", "BLOCKED_INVALID"
    ] = "READY_FOR_REVIEW"
    is_publishable: bool = False
    validation_warnings: list[Any] = Field(default_factory=list)
    condition_provenance_json: dict[str, Any] = Field(default_factory=dict)
    rule_tree: dict[str, Any] | None = None
    human_explanation: str | None = None
    candidate_version: int = 1
    ast_history_json: list[dict[str, Any]] = Field(default_factory=list)

    source_text: str
    original_source_text: str | None = None
    source_page: int | None = None
    source_section: str | None = None

    reviewed_by_user_id: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None
    extracted_at: datetime
    created_at: datetime
    updated_at: datetime

    document_name: str | None = None
    scheme_name: str | None = None


class AstExtractionResponse(BaseModel):
    candidate: AstCandidateOut
    reused: bool = False
