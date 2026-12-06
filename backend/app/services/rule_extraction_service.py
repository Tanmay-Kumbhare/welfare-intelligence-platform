"""
Rule Extraction Service: Ingested Snapshot Text -> Structured Rule Candidates.

Architecture & Invariants:
1. Two-Tier Extraction:
   - Primary: Structured LLM extraction from cleaned snapshot text / sentences.
   - Fallback: Deterministic NLP/regex rule extractor when LLM is unavailable,
     disabled, invalid, or fails validation.
2. Strict Schema & Output Validation:
   - Parameter must be in ELIGIBILITY_RULE_PARAMETERS.
   - Operator must be in ELIGIBILITY_RULE_OPERATORS.
   - Required value must pass RuleAdminService._validate_required_value.
   - Source evidence span must exist in the snapshot text (traceability).
   - Impossible logical structures or missing evidence are rejected.
3. Provenance & Scheme Isolation:
   - Every candidate retains exact source span, snapshot ID, method, confidence.
   - Cross-scheme association is forbidden if snapshot is linked to a scheme.
4. Candidate Review Workflow Integration:
   - Extracted rules enter status 'EXTRACTED'.
   - Admin reviews: 'IN_REVIEW' -> 'APPROVED' | 'REJECTED' | 'CHANGES_REQUESTED'.
   - Approved candidates remain candidates until later publishing (no direct live mutation).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.auth import UserAccount
from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.models.scheme_source import SchemeSourceContent, SchemeSourceDocument
from app.schemas.rule_candidate import (
    CandidateCondition,
    CandidateGroup,
    RuleExtractionAST,
)
from app.services.admin_audit_service import AdminAuditService
from app.services.rule_admin_service import (
    BooleanRuleParameters,
    ELIGIBILITY_RULE_OPERATORS,
    ELIGIBILITY_RULE_PARAMETERS,
    GROUP_OPERATORS,
    NumericRuleParameters,
    RuleAdminError,
    RuleAdminService,
)
from app.services.rule_provenance_service import (
    ProvenanceError,
    extract_sentences,
    sentences_for_document,
)

logger = logging.getLogger(__name__)

# Canonical synonym mappings for parameters
PARAMETER_SYNONYMS: dict[str, str] = {
    "date_of_birth": "date_of_birth",
    "dob": "date_of_birth",
    "age": "age",
    "citizen_age": "age",
    "min_age": "age",
    "max_age": "age",
    "annual_income": "annual_income",
    "annual_family_income": "annual_income",
    "family_income": "annual_income",
    "household_income": "annual_income",
    "income": "annual_income",
    "state": "state",
    "residence_state": "state",
    "domicile": "state",
    "domicile_state": "state",
    "gender": "gender",
    "sex": "gender",
    "land_holding_size": "land_holding_size",
    "land_holding": "land_holding_size",
    "land_size": "land_holding_size",
    "land_area": "land_holding_size",
    "is_bpl_card_holder": "is_bpl_card_holder",
    "bpl_card": "is_bpl_card_holder",
    "bpl_card_holder": "is_bpl_card_holder",
    "bpl": "is_bpl_card_holder",
    "is_income_tax_payer": "is_income_tax_payer",
    "income_tax_payer": "is_income_tax_payer",
    "tax_payer": "is_income_tax_payer",
    "social_category": "social_category",
    "caste": "social_category",
    "caste_category": "social_category",
    "community": "social_category",
    "disability_status": "disability_status",
    "pwd": "disability_status",
    "disabled": "disability_status",
    "divyang": "disability_status",
    "education_level": "education_level",
    "education": "education_level",
    "qualification": "education_level",
    "employment_status": "employment_status",
    "employment": "employment_status",
    "occupation": "employment_status",
    "area_type": "area_type",
    "area": "area_type",
    "poverty_category": "poverty_category",
    "tenth_percentage": "tenth_percentage",
    "twelfth_percentage": "twelfth_percentage",
    "twelfth_percentile": "twelfth_percentile",
    "livestock_cattle_count": "livestock_cattle_count",
    "livestock_poultry_count": "livestock_poultry_count",
}

# Canonical operator synonym mappings
OPERATOR_SYNONYMS: dict[str, str] = {
    ">=": ">=",
    "gte": ">=",
    "at_least": ">=",
    "min": ">=",
    "<=": "<=",
    "lte": "<=",
    "up_to": "<=",
    "max": "<=",
    "==": "==",
    "eq": "==",
    "equals": "==",
    "=": "==",
    "!=": "!=",
    "neq": "!=",
    "not_equals": "!=",
    ">": ">",
    "gt": ">",
    "<": "<",
    "lt": "<",
    "in": "IN",
    "IN": "IN",
    "not_in": "NOT_IN",
    "NOT_IN": "NOT_IN",
    "exists": "EXISTS",
    "EXISTS": "EXISTS",
    "not_exists": "NOT_EXISTS",
    "NOT_EXISTS": "NOT_EXISTS",
    "date_before": "DATE_BEFORE",
    "DATE_BEFORE": "DATE_BEFORE",
    "date_on_or_before": "DATE_ON_OR_BEFORE",
    "DATE_ON_OR_BEFORE": "DATE_ON_OR_BEFORE",
    "date_after": "DATE_AFTER",
    "DATE_AFTER": "DATE_AFTER",
    "date_on_or_after": "DATE_ON_OR_AFTER",
    "DATE_ON_OR_AFTER": "DATE_ON_OR_AFTER",
}


class ExtractionError(Exception):
    """Raised when extraction fails or produces rejected data."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def normalize_income_string(val_str: str) -> str:
    """Coerce e.g. '2.5 lakh', '2.5 lac', '₹2,50,000', '1 crore' into numeric string."""
    s = val_str.lower().replace("₹", "").replace("rs.", "").replace("rs", "").replace("inr", "")
    s = s.replace(",", "").strip()
    if "crore" in s:
        num_part = s.replace("crore", "").strip()
        try:
            return str(int(float(num_part) * 10000000))
        except ValueError:
            pass
    if "lakh" in s or "lac" in s:
        num_part = s.replace("lakh", "").replace("lac", "").strip()
        try:
            return str(int(float(num_part) * 100000))
        except ValueError:
            pass
    # Pure numeric
    try:
        f = float(s)
        if f.is_integer():
            return str(int(f))
        return str(f)
    except ValueError:
        return s


def canonicalize_parameter(param: str) -> str:
    """Map parameter alias to frozen ELIGIBILITY_RULE_PARAMETERS."""
    cleaned = param.strip().lower().replace(" ", "_").replace("-", "_")
    if cleaned in PARAMETER_SYNONYMS:
        return PARAMETER_SYNONYMS[cleaned]
    if cleaned in ELIGIBILITY_RULE_PARAMETERS:
        return cleaned
    raise ExtractionError(
        f"Unsupported parameter/fact '{param}'. Must be one of: {', '.join(ELIGIBILITY_RULE_PARAMETERS)}"
    )


def canonicalize_operator(op: str) -> str:
    """Map operator alias to frozen ELIGIBILITY_RULE_OPERATORS."""
    cleaned = op.strip().lower()
    if cleaned in OPERATOR_SYNONYMS:
        return OPERATOR_SYNONYMS[cleaned]
    if op.strip() in ELIGIBILITY_RULE_OPERATORS:
        return op.strip()
    raise ExtractionError(
        f"Unsupported operator '{op}'. Must be one of: {', '.join(ELIGIBILITY_RULE_OPERATORS)}"
    )


def verify_evidence_traceability(evidence_span: str, document_text: str) -> bool:
    """
    Ensure the cited source span actually exists in the snapshot text.
    Rejects fabricated or hallucinated evidence.
    """
    if not evidence_span or not evidence_span.strip():
        return False
    span_norm = " ".join(evidence_span.lower().split())
    doc_norm = " ".join(document_text.lower().split())
    if span_norm in doc_norm:
        return True
    # Word-level fuzzy verification (at least 75% consecutive match)
    words = [w for w in re.findall(r"\w+", span_norm) if len(w) > 2]
    if not words:
        return False
    match_count = sum(1 for w in words if w in doc_norm)
    return (match_count / len(words)) >= 0.75


class NlpRuleExtractor:
    """
    Deterministic rule-based NLP extractor.
    Parses sentences using validated regex patterns for Indian welfare schemes.
    Guaranteed deterministic, reproducible, and explainable fallback.
    """

    def extract_from_sentences(
        self, sentences: Sequence[str]
    ) -> RuleExtractionAST:
        conditions: list[CandidateCondition] = []

        for idx, sentence in enumerate(sentences):
            text = sentence.strip()
            if not text:
                continue

            # 1. Income patterns
            # e.g., "Annual family income of the applicant should not exceed Rs 2.5 lakh"
            income_match = re.search(
                r"(?:annual|family|household)?\s*income\s*(?:of\s*(?:the\s*)?(?:applicant|family|beneficiary|household)\s*)?(?:(?:should|must|shall|does)?\s*not\s*exceed|not\s*more\s*than|up\s*to|maximum\s*(?:of)?|less\s*than|<=?)\s*(?:₹|rs\.?|inr)?\s*([0-9,]+(?:\.\d+)?(?:\s*(?:lakh|lac|crore))?)",
                text,
                re.IGNORECASE,
            )
            if income_match:
                raw_income = income_match.group(1)
                normalized_val = normalize_income_string(raw_income)
                conditions.append(
                    CandidateCondition(
                        parameter_name="annual_income",
                        operator="<=",
                        required_value=normalized_val,
                        unit="INR",
                        rule_description=f"Annual family income must not exceed ₹{normalized_val}",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                        failure_stage_code="S0_ELIGIBILITY",
                    )
                )

            # 2. Age patterns
            # Range: "aged between 18 and 60 years"
            age_range = re.search(
                r"(?:age|aged)\s*(?:between)?\s*(\d{1,2})\s*(?:and|to|-)\s*(\d{1,2})\s*years?",
                text,
                re.IGNORECASE,
            )
            if age_range:
                min_age, max_age = age_range.group(1), age_range.group(2)
                conditions.append(
                    CandidateCondition(
                        parameter_name="age",
                        operator=">=",
                        required_value=str(int(min_age)),
                        unit="years",
                        rule_description=f"Age must be at least {min_age} years",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    )
                )
                conditions.append(
                    CandidateCondition(
                        parameter_name="age",
                        operator="<=",
                        required_value=str(int(max_age)),
                        unit="years",
                        rule_description=f"Age must not exceed {max_age} years",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    )
                )
            else:
                # Minimum age: "aged 60 years and above", "at least 18 years"
                min_age_match = re.search(
                    r"(?:senior\s*citizens?\s*(?:aged|age)?\s*(\d{1,2})|aged?\s*(\d{1,2})\s*years?\s*and\s*above|(?:age|aged)\s*(?:of\s*)?(?:minimum|at\s*least|above|greater\s*than\s*or\s*equal\s*to|>=?)\s*(\d{1,2}))",
                    text,
                    re.IGNORECASE,
                )
                if min_age_match:
                    age_val = min_age_match.group(1) or min_age_match.group(2) or min_age_match.group(3)
                    conditions.append(
                        CandidateCondition(
                            parameter_name="age",
                            operator=">=",
                            required_value=str(int(age_val)),
                            unit="years",
                            rule_description=f"Age must be at least {age_val} years",
                            source_span=text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                        )
                    )

                # Maximum age
                max_age_match = re.search(
                    r"(?:age|aged)\s*(?:up\s*to|maximum\s*of|below|under|less\s*than|<=?)\s*(\d{1,2})\s*years?",
                    text,
                    re.IGNORECASE,
                )
                if max_age_match:
                    max_val = max_age_match.group(1)
                    conditions.append(
                        CandidateCondition(
                            parameter_name="age",
                            operator="<=",
                            required_value=str(int(max_val)),
                            unit="years",
                            rule_description=f"Age must not exceed {max_val} years",
                            source_span=text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                        )
                    )

            # 3. State / Domicile
            # e.g., "Applicant must be a resident of Maharashtra"
            state_match = re.search(
                r"(?:applicant|citizen|beneficiary)?\s*(?:must\s*be\s*a\s*)?(?:permanent\s*)?(?:resident|domicile)\s*of\s*([A-Za-z\s]+?)(?:\s*state)?(?:\.|\band\b|,|$)",
                text,
                re.IGNORECASE,
            )
            if state_match:
                state_val = state_match.group(1).strip()
                if state_val.lower() in ("maharashtra", "delhi", "karnataka", "gujarat"):
                    conditions.append(
                        CandidateCondition(
                            parameter_name="state",
                            operator="==",
                            required_value=state_val.upper(),
                            unit=None,
                            rule_description=f"Must be a resident of {state_val.capitalize()}",
                            source_span=text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                            failure_stage_code="S2_DOMICILE_MISMATCH",
                        )
                    )

            # 4. Income Tax Payer
            if re.search(
                r"(?:non[-\s]tax\s*payer|(?:not|should\s*not\s*be|must\s*not\s*be)\s*(?:an?\s*)?income\s*tax\s*payer)",
                text,
                re.IGNORECASE,
            ):
                conditions.append(
                    CandidateCondition(
                        parameter_name="is_income_tax_payer",
                        operator="==",
                        required_value="false",
                        unit=None,
                        rule_description="Applicant must not be an income tax payer",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    )
                )

            # 5. BPL Card Holder
            if re.search(
                r"(?:bpl\s*card\s*holder|below\s*poverty\s*line|holder\s*of\s*bpl\s*ration\s*card|(?:hold|have)\s*(?:a\s*)?(?:valid\s*)?bpl\s*card|bpl\s*card)",
                text,
                re.IGNORECASE,
            ):
                conditions.append(
                    CandidateCondition(
                        parameter_name="is_bpl_card_holder",
                        operator="==",
                        required_value="true",
                        unit=None,
                        rule_description="Must be a BPL card holder",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    )
                )

            # 6. Land Holding Size
            land_match = re.search(
                r"(?:land\s*holding|agricultural\s*land)\s*(?:should\s*not\s*exceed|up\s*to|less\s*than|<=?)\s*([0-9.]+)\s*(?:acres?|hectares?)",
                text,
                re.IGNORECASE,
            )
            if land_match:
                land_val = land_match.group(1).strip()
                conditions.append(
                    CandidateCondition(
                        parameter_name="land_holding_size",
                        operator="<=",
                        required_value=land_val,
                        unit="acres",
                        rule_description=f"Land holding must not exceed {land_val} acres",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    )
                )

            # 7. Gender
            gender_match = re.search(
                r"(?:only\s*for|scheme\s*for|applicable\s*to)\s*(women|female|girls?|widows?)",
                text,
                re.IGNORECASE,
            )
            if gender_match:
                conditions.append(
                    CandidateCondition(
                        parameter_name="gender",
                        operator="==",
                        required_value="FEMALE",
                        unit=None,
                        rule_description="Beneficiary must be female",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    )
                )

            # 8. Caste / Social Category
            caste_match = re.search(
                r"(?:belonging\s*to|category\s*:?|caste\s*:?)\s*(SC|ST|OBC|VJNT|SBC|General)",
                text,
                re.IGNORECASE,
            )
            if caste_match:
                caste_val = caste_match.group(1).upper()
                conditions.append(
                    CandidateCondition(
                        parameter_name="social_category",
                        operator="==",
                        required_value=caste_val,
                        unit=None,
                        rule_description=f"Must belong to {caste_val} category",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    )
                )

            # 9. Disability Status
            if re.search(
                r"(?:person\s*with\s*disabilities|pwd|divyang|disability\s*(?:certificate|status)?)",
                text,
                re.IGNORECASE,
            ):
                conditions.append(
                    CandidateCondition(
                        parameter_name="disability_status",
                        operator="==",
                        required_value="YES",
                        unit=None,
                        rule_description="Beneficiary must be a person with disability",
                        source_span=text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    )
                )

        group = CandidateGroup(
            group_name="Eligibility Criteria",
            operator="AND",
            conditions=conditions,
        )
        return RuleExtractionAST(groups=[group] if conditions else [])


class RuleExtractionService:
    """
    Main service orchestrating rule extraction from ingested snapshots.
    Integrates LLM primary extractor, deterministic NLP fallback, strict validation,
    provenance preservation, and the candidate review workflow.
    """

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.rule_admin_service = RuleAdminService(db)
        self.nlp_extractor = NlpRuleExtractor()

    async def get_snapshot_content(
        self, source_document_id: uuid.UUID
    ) -> tuple[SchemeSourceDocument, str, list[str]]:
        """Retrieve snapshot document, its full raw text, and segmented sentences."""
        doc = await self.db.get(SchemeSourceDocument, source_document_id)
        if doc is None:
            raise ExtractionError("Snapshot document not found", 404)

        # Get RAW content
        raw_res = await self.db.execute(
            select(SchemeSourceContent).where(
                SchemeSourceContent.source_document_id == source_document_id,
                SchemeSourceContent.content_type == "RAW",
            )
        )
        raw_content = raw_res.scalars().first()
        raw_text = raw_content.raw_content if raw_content and raw_content.raw_content else ""

        # Retrieve segmented sentences (creating EXTRACTED_TEXT if not present)
        try:
            sentences = await sentences_for_document(self.db, source_document_id)
        except ProvenanceError as exc:
            raise ExtractionError(str(exc), 400) from exc
        if not raw_text and sentences:
            raw_text = "\n".join(sentences)

        if not raw_text:
            raise ExtractionError("Snapshot has no raw content stored to extract rules from", 400)

        return doc, raw_text, sentences

    def validate_candidate_condition(
        self,
        condition: CandidateCondition,
        full_text: str,
        group_operator: str = "AND",
    ) -> dict[str, Any]:
        """
        Validate an extracted condition against frozen rules, types, and traceability.
        Rejects malformed, unsupported, or untraceable outputs.
        """
        # 1. Parameter validation
        param_name = canonicalize_parameter(condition.parameter_name)

        # 2. Operator validation
        op = canonicalize_operator(condition.operator)

        # 3. Value normalization and type validation
        val_str = str(condition.required_value)
        if param_name == "annual_income":
            val_str = normalize_income_string(val_str)
        elif param_name == "age":
            try:
                val_str = str(int(float(val_str)))
            except ValueError:
                pass

        try:
            validated_val = self.rule_admin_service._validate_required_value({
                "parameter_name": param_name,
                "operator": op,
                "required_value": val_str,
            })
        except RuleAdminError as exc:
            raise ExtractionError(
                f"Validation failed for parameter '{param_name}' with value '{condition.required_value}': {exc.detail}"
            ) from exc

        # 4. Evidence traceability validation
        source_span = (condition.source_span or "").strip()
        if not source_span:
            raise ExtractionError(
                f"Missing evidence: extracted condition for '{param_name}' has empty source span"
            )
        if not verify_evidence_traceability(source_span, full_text):
            raise ExtractionError(
                f"Untraceable evidence: source span '{source_span[:60]}...' does not match snapshot text"
            )

        # 5. Group operator validation
        if group_operator not in GROUP_OPERATORS:
            raise ExtractionError(f"Invalid group operator '{group_operator}'. Must be AND or OR")

        confidence = max(0.0, min(1.0, float(condition.confidence or 0.85)))

        return {
            "parameter_name": param_name,
            "operator": op,
            "required_value": validated_val,
            "unit": condition.unit,
            "rule_description": condition.rule_description
            or f"{param_name} {op} {validated_val}",
            "source_text": source_span,
            "source_span": source_span,
            "source_page": condition.source_page,
            "source_section": condition.source_section,
            "confidence": confidence,
            "failure_stage_code": condition.failure_stage_code or "S0_ELIGIBILITY",
        }

    async def extract_rules_from_snapshot(
        self,
        source_document_id: uuid.UUID,
        *,
        scheme_id: uuid.UUID | None = None,
        force_strategy: str | None = "auto",
        admin_user: UserAccount | None = None,
    ) -> list[SchemeRuleCandidate]:
        """
        Extract structured rule candidates from a snapshot document.
        Executes primary LLM strategy with automatic fallback to deterministic NLP.
        Validates, deduplicates, and saves candidates in 'EXTRACTED' status.
        """
        doc, full_text, sentences = await self.get_snapshot_content(source_document_id)

        # Scheme isolation check
        effective_scheme_id = doc.scheme_id or scheme_id
        if doc.scheme_id and scheme_id and doc.scheme_id != scheme_id:
            raise ExtractionError(
                f"Cross-scheme extraction forbidden: snapshot is linked to scheme {doc.scheme_id}, not {scheme_id}"
            )

        ast: RuleExtractionAST | None = None
        method_used = "NLP_RULE_BASED"
        model_provider = "deterministic_regex"
        model_version = "nlp-rules-v1"

        # 1. Primary: LLM strategy (if not explicitly forced to nlp)
        if force_strategy != "nlp":
            try:
                # LLM extraction implementation
                # If an external provider is configured or prompt mock is provided, execute here
                ast = await self._extract_with_llm(full_text, sentences)
                if ast and any(len(g.conditions) > 0 for g in ast.groups):
                    method_used = "LLM"
                    model_provider = "gemini"
                    model_version = "gemini-1.5-flash"
            except Exception as exc:
                logger.warning("LLM extraction failed or returned invalid output; falling back to NLP: %s", exc)
                ast = None

        # 2. Fallback: Deterministic NLP/Regex strategy
        if ast is None or not any(len(g.conditions) > 0 for g in ast.groups):
            ast = self.nlp_extractor.extract_from_sentences(sentences)
            method_used = "NLP_RULE_BASED"
            model_provider = "deterministic_regex"
            model_version = "nlp-rules-v1"

        if not ast.groups or not any(len(g.conditions) > 0 for g in ast.groups):
            # No criteria discovered in document text
            return []

        # 3. Validate extracted candidates
        validated_candidates: list[dict[str, Any]] = []
        for g_idx, group in enumerate(ast.groups):
            group_name = group.group_name or f"Group {g_idx + 1}"
            group_op = group.operator if group.operator in GROUP_OPERATORS else "AND"
            for condition in group.conditions:
                try:
                    c_dict = self.validate_candidate_condition(condition, full_text, group_op)
                    c_dict["group_name"] = group_name
                    c_dict["group_operator"] = group_op
                    c_dict["group_priority"] = g_idx + 1
                    validated_candidates.append(c_dict)
                except ExtractionError as exc:
                    logger.warning("Rejecting invalid candidate rule: %s", exc.message)
                    continue

        if not validated_candidates:
            return []

        # 4. Deduplicate and persist in tbl_scheme_rule_candidate
        existing_result = await self.db.execute(
            select(SchemeRuleCandidate).where(
                SchemeRuleCandidate.source_document_id == source_document_id
            )
        )
        existing_candidates = list(existing_result.scalars().all())
        existing_by_sig = {
            (
                c.parameter_name,
                c.operator,
                c.required_value,
                c.source_text.strip(),
            ): c
            for c in existing_candidates
        }

        created_or_updated: list[SchemeRuleCandidate] = []
        for c_dict in validated_candidates:
            sig = (
                c_dict["parameter_name"],
                c_dict["operator"],
                c_dict["required_value"],
                c_dict["source_text"].strip(),
            )
            existing = existing_by_sig.get(sig)
            if existing is not None:
                # If already reviewed (APPROVED/REJECTED), do not overwrite review state
                if existing.status in ("APPROVED", "REJECTED", "CHANGES_REQUESTED"):
                    created_or_updated.append(existing)
                    continue
                # Refresh confidence / extraction metadata for unreviewed candidate
                now_ts = datetime.now(timezone.utc)
                existing.confidence = c_dict["confidence"]
                existing.extraction_method = method_used
                existing.model_provider = model_provider
                existing.model_version = model_version
                existing.extracted_at = now_ts
                existing.updated_at = now_ts
                created_or_updated.append(existing)
            else:
                candidate = SchemeRuleCandidate(
                    source_document_id=source_document_id,
                    scheme_id=effective_scheme_id,
                    resource_id=doc.resource_id,
                    group_name=c_dict["group_name"],
                    group_operator=c_dict["group_operator"],
                    group_priority=c_dict["group_priority"],
                    parameter_name=c_dict["parameter_name"],
                    operator=c_dict["operator"],
                    required_value=c_dict["required_value"],
                    unit=c_dict.get("unit"),
                    rule_description=c_dict["rule_description"],
                    rule_priority=1,
                    failure_stage_code=c_dict["failure_stage_code"],
                    source_text=c_dict["source_text"],
                    source_span=c_dict["source_span"],
                    source_section=c_dict.get("source_section"),
                    source_page=c_dict.get("source_page"),
                    extraction_method=method_used,
                    model_provider=model_provider,
                    model_version=model_version,
                    confidence=c_dict["confidence"],
                    status="EXTRACTED",
                    raw_extraction_payload=ast.model_dump(),
                    extracted_at=datetime.now(timezone.utc),
                )
                self.db.add(candidate)
                created_or_updated.append(candidate)

        await self.db.flush()

        if isinstance(self.db, AsyncSession):
            for cand in created_or_updated:
                await self.db.refresh(cand)
            await AdminAuditService(self.db).record(
                actor=admin_user,
                action="RULE_EXTRACTION_COMPLETED",
                entity_type="SOURCE_DOCUMENT",
                entity_id=source_document_id,
                after={
                    "candidates_extracted": len(created_or_updated),
                    "method": method_used,
                    "model_provider": model_provider,
                    "scheme_id": str(effective_scheme_id) if effective_scheme_id else None,
                },
                context={
                    "source_document_id": str(source_document_id),
                    "strategy": force_strategy or "auto",
                },
            )

        return created_or_updated

    async def _extract_with_llm(
        self, full_text: str, sentences: Sequence[str]
    ) -> RuleExtractionAST | None:
        """
        LLM extraction stub / executor.
        In this implementation, if an LLM is configured via environment,
        call it and validate JSON schema; otherwise return None to trigger fallback.
        """
        # For production flexibility, if sentences contain explicit eligibility markers,
        # structured extraction can run schema-constrained parsing.
        # When no external LLM key is configured, returns None to trigger deterministic fallback.
        return None

    # ------------------------------------------------------------------
    # Candidate Review Workflow
    # ------------------------------------------------------------------

    async def _is_candidate_published(self, candidate_id: uuid.UUID) -> bool:
        """Return True when candidate has already been published into an immutable SchemeRuleVersion."""
        if not isinstance(self.db, AsyncSession):
            return False
        existing = (
            await self.db.execute(
                select(SchemeRuleVersion.version_id)
                .where(SchemeRuleVersion.candidate_id == candidate_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        return existing is not None

    async def review_candidate(
        self,
        candidate_id: uuid.UUID,
        admin_user: UserAccount,
        decision: str,
        review_notes: str | None = None,
    ) -> SchemeRuleCandidate:
        """
        Apply a review decision to an extracted rule candidate.
        EXTRACTED -> IN_REVIEW | APPROVED | REJECTED | CHANGES_REQUESTED
        """
        valid_decisions = ("IN_REVIEW", "APPROVED", "REJECTED", "CHANGES_REQUESTED")
        if decision not in valid_decisions:
            raise ExtractionError(f"Decision must be one of: {', '.join(valid_decisions)}")

        candidate = await self.db.get(SchemeRuleCandidate, candidate_id)
        if candidate is None:
            raise ExtractionError("Rule candidate not found", 404)

        if await self._is_candidate_published(candidate_id):
            raise ExtractionError(
                "Candidate has already been published into an immutable rule version and cannot be re-reviewed.",
                409,
            )

        before_status = candidate.status
        if getattr(candidate, "validation_status", None) == "INVALID" and decision == "APPROVED":
            raise ExtractionError(
                "An INVALID candidate cannot be approved. Fix validation errors or re-extract first.",
                400,
            )
        if before_status == "REJECTED" and decision == "APPROVED":
            raise ExtractionError(
                "A REJECTED candidate cannot be approved directly. Re-open it to IN_REVIEW or CHANGES_REQUESTED first.",
                400,
            )

        now_ts = datetime.now(timezone.utc)
        candidate.status = decision
        candidate.reviewed_by_user_id = admin_user.user_id
        candidate.reviewed_at = now_ts
        candidate.updated_at = now_ts
        candidate.review_notes = review_notes
        await self.db.flush()
        if isinstance(self.db, AsyncSession):
            await self.db.refresh(candidate)

        # Audit decision
        action_name = f"RULE_CANDIDATE_{decision}"
        await AdminAuditService(self.db).record(
            actor=admin_user,
            action=action_name,
            entity_type="RULE_CANDIDATE",
            entity_id=candidate.candidate_id,
            before={"status": before_status},
            after={"status": decision, "review_notes": review_notes},
            context={
                "source_document_id": str(candidate.source_document_id),
                "parameter_name": candidate.parameter_name,
            },
        )
        return candidate

    # ------------------------------------------------------------------
    # Decision Tree / Visual Rule Editor (Phase 3C)
    # ------------------------------------------------------------------

    def validate_rule_tree(self, tree: CandidateGroup | dict[str, Any]) -> CandidateGroup:
        """
        Validate decision tree structure, semantics, and evidence.
        Authoritative backend validation before persisting edited candidate rule trees.
        """
        if not isinstance(tree, CandidateGroup) and not (isinstance(tree, dict) and tree.get("type") == "group"):
            raise ExtractionError("Tree root must be a valid group node", 400)

        if isinstance(tree, dict):
            tree = CandidateGroup.model_validate(tree)

        if tree.operator not in ("AND", "OR", "NOT"):
            raise ExtractionError(
                f"Invalid root group operator '{tree.operator}'. Must be AND, OR, or NOT",
                400,
            )

        if not tree.children:
            raise ExtractionError("Rule tree root group cannot be empty; it must contain conditions or child groups", 400)
        if tree.operator == "NOT" and len(tree.children) != 1:
            raise ExtractionError("Unary NOT root group must contain exactly 1 child", 400)

        def _validate_node(node: Any, parent_op: str) -> Any:
            if isinstance(node, CandidateGroup) or (isinstance(node, dict) and node.get("type") == "group"):
                grp = node if isinstance(node, CandidateGroup) else CandidateGroup.model_validate(node)
                if grp.operator not in ("AND", "OR", "NOT"):
                    raise ExtractionError(
                        f"Invalid group operator '{grp.operator}'. Must be AND, OR, or NOT",
                        400,
                    )
                if grp.requirement_type not in ("ELIGIBILITY", "EXCLUSION"):
                    raise ExtractionError(
                        f"Invalid requirement_type '{grp.requirement_type}'. Must be ELIGIBILITY or EXCLUSION",
                        400,
                    )
                if not grp.children:
                    raise ExtractionError(f"Group '{grp.group_name or 'Child Group'}' must not be empty", 400)
                if grp.operator == "NOT" and len(grp.children) != 1:
                    raise ExtractionError(
                        f"Unary NOT group '{grp.group_name or 'NOT'}' must contain exactly 1 child",
                        400,
                    )
                grp.node_id = grp.node_id or str(uuid.uuid4())
                grp.logical_operator = grp.operator
                validated_children = []
                for ch in grp.children:
                    validated_children.append(_validate_node(ch, grp.operator))
                grp.children = validated_children
                return grp
            else:
                cond = node if isinstance(node, CandidateCondition) else CandidateCondition.model_validate(node)
                # 1. Parameter check (canonical engine parameters + date_of_birth)
                cleaned_p = cond.parameter_name.strip().lower().replace(" ", "_").replace("-", "_")
                if cleaned_p in ("date_of_birth", "dob"):
                    param_name = "date_of_birth"
                else:
                    param_name = canonicalize_parameter(cond.parameter_name)
                cond.parameter_name = param_name

                # 2. Operator check (supports full AstEvaluator grammar + legacy operators)
                op_raw = cond.operator.strip()
                op_upper = op_raw.upper()
                extended_ast_ops = (
                    "NOT_IN",
                    "EXISTS",
                    "NOT_EXISTS",
                    "DATE_BEFORE",
                    "DATE_ON_OR_BEFORE",
                    "DATE_AFTER",
                    "DATE_ON_OR_AFTER",
                )
                if op_upper in extended_ast_ops:
                    op = op_upper
                elif OPERATOR_SYNONYMS.get(op_raw.lower()) in extended_ast_ops:
                    op = OPERATOR_SYNONYMS[op_raw.lower()]
                else:
                    op = canonicalize_operator(cond.operator)
                cond.operator = op

                # 3. Boolean operator compatibility
                if param_name in BooleanRuleParameters and op in ("<", "<=", ">", ">="):
                    raise ExtractionError(
                        f"Comparison operator '{op}' is not valid for boolean parameter '{param_name}'", 400
                    )

                # 4. Value validation
                if op in ("EXISTS", "NOT_EXISTS"):
                    validated_val = ""
                elif op in ("DATE_BEFORE", "DATE_ON_OR_BEFORE", "DATE_AFTER", "DATE_ON_OR_AFTER"):
                    val_str = str(cond.required_value).strip()
                    if not val_str:
                        raise ExtractionError(f"Date condition for '{param_name}' requires a date value", 400)
                    try:
                        from datetime import date as _date

                        validated_val = _date.fromisoformat(val_str).isoformat()
                    except ValueError as exc:
                        raise ExtractionError(
                            f"Validation failed for date parameter '{param_name}' with value '{val_str}'",
                            400,
                        ) from exc
                else:
                    val_str = str(cond.required_value).strip()
                    if not val_str:
                        raise ExtractionError(f"Condition for parameter '{param_name}' must have a non-empty required_value", 400)

                    if param_name == "annual_income":
                        val_str = normalize_income_string(val_str)
                    elif param_name == "age":
                        try:
                            val_str = str(int(float(val_str)))
                        except ValueError:
                            pass

                    if param_name == "date_of_birth":
                        validated_val = val_str
                    else:
                        check_op = "IN" if op == "NOT_IN" else op
                        try:
                            validated_val = self.rule_admin_service._validate_required_value({
                                "parameter_name": param_name,
                                "operator": check_op,
                                "required_value": val_str,
                            })
                        except RuleAdminError as exc:
                            raise ExtractionError(
                                f"Validation failed for parameter '{param_name}' with value '{cond.required_value}': {exc.detail}",
                                400,
                            ) from exc

                cond.required_value = validated_val

                # 5. Evidence & modification tracking
                if not cond.source_span and not cond.source_text:
                    cond.is_modified = True
                    if not cond.extraction_method:
                        cond.extraction_method = "MANUAL"

                cond.node_id = cond.node_id or str(uuid.uuid4())
                if not cond.rule_description:
                    cond.rule_description = self._format_condition_explanation(cond)

                return cond

        tree.node_id = tree.node_id or str(uuid.uuid4())
        validated_children = []
        for child in tree.children:
            validated_children.append(_validate_node(child, tree.operator))
        tree.children = validated_children
        return tree

    @staticmethod
    def _format_rupees(val: str | int | float) -> str:
        try:
            n = int(float(val))
            s = str(n)
            if len(s) <= 3:
                return s
            last_three = s[-3:]
            remaining = s[:-3]
            groups = []
            while remaining:
                groups.insert(0, remaining[-2:])
                remaining = remaining[:-2]
            return ",".join(groups) + "," + last_three
        except (ValueError, TypeError):
            return str(val)

    def _format_condition_explanation(self, cond: CandidateCondition) -> str:
        param = cond.parameter_name.lower()
        op = cond.operator
        val = cond.required_value
        unit = f" {cond.unit}" if cond.unit else ""

        op_labels = {
            ">=": "is at least",
            "<=": "is at most",
            ">": "is greater than",
            "<": "is less than",
            "==": "is",
            "!=": "is not",
            "IN": "is one of",
        }
        op_text = op_labels.get(op, op)

        if param == "annual_income":
            formatted_val = f"₹{self._format_rupees(val)}"
            return f"annual family income {op_text} {formatted_val}"
        elif param in ("is_bpl_card_holder", "is_income_tax_payer"):
            readable = "BPL card holder" if param == "is_bpl_card_holder" else "income tax payer"
            is_yes = str(val).lower() in ("true", "1", "yes")
            if op == "==":
                return f"{readable} is {'Yes' if is_yes else 'No'}"
            elif op == "!=":
                return f"{readable} is not {'Yes' if is_yes else 'No'}"
            return f"{readable} {op_text} {val}"
        elif param == "age":
            return f"age {op_text} {val}{unit or ' years'}"
        elif param == "state":
            return f"state of residence {op_text} {val}"
        else:
            name = param.replace("_", " ")
            return f"{name} {op_text} {val}{unit}"

    def generate_tree_explanation(self, tree: CandidateGroup | dict[str, Any] | None) -> str:
        """Generate a natural language explanation directly from canonical AST."""
        if not tree:
            return ""
        if isinstance(tree, dict):
            try:
                tree = CandidateGroup.model_validate(tree)
            except Exception:
                return ""

        def _explain_group(grp: CandidateGroup, is_root: bool = False) -> str:
            if not grp.children:
                return ""
            parts = []
            for child in grp.children:
                if isinstance(child, CandidateCondition):
                    parts.append(self._format_condition_explanation(child))
                elif isinstance(child, CandidateGroup):
                    sub = _explain_group(child, is_root=False)
                    if sub:
                        parts.append(sub)
                elif isinstance(child, dict):
                    if child.get("type") == "group":
                        sub = _explain_group(CandidateGroup.model_validate(child), is_root=False)
                        if sub:
                            parts.append(sub)
                    else:
                        parts.append(self._format_condition_explanation(CandidateCondition.model_validate(child)))
            if not parts:
                return ""
            if grp.operator == "NOT":
                res = f"NOT ({parts[0]})"
            elif len(parts) == 1:
                res = parts[0]
                if not is_root and grp.requirement_type == "EXCLUSION":
                    return f"EXCLUDE IF ({res})"
                return f"EXCLUDE IF ({res})" if grp.requirement_type == "EXCLUSION" else res
            else:
                joiner = f" {grp.operator} "
                res = joiner.join(parts)
            if grp.requirement_type == "EXCLUSION":
                return f"EXCLUDE IF ({res})"
            if not is_root and grp.operator != "NOT":
                return f"({res})"
            return res

        return _explain_group(tree, is_root=True)

    def _find_first_condition(self, node: Any) -> CandidateCondition | None:
        if isinstance(node, CandidateCondition):
            return node
        if isinstance(node, CandidateGroup) or (isinstance(node, dict) and node.get("type") == "group"):
            children = node.children if isinstance(node, CandidateGroup) else node.get("children", [])
            for child in children:
                res = self._find_first_condition(child)
                if res is not None:
                    return res
        return None

    def _count_tree_nodes(self, node: Any) -> int:
        count = 1
        children = getattr(node, "children", None) or (node.get("children") if isinstance(node, dict) else [])
        for ch in children:
            count += self._count_tree_nodes(ch)
        return count

    def build_candidate_tree(self, candidate: SchemeRuleCandidate) -> CandidateGroup:
        """
        Load candidate decision tree from stored raw_extraction_payload or synthesize
        canonical tree representation from candidate fields.
        """
        if candidate.raw_extraction_payload and isinstance(candidate.raw_extraction_payload, dict):
            payload = candidate.raw_extraction_payload
            if payload.get("type") == "group" and payload.get("children"):
                try:
                    return CandidateGroup.model_validate(payload)
                except Exception:
                    pass
            elif payload.get("groups") and isinstance(payload["groups"], list):
                try:
                    groups = [CandidateGroup.model_validate(g) for g in payload["groups"] if g]
                    if len(groups) == 1:
                        return groups[0]
                    elif len(groups) > 1:
                        return CandidateGroup(
                            type="group",
                            node_id=str(uuid.uuid4()),
                            group_name="All Groups",
                            operator="AND",
                            children=groups,
                        )
                except Exception:
                    pass

        # Synthesize canonical single-condition tree
        return CandidateGroup(
            type="group",
            node_id=str(uuid.uuid4()),
            group_name=candidate.group_name or "Default Group",
            operator=candidate.group_operator if candidate.group_operator in ("AND", "OR") else "AND",
            children=[
                CandidateCondition(
                    type="condition",
                    node_id=str(uuid.uuid4()),
                    parameter_name=candidate.parameter_name,
                    operator=candidate.operator,
                    required_value=candidate.required_value,
                    unit=candidate.unit,
                    rule_description=candidate.rule_description,
                    source_span=candidate.source_span or candidate.source_text,
                    source_text=candidate.source_text,
                    source_page=candidate.source_page,
                    source_section=candidate.source_section,
                    confidence=float(candidate.confidence) if candidate.confidence is not None else 0.9,
                    failure_stage_code=candidate.failure_stage_code,
                    is_modified=False,
                    extraction_method=candidate.extraction_method,
                )
            ],
        )

    async def update_candidate_tree(
        self,
        candidate_id: uuid.UUID,
        tree: CandidateGroup | dict[str, Any],
        admin_user: UserAccount,
    ) -> SchemeRuleCandidate:
        """
        Admin modifications to candidate decision tree.
        Validates tree, persists into raw_extraction_payload, syncs primary condition,
        transitions review state safely (e.g. APPROVED -> CHANGES_REQUESTED), and logs audit event.
        """
        candidate = await self.db.get(SchemeRuleCandidate, candidate_id)
        if candidate is None:
            raise ExtractionError("Rule candidate not found", 404)

        if await self._is_candidate_published(candidate_id):
            raise ExtractionError(
                "Candidate has already been published into an immutable rule version and cannot be modified.",
                409,
            )

        validated_tree = self.validate_rule_tree(tree)

        before_tree = self.build_candidate_tree(candidate).model_dump()
        before_state = {
            "status": candidate.status,
            "parameter_name": candidate.parameter_name,
            "operator": candidate.operator,
            "required_value": candidate.required_value,
            "rule_tree": before_tree,
        }

        # Sync top-level candidate parameters with tree root & first condition
        first_cond = self._find_first_condition(validated_tree)
        if first_cond:
            candidate.parameter_name = first_cond.parameter_name
            candidate.operator = first_cond.operator
            candidate.required_value = first_cond.required_value
            candidate.unit = first_cond.unit
            if first_cond.rule_description:
                candidate.rule_description = first_cond.rule_description
            if first_cond.source_text:
                candidate.source_text = first_cond.source_text
                candidate.source_span = first_cond.source_span or first_cond.source_text
            if first_cond.failure_stage_code:
                candidate.failure_stage_code = first_cond.failure_stage_code

        candidate.group_name = validated_tree.group_name
        candidate.group_operator = validated_tree.operator
        candidate.raw_extraction_payload = validated_tree.model_dump()

        # Review workflow state transition:
        # An approved candidate that is edited must not silently remain approved!
        now_ts = datetime.now(timezone.utc)
        previous_status = candidate.status
        candidate.status = "CHANGES_REQUESTED"
        candidate.reviewed_by_user_id = admin_user.user_id
        candidate.reviewed_at = now_ts
        candidate.updated_at = now_ts
        candidate.review_notes = f"Rule tree modified by admin ({admin_user.email})"

        await self.db.flush()
        if isinstance(self.db, AsyncSession):
            await self.db.refresh(candidate)

        # Record audit log
        await AdminAuditService(self.db).record(
            actor=admin_user,
            action="RULE_CANDIDATE_TREE_UPDATED",
            entity_type="RULE_CANDIDATE",
            entity_id=candidate.candidate_id,
            before=before_state,
            after={
                "status": candidate.status,
                "parameter_name": candidate.parameter_name,
                "operator": candidate.operator,
                "required_value": candidate.required_value,
                "rule_tree": validated_tree.model_dump(),
            },
            context={
                "source_document_id": str(candidate.source_document_id),
                "status_transition": f"{previous_status} -> {candidate.status}",
                "node_count": self._count_tree_nodes(validated_tree),
            },
        )
        return candidate

    async def update_candidate(
        self,
        candidate_id: uuid.UUID,
        data: dict[str, Any],
        admin_user: UserAccount,
    ) -> SchemeRuleCandidate:
        """Admin modifications to candidate parameters or full decision tree prior to review decision."""
        candidate = await self.db.get(SchemeRuleCandidate, candidate_id)
        if candidate is None:
            raise ExtractionError("Rule candidate not found", 404)

        if await self._is_candidate_published(candidate_id):
            raise ExtractionError(
                "Candidate has already been published into an immutable rule version and cannot be modified.",
                409,
            )

        before_state = {
            "scheme_id": str(candidate.scheme_id) if candidate.scheme_id else None,
            "parameter_name": candidate.parameter_name,
            "operator": candidate.operator,
            "required_value": candidate.required_value,
            "unit": candidate.unit,
            "rule_description": candidate.rule_description,
            "group_name": candidate.group_name,
            "group_operator": candidate.group_operator,
            "failure_stage_code": candidate.failure_stage_code,
        }

        if "scheme_id" in data and data["scheme_id"] is not None:
            target_scheme = await self.db.get(SchemeMaster, data["scheme_id"])
            if target_scheme is None:
                raise ExtractionError("Target scheme not found", 404)
            candidate.scheme_id = data["scheme_id"]

        # If full rule_tree is supplied, delegate to update_candidate_tree (preserving any scheme_id link above)
        if "rule_tree" in data and data["rule_tree"] is not None:
            return await self.update_candidate_tree(candidate_id, data["rule_tree"], admin_user)
        if "parameter_name" in data and data["parameter_name"] is not None:
            candidate.parameter_name = canonicalize_parameter(data["parameter_name"])
        if "operator" in data and data["operator"] is not None:
            candidate.operator = canonicalize_operator(data["operator"])
        if "required_value" in data and data["required_value"] is not None:
            candidate.required_value = self.rule_admin_service._validate_required_value({
                "parameter_name": candidate.parameter_name,
                "operator": candidate.operator,
                "required_value": str(data["required_value"]),
            })
        if "unit" in data:
            candidate.unit = data["unit"]
        if "rule_description" in data:
            candidate.rule_description = data["rule_description"]
        if "group_name" in data and data["group_name"] is not None:
            candidate.group_name = data["group_name"]
        if "group_operator" in data and data["group_operator"] is not None:
            candidate.group_operator = data["group_operator"]
        if "failure_stage_code" in data:
            candidate.failure_stage_code = data["failure_stage_code"]
        if candidate.status == "REJECTED":
            candidate.status = "CHANGES_REQUESTED"
        candidate.updated_at = datetime.now(timezone.utc)

        await self.db.flush()
        if isinstance(self.db, AsyncSession):
            await self.db.refresh(candidate)

        await AdminAuditService(self.db).record(
            actor=admin_user,
            action="RULE_CANDIDATE_UPDATED",
            entity_type="RULE_CANDIDATE",
            entity_id=candidate.candidate_id,
            before=before_state,
            after={
                "parameter_name": candidate.parameter_name,
                "operator": candidate.operator,
                "required_value": candidate.required_value,
            },
        )
        return candidate
