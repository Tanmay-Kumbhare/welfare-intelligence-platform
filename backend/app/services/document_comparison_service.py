"""
Document Comparison Service (Phase 3: Person 2).

Compares structured fields extracted from citizen documents against the
citizen's stored profile attributes:
- Full Name: extracted name vs citizen profile name (with token/prefix normalization).
- Date of Birth: extracted DOB vs profile date of birth (ISO date normalization).
- Gender: extracted gender vs profile gender.
- Annual Income: extracted income vs financial profile income.
- Address / District / State / Pincode: extracted location vs location profile.
- Educational Institution / Percentage: extracted education data vs education records.

Invariants:
- Compares ONLY fields present in both sources.
- Normalizes formatting, whitespace, and letter casing to prevent false mismatches.
- Never treats missing OCR values as mismatches (returns NOT_AVAILABLE).
- Strictly read-only: NEVER modifies the citizen's profile.
- Comparison outcomes are strictly: MATCH | MISMATCH | NOT_AVAILABLE.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Optional

from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.services.citizen_document_extraction_service import DocumentExtractionService

logger = logging.getLogger(__name__)


@dataclass
class FieldComparison:
    """Individual field comparison outcome."""

    field_key: str
    field_label: str
    extracted_value: Any
    profile_value: Any
    result: str  # "MATCH" | "MISMATCH" | "NOT_AVAILABLE"
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ComparisonReport:
    """Full document vs citizen profile comparison report."""

    document_id: str
    citizen_id: str
    document_type: str
    overall_status: str  # "CONSISTENT" | "DISCREPANCY_DETECTED" | "INSUFFICIENT_DATA"
    total_evaluated: int
    matched_count: int
    mismatched_count: int
    not_available_count: int
    fields: list[FieldComparison]

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "citizen_id": self.citizen_id,
            "document_type": self.document_type,
            "overall_status": self.overall_status,
            "summary": {
                "total_evaluated": self.total_evaluated,
                "matched_count": self.matched_count,
                "mismatched_count": self.mismatched_count,
                "not_available_count": self.not_available_count,
            },
            "fields": [f.to_dict() for f in self.fields],
        }


class DocumentComparisonService:
    """Deterministic comparison engine between extracted document data and citizen profile."""

    @staticmethod
    def normalize_name_tokens(name: Optional[str]) -> set[str]:
        """Normalize person name to a set of lowercased tokens, removing prefixes."""
        if not name:
            return set()
        cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", name.lower())
        tokens = cleaned.split()
        stop_words = {"shri", "smt", "kumari", "mr", "mrs", "ms", "dr", "kumar"}
        return {t for t in tokens if t not in stop_words and len(t) > 1}

    @staticmethod
    def normalize_date_val(val: Any) -> Optional[str]:
        """Convert date instance or string to ISO 'YYYY-MM-DD'."""
        if val is None:
            return None
        if isinstance(val, (date, datetime)):
            return val.strftime("%Y-%m-%d")
        return DocumentExtractionService.normalize_date(str(val))

    def compare_name(
        self,
        extracted_name: Optional[str],
        profile_name: Optional[str],
    ) -> FieldComparison:
        """Compare extracted full/applicant/student name with profile name."""
        if not extracted_name:
            return FieldComparison(
                field_key="full_name",
                field_label="Full Name",
                extracted_value=None,
                profile_value=profile_name,
                result="NOT_AVAILABLE",
                message="Name not extracted from document OCR text.",
            )
        if not profile_name:
            return FieldComparison(
                field_key="full_name",
                field_label="Full Name",
                extracted_value=extracted_name,
                profile_value=None,
                result="NOT_AVAILABLE",
                message="Name not present in citizen profile.",
            )

        extracted_tokens = self.normalize_name_tokens(extracted_name)
        profile_tokens = self.normalize_name_tokens(profile_name)

        if not extracted_tokens or not profile_tokens:
            return FieldComparison(
                field_key="full_name",
                field_label="Full Name",
                extracted_value=extracted_name,
                profile_value=profile_name,
                result="NOT_AVAILABLE",
                message="Insufficient name characters for comparison.",
            )

        # 1. Exact token set match (handles 'Patil Aarav' vs 'Aarav Patil')
        if extracted_tokens == profile_tokens:
            return FieldComparison(
                field_key="full_name",
                field_label="Full Name",
                extracted_value=extracted_name,
                profile_value=profile_name,
                result="MATCH",
                message="Extracted name matches citizen profile name.",
            )

        # 2. Token subset match (e.g. 'Aarav Sunil Patil' vs 'Aarav Patil')
        overlap = extracted_tokens.intersection(profile_tokens)
        min_tokens = min(len(extracted_tokens), len(profile_tokens))
        if len(overlap) >= min_tokens and len(overlap) >= 2:
            return FieldComparison(
                field_key="full_name",
                field_label="Full Name",
                extracted_value=extracted_name,
                profile_value=profile_name,
                result="MATCH",
                message="Extracted name matches citizen profile name (middle name or initial variant).",
            )

        return FieldComparison(
            field_key="full_name",
            field_label="Full Name",
            extracted_value=extracted_name,
            profile_value=profile_name,
            result="MISMATCH",
            message=f"Extracted name '{extracted_name}' does not match profile name '{profile_name}'.",
        )

    def compare_date_of_birth(
        self,
        extracted_dob: Optional[str],
        profile_dob: Any,
    ) -> FieldComparison:
        """Compare extracted date of birth with profile date of birth."""
        norm_extracted = self.normalize_date_val(extracted_dob)
        norm_profile = self.normalize_date_val(profile_dob)

        if not norm_extracted:
            return FieldComparison(
                field_key="date_of_birth",
                field_label="Date of Birth",
                extracted_value=extracted_dob,
                profile_value=norm_profile,
                result="NOT_AVAILABLE",
                message="Date of birth not extracted from document OCR text.",
            )
        if not norm_profile:
            return FieldComparison(
                field_key="date_of_birth",
                field_label="Date of Birth",
                extracted_value=norm_extracted,
                profile_value=None,
                result="NOT_AVAILABLE",
                message="Date of birth not present in citizen profile.",
            )

        if norm_extracted == norm_profile:
            return FieldComparison(
                field_key="date_of_birth",
                field_label="Date of Birth",
                extracted_value=norm_extracted,
                profile_value=norm_profile,
                result="MATCH",
                message="Extracted date of birth matches citizen profile.",
            )

        return FieldComparison(
            field_key="date_of_birth",
            field_label="Date of Birth",
            extracted_value=norm_extracted,
            profile_value=norm_profile,
            result="MISMATCH",
            message=f"Extracted date of birth ({norm_extracted}) does not match profile ({norm_profile}).",
        )

    def compare_gender(
        self,
        extracted_gender: Optional[str],
        profile_gender: Optional[str],
    ) -> FieldComparison:
        """Compare extracted gender with profile gender."""
        if not extracted_gender:
            return FieldComparison(
                field_key="gender",
                field_label="Gender",
                extracted_value=None,
                profile_value=profile_gender,
                result="NOT_AVAILABLE",
                message="Gender not extracted from document OCR text.",
            )
        if not profile_gender:
            return FieldComparison(
                field_key="gender",
                field_label="Gender",
                extracted_value=extracted_gender,
                profile_value=None,
                result="NOT_AVAILABLE",
                message="Gender not present in citizen profile.",
            )

        norm_ext = extracted_gender.upper().strip()
        norm_prof = profile_gender.upper().strip()

        if norm_ext == norm_prof:
            return FieldComparison(
                field_key="gender",
                field_label="Gender",
                extracted_value=norm_ext,
                profile_value=norm_prof,
                result="MATCH",
                message="Extracted gender matches citizen profile.",
            )

        return FieldComparison(
            field_key="gender",
            field_label="Gender",
            extracted_value=norm_ext,
            profile_value=norm_prof,
            result="MISMATCH",
            message=f"Extracted gender '{norm_ext}' does not match profile '{norm_prof}'.",
        )

    def compare_annual_income(
        self,
        extracted_income: Optional[float],
        profile_income: Any,
    ) -> FieldComparison:
        """Compare extracted annual income with profile financial income."""
        if extracted_income is None:
            return FieldComparison(
                field_key="annual_income",
                field_label="Annual Income",
                extracted_value=None,
                profile_value=float(profile_income) if profile_income is not None else None,
                result="NOT_AVAILABLE",
                message="Annual income not extracted from document OCR text.",
            )
        if profile_income is None:
            return FieldComparison(
                field_key="annual_income",
                field_label="Annual Income",
                extracted_value=extracted_income,
                profile_value=None,
                result="NOT_AVAILABLE",
                message="Annual income not recorded in citizen financial profile.",
            )

        try:
            prof_val = float(profile_income)
            ext_val = float(extracted_income)
        except (ValueError, TypeError):
            return FieldComparison(
                field_key="annual_income",
                field_label="Annual Income",
                extracted_value=extracted_income,
                profile_value=profile_income,
                result="NOT_AVAILABLE",
                message="Unable to parse income values numerically.",
            )

        # Allow 5% variance or exact match
        if abs(ext_val - prof_val) <= 1.0 or (prof_val > 0 and abs(ext_val - prof_val) / prof_val <= 0.05):
            return FieldComparison(
                field_key="annual_income",
                field_label="Annual Income",
                extracted_value=f"₹{int(ext_val):,}",
                profile_value=f"₹{int(prof_val):,}",
                result="MATCH",
                message="Extracted annual income matches citizen profile.",
            )

        return FieldComparison(
            field_key="annual_income",
            field_label="Annual Income",
            extracted_value=f"₹{int(ext_val):,}",
            profile_value=f"₹{int(prof_val):,}",
            result="MISMATCH",
            message=f"Extracted annual income (₹{int(ext_val):,}) differs from profile (₹{int(prof_val):,}).",
        )

    def compare_location(
        self,
        extracted_data: dict[str, Any],
        citizen: CitizenMaster,
    ) -> list[FieldComparison]:
        """Compare address, PIN code, and district with citizen location profile."""
        loc = getattr(citizen, "location_profile", None)
        comparisons: list[FieldComparison] = []

        # 1. PIN code
        ext_pincode = extracted_data.get("pincode")
        prof_pincode = getattr(loc, "pincode", None) if loc else None
        if ext_pincode and prof_pincode:
            if ext_pincode.strip() == str(prof_pincode).strip():
                comparisons.append(FieldComparison(
                    field_key="pincode",
                    field_label="PIN Code",
                    extracted_value=ext_pincode,
                    profile_value=prof_pincode,
                    result="MATCH",
                    message="Extracted PIN code matches profile location.",
                ))
            else:
                comparisons.append(FieldComparison(
                    field_key="pincode",
                    field_label="PIN Code",
                    extracted_value=ext_pincode,
                    profile_value=prof_pincode,
                    result="MISMATCH",
                    message=f"Extracted PIN code ({ext_pincode}) differs from profile ({prof_pincode}).",
                ))
        elif ext_pincode or prof_pincode:
            comparisons.append(FieldComparison(
                field_key="pincode",
                field_label="PIN Code",
                extracted_value=ext_pincode,
                profile_value=prof_pincode,
                result="NOT_AVAILABLE",
                message="PIN code available in only one source.",
            ))

        # 2. District
        ext_district = extracted_data.get("district")
        prof_district = getattr(loc, "district", None) if loc else None
        if ext_district and prof_district:
            if ext_district.strip().lower() == prof_district.strip().lower():
                comparisons.append(FieldComparison(
                    field_key="district",
                    field_label="District",
                    extracted_value=ext_district,
                    profile_value=prof_district,
                    result="MATCH",
                    message="Extracted district matches profile.",
                ))
            else:
                comparisons.append(FieldComparison(
                    field_key="district",
                    field_label="District",
                    extracted_value=ext_district,
                    profile_value=prof_district,
                    result="MISMATCH",
                    message=f"Extracted district '{ext_district}' differs from profile '{prof_district}'.",
                ))

        # 3. Address Text
        ext_address = extracted_data.get("address")
        if ext_address and loc:
            prof_addr_parts = [
                getattr(loc, "address_line_1", None),
                getattr(loc, "village_city", None),
                getattr(loc, "district", None),
            ]
            prof_combined = ", ".join(filter(None, prof_addr_parts))
            if prof_combined:
                # Check city/district keyword match
                city_district_keywords = [
                    p.lower().strip() for p in (getattr(loc, "village_city", None), getattr(loc, "district", None))
                    if p and len(p.strip()) > 2
                ]
                ext_addr_lower = ext_address.lower()
                has_token_match = any(kw in ext_addr_lower for kw in city_district_keywords)
                if has_token_match:
                    comparisons.append(FieldComparison(
                        field_key="address",
                        field_label="Address",
                        extracted_value=ext_address,
                        profile_value=prof_combined,
                        result="MATCH",
                        message="Extracted address locality aligns with profile location.",
                    ))
                else:
                    comparisons.append(FieldComparison(
                        field_key="address",
                        field_label="Address",
                        extracted_value=ext_address,
                        profile_value=prof_combined,
                        result="MISMATCH",
                        message="Extracted address does not match citizen profile district or city.",
                    ))

        return comparisons

    def compare_education(
        self,
        extracted_data: dict[str, Any],
        citizen: CitizenMaster,
    ) -> list[FieldComparison]:
        """Compare institution name and percentage with education records or metadata."""
        comparisons: list[FieldComparison] = []
        ext_inst = extracted_data.get("institution_name")
        ext_pct = extracted_data.get("percentage")

        # Find profile institution
        prof_inst = None
        demographic = getattr(citizen, "demographic_profile", None)
        if demographic and demographic.type_specific_metadata:
            prof_inst = demographic.type_specific_metadata.get("institution_name")

        edu_records = getattr(citizen, "education_records", []) or []
        for rec in edu_records:
            if not prof_inst and getattr(rec, "details", None):
                prof_inst = rec.details.get("institute") or rec.details.get("school_college")

        if ext_inst and prof_inst:
            ext_tokens = self.normalize_name_tokens(ext_inst)
            prof_tokens = self.normalize_name_tokens(prof_inst)
            overlap = ext_tokens.intersection(prof_tokens)
            if overlap:
                comparisons.append(FieldComparison(
                    field_key="institution_name",
                    field_label="Institution",
                    extracted_value=ext_inst,
                    profile_value=prof_inst,
                    result="MATCH",
                    message="Extracted educational institution matches citizen profile.",
                ))
            else:
                comparisons.append(FieldComparison(
                    field_key="institution_name",
                    field_label="Institution",
                    extracted_value=ext_inst,
                    profile_value=prof_inst,
                    result="MISMATCH",
                    message=f"Extracted institution '{ext_inst}' differs from profile '{prof_inst}'.",
                ))
        elif ext_inst or prof_inst:
            comparisons.append(FieldComparison(
                field_key="institution_name",
                field_label="Institution",
                extracted_value=ext_inst,
                profile_value=prof_inst,
                result="NOT_AVAILABLE",
                message="Institution available in only one source.",
            ))

        # Percentage comparison
        if ext_pct is not None:
            prof_pct = None
            for rec in edu_records:
                if rec.percentage is not None:
                    prof_pct = float(rec.percentage)
                    break

            if prof_pct is not None:
                if abs(float(ext_pct) - prof_pct) <= 0.5:
                    comparisons.append(FieldComparison(
                        field_key="percentage",
                        field_label="Percentage / Marks",
                        extracted_value=f"{ext_pct}%",
                        profile_value=f"{prof_pct}%",
                        result="MATCH",
                        message="Extracted marks percentage matches educational record.",
                    ))
                else:
                    comparisons.append(FieldComparison(
                        field_key="percentage",
                        field_label="Percentage / Marks",
                        extracted_value=f"{ext_pct}%",
                        profile_value=f"{prof_pct}%",
                        result="MISMATCH",
                        message=f"Extracted percentage ({ext_pct}%) differs from recorded percentage ({prof_pct}%).",
                    ))

        return comparisons

    def compare_document_with_profile(
        self,
        document: CitizenDocument,
        citizen: CitizenMaster,
    ) -> ComparisonReport:
        """
        Executes complete comparison between document extracted_data and citizen profile.
        Returns a ComparisonReport with all field comparisons and overall status.
        """
        extracted_data = document.extracted_data or {}
        doc_type = (document.detected_type or document.requirement_type or "UNKNOWN").upper()
        comparisons: list[FieldComparison] = []

        # 1. Full / Applicant / Student Name (applicable to all documents)
        name_candidate = (
            extracted_data.get("full_name")
            or extracted_data.get("applicant_name")
            or extracted_data.get("student_name")
        )
        if name_candidate or citizen.full_name:
            comparisons.append(self.compare_name(name_candidate, citizen.full_name))

        # 2. Date of Birth (Identity / Age / 10th Marksheet / if extracted)
        is_dob_relevant = (
            "date_of_birth" in extracted_data
            or any(kw in doc_type for kw in ("IDENTITY", "AADHAAR", "PAN", "VOTER", "10TH", "AGE"))
        )
        if is_dob_relevant and (extracted_data.get("date_of_birth") or citizen.date_of_birth):
            comparisons.append(self.compare_date_of_birth(extracted_data.get("date_of_birth"), citizen.date_of_birth))

        # 3. Gender (Identity / if extracted)
        is_gender_relevant = (
            "gender" in extracted_data
            or any(kw in doc_type for kw in ("IDENTITY", "AADHAAR", "PAN", "VOTER"))
        )
        if is_gender_relevant and (extracted_data.get("gender") or citizen.gender):
            comparisons.append(self.compare_gender(extracted_data.get("gender"), citizen.gender))

        # 4. Annual Income (Income Certificate / BPL / if extracted)
        is_income_relevant = (
            "annual_income" in extracted_data
            or any(kw in doc_type for kw in ("INCOME", "BPL", "SALARY"))
        )
        fin = getattr(citizen, "financial_profile", None)
        prof_income = getattr(fin, "annual_income", None) if fin else None
        if is_income_relevant and (extracted_data.get("annual_income") is not None or prof_income is not None):
            comparisons.append(self.compare_annual_income(extracted_data.get("annual_income"), prof_income))

        # 5. Location Details (Address / Domicile / if extracted)
        is_location_relevant = (
            "pincode" in extracted_data
            or "address" in extracted_data
            or any(kw in doc_type for kw in ("ADDRESS", "DOMICILE"))
        )
        if is_location_relevant:
            comparisons.extend(self.compare_location(extracted_data, citizen))

        # 6. Education Details (Marksheet / Bonafide / Education / if extracted)
        is_edu_relevant = (
            "percentage" in extracted_data
            or "institution_name" in extracted_data
            or "school_name" in extracted_data
            or any(kw in doc_type for kw in ("MARKSHEET", "BONAFIDE", "COLLEGE", "EDUCATION", "10TH", "12TH"))
        )
        if is_edu_relevant:
            comparisons.extend(self.compare_education(extracted_data, citizen))

        # Aggregation
        matched_count = sum(1 for c in comparisons if c.result == "MATCH")
        mismatched_count = sum(1 for c in comparisons if c.result == "MISMATCH")
        not_available_count = sum(1 for c in comparisons if c.result == "NOT_AVAILABLE")
        total_evaluated = matched_count + mismatched_count

        if mismatched_count > 0:
            overall_status = "DISCREPANCY_DETECTED"
        elif matched_count > 0:
            overall_status = "CONSISTENT"
        else:
            overall_status = "INSUFFICIENT_DATA"

        logger.info(
            "Profile comparison completed: doc_id=%s, matched=%d, mismatched=%d, status=%s",
            str(document.document_id),
            matched_count,
            mismatched_count,
            overall_status,
        )

        return ComparisonReport(
            document_id=str(document.document_id),
            citizen_id=str(citizen.citizen_id),
            document_type=doc_type,
            overall_status=overall_status,
            total_evaluated=total_evaluated,
            matched_count=matched_count,
            mismatched_count=mismatched_count,
            not_available_count=not_available_count,
            fields=comparisons,
        )

