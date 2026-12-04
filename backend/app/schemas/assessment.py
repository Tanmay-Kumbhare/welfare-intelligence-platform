"""Pydantic v2 schemas for eligibility assessment domain."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict

from app.schemas.scheme import DocumentResponse, SchemeResponse


class SchemeDocumentStatus(BaseModel):
    document_type: str
    name: str
    required: bool
    status: str # "VALID", "INVALID", "MISSING", "PENDING"
    validation_message: Optional[str] = None


class RuleEvaluationDetail(BaseModel):
    """Evidence for a single rule evaluation."""
    parameter: str
    actual: Any
    operator: str
    required: str
    passed: bool
    is_missing: bool = False
    description: Optional[str] = None


class GroupEvaluationDetail(BaseModel):
    """Evidence for a single rule group evaluation."""
    group_name: str
    intra_group_operator: str
    group_passed: bool
    rules: list[RuleEvaluationDetail]


class EvaluationDetails(BaseModel):
    """Full JSONB evaluation_details structure."""
    overall_result: bool
    group_combining_operator: str
    rule_match_score: Optional[float] = None
    total_rules: Optional[int] = None
    passed_rules_count: Optional[int] = None
    failed_rules_count: Optional[int] = None
    missing_rules_count: Optional[int] = None
    groups: list[GroupEvaluationDetail]


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    assessment_id: uuid.UUID
    citizen_id: uuid.UUID
    scheme_id: uuid.UUID
    eligibility_result: bool
    eligibility_status: Optional[str] = None
    rule_version_id: Optional[uuid.UUID] = None
    scheme_version_number: Optional[int] = None
    missing_facts: list[str] = []
    missing_critical_facts: list[str] = []
    match_score: Optional[float] = None
    matched_rules: list[str] = []
    failed_rules: list[str] = []
    unknown_rules: list[str] = []
    failed_mandatory_rules: list[str] = []
    reason: Optional[str] = None
    evaluation_details: Optional[dict[str, Any]] = None
    assessment_date: date


class RecommendationItem(BaseModel):
    """Single item in a citizen's recommendations list."""
    scheme: SchemeResponse
    eligibility_result: bool
    eligibility_status: Optional[str] = None
    rule_version_id: Optional[uuid.UUID] = None
    scheme_version_number: Optional[int] = None
    missing_critical_facts: list[str] = []
    is_stale: bool = False
    rule_match_score: Optional[float] = None
    match_score: Optional[float] = None
    matched_rules: list[str] = []
    failed_rules: list[str] = []
    unknown_rules: list[str] = []
    failed_mandatory_rules: list[str] = []
    reason: Optional[str] = None
    evaluation_details: Optional[dict[str, Any]] = None
    assessment_date: date
    documents: list[DocumentResponse] = []
    document_status: Optional[str] = None
    scheme_documents: list[SchemeDocumentStatus] = []
    recommendation_explanation: Optional[str] = None
    gap_analysis: Optional[Any] = None
    alternative_schemes: Optional[List[Any]] = None


class RecommendationsResponse(BaseModel):
    """Full recommendations response for a citizen."""
    citizen_id: uuid.UUID
    total_schemes_evaluated: int
    eligible_count: int
    ineligible_count: int
    information_needed_count: int = 0
    is_stale: bool = False
    requires_reevaluation: bool = False
    reevaluation_reason: Optional[str] = None
    eligible_schemes: list[RecommendationItem]
    ineligible_schemes: list[RecommendationItem]
    information_needed_schemes: list[RecommendationItem] = []

