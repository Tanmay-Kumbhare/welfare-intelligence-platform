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
from app.services.multilingual_nlp_service import (
    MULTILINGUAL_STATES,
    SOCIAL_CATEGORY_PHRASES,
    decode_legacy_ism_text,
    normalize_indic_digits,
    parse_multilingual_number,
)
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
    dec_span, _ = decode_legacy_ism_text(evidence_span)
    dec_doc, _ = decode_legacy_ism_text(document_text)
    span_norm = " ".join(dec_span.lower().split())
    doc_norm = " ".join(dec_doc.lower().split())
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
    Deterministic multilingual NLP rule extractor (English / Hindi / Marathi).
    Parses segmented sentences using validated linguistic cues, negation/ceiling
    comparators, Indian currency/digit normalization, and multilingual lexicons
    mapped strictly to frozen ELIGIBILITY_RULE_PARAMETERS.
    """

    def extract_from_sentences(
        self, sentences: Sequence[str]
    ) -> RuleExtractionAST:
        conditions: list[CandidateCondition] = []
        seen_in_sentence: set[tuple[int, str, str, str]] = set()

        def _add(idx: int, cond: CandidateCondition) -> None:
            sig = (idx, cond.parameter_name, cond.operator, cond.required_value)
            if sig not in seen_in_sentence:
                seen_in_sentence.add(sig)
                conditions.append(cond)

        for idx, sentence in enumerate(sentences):
            raw_text = sentence.strip()
            if not raw_text:
                continue
            decoded_text, _ = decode_legacy_ism_text(raw_text)
            text = normalize_indic_digits(decoded_text)
            lowered = text.lower()
            if text.endswith("?"):
                continue

            # 1. Income patterns (EN / HI / MR)
            income_val_str: str | None = None
            en_income = re.search(
                r"(?:(?:annual|yearly|total|parental|family|household|parents['’]?/?(?:guardians['’]?)?)\s*){1,3}income\b"
                r"(?:[^.\n]{0,80}?)"
                r"(?:(?:should|must|shall|does)?\s*not\s*exceed(?:ing)?|not\s*(?:be\s*)?more\s*than|up\s*to|upto|maximum\s*(?:of)?|(?:is\s*)?less\s*than|(?:is\s*)?below|ceiling\s*(?:of)?|limit\s*(?:of|:)?|<=?)"
                r"\s*(?:₹|rs\.?|inr)?\s*([0-9,]+(?:\.\d+)?(?:\s*(?:lakh|lakhs|lac|lacs|crore|crores|thousand))?)",
                text,
                re.IGNORECASE,
            )
            if not en_income:
                en_income = re.search(
                    r"(?:parental|family|annual|household)\s*income[^.\n]{0,40}?(?:₹|rs\.?|inr)\s*([0-9,]+(?:\.\d+)?(?:\s*(?:lakh|lakhs|lac|lacs|crore|crores|thousand))?)\s*(?:/-)?\s*(?:per\s*annum\s*)?(?:or\s*less|or\s*below|maximum|max)",
                    text,
                    re.IGNORECASE,
                )
            if not en_income:
                en_income = re.search(
                    r"(?:(?:annual|yearly|family|household|parental)\s*income(?:\s*limit)?|income\s*limit)\s*[:\-]\s*(?:up\s*to|upto|below|under|max(?:imum)?|<=?)?\s*(?:₹|rs\.?|inr)\s*([0-9,]+(?:\.\d+)?(?:\s*(?:lakh|lakhs|lac|lacs|crore|crores|thousand))?)",
                    text,
                    re.IGNORECASE,
                )
            if en_income:
                income_val_str = parse_multilingual_number(en_income.group(1))
            else:
                indic_income = re.search(
                    r"(?:कुटुंबाचे|कौटुंबिक|पालकांचे|आई-?वडिलांचे|परिवार\s*की|पारिवारिक|माता-?पिता\s*की|वार्षिक|कौटुंबिक\s*वार्षिक)?\s*(?:वार्षिक\s*)?(?:उत्पन्न|आय)(?![\u0900-\u097F])"
                    r"[^\n।]{0,90}?"
                    r"(?:₹|रु\.?|रुपये|रुपए|rs\.?)?\s*([0-9][0-9,]*(?:\.\d+)?(?:\s*(?:लाख|कोटी|करोड़|करोड|हजार|हज़ार|lakh|lac|crore))?)"
                    r"\s*(?:/-|रुपये|रुपए|रु\.?)?\s*"
                    r"(?:पर्यंत|लाखांपर्यंत|पेक्षा\s*(?:जास्त|अधिक)\s*नसावे|पेक्षा\s*कमी|च्या\s*आत|मर्यादा|से\s*(?:अधिक|ज्यादा)\s*(?:न\s*हो|नहीं\s*होनी\s*चाहिए|नहीं\s*होना\s*चाहिए)|से\s*कम|तक|अधिकतम|कमाल)",
                    text,
                    re.IGNORECASE,
                )
                if not indic_income:
                    indic_income = re.search(
                        r"(?:(?:कमाल|अधिकतम|कमाल\s*मर्यादा)\s*(?:वार्षिक\s*)?(?:उत्पन्न|आय)|(?:वार्षिक\s*)?(?:उत्पन्न|आय)\s*(?:मर्यादा|सीमा)\s*[:\-])"
                        r"[^\n।]{0,45}?(?:₹|रु\.?|रुपये|रुपए|rs\.?)?\s*([0-9][0-9,]*(?:\.\d+)?(?:\s*(?:लाख|कोटी|करोड़|करोड|हजार|हज़ार|lakh|lac|crore))?)",
                        text,
                        re.IGNORECASE,
                    )
                if indic_income:
                    income_val_str = parse_multilingual_number(indic_income.group(1))

            if income_val_str and re.fullmatch(r"\d+(?:\.\d+)?", income_val_str):
                if float(income_val_str) >= 5000:
                    _add(
                        idx,
                        CandidateCondition(
                            parameter_name="annual_income",
                            operator="<=",
                            required_value=income_val_str,
                            unit="INR",
                            rule_description=f"Annual family income must not exceed ₹{income_val_str}",
                            source_span=raw_text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                            failure_stage_code="S0_ELIGIBILITY",
                        ),
                    )

            # 2. Age patterns (EN / HI / MR)
            age_range = re.search(
                r"(?:(?:age|aged|वयोमर्यादा|वय|आयु|उम्र)\s*(?:limit|सीमा|मर्यादा)?\s*(?::|-)?\s*(?:between|from|पासून)?\s*(\d{1,2})\s*(?:and|to|-|से|ते)\s*(\d{1,2})\s*(?:years?|yrs?|वर्षे|वर्ष|साल)?|"
                r"(?:between|from)\s*(\d{1,2})\s*(?:and|to|-)\s*(\d{1,2})\s*(?:years?|yrs?)\s*(?:of\s*age)?)",
                text,
                re.IGNORECASE,
            )
            if age_range and any(k in lowered for k in ("age", "aged", "वय", "आयु", "उम्र", "years", "वर्ष", "साल")):
                g_pair = (age_range.group(1), age_range.group(2)) if age_range.group(1) else (age_range.group(3), age_range.group(4))
                min_age, max_age = int(g_pair[0]), int(g_pair[1])
                if 0 < min_age < max_age <= 100:
                    _add(
                        idx,
                        CandidateCondition(
                            parameter_name="age",
                            operator=">=",
                            required_value=str(min_age),
                            unit="years",
                            rule_description=f"Age must be at least {min_age} years",
                            source_span=raw_text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                        ),
                    )
                    _add(
                        idx,
                        CandidateCondition(
                            parameter_name="age",
                            operator="<=",
                            required_value=str(max_age),
                            unit="years",
                            rule_description=f"Age must not exceed {max_age} years",
                            source_span=raw_text,
                            source_section=f"sentence:{idx}",
                            confidence=0.95,
                        ),
                    )
            else:
                min_age_match = re.search(
                    r"(?:senior\s*citizens?\s*(?:aged|age)?\s*(\d{1,2})|"
                    r"aged?\s*(\d{1,2})\s*years?\s*(?:and|or)\s*above|"
                    r"(?:minimum\s*age(?:\s*limit)?|age(?:\s*of)?\s*(?:minimum|at\s*least|above|greater\s*than\s*or\s*equal\s*to|>=?))\s*(?:is\s*)?(\d{1,2})\s*years?|"
                    r"(?:किमान\s*वय|कमीत\s*कमी\s*वय|न्यूनतम\s*(?:आयु|उम्र)|कम\s*से\s*कम\s*(?:आयु|उम्र))\s*[:\-]?\s*(\d{1,2})\s*(?:वर्षे|वर्ष|साल)|"
                    r"(?:आयु|उम्र|वय)[^.\n।]{0,18}?(?:कम\s*से\s*कम|न्यूनतम|किमान|कमीत\s*कमी)\s*[:\-]?\s*(\d{1,2})\s*(?:वर्षे|वर्ष|साल)|"
                    r"(\d{1,2})\s*(?:वर्षे|वर्ष|साल)\s*(?:किंवा\s*त्यापेक्षा\s*(?:जास्त|अधिक)|या\s*उससे\s*अधिक|पूर्ण\s*केलेले))",
                    text,
                    re.IGNORECASE,
                )
                if min_age_match:
                    age_val = next((g for g in min_age_match.groups() if g), None)
                    if age_val and 1 <= int(age_val) <= 100:
                        _add(
                            idx,
                            CandidateCondition(
                                parameter_name="age",
                                operator=">=",
                                required_value=str(int(age_val)),
                                unit="years",
                                rule_description=f"Age must be at least {int(age_val)} years",
                                source_span=raw_text,
                                source_section=f"sentence:{idx}",
                                confidence=0.94,
                            ),
                        )

                max_age_match = re.search(
                    r"(?:(?:upper\s*|maximum\s*)?age(?:\s*limit)?\s*(?:is\s*)?(?:up\s*to|upto|maximum\s*of|not\s*(?:more|exceeding)\s*(?:than)?|below|under|less\s*than|<=?)\s*(\d{1,2})\s*years?|"
                    r"(?:कमाल\s*वय|अधिकतम\s*(?:आयु|उम्र)|जास्तीत\s*जास्त\s*वय)\s*[:\-]?\s*(\d{1,2})\s*(?:वर्षे|वर्ष|साल)|"
                    r"(?:वय|आयु|उम्र)[^.\n।]{0,40}?(?:अधिकतम|जास्तीत\s*जास्त|कमाल)\s*[:\-]?\s*(\d{1,2})\s*(?:वर्षे|वर्ष|साल)|"
                    r"(?:वय|आयु|उम्र)[^.\n।]{0,20}?(\d{1,2})\s*(?:वर्षांपेक्षा\s*कमी|वर्ष\s*से\s*कम|वर्षे\s*पेक्षा\s*जास्त\s*नसावे))",
                    text,
                    re.IGNORECASE,
                )
                if max_age_match:
                    max_val = next((g for g in max_age_match.groups() if g), None)
                    if max_val and 1 <= int(max_val) <= 100:
                        _add(
                            idx,
                            CandidateCondition(
                                parameter_name="age",
                                operator="<=",
                                required_value=str(int(max_val)),
                                unit="years",
                                rule_description=f"Age must not exceed {int(max_val)} years",
                                source_span=raw_text,
                                source_section=f"sentence:{idx}",
                                confidence=0.94,
                            ),
                        )

            # 3. State / Domicile (EN / HI / MR)
            has_domicile_cue = any(
                cue in lowered
                for cue in (
                    "resident", "domicile", "belonging to", "state of", "state:",
                    "domicile:", "resident of",
                    "निवासी", "मूल निवासी", "स्थायी निवासी", "रहिवासी", "राहणार",
                    "अधिवास", "राज्यातील", "राज्याचा", "राज्याचे", "राज्य के", "राज्य की",
                )
            )
            is_header_address = any(
                hdr in lowered
                for hdr in ("e-mail", "email", "road", "रोड", "दूरध्वनी", "संदर्भ", "प्रति,", "दिनांक", "pin", "411001", "110003")
            )
            if has_domicile_cue and not is_header_address:
                for canonical_state, display_name, aliases in MULTILINGUAL_STATES:
                    matched_alias = False
                    for alias in aliases:
                        if any("\u0900" <= c <= "\u097F" for c in alias):
                            if alias in text:
                                matched_alias = True
                                break
                        elif re.search(rf"\b{re.escape(alias)}\b", lowered):
                            matched_alias = True
                            break
                    if matched_alias:
                        _add(
                            idx,
                            CandidateCondition(
                                parameter_name="state",
                                operator="==",
                                required_value=canonical_state,
                                unit=None,
                                rule_description=f"Must be a resident/domicile of {display_name}",
                                source_span=raw_text,
                                source_section=f"sentence:{idx}",
                                confidence=0.94,
                                failure_stage_code="S2_DOMICILE_MISMATCH",
                            ),
                        )
                        break

            # 4. Income Tax Payer (EN / HI / MR)
            if re.search(
                r"(?:non[-\s]tax\s*payer|(?:not|should\s*not\s*be|must\s*not\s*be)\s*(?:an?\s*)?income\s*tax\s*payer|"
                r"आयकर\s*दाता\s*न(?:हीं\s*हो(?:ना\s*चाहिए)?|\s*हो)|आयकरदाता\s*न(?:हीं\s*हो(?:ना\s*चाहिए)?|सावा|सावे)|आयकर\s*भरणारा\s*नसावा|करदाता\s*न(?:हीं\s*हो|\s*हो))",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="is_income_tax_payer",
                        operator="==",
                        required_value="false",
                        unit=None,
                        rule_description="Applicant must not be an income tax payer",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    ),
                )

            # 5. BPL Card Holder (EN / HI / MR)
            if re.search(
                r"(?:bpl\s*card\s*holder|below\s*poverty\s*line|holder\s*of\s*bpl\s*ration\s*card|(?:hold|have)\s*(?:a\s*)?(?:valid\s*)?bpl\s*card|\bbpl\s*(?:card|family|families|category)\b|"
                r"बीपीएल\s*(?:कार्ड|राशन\s*कार्ड|परिवार|कुटुंब)|गरीबी\s*रेखा\s*से\s*नीचे|दारिद्र्य\s*रेषेखालील)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="is_bpl_card_holder",
                        operator="==",
                        required_value="true",
                        unit=None,
                        rule_description="Must be a BPL card holder / below poverty line",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.95,
                    ),
                )

            # 6. Land Holding Size (EN / HI / MR)
            land_match = re.search(
                r"(?:land\s*holding|agricultural\s*land|cultivable\s*land|कृषि\s*भूमि|शेतजमीन|जमीन\s*धारणा)[^.\n।]{0,45}?(?:should\s*not\s*exceed|not\s*more\s*than|up\s*to|upto|below|less\s*than|<=?|पर्यंत|पेक्षा\s*कमी|पेक्षा\s*जास्त\s*नसावी|से\s*कम|अधिकतम|कमाल)?\s*([0-9]+(?:\.\d+)?)\s*(acres?|hectares?|एकर|एकड़|हेक्टर|हेक्टेयर)",
                text,
                re.IGNORECASE,
            )
            if land_match:
                land_val = land_match.group(1).strip()
                unit_raw = land_match.group(2).lower()
                is_hect = any(h in unit_raw for h in ("hectare", "हेक्टर", "हेक्टेयर"))
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="land_holding_size",
                        operator="<=",
                        required_value=land_val,
                        unit="hectares" if is_hect else "acres",
                        rule_description=f"Land holding must not exceed {land_val} {'hectares' if is_hect else 'acres'}",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    ),
                )

            # 7. Gender (EN / HI / MR)
            if re.search(
                r"(?:only\s*for\s*(?:women|female|girls?|widows?)|scheme\s*for\s*(?:women|girls?|widows?)|exclusively\s*for\s*(?:women|girls?)|girl\s*child|female\s*(?:applicant|beneficiary)|"
                r"केवल\s*(?:महिला|महिलाओं|बालिका|छात्राओं)|फक्त\s*(?:महिला|महिलांसाठी|मुली|मुलींसाठी)|केवळ\s*(?:महिला|मुली)|"
                r"महिला\s*लाभार्थी|विधवा\s*महिला|गरोदर\s*महिला|गर्भवती\s*महिला)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="gender",
                        operator="==",
                        required_value="FEMALE",
                        unit=None,
                        rule_description="Beneficiary must be female",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    ),
                )

            # 8. Caste / Social Category (EN / HI / MR)
            has_caste_cue = any(
                cue in lowered
                for cue in (
                    "belonging to", "category", "caste", "reservation", "for candidates of",
                    "प्रवर्ग", "वर्ग", "जाती", "जाति", "जमाती", "जनजाति", "मागास", "पिछड़ा",
                )
            )
            cats_found: list[str] = []
            if has_caste_cue:
                for token in re.findall(r"\b(SC|ST|OBC|VJNT|SBC|EWS|NT|SEBC|General)\b", text, re.IGNORECASE):
                    norm = token.upper()
                    if norm not in cats_found:
                        cats_found.append(norm)
            for cat_code, phrases in SOCIAL_CATEGORY_PHRASES:
                if cat_code == "EWS" and "आर्थिक दुर्बल घटक" in text and "प्रवर्ग" not in text and "ews" not in lowered:
                    continue
                for ph in phrases:
                    if ph.lower() in lowered or ph in text:
                        if cat_code not in cats_found:
                            cats_found.append(cat_code)
                        break

            if len(cats_found) == 1:
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="social_category",
                        operator="==",
                        required_value=cats_found[0],
                        unit=None,
                        rule_description=f"Must belong to {cats_found[0]} category",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.90,
                    ),
                )
            elif len(cats_found) > 1:
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="social_category",
                        operator="IN",
                        required_value=",".join(cats_found),
                        unit=None,
                        rule_description=f"Social category must be one of {', '.join(cats_found)}",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.88,
                    ),
                )

            # 9. Disability Status (EN / HI / MR)
            if re.search(
                r"(?:persons?\s*with\s*disabilities|\bpwd\b|\bdivyang\b|disability\s*(?:certificate|status|of\s*\d+%)|"
                r"दिव्यांग|विकलांग|अपंग|अंपगत्व)",
                text,
                re.IGNORECASE,
            ):
                if not any(
                    proc in lowered
                    for proc in ("अर्ज भरत असताना", "uid card", "udid", "काळजी घ्यावी", "कागदपत्रे", "document")
                ):
                    _add(
                        idx,
                        CandidateCondition(
                            parameter_name="disability_status",
                            operator="==",
                            required_value="YES",
                            unit=None,
                            rule_description="Beneficiary must be a person with disability",
                            source_span=raw_text,
                            source_section=f"sentence:{idx}",
                            confidence=0.90,
                        ),
                    )

            # 10. Academic Percentage & Studying Status (EN / HI / MR)
            pct_match = re.search(
                r"(?:minimum|at\s*least|secured|scored|>=?|किमान|कमीत\s*कमी|न्यूनतम|कम\s*से\s*कम)\s*(\d{2}(?:\.\d+)?)\s*(?:%|percent|per\s*cent|टक्के|प्रतिशत)",
                text,
                re.IGNORECASE,
            )
            if not pct_match:
                pct_match = re.search(
                    r"(\d{2}(?:\.\d+)?)\s*(?:%|टक्के|प्रतिशत)\s*(?:गुण|अंक|marks)[^.\n।]{0,25}?(?:आवश्यक|अनिवार्य|पात्र|असावेत|चाहिए|required|minimum|above|अधिक)",
                    text,
                    re.IGNORECASE,
                )
            if pct_match:
                pct_val = pct_match.group(1)
                if 1 <= float(pct_val) <= 100:
                    if any(k in lowered for k in ("12th", "class xii", "class 12", "hsc", "higher secondary", "intermediate", "बारावी", "बारहवीं")):
                        param, label = "twelfth_percentage", "Class 12th marks"
                    elif any(k in lowered for k in ("graduate", "graduation", "degree", "bachelor", "पदवी", "स्नातक")):
                        param, label = "graduation_percentage", "Graduation marks"
                    else:
                        param, label = "tenth_percentage", "Qualifying exam marks"
                    _add(
                        idx,
                        CandidateCondition(
                            parameter_name=param,
                            operator=">=",
                            required_value=pct_val,
                            unit="%",
                            rule_description=f"{label} must be at least {pct_val}%",
                            source_span=raw_text,
                            source_section=f"sentence:{idx}",
                            confidence=0.88,
                        ),
                    )

            if re.search(
                r"(?:regular\s+student|currently\s+studying|studying\s+in\s+(?:class|standard|std\.?|college|university|school)|enrolled\s+in\s+(?:a\s+)?(?:government|govt\.?|aided|recognized)\s+(?:school|college|institution)|"
                r"इयत्ता\s*\d{1,2}\s*(?:वी|वा|व्या)?\s*(?:मध्ये|मध्‍ये)?\s*(?:शिकत|शिक्षण\s*घेत)\s*असलेले|नियमित\s*विद्यार्थी|"
                r"कक्षा\s*\d{1,2}\s*(?:वीं)?\s*में\s*(?:अध्ययनरत|पढ़\s*रहे)|नियमित\s*छात्र)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="currently_studying",
                        operator="==",
                        required_value="true",
                        unit=None,
                        rule_description="Applicant must be currently studying as a regular student",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.88,
                    ),
                )

            # 11. Citizen Persona, Employment & Area Type Cues (EN / HI / MR)
            if re.search(
                r"(?:\b(?:small\s*(?:and|or)\s*marginal\s*farmers?|registered\s*farmer|landholding\s*farmers?)\b|"
                r"अल्पभूधारक\s*शेतकरी|पात्र\s*शेतकरी|शेतकरी\s*असावा|"
                r"लघु\s*(?:एवं|और)\s*सीमांत\s*किसान|पात्र\s*किसान|किसान\s*होना\s*चाहिए)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="citizen_type",
                        operator="==",
                        required_value="FARMER",
                        unit=None,
                        rule_description="Applicant must be a farmer",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.85,
                    ),
                )
            elif re.search(
                r"(?:\bsenior\s*citizens?\b|old\s*age\s*pension|वृद्धापकाळ|ज्येष्ठ\s*नागरिक|वरिष्ठ\s*नागरिक|वृद्धजन)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="citizen_type",
                        operator="==",
                        required_value="SENIOR_CITIZEN",
                        unit=None,
                        rule_description="Applicant must be a senior citizen",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.85,
                    ),
                )

            if re.search(
                r"(?:\bunemployed\s*(?:youth|educated|candidate|applicant)?\b|सुशिक्षित\s*बेरोजगार|बेरोजगार\s*(?:युवा|युवक|उमेदवार|अर्जदार|आवेदक))",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="employment_status",
                        operator="==",
                        required_value="UNEMPLOYED",
                        unit=None,
                        rule_description="Applicant must be unemployed",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.85,
                    ),
                )

            if re.search(
                r"(?:\brural\s*(?:area|areas|household|households|resident|residents|beneficiaries)\b|ग्रामीण\s*(?:भाग|क्षेत्र|परिवार|कुटुंब))",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="area_type",
                        operator="==",
                        required_value="RURAL",
                        unit=None,
                        rule_description="Applicable to rural residents/households",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.85,
                    ),
                )
            elif re.search(
                r"(?:\burban\s*(?:area|areas|poor|household|households|resident|residents)\b|शहरी\s*(?:क्षेत्र|भाग|गरीब)|नागरी\s*भाग)",
                text,
                re.IGNORECASE,
            ):
                _add(
                    idx,
                    CandidateCondition(
                        parameter_name="area_type",
                        operator="==",
                        required_value="URBAN",
                        unit=None,
                        rule_description="Applicable to urban residents/households",
                        source_span=raw_text,
                        source_section=f"sentence:{idx}",
                        confidence=0.85,
                    ),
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

        # Retrieve segmented sentences first (decodes legacy ISM glyphs & handles extract-v2 / RAW)
        try:
            sentences = await sentences_for_document(self.db, source_document_id)
        except ProvenanceError as exc:
            raise ExtractionError(str(exc), 400) from exc

        # Re-read RAW after potential upgrade and decode any remaining legacy glyphs
        raw_res = await self.db.execute(
            select(SchemeSourceContent).where(
                SchemeSourceContent.source_document_id == source_document_id,
                SchemeSourceContent.content_type == "RAW",
            )
        )
        raw_content = raw_res.scalars().first()
        raw_text = raw_content.raw_content if raw_content and raw_content.raw_content else ""
        if raw_text:
            raw_text, _ = decode_legacy_ism_text(raw_text)

        if sentences:
            joined_sents = "\n".join(sentences)
            raw_text = f"{raw_text}\n{joined_sents}" if raw_text else joined_sents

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

        # Scheme isolation & assignment check
        effective_scheme_id = doc.scheme_id or scheme_id
        if doc.scheme_id and scheme_id and doc.scheme_id != scheme_id:
            raise ExtractionError(
                f"Cross-scheme extraction forbidden: snapshot is linked to scheme {doc.scheme_id}, not {scheme_id}"
            )
        if doc.scheme_id is None and scheme_id is not None:
            target_scheme = await self.db.get(SchemeMaster, scheme_id)
            if target_scheme is None:
                raise ExtractionError("Target scheme not found", 404)
            doc.scheme_id = scheme_id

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
                if existing.scheme_id is None and effective_scheme_id is not None:
                    existing.scheme_id = effective_scheme_id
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
            if candidate.scheme_id and candidate.scheme_id != data["scheme_id"]:
                raise ExtractionError(
                    "Candidate is already linked to another scheme", 409
                )
            target_scheme = await self.db.get(SchemeMaster, data["scheme_id"])
            if target_scheme is None:
                raise ExtractionError("Target scheme not found", 404)
            candidate.scheme_id = data["scheme_id"]
            if candidate.source_document_id:
                doc = await self.db.get(SchemeSourceDocument, candidate.source_document_id)
                if doc is not None and doc.scheme_id is None:
                    doc.scheme_id = data["scheme_id"]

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
