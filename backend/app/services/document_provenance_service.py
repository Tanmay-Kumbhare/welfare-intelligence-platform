"""
Document Provenance & Fact Integration Service (Phase 4).

Integrates document-derived information from structured extractions (Phase 3)
into the canonical citizen profile facts system (tbl_profile_fact and tbl_profile_fact_provenance).

Invariants & Safeguards:
1. Every profile fact retains: fact_code, fact_value, source document reference,
   source_type, extraction timestamp, verification_status, created/updated timestamps,
   and complete provenance audit history.
2. Clear status distinction:
   - USER_PROVIDED: user entered data in dynamic profile forms.
   - DOCUMENT_EXTRACTED: candidate facts extracted from verified documents.
   - PENDING_REVIEW: conflict detected between document and profile, pending human review.
   - VERIFIED: admin-approved or officially confirmed fact.
   - REJECTED: admin-rejected candidate fact.
3. Conflict Protection:
   - When an extracted value conflicts with an existing profile fact, the profile fact
     value is NEVER automatically overwritten.
   - The fact is flagged as PENDING_REVIEW.
   - Both the existing profile value and the candidate document value are preserved in
     tbl_profile_fact_provenance with action_performed="CONFLICT_DETECTED".
4. Deterministic and explainable: NO external LLM or cloud AI calls.
5. Eligibility Protection: Unverified document facts must not silently drive scheme eligibility.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Sequence

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.cache import cache, citizen_facts_key, invalidate_recommendations_for_citizen
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.models.profile_fact import ProfileFact, ProfileFactProvenance
from app.services.citizen_document_extraction_service import DocumentExtractionService

logger = logging.getLogger(__name__)

# Human-readable labels for profile facts
FACT_LABELS: dict[str, str] = {
    "FULL_NAME": "Full Name",
    "DATE_OF_BIRTH": "Date of Birth",
    "AGE": "Age",
    "GENDER": "Gender",
    "ANNUAL_INCOME": "Annual Family Income",
    "SOCIAL_CATEGORY": "Social Category",
    "MARITAL_STATUS": "Marital Status",
    "DISABILITY_STATUS": "Disability Status",
    "PINCODE": "Pincode",
    "DISTRICT": "District",
    "STATE": "State",
    "ADDRESS": "Address",
    "INSTITUTION": "School / College / Institution",
    "COURSE": "Course / Degree",
    "MARKS_PERCENTAGE": "Academic Percentage",
    "ROLL_NUMBER": "Roll Number",
    "EMPLOYMENT_STATUS": "Employment Status",
    "MOBILE_NUMBER": "Mobile Number",
    "EMAIL": "Email Address",
    "CITIZEN_TYPE": "Citizen Category",
    "DOCUMENT_NUMBER": "Identity Document Number",
}


def get_fact_label(fact_code: str) -> str:
    """Return friendly display label for fact_code."""
    return FACT_LABELS.get(fact_code, fact_code.replace("_", " ").title())


def normalize_value_for_comparison(val: Any, data_type: str) -> str:
    """Normalize a value for comparison according to its data type."""
    if val is None:
        return ""
    s = str(val).strip()
    if not s or s.lower() == "none" or s.lower() == "null":
        return ""

    if data_type in ("DECIMAL", "INTEGER"):
        cleaned = re.sub(r"[^\d\.]", "", s)
        try:
            d = Decimal(cleaned)
            # Remove trailing zeros for comparison (e.g. 240000.00 -> 240000)
            return f"{d.normalize():f}"
        except Exception:
            return s.lower()

    if data_type == "DATE":
        norm = DocumentExtractionService.normalize_date(s)
        if norm:
            return norm
        return s.strip().lower()

    if data_type == "BOOLEAN":
        return "true" if s.upper() in ("TRUE", "1", "YES") else "false"

    # Default STRING comparison: normalize whitespace and lower-case
    return re.sub(r"\s+", " ", s).strip().lower()


def values_are_equivalent(val1: Any, val2: Any, data_type: str) -> bool:
    """Check if two values are semantically equivalent."""
    norm1 = normalize_value_for_comparison(val1, data_type)
    norm2 = normalize_value_for_comparison(val2, data_type)
    if not norm1 and not norm2:
        return True
    if not norm1 or not norm2:
        return False
    return norm1 == norm2


class DocumentProvenanceService:
    """Coordinates document structured extraction results with citizen profile facts and provenance."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def map_document_to_candidate_facts(
        self,
        extracted_data: dict[str, Any],
        document: CitizenDocument,
    ) -> list[dict[str, Any]]:
        """
        Maps raw structured extraction fields from Phase 3 into canonical candidate facts.
        Skips empty, null, or invalid values.
        """
        candidates: list[dict[str, Any]] = []

        if not extracted_data or not isinstance(extracted_data, dict):
            return candidates

        # 1. Full Name / Student Name / Applicant Name / Resident Name / Owner / Account Holder
        name = (
            extracted_data.get("full_name")
            or extracted_data.get("student_name")
            or extracted_data.get("applicant_name")
            or extracted_data.get("resident_name")
            or extracted_data.get("account_holder_name")
            or extracted_data.get("owner_name")
        )
        if name and isinstance(name, str) and name.strip() and name.strip().lower() != "none":
            clean_name = re.sub(r"\s+", " ", name).strip()
            # Title case if all upper
            if clean_name.isupper():
                clean_name = clean_name.title()
            candidates.append({
                "fact_code": "FULL_NAME",
                "fact_value": clean_name,
                "data_type": "STRING",
                "source_text": f"Name from {document.original_filename}: {name}",
            })

        # 2. Date of Birth
        dob = extracted_data.get("date_of_birth")
        if dob:
            norm_dob = DocumentExtractionService.normalize_date(str(dob))
            if norm_dob:
                candidates.append({
                    "fact_code": "DATE_OF_BIRTH",
                    "fact_value": norm_dob,
                    "data_type": "DATE",
                    "source_text": f"DOB from {document.original_filename}: {dob}",
                })

        # 3. Gender
        gender = extracted_data.get("gender")
        if gender and isinstance(gender, str):
            g_upper = gender.strip().upper()
            if g_upper in ("MALE", "M"):
                std_gender = "MALE"
            elif g_upper in ("FEMALE", "F"):
                std_gender = "FEMALE"
            elif g_upper in ("OTHER", "TRANSGENDER"):
                std_gender = "OTHER"
            else:
                std_gender = None

            if std_gender:
                candidates.append({
                    "fact_code": "GENDER",
                    "fact_value": std_gender,
                    "data_type": "STRING",
                    "source_text": f"Gender from {document.original_filename}: {gender}",
                })

        # 4. Annual Income
        income = extracted_data.get("annual_income")
        if income is not None:
            cleaned_inc = re.sub(r"[^\d\.]", "", str(income))
            try:
                dec_inc = Decimal(cleaned_inc)
                if dec_inc >= 0:
                    candidates.append({
                        "fact_code": "ANNUAL_INCOME",
                        "fact_value": str(int(dec_inc) if dec_inc % 1 == 0 else dec_inc),
                        "data_type": "DECIMAL",
                        "source_text": f"Annual income from {document.original_filename}: {income}",
                    })
            except Exception:
                pass

        # 5. Location facts: Pincode, District, State, Address
        pincode = extracted_data.get("pincode")
        if pincode:
            m = re.search(r"\b(\d{6})\b", str(pincode))
            if m:
                candidates.append({
                    "fact_code": "PINCODE",
                    "fact_value": m.group(1),
                    "data_type": "STRING",
                    "source_text": f"Pincode from {document.original_filename}: {pincode}",
                })

        district = extracted_data.get("district")
        if district and isinstance(district, str) and district.strip():
            candidates.append({
                "fact_code": "DISTRICT",
                "fact_value": district.strip().upper(),
                "data_type": "STRING",
                "source_text": f"District from {document.original_filename}: {district}",
            })

        state = extracted_data.get("state")
        if state and isinstance(state, str) and state.strip():
            candidates.append({
                "fact_code": "STATE",
                "fact_value": state.strip().upper(),
                "data_type": "STRING",
                "source_text": f"State from {document.original_filename}: {state}",
            })

        address = extracted_data.get("address")
        if address and isinstance(address, str) and len(address.strip()) > 5:
            candidates.append({
                "fact_code": "ADDRESS",
                "fact_value": re.sub(r"\s+", " ", address).strip(),
                "data_type": "STRING",
                "source_text": f"Address from {document.original_filename}: {address}",
            })

        # 6. Education facts: Institution, Course, Percentage, Roll Number
        institution = extracted_data.get("institution_name") or extracted_data.get("school_name")
        if institution and isinstance(institution, str) and institution.strip():
            candidates.append({
                "fact_code": "INSTITUTION",
                "fact_value": re.sub(r"\s+", " ", institution).strip().upper(),
                "data_type": "STRING",
                "source_text": f"Institution from {document.original_filename}: {institution}",
            })

        course = extracted_data.get("course")
        if course and isinstance(course, str) and course.strip():
            candidates.append({
                "fact_code": "COURSE",
                "fact_value": re.sub(r"\s+", " ", course).strip().upper(),
                "data_type": "STRING",
                "source_text": f"Course from {document.original_filename}: {course}",
            })

        pct = extracted_data.get("percentage")
        if pct is not None:
            cleaned_pct = re.sub(r"[^\d\.]", "", str(pct))
            try:
                dec_pct = Decimal(cleaned_pct)
                if 0 <= dec_pct <= 100:
                    candidates.append({
                        "fact_code": "MARKS_PERCENTAGE",
                        "fact_value": str(dec_pct),
                        "data_type": "DECIMAL",
                        "source_text": f"Percentage from {document.original_filename}: {pct}%",
                    })
            except Exception:
                pass

        roll_no = extracted_data.get("roll_number")
        if roll_no and str(roll_no).strip():
            candidates.append({
                "fact_code": "ROLL_NUMBER",
                "fact_value": str(roll_no).strip(),
                "data_type": "STRING",
                "source_text": f"Roll number from {document.original_filename}: {roll_no}",
            })

        # 7. Document number (Aadhaar / PAN / Voter ID)
        doc_num = extracted_data.get("document_number")
        if doc_num and str(doc_num).strip():
            candidates.append({
                "fact_code": "DOCUMENT_NUMBER",
                "fact_value": str(doc_num).strip(),
                "data_type": "STRING",
                "source_text": f"Document number from {document.original_filename}: {doc_num}",
            })

        # 8. Domain-specific canonical facts (Caste, Disability, Poverty, Land, Business)
        social_cat = extracted_data.get("social_category")
        if social_cat and isinstance(social_cat, str) and social_cat.strip():
            candidates.append({
                "fact_code": "SOCIAL_CATEGORY",
                "fact_value": social_cat.strip().upper(),
                "data_type": "STRING",
                "source_text": f"Social category from {document.original_filename}: {social_cat}",
            })

        dis_status = extracted_data.get("disability_status")
        if dis_status and isinstance(dis_status, str) and dis_status.strip():
            candidates.append({
                "fact_code": "DISABILITY_STATUS",
                "fact_value": dis_status.strip().upper(),
                "data_type": "STRING",
                "source_text": f"Disability status from {document.original_filename}: {dis_status}",
            })

        pov_cat = extracted_data.get("poverty_category")
        if pov_cat and isinstance(pov_cat, str) and pov_cat.strip():
            candidates.append({
                "fact_code": "POVERTY_CATEGORY",
                "fact_value": pov_cat.strip().upper(),
                "data_type": "STRING",
                "source_text": f"Poverty category from {document.original_filename}: {pov_cat}",
            })

        land_size = extracted_data.get("land_holding_size")
        if land_size is not None:
            try:
                dec_land = Decimal(str(land_size))
                if dec_land >= 0:
                    candidates.append({
                        "fact_code": "LAND_HOLDING",
                        "fact_value": str(dec_land),
                        "data_type": "DECIMAL",
                        "source_text": f"Land holding from {document.original_filename}: {land_size}",
                    })
            except Exception:
                pass

        ent_name = extracted_data.get("enterprise_name")
        if ent_name and isinstance(ent_name, str) and ent_name.strip():
            candidates.append({
                "fact_code": "BUSINESS_NAME",
                "fact_value": re.sub(r"\s+", " ", ent_name).strip().upper(),
                "data_type": "STRING",
                "source_text": f"Business name from {document.original_filename}: {ent_name}",
            })

        return candidates

    async def integrate_document_facts(
        self,
        document: CitizenDocument,
        acting_user_id: Optional[uuid.UUID] = None,
    ) -> dict[str, Any]:
        """
        Integrates structured extraction results for a document into tbl_profile_fact and provenance.

        Non-destructive behavior:
        - If no open fact exists for the citizen: creates a new ProfileFact with
          source="DOCUMENT", verification_status="DOCUMENT_EXTRACTED", verified=False.
        - If an open fact exists and values match: adds provenance with action_performed="DOCUMENT_CONFIRMED".
        - If an open fact exists and values conflict:
            * Existing fact_value is preserved untouched.
            * fact.verification_status is marked PENDING_REVIEW (if not already VERIFIED).
            * A provenance record is added with action_performed="CONFLICT_DETECTED",
              previous_value=existing_value, new_value=extracted_value.
        - Idempotent: does not duplicate provenance records if identical record exists.
        """
        extracted = document.extracted_data
        if not extracted or not isinstance(extracted, dict):
            # Attempt structured extraction if text exists but extracted_data is empty
            if document.extracted_text and document.extracted_text.strip():
                extractor = DocumentExtractionService()
                res = extractor.extract_structured_data(
                    document.extracted_text,
                    detected_type=document.detected_type,
                    requirement_type=document.requirement_type,
                )
                if res.is_success and res.data:
                    extracted = res.data
                    document.extracted_data = extracted
                    document.extraction_status = "COMPLETED"
                    document.extracted_at = datetime.now(timezone.utc)
                    await self.db.flush()

        if not extracted:
            return {
                "document_id": str(document.document_id),
                "integrated_count": 0,
                "created_facts": [],
                "confirmed_facts": [],
                "conflicting_facts": [],
                "message": "No structured extraction data available for integration",
            }

        candidate_facts = self.map_document_to_candidate_facts(extracted, document)
        if not candidate_facts:
            return {
                "document_id": str(document.document_id),
                "integrated_count": 0,
                "created_facts": [],
                "confirmed_facts": [],
                "conflicting_facts": [],
                "message": "No valid profile facts extracted from document",
            }

        # Query all active (open) facts for this citizen
        q_open = (
            select(ProfileFact)
            .where(
                ProfileFact.citizen_id == document.citizen_id,
                ProfileFact.effective_until.is_(None),
            )
            .options(selectinload(ProfileFact.provenance_records))
        )
        res_open = await self.db.execute(q_open)
        existing_facts_map: dict[str, ProfileFact] = {f.fact_code: f for f in res_open.scalars().all()}

        created_facts: list[str] = []
        confirmed_facts: list[str] = []
        conflicting_facts: list[str] = []
        details: list[dict[str, Any]] = []

        for candidate in candidate_facts:
            fact_code = candidate["fact_code"]
            extracted_val = candidate["fact_value"]
            data_type = candidate["data_type"]
            source_text = candidate.get("source_text")

            existing_fact = existing_facts_map.get(fact_code)

            if existing_fact is None:
                # -------------------------------------------------------------
                # 1. No existing fact -> Create candidate ProfileFact
                # -------------------------------------------------------------
                new_fact = ProfileFact(
                    citizen_id=document.citizen_id,
                    fact_code=fact_code,
                    fact_value=extracted_val,
                    data_type=data_type,
                    source="DOCUMENT",
                    verified=False,
                    verification_status="DOCUMENT_EXTRACTED",
                )
                self.db.add(new_fact)
                await self.db.flush()

                prov = ProfileFactProvenance(
                    fact_id=new_fact.fact_id,
                    source_type="DOCUMENT",
                    source_reference=document.original_filename,
                    source_text=source_text,
                    document_id=document.document_id,
                    verification_status="DOCUMENT_EXTRACTED",
                    previous_value=None,
                    new_value=extracted_val,
                    action_performed="FACT_CREATED",
                    acting_user_id=acting_user_id,
                    reason=f"Candidate fact extracted from uploaded document '{document.original_filename}'",
                )
                self.db.add(prov)
                await self.db.flush()

                existing_facts_map[fact_code] = new_fact
                created_facts.append(fact_code)
                details.append({
                    "fact_code": fact_code,
                    "action": "FACT_CREATED",
                    "status": "DOCUMENT_EXTRACTED",
                    "value": extracted_val,
                })
            else:
                # -------------------------------------------------------------
                # 2. Existing open fact exists -> Compare values
                # -------------------------------------------------------------
                # Check idempotency: check if identical provenance already exists for this document & value
                has_duplicate_prov = any(
                    p.document_id == document.document_id and p.new_value == extracted_val
                    for p in existing_fact.provenance_records
                )
                if has_duplicate_prov:
                    continue

                is_match = values_are_equivalent(existing_fact.fact_value, extracted_val, data_type)

                if is_match:
                    # Values match: Document confirms existing profile fact
                    prov = ProfileFactProvenance(
                        fact_id=existing_fact.fact_id,
                        source_type="DOCUMENT",
                        source_reference=document.original_filename,
                        source_text=source_text,
                        document_id=document.document_id,
                        verification_status=existing_fact.verification_status,
                        previous_value=existing_fact.fact_value,
                        new_value=extracted_val,
                        action_performed="DOCUMENT_CONFIRMED",
                        acting_user_id=acting_user_id,
                        reason=f"Document '{document.original_filename}' confirms profile value",
                    )
                    self.db.add(prov)
                    await self.db.flush()

                    confirmed_facts.append(fact_code)
                    details.append({
                        "fact_code": fact_code,
                        "action": "DOCUMENT_CONFIRMED",
                        "status": existing_fact.verification_status,
                        "value": existing_fact.fact_value,
                    })
                else:
                    # CONFLICT DETECTED: Values differ!
                    # Preserve existing value, mark PENDING_REVIEW, record conflict audit
                    if not existing_fact.verified and existing_fact.verification_status != "VERIFIED":
                        existing_fact.verification_status = "PENDING_REVIEW"

                    prov = ProfileFactProvenance(
                        fact_id=existing_fact.fact_id,
                        source_type="DOCUMENT",
                        source_reference=document.original_filename,
                        source_text=source_text,
                        document_id=document.document_id,
                        verification_status="PENDING_REVIEW",
                        previous_value=existing_fact.fact_value,
                        new_value=extracted_val,
                        action_performed="CONFLICT_DETECTED",
                        acting_user_id=acting_user_id,
                        reason=(
                            f"Document extracted value '{extracted_val}' conflicts with "
                            f"existing profile value '{existing_fact.fact_value}'. Pending review."
                        ),
                    )
                    self.db.add(prov)
                    await self.db.flush()

                    conflicting_facts.append(fact_code)
                    details.append({
                        "fact_code": fact_code,
                        "action": "CONFLICT_DETECTED",
                        "status": "PENDING_REVIEW",
                        "profile_value": existing_fact.fact_value,
                        "document_value": extracted_val,
                    })

        await self.db.commit()

        # Invalidate cached citizen facts and recommendations in Redis
        try:
            await cache.delete(citizen_facts_key(document.citizen_id))
            await invalidate_recommendations_for_citizen(document.citizen_id)
        except Exception:
            pass

        return {
            "document_id": str(document.document_id),
            "integrated_count": len(created_facts) + len(confirmed_facts) + len(conflicting_facts),
            "created_facts": created_facts,
            "confirmed_facts": confirmed_facts,
            "conflicting_facts": conflicting_facts,
            "details": details,
        }

    async def get_citizen_facts_with_provenance(
        self,
        citizen_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """
        Fetch all open profile facts for a citizen along with complete provenance audit records.
        Identifies active conflicts and preserves historical evidence trails.
        """
        # Fetch facts with their provenance records
        q = (
            select(ProfileFact)
            .where(
                ProfileFact.citizen_id == citizen_id,
                ProfileFact.effective_until.is_(None),
            )
            .options(selectinload(ProfileFact.provenance_records))
            .order_by(ProfileFact.fact_code.asc())
        )
        res = await self.db.execute(q)
        facts = res.scalars().all()

        # Collect all referenced document_ids to fetch filenames in bulk
        doc_ids = set()
        for f in facts:
            for p in f.provenance_records:
                if p.document_id:
                    doc_ids.add(p.document_id)

        doc_name_map: dict[uuid.UUID, str] = {}
        if doc_ids:
            q_docs = select(CitizenDocument.document_id, CitizenDocument.original_filename).where(
                CitizenDocument.document_id.in_(doc_ids)
            )
            res_docs = await self.db.execute(q_docs)
            for row in res_docs.all():
                doc_name_map[row[0]] = row[1]

        output: list[dict[str, Any]] = []

        for fact in facts:
            # Sort provenance chronologically (tie-break equal timestamps so
            # admin resolution sorts after earlier/same-timestamp conflicts)
            sorted_prov = sorted(
                fact.provenance_records,
                key=lambda p: (
                    p.created_at or datetime.min.replace(tzinfo=timezone.utc),
                    1 if p.action_performed in ("ADMIN_VERIFIED", "ADMIN_REJECTED") else 0,
                ),
            )

            # Check if this fact has an unresolved conflict
            has_conflict = False
            conflicting_val: Optional[str] = None
            conflicting_doc_id: Optional[str] = None
            conflicting_doc_name: Optional[str] = None

            # Walk newest -> oldest; stop if an admin resolution occurred before any older conflict
            for p in reversed(sorted_prov):
                if p.action_performed in ("ADMIN_VERIFIED", "ADMIN_REJECTED"):
                    break
                if p.action_performed == "CONFLICT_DETECTED" or p.verification_status == "PENDING_REVIEW":
                    if p.new_value and p.new_value != fact.fact_value:
                        has_conflict = True
                        conflicting_val = p.new_value
                        conflicting_doc_id = str(p.document_id) if p.document_id else None
                        conflicting_doc_name = (
                            doc_name_map.get(p.document_id)
                            or p.source_reference
                            or "Document"
                        )
                        break

            # Find latest document provenance info
            latest_doc_name: Optional[str] = None
            latest_doc_id: Optional[str] = None
            for p in reversed(sorted_prov):
                if p.document_id:
                    latest_doc_id = str(p.document_id)
                    latest_doc_name = doc_name_map.get(p.document_id) or p.source_reference
                    break

            provenance_list = [
                {
                    "provenance_id": str(p.provenance_id),
                    "source_type": p.source_type,
                    "source_reference": p.source_reference,
                    "source_text": p.source_text,
                    "document_id": str(p.document_id) if p.document_id else None,
                    "document_filename": doc_name_map.get(p.document_id),
                    "form_answer_id": str(p.form_answer_id) if p.form_answer_id else None,
                    "verification_status": p.verification_status,
                    "verification_date": p.verification_date.isoformat() if p.verification_date else None,
                    "previous_value": p.previous_value,
                    "new_value": p.new_value,
                    "action_performed": p.action_performed,
                    "acting_user_id": str(p.acting_user_id) if p.acting_user_id else None,
                    "reason": p.reason,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                }
                for p in sorted_prov
            ]

            output.append({
                "fact_id": str(fact.fact_id),
                "citizen_id": str(fact.citizen_id),
                "fact_code": fact.fact_code,
                "fact_label": get_fact_label(fact.fact_code),
                "fact_value": fact.fact_value,
                "data_type": fact.data_type,
                "source": fact.source,
                "verified": fact.verified,
                "verification_status": fact.verification_status,
                "created_at": fact.created_at.isoformat() if fact.created_at else None,
                "updated_at": fact.updated_at.isoformat() if fact.updated_at else None,
                "has_conflict": has_conflict,
                "conflicting_value": conflicting_val,
                "conflicting_document_id": conflicting_doc_id,
                "conflicting_document_name": conflicting_doc_name,
                "latest_document_id": latest_doc_id,
                "latest_document_name": latest_doc_name,
                "provenance_count": len(provenance_list),
                "provenance_records": provenance_list,
            })

        return output

    async def get_conflicting_facts(
        self,
        citizen_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """Return only active facts that have detected conflicts."""
        all_facts = await self.get_citizen_facts_with_provenance(citizen_id)
        return [f for f in all_facts if f["has_conflict"]]

    async def get_fact_history(
        self,
        fact_id: uuid.UUID,
        citizen_id: uuid.UUID,
    ) -> Optional[dict[str, Any]]:
        """Retrieve full chronological audit history for a single fact."""
        q = (
            select(ProfileFact)
            .where(
                ProfileFact.fact_id == fact_id,
                ProfileFact.citizen_id == citizen_id,
            )
            .options(selectinload(ProfileFact.provenance_records))
        )
        res = await self.db.execute(q)
        fact = res.scalar_one_or_none()
        if not fact:
            return None

        # Collect document filenames
        doc_ids = {p.document_id for p in fact.provenance_records if p.document_id}
        doc_name_map: dict[uuid.UUID, str] = {}
        if doc_ids:
            q_docs = select(CitizenDocument.document_id, CitizenDocument.original_filename).where(
                CitizenDocument.document_id.in_(doc_ids)
            )
            res_docs = await self.db.execute(q_docs)
            for row in res_docs.all():
                doc_name_map[row[0]] = row[1]

        sorted_prov = sorted(
            fact.provenance_records,
            key=lambda p: p.created_at or datetime.min.replace(tzinfo=timezone.utc),
        )

        return {
            "fact_id": str(fact.fact_id),
            "citizen_id": str(fact.citizen_id),
            "fact_code": fact.fact_code,
            "fact_label": get_fact_label(fact.fact_code),
            "fact_value": fact.fact_value,
            "data_type": fact.data_type,
            "source": fact.source,
            "verified": fact.verified,
            "verification_status": fact.verification_status,
            "created_at": fact.created_at.isoformat() if fact.created_at else None,
            "updated_at": fact.updated_at.isoformat() if fact.updated_at else None,
            "provenance_records": [
                {
                    "provenance_id": str(p.provenance_id),
                    "source_type": p.source_type,
                    "source_reference": p.source_reference,
                    "source_text": p.source_text,
                    "document_id": str(p.document_id) if p.document_id else None,
                    "document_filename": doc_name_map.get(p.document_id),
                    "form_answer_id": str(p.form_answer_id) if p.form_answer_id else None,
                    "verification_status": p.verification_status,
                    "verification_date": p.verification_date.isoformat() if p.verification_date else None,
                    "previous_value": p.previous_value,
                    "new_value": p.new_value,
                    "action_performed": p.action_performed,
                    "acting_user_id": str(p.acting_user_id) if p.acting_user_id else None,
                    "reason": p.reason,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                }
                for p in sorted_prov
            ],
        }

    # --------------------------------------------------------------------------
    # Admin Verification Readiness (Phase 5 prep)
    # --------------------------------------------------------------------------

    async def admin_verify_fact(
        self,
        fact_id: uuid.UUID,
        admin_user_id: uuid.UUID,
        approved_value: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> ProfileFact:
        """
        Approve/verify a fact (ready for Phase 5 verification workflow).
        Updates fact_value if approved_value is provided, sets verified=True,
        verification_status='VERIFIED', and records an immutable audit record.
        """
        q = (
            select(ProfileFact)
            .where(ProfileFact.fact_id == fact_id)
            .options(selectinload(ProfileFact.provenance_records))
        )
        res = await self.db.execute(q)
        fact = res.scalar_one_or_none()
        if not fact:
            raise ValueError(f"Profile fact {fact_id} not found")

        prev_val = fact.fact_value
        if approved_value is not None:
            fact.fact_value = approved_value

        fact.verified = True
        fact.verification_status = "VERIFIED"
        fact.source = "ADMIN_VERIFIED"

        now = datetime.now(timezone.utc)
        prov = ProfileFactProvenance(
            fact_id=fact.fact_id,
            source_type="ADMIN_VERIFIED",
            source_reference="ADMIN_REVIEW",
            verification_status="VERIFIED",
            verification_date=now,
            previous_value=prev_val,
            new_value=fact.fact_value,
            action_performed="ADMIN_VERIFIED",
            acting_user_id=admin_user_id,
            reason=reason or "Admin verified fact value",
        )
        self.db.add(prov)
        await self.db.commit()

        try:
            await cache.delete(citizen_facts_key(fact.citizen_id))
            await invalidate_recommendations_for_citizen(fact.citizen_id)
        except Exception:
            pass

        return fact

    # ------------------------------------------------------------------
    # Read-Only Prefill Aggregator for Profiles & Dynamic Forms
    # ------------------------------------------------------------------

    _DEVANAGARI_GEO_MAP: dict[str, str] = {
        "महाराष्ट्र": "Maharashtra",
        "नागपूर": "Nagpur",
        "पुणे": "Pune",
        "मुंबई": "Mumbai City",
        "ठाणे": "Thane",
        "नाशिक": "Nashik",
        "औरंगाबाद": "Aurangabad (Chhatrapati Sambhaji Nagar)",
        "छत्रपती संभाजीनगर": "Aurangabad (Chhatrapati Sambhaji Nagar)",
        "कोल्हापूर": "Kolhapur",
        "सातारा": "Satara",
        "सांगली": "Sangli",
        "सोलापूर": "Solapur",
        "अमरावती": "Amravati",
        "अकोला": "Akola",
        "वर्धा": "Wardha",
        "चंद्रपूर": "Chandrapur",
        "गोंदिया": "Gondia",
        "भंडारा": "Bhandara",
        "जळगाव": "Jalgaon",
        "लातूर": "Latur",
        "नांदेड": "Nanded",
        "कामठी": "Kamptee",
        "भोपाल": "Bhopal",
        "हुजूर": "Huzur",
        "मध्य प्रदेश": "Madhya Pradesh",
        "दिल्ली": "Delhi",
        "कर्नाटक": "Karnataka",
        "गुजरात": "Gujarat",
    }

    @classmethod
    def _has_latin(cls, text: str) -> bool:
        return bool(re.search(r"[A-Za-z]", text or ""))

    @classmethod
    def _normalize_geo(cls, value: Optional[str]) -> Optional[str]:
        if not value or not isinstance(value, str):
            return None
        cleaned = re.sub(r"\s+", " ", value).strip(" ,.-")
        if not cleaned:
            return None
        if cleaned in cls._DEVANAGARI_GEO_MAP:
            return cls._DEVANAGARI_GEO_MAP[cleaned]
        if cls._has_latin(cleaned):
            # Map common district/state uppercase OCR variants
            upper = cleaned.upper()
            alias_map = {
                "MUMBAI": "Mumbai City",
                "AURANGABAD": "Aurangabad (Chhatrapati Sambhaji Nagar)",
                "CHHATRAPATI SAMBHAJINAGAR": "Aurangabad (Chhatrapati Sambhaji Nagar)",
            }
            if upper in alias_map:
                return alias_map[upper]
            return cleaned.title() if cleaned.isupper() else cleaned
        return cleaned

    @classmethod
    def _doc_priority(cls, doc: CitizenDocument) -> int:
        dt = ((doc.detected_type or "") + " " + (doc.requirement_type or "")).upper()
        if "AADHAAR" in dt or "IDENTITY" in dt:
            return 1
        if "DOMICILE" in dt or "ADDRESS" in dt:
            return 2
        if "BIRTH" in dt or "AGE" in dt:
            return 3
        if "PAN" in dt or "VOTER" in dt:
            return 4
        if "CASTE" in dt:
            return 5
        if "PREVIOUS_MARKSHEET" in dt or ("MARKSHEET" in dt and "10" not in dt and "12" not in dt):
            return 6
        if "10TH" in dt:
            return 7
        if "12TH" in dt:
            return 8
        if "BANK" in dt or "PASSBOOK" in dt:
            return 9
        if "INCOME" in dt:
            return 10
        return 11

    @classmethod
    def _map_degree_code(cls, course_text: str) -> Optional[str]:
        c = course_text.upper()
        if any(k in c for k in ("B.TECH", "BTECH", "B.E", "BACHELOR OF TECHNOLOGY", "BACHELOR OF ENGINEERING")):
            return "B_TECH_BE"
        if "B.SC" in c or "BACHELOR OF SCIENCE" in c:
            return "B_SC"
        if "B.COM" in c or "BACHELOR OF COMMERCE" in c:
            return "B_COM"
        if "B.A." in c or c == "B.A" or "BACHELOR OF ARTS" in c:
            return "B_A"
        if "BCA" in c or "COMPUTER APPLICATION" in c:
            return "BCA"
        if "BBA" in c or "BMS" in c:
            return "BBA_BMS"
        if "MBBS" in c or "BDS" in c:
            return "MBBS_BDS"
        if "B.PHARM" in c:
            return "B_PHARM"
        if "B.ARCH" in c:
            return "B_ARCH"
        if "LLB" in c or "LL.B" in c:
            return "LLB"
        if any(k in c for k in ("M.TECH", "MTECH", "M.E", "MASTER OF TECHNOLOGY")):
            return "M_TECH_ME"
        if "M.SC" in c:
            return "M_SC"
        if "M.COM" in c:
            return "M_COM"
        if "MCA" in c:
            return "MCA"
        if "MBA" in c or "MMS" in c:
            return "MBA"
        if "BACHELOR" in c:
            return "OTHER_UG"
        if "MASTER" in c:
            return "OTHER_PG"
        return None

    @classmethod
    def _map_current_year_enum_and_num(cls, yos_text: Optional[str]) -> tuple[Optional[str], Optional[int]]:
        if not yos_text:
            return None, None
        low = str(yos_text).lower()
        mapping = [
            (("first", "fy", "1st", "sem 1", "sem 2", "semester 1", "semester 2"), ("FIRST_YEAR", 1)),
            (("second", "sy", "2nd", "sem 3", "sem 4", "semester 3", "semester 4"), ("SECOND_YEAR", 2)),
            (("third", "ty", "3rd", "sem 5", "sem 6", "semester 5", "semester 6"), ("THIRD_YEAR", 3)),
            (("fourth", "be", "final", "4th", "sem 7", "sem 8", "semester 7", "semester 8"), ("FOURTH_YEAR", 4)),
            (("fifth", "5th"), ("FIFTH_YEAR", 5)),
        ]
        for keys, val in mapping:
            if any(k in low for k in keys):
                return val
        m = re.search(r"\b([1-5])\b", low)
        if m:
            idx = int(m.group(1))
            names = {1: "FIRST_YEAR", 2: "SECOND_YEAR", 3: "THIRD_YEAR", 4: "FOURTH_YEAR", 5: "FIFTH_YEAR"}
            return names[idx], idx
        return None, None

    async def build_extracted_prefill(self, citizen_id: uuid.UUID) -> dict[str, Any]:
        """
        Read-only aggregation of structured data from all valid/extracted citizen documents.
        Produces normalized dictionaries for:
          - `profile`: Citizen profile UI fields (ProfilePage.jsx)
          - `form_fields`: Canonical dynamic form fields / question codes (CheckEligibilityPage.jsx)
          - `education_records`: Structured qualification suggestions from marksheets
          - `sources`: Contributing uploaded documents
        """
        q = (
            select(CitizenDocument)
            .where(CitizenDocument.citizen_id == citizen_id)
            .order_by(CitizenDocument.extracted_at.desc().nulls_last(), CitizenDocument.uploaded_at.desc())
        )
        res = await self.db.execute(q)
        all_docs = [
            d for d in res.scalars().all()
            if (d.validation_status or "").upper() not in ("INVALID", "REJECTED")
        ]

        docs_with_data = [
            d for d in all_docs
            if d.extracted_data and isinstance(d.extracted_data, dict)
        ]
        prioritized = sorted(docs_with_data, key=self._doc_priority)

        profile: dict[str, Any] = {}
        form_fields: dict[str, Any] = {}
        education_records: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []

        # Helper to pick first usable value preferring Latin script for dropdown/profile selects
        def pick_best(keys: tuple[str, ...], *, exclude_income: bool = False, prefer_latin: bool = True) -> Any:
            fallback = None
            for doc in prioritized:
                dt = ((doc.detected_type or "") + " " + (doc.requirement_type or "")).upper()
                if exclude_income and "INCOME" in dt:
                    continue
                data = doc.extracted_data or {}
                for k in keys:
                    v = data.get(k)
                    if v is None or v == "" or str(v).lower() in ("none", "null"):
                        continue
                    if isinstance(v, str) and prefer_latin:
                        if self._has_latin(v):
                            return v
                        if fallback is None:
                            fallback = v
                    else:
                        return v
            return fallback

        # 1. Identity & Personal Info (never copy Income Certificate's parent name into citizen full_name)
        name_val = pick_best(("full_name", "student_name", "resident_name", "account_holder_name", "owner_name"), exclude_income=True)
        if name_val and isinstance(name_val, str):
            clean_name = re.sub(r"\s+", " ", name_val).strip()
            profile["full_name"] = clean_name.title() if clean_name.isupper() else clean_name

        dob_val = pick_best(("date_of_birth",))
        if dob_val:
            norm_dob = DocumentExtractionService.normalize_date(str(dob_val))
            if norm_dob:
                profile["date_of_birth"] = norm_dob

        gender_val = pick_best(("gender",))
        if gender_val and isinstance(gender_val, str):
            gu = gender_val.strip().upper()
            if gu in ("MALE", "M"):
                profile["gender"] = "MALE"
            elif gu in ("FEMALE", "F"):
                profile["gender"] = "FEMALE"
            elif gu in ("OTHER", "TRANSGENDER"):
                profile["gender"] = "OTHER"

        # 2. Financial / Income / Poverty / Land
        income_val = pick_best(("annual_income",))
        if income_val is not None:
            try:
                num_inc = float(re.sub(r"[^\d.]", "", str(income_val)))
                if num_inc >= 0:
                    val_int_or_float = int(num_inc) if num_inc.is_integer() else num_inc
                    profile["annual_income"] = val_int_or_float
                    form_fields["annual_income"] = val_int_or_float
                    form_fields["financial.annual_income"] = val_int_or_float
            except Exception:
                pass

        pov_val = pick_best(("poverty_category",))
        if pov_val and isinstance(pov_val, str):
            pu = pov_val.strip().upper()
            if pu in ("APL", "BPL", "AAY", "EWS"):
                profile["poverty_category"] = pu
                profile["is_bpl_card_holder"] = pu in ("BPL", "AAY")
                form_pov = pu if pu != "EWS" else "NONE"
                form_fields["poverty_category"] = form_pov
                form_fields["financial.poverty_category"] = form_pov
                form_fields["is_bpl_card_holder"] = pu in ("BPL", "AAY")
                form_fields["financial.is_bpl_card_holder"] = pu in ("BPL", "AAY")

        fam_size = pick_best(("family_members_count",))
        if fam_size is not None:
            try:
                fs = int(fam_size)
                if fs > 0:
                    profile["family_size"] = fs
                    form_fields["family_size"] = fs
                    form_fields["family.family_size"] = fs
            except Exception:
                pass

        land_val = pick_best(("land_holding_size",))
        if land_val is not None:
            try:
                lf = float(land_val)
                profile["land_holding_size"] = lf
                form_fields["land_holding_size"] = lf
                form_fields["total_land_area"] = lf
                form_fields["agriculture.land_holding_size"] = lf
                form_fields["agriculture.total_land_area"] = lf
                form_fields["farmer_status"] = "YES"
                form_fields["agriculture.farmer_status"] = "YES"
                profile.setdefault("citizen_type", "FARMER")
            except Exception:
                pass

        # 3. Social Category & Disability
        cat_val = pick_best(("social_category",))
        if cat_val and isinstance(cat_val, str):
            cu = cat_val.strip().upper()
            profile["social_category"] = "OPEN" if cu in ("GENERAL", "GEN", "OPEN") else cu
            form_cat = "GEN" if cu in ("GENERAL", "GEN", "OPEN", "EWS") else cu
            form_fields["social_category"] = form_cat
            form_fields["demographic.social_category"] = form_cat

        dis_pct = pick_best(("disability_percentage",))
        dis_status_raw = pick_best(("disability_status",))
        dis_type_raw = pick_best(("disability_type",))
        udid_raw = pick_best(("udid_number",))
        if dis_pct is not None or dis_status_raw or udid_raw:
            pct_num = None
            if dis_pct is not None:
                try:
                    pct_num = float(dis_pct)
                    profile["disability_percentage"] = int(pct_num) if pct_num.is_integer() else pct_num
                    form_fields["disability_percentage"] = profile["disability_percentage"]
                    form_fields["disability.disability_percentage"] = profile["disability_percentage"]
                except Exception:
                    pass
            if pct_num is not None:
                profile["disability_status"] = "PWD_40_PLUS" if pct_num >= 40 else "PWD_UNDER_40"
            elif dis_status_raw:
                su = str(dis_status_raw).upper()
                profile["disability_status"] = "PWD_40_PLUS" if "40" in su or "YES" in su or "BENCHMARK" in su else "PWD_UNDER_40"
            form_fields["has_disability"] = "YES"
            form_fields["disability.disability_status"] = "YES"
            form_fields["has_disability_certificate"] = True
            form_fields["disability.certificate_available"] = True
        if udid_raw:
            profile["udid_number"] = str(udid_raw).strip()
        if dis_type_raw:
            dt_u = str(dis_type_raw).upper()
            if "ORTHO" in dt_u or "LOCOMOTOR" in dt_u:
                profile["disability_type"] = "ORTHOPEDIC"
                form_fields["disability_type"] = "PHYSICAL"
            elif "VISUAL" in dt_u or "BLIND" in dt_u:
                profile["disability_type"] = "VISUAL"
                form_fields["disability_type"] = "VISUAL"
            elif "HEARING" in dt_u or "DEAF" in dt_u:
                profile["disability_type"] = "HEARING"
                form_fields["disability_type"] = "HEARING"
            else:
                profile["disability_type"] = "OTHER"
                form_fields["disability_type"] = "OTHER"

        # 4. Location / Address
        raw_state = pick_best(("state",))
        norm_state = self._normalize_geo(raw_state)
        if norm_state:
            profile["state"] = norm_state
            form_fields["state"] = norm_state
            form_fields["location.state"] = norm_state

        raw_dist = pick_best(("district",))
        norm_dist = self._normalize_geo(raw_dist)
        if norm_dist:
            profile["district"] = norm_dist
            form_fields["district"] = norm_dist
            form_fields["location.district"] = norm_dist

        raw_village = pick_best(("village", "taluka"))
        norm_village = self._normalize_geo(raw_village)
        if norm_village:
            profile["village_city"] = norm_village
            form_fields["village_city"] = norm_village
            form_fields["location.village_city"] = norm_village

        raw_addr = pick_best(("address",))
        if raw_addr and isinstance(raw_addr, str) and len(raw_addr.strip()) >= 5:
            clean_addr = re.sub(r"\s+", " ", raw_addr).strip()
            profile["address_line_1"] = clean_addr
            form_fields["address_line_1"] = clean_addr
            form_fields["location.address_line_1"] = clean_addr

        raw_pin = pick_best(("pincode",))
        if raw_pin:
            pm = re.search(r"\b(\d{6})\b", str(raw_pin))
            if pm:
                profile["pincode"] = pm.group(1)
                form_fields["pincode"] = pm.group(1)
                form_fields["location.pincode"] = pm.group(1)

        # 5. Bank Account Summary
        for bk in ("bank_name", "branch_name", "account_number", "ifsc_code", "micr_code", "cif_number"):
            bval = pick_best((bk,))
            if bval:
                profile[bk] = str(bval).strip()

        # 6. Academic Records & Education Prefill (10th, 12th, College/FY, Bonafide)
        highest_rank = 0
        highest_form_edu = None
        latest_inst = None
        latest_course = None
        latest_pct = None
        latest_yos_num = None
        latest_acad_year = None
        is_currently_studying = False
        seen_edu_levels: set[str] = set()

        for doc in docs_with_data:
            dt_str = ((doc.detected_type or "") + " " + (doc.requirement_type or "")).upper()
            if not any(kw in dt_str for kw in ("MARKSHEET", "BONAFIDE")):
                continue
            d = doc.extracted_data or {}
            inst = d.get("institution_name") or d.get("school_name")
            course = d.get("course") or ""
            yr = d.get("examination_year") or d.get("academic_year")
            pct = d.get("percentage")
            cgpa = d.get("cgpa")
            roll = d.get("roll_number")
            cert = d.get("certificate_number")
            yos = d.get("year_of_study")

            if "10TH" in dt_str or "SECONDARY SCHOOL EXAMINATION" in (d.get("examination_name") or "").upper():
                lvl = "10TH_SSC"
                rank = 2
                form_lvl = "SECONDARY"
                curr = False
            elif "12TH" in dt_str or "HIGHER SECONDARY" in (d.get("examination_name") or "").upper():
                lvl = "12TH_HSC"
                rank = 3
                form_lvl = "HIGHER_SECONDARY"
                curr = False
            else:
                cu = course.upper()
                if any(k in cu for k in ("M.TECH", "M.SC", "M.COM", "M.A", "MBA", "MCA", "MASTER", "POSTGRADUATE")):
                    lvl = "POSTGRADUATE"
                    rank = 5
                    form_lvl = "POST_GRADUATE"
                elif "DIPLOMA" in cu:
                    lvl = "DIPLOMA"
                    rank = 3
                    form_lvl = "HIGHER_SECONDARY"
                else:
                    lvl = "UNDERGRADUATE"
                    rank = 4
                    form_lvl = "GRADUATE"
                curr = True
                is_currently_studying = True

            if lvl not in seen_edu_levels:
                seen_edu_levels.add(lvl)
                details: dict[str, Any] = {
                    "institute": inst or "",
                    "result_status": "PASSED" if (d.get("overall_result") or "").upper() == "PASS" else ("PURSUING" if curr else "PASSED"),
                    "is_current": curr,
                }
                if roll:
                    details["seat_number"] = str(roll)
                if cert:
                    details["certificate_number"] = str(cert)
                if lvl in ("10TH_SSC", "12TH_HSC"):
                    inst_up = (inst or "").upper() + " " + (d.get("examination_name") or "").upper()
                    if "CENTRAL BOARD" in inst_up or "CBSE" in inst_up:
                        details["board"] = "CBSE"
                    elif any(k in inst_up for k in ("NAGPUR DIVISIONAL", "PUNE", "MAHARASHTRA", "HIGHER SECONDARY")):
                        details["board"] = "MAHARASHTRA_STATE_BOARD"
                    details["evaluation_type"] = "PERCENTAGE"
                else:
                    deg = self._map_degree_code(course)
                    if deg:
                        details["degree"] = deg
                    cy_enum, cy_num = self._map_current_year_enum_and_num(yos)
                    if cy_enum:
                        details["current_year"] = cy_enum
                    if cgpa is not None:
                        details["cgpa"] = float(cgpa)
                        details["cgpa_scale"] = 10
                        details["evaluation_type"] = "CGPA"
                    else:
                        details["evaluation_type"] = "PERCENTAGE"

                education_records.append({
                    "level": lvl,
                    "is_current": curr,
                    "passing_year": int(yr) if yr and not curr else None,
                    "percentage": float(pct) if pct is not None else None,
                    "details": details,
                    "source_filename": doc.original_filename,
                })

            if rank > highest_rank:
                highest_rank = rank
                highest_form_edu = form_lvl
                latest_inst = inst or latest_inst
                latest_course = course or latest_course
                _, cy_num = self._map_current_year_enum_and_num(yos)
                latest_yos_num = cy_num or latest_yos_num
                if yr:
                    latest_acad_year = str(yr)
            if pct is not None and (latest_pct is None or rank >= highest_rank):
                latest_pct = float(pct)

        if highest_form_edu:
            profile["education_level"] = highest_form_edu
            form_fields["education_level"] = highest_form_edu
            form_fields["demographic.education_level"] = highest_form_edu
            form_fields["education.education_level"] = highest_form_edu
        if is_currently_studying:
            profile.setdefault("citizen_type", "STUDENT")
            form_fields["currently_studying"] = True
            form_fields["education.currently_studying"] = True
        if latest_inst:
            form_fields["institution_name"] = latest_inst
            form_fields["education.institution_name"] = latest_inst
        if latest_course:
            form_fields["course_name"] = latest_course
            form_fields["education.course_name"] = latest_course
        if latest_yos_num is not None:
            form_fields["year_of_study"] = latest_yos_num
            form_fields["education.year_of_study"] = latest_yos_num
        if latest_acad_year:
            form_fields["academic_year"] = latest_acad_year
            form_fields["education.academic_year"] = latest_acad_year
        if latest_pct is not None:
            form_fields["marks_percentage"] = latest_pct
            form_fields["education.marks_percentage"] = latest_pct

        # 7. Document availability flags from uploaded documents
        doc_flag_rules = {
            "has_aadhaar": ("AADHAAR", "IDENTITY"),
            "has_ration_card": ("RATION", "BPL"),
            "has_income_certificate": ("INCOME",),
            "has_domicile_certificate": ("DOMICILE", "ADDRESS"),
            "has_bonafide_certificate": ("BONAFIDE",),
            "has_marksheet": ("MARKSHEET", "10TH", "12TH"),
            "has_land_records": ("LAND", "7/12", "SATBARA", "FARMER"),
            "has_bank_account": ("BANK", "PASSBOOK"),
            "has_caste_certificate": ("CASTE",),
            "has_disability_certificate": ("DISABILITY", "UDID"),
            "has_udyam_registration": ("UDYAM", "MSME"),
        }
        for flag_key, kws in doc_flag_rules.items():
            matched = any(
                any(kw in ((d.detected_type or "") + " " + (d.requirement_type or "")).upper() for kw in kws)
                for d in all_docs
            )
            if matched:
                form_fields[flag_key] = True
                form_fields[f"document.{flag_key}"] = True

        # Sources summary
        for doc in docs_with_data:
            sources.append({
                "document_id": str(doc.document_id),
                "original_filename": doc.original_filename,
                "requirement_type": doc.requirement_type,
                "detected_type": doc.detected_type,
            })

        return {
            "profile": profile,
            "form_fields": form_fields,
            "education_records": education_records,
            "sources": sources,
        }


    async def admin_reject_fact(
        self,
        fact_id: uuid.UUID,
        admin_user_id: uuid.UUID,
        reason: Optional[str] = None,
    ) -> ProfileFact:
        """
        Reject a candidate fact (ready for Phase 5 verification workflow).
        Marks verification_status='REJECTED' without deleting historical records.
        """
        q = (
            select(ProfileFact)
            .where(ProfileFact.fact_id == fact_id)
            .options(selectinload(ProfileFact.provenance_records))
        )
        res = await self.db.execute(q)
        fact = res.scalar_one_or_none()
        if not fact:
            raise ValueError(f"Profile fact {fact_id} not found")

        fact.verified = False
        fact.verification_status = "REJECTED"

        now = datetime.now(timezone.utc)
        prov = ProfileFactProvenance(
            fact_id=fact.fact_id,
            source_type="ADMIN_VERIFIED",
            source_reference="ADMIN_REVIEW",
            verification_status="REJECTED",
            verification_date=now,
            previous_value=fact.fact_value,
            new_value=fact.fact_value,
            action_performed="ADMIN_REJECTED",
            acting_user_id=admin_user_id,
            reason=reason or "Admin rejected candidate fact",
        )
        self.db.add(prov)
        await self.db.commit()

        try:
            await cache.delete(citizen_facts_key(fact.citizen_id))
            await invalidate_recommendations_for_citizen(fact.citizen_id)
        except Exception:
            pass

        return fact


