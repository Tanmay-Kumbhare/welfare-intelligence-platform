"""
Profile synchronization service.

Closes the loop the form pipeline leaves open: the citizen profile
(tbl_citizen_master + demographic/financial/location singletons) can be
edited directly (ProfilePage → PUT /citizens/{id}), but the profile-fact
layer (tbl_profile_fact) that the eligibility engine actually reads was
only ever written by normalizing a COMPLETED submission. Without this
service a direct profile edit is invisible to the engine until the user
re-submits the whole form.

Two operations, one authority:

    sync_facts_from_profile(citizen_id)
        Re-derive every fact that has a canonical column in the citizen's
        profile tables. Uses the SAME registry (profile_mapping.REGISTRY)
        and the SAME ProfileRepository as submission normalization — no
        new tables, no duplicate mapping logic, no changes to the
        eligibility engine or normalization service.

        Execution is fully batched for remote databases: one SELECT for
        all open facts, in-memory compare/mutate, one bulk INSERT for new
        facts, one SELECT + one bulk INSERT for provenance, one SELECT +
        at most one INSERT for derivations — a handful of round trips
        instead of 2-3 per fact.

    compute_prefill(citizen_id, questions)
        For each form question with a profile_field, return the value
        stored in the citizen's profile so the welfare form can prefill
        instead of re-asking. Read-only.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.citizen import CitizenMaster
from app.models.profile_fact import ProfileFact, ProfileFactProvenance
from app.repositories.profile_repository import ProfileRepository, SINGLETON_DOMAINS
from app.services.profile_mapping import (
    DERIVATION_RULES,
    ProfileField,
    canonical_fact_value,
    resolve_profile_field,
)

# Sources authoritative enough to overwrite an existing VERIFIED fact —
# same policy as normalization. A citizen's own profile edit is treated as
# self-reported (USER_INPUT); it does NOT override an admin/government
# verified fact.
_VERIFIED_SOURCES = ("ADMIN_VERIFIED", "GOVERNMENT_API", "EXTERNAL_VERIFICATION")

# Registry keys mapped onto the citizen-master identity row (no singleton
# profile row). Values are read from CitizenMaster columns.
_IDENTITY_KEYS = {
    "citizen.full_name": lambda c: c.full_name,
    "citizen.date_of_birth": lambda c: c.date_of_birth,
    "citizen.gender": lambda c: c.gender,
    "citizen.mobile_number": lambda c: c.mobile_number,
    "citizen.email_id": lambda c: c.email_id,
    "citizen.citizen_type": lambda c: c.citizen_type,
    "demographic.date_of_birth": lambda c: c.date_of_birth,
    "demographic.gender": lambda c: c.gender,
}

# profile_field registry keys for the identity answers the form never asks
# (set once at registration; prefill may mirror them for display-only use,
# fact sync never rewrites the identity columns themselves).
_PREFILL_IDENTITY_BARE = {
    "full_name": lambda c: c.full_name,
    "date_of_birth": lambda c: c.date_of_birth.isoformat() if c.date_of_birth else None,
    "gender": lambda c: c.gender,
    "mobile_number": lambda c: c.mobile_number,
    "email_id": lambda c: c.email_id,
    "citizen_type": lambda c: c.citizen_type,
}


class ProfileSyncService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.profiles = ProfileRepository(db)

    # ------------------------------------------------------------------
    # Fact re-sync (write path)
    # ------------------------------------------------------------------

    async def sync_facts_from_profile(self, citizen_id: uuid.UUID) -> dict[str, Any]:
        """
        Re-derive profile facts from the citizen's profile tables.

        Only fact_codes whose registry entry has a canonical `column` are
        synced — exactly the values a direct profile edit can change. Facts
        without a column (document possession flags, asset booleans, …) are
        not derivable from the profile tables and are left untouched: they
        remain submission-sourced until a new submission or an admin
        verifies them.

        Returns a small summary dict for the API response.
        """
        citizen = await self._load_citizen_full(citizen_id)
        if citizen is None:
            return {"citizen_id": str(citizen_id), "facts_updated": [], "skipped_verified": []}

        summary: dict[str, Any] = {"facts_updated": [], "skipped_verified": []}
        source = "USER_INPUT"  # self-reported profile edit

        syncable = list(_iter_syncable_entries())
        fact_codes = {entry.fact_code for _, entry in syncable if entry.fact_code}

        # ONE batched SELECT for every open fact this run may touch.
        open_facts: dict[str, ProfileFact] = {}
        if fact_codes:
            open_facts = await self.profiles.get_open_facts(citizen_id, list(fact_codes))

        # Rows to bulk-insert at the end of the derive phase (one flush),
        # indexed by fact_code so later phases can dedup against them.
        new_fact_rows: list[dict[str, Any]] = []
        pending_by_code: dict[str, dict[str, Any]] = {}
        existing_edit_facts: dict[str, ProfileFact] = {}  # fact_code -> mutated open fact
        phase1_new_codes: list[str] = []  # phase-1 created codes → get PROFILE_EDIT provenance

        def _note_updated(code: str) -> None:
            if code not in summary["facts_updated"]:
                summary["facts_updated"].append(code)

        def _note_skipped(code: str) -> None:
            if code not in summary["skipped_verified"]:
                summary["skipped_verified"].append(code)

        # ----------------------------------------------------------------
        # Phase 1 — canonical column facts (identity + singleton profiles)
        # ----------------------------------------------------------------
        for key, entry in syncable:
            fact_code = entry.fact_code
            if fact_code is None:
                continue

            value = self._read_value(citizen, key, entry)
            serialized = canonical_fact_value(entry.data_type, value)

            existing = open_facts.get(fact_code)
            if existing is None:
                if serialized is None:
                    continue  # nothing to create from an empty profile field
                new_fact_rows.append(
                    {
                        "citizen_id": citizen_id,
                        "fact_code": fact_code,
                        "fact_value": serialized,
                        "data_type": entry.data_type,
                        "source": source,
                        "verified": False,
                    }
                )
                pending_by_code[fact_code] = new_fact_rows[-1]
                _note_updated(fact_code)
                phase1_new_codes.append(fact_code)
                continue

            if existing.verified and source not in _VERIFIED_SOURCES:
                _note_skipped(fact_code)
                continue

            if existing.fact_value != serialized:
                if serialized is None:
                    # Profile field was cleared; keep the last known value
                    # rather than wiping a fact the engine may rely on.
                    continue
                existing.fact_value = serialized
                existing.data_type = entry.data_type
                existing.source = source
                _note_updated(fact_code)
                existing_edit_facts[fact_code] = existing

        # ----------------------------------------------------------------
        # Phase 2 — repeatable education facts (batched lookup/compare)
        # ----------------------------------------------------------------
        await self._sync_education_facts(citizen, summary, new_fact_rows, pending_by_code)

        # ----------------------------------------------------------------
        # Phase 3 — one bulk INSERT for every new fact row
        # ----------------------------------------------------------------
        created_facts = await self.profiles.create_facts(new_fact_rows)
        created_by_code = {fact.fact_code: fact for fact in created_facts}
        new_fact_rows.clear()  # derivations append to a fresh list below

        # ----------------------------------------------------------------
        # Phase 4 — provenance, batched (single SELECT + single INSERT)
        # ----------------------------------------------------------------
        # Facts touched in phase 1 (created or value-mutated) get the same
        # PROFILE_EDIT provenance rows the per-fact path used to add —
        # deduplicated on the reference so repeated edits never stack
        # duplicates.
        # Only phase-1 codes get provenance (education facts never had
        # PROFILE_EDIT provenance in the original per-fact path).
        prov_codes = sorted(
            [code for code in phase1_new_codes if code in created_by_code]
            + list(existing_edit_facts)
        )
        provenance_rows: list[dict[str, Any]] = []

        if prov_codes:
            refs = [f"PROFILE_EDIT:{code}" for code in prov_codes]
            # Lookup only existing-fact provenance: brand-new facts cannot
            # have a PROFILE_EDIT row yet.
            existing_ids = [existing_edit_facts[code].fact_id for code in existing_edit_facts]
            known = await self.profiles.get_provenance_by_references(existing_ids, refs)

            for code in prov_codes:
                fact = existing_edit_facts.get(code) or created_by_code.get(code)  # phase-1 created fact
                if fact is None:
                    continue
                reference = f"PROFILE_EDIT:{code}"
                if (fact.fact_id, reference) in known:
                    continue
                provenance_rows.append(
                    {
                        "fact_id": fact.fact_id,
                        "source_type": "USER_INPUT",
                        "source_reference": reference,
                        "source_text": f"{code} updated from a direct citizen profile edit",
                        "form_answer_id": None,
                        "verification_status": "PENDING",
                    }
                )
            if provenance_rows:
                await self.profiles.add_provenances(provenance_rows)

        # ----------------------------------------------------------------
        # Phase 5 — derivations, batched (single SELECT + at most one INSERT)
        # ----------------------------------------------------------------
        facts_by_code: dict[str, ProfileFact] = dict(open_facts)
        facts_by_code.update(created_by_code)
        derived_rows: list[dict[str, Any]] = []
        await self._rerun_derivations(citizen_id, summary, facts_by_code, derived_rows)
        if derived_rows:
            # Derivation rows receive their single bulk INSERT here.
            created_derived = await self.profiles.create_facts(derived_rows)
            facts_by_code.update({f.fact_code: f for f in created_derived})

        await self.db.flush()
        summary["facts_updated"] = sorted(set(summary["facts_updated"]))
        summary["skipped_verified"] = sorted(set(summary["skipped_verified"]))
        return summary

    async def _sync_education_facts(
        self,
        citizen: CitizenMaster,
        summary: dict[str, Any],
        new_fact_rows: list[dict[str, Any]],
        pending_by_code: dict[str, dict[str, Any]],
    ) -> None:
        """Derive and synchronize facts from repeatable education records.

        Batched: builds the full desired-facts list in memory, then applies
        get-or-update against one pre-loaded slice instead of one SELECT per
        code (see _apply_desired_facts)."""
        records = citizen.education_records or []
        if not records:
            return

        level_weights = {
            "PHD": 70,
            "POSTGRADUATE": 60,
            "UNDERGRADUATE": 50,
            "DIPLOMA": 40,
            "ITI": 30,
            "12TH_HSC": 20,
            "10TH_SSC": 10,
            "OTHER": 5,
        }

        # 1. Determine highest education level
        highest_rec = max(records, key=lambda r: level_weights.get(r.level.upper(), 0))
        highest_level = highest_rec.level.upper()

        desired: list[tuple[str, str, str]] = [
            ("EDUCATION_LEVEL", highest_level, "STRING"),
            ("HIGHEST_EDUCATION_LEVEL", highest_level, "STRING"),
        ]

        # Backward compatibility with demographic_profile
        if citizen.demographic_profile is not None:
            citizen.demographic_profile.education_level = highest_level

        # 2. 10th / SSC percentage
        ssc_rec = next((r for r in records if "10" in r.level.upper() or "SSC" in r.level.upper()), None)
        if ssc_rec and ssc_rec.percentage is not None:
            desired.append(("TENTH_PERCENTAGE", str(float(ssc_rec.percentage)), "DECIMAL"))

        # 3. 12th / HSC percentage
        hsc_rec = next((r for r in records if "12" in r.level.upper() or "HSC" in r.level.upper()), None)
        if hsc_rec and hsc_rec.percentage is not None:
            desired.append(("TWELFTH_PERCENTAGE", str(float(hsc_rec.percentage)), "DECIMAL"))

        # 4. Current education facts
        has_current = any(bool(getattr(r, "is_current", False)) for r in records)
        if has_current:
            desired.append(("CURRENTLY_STUDYING", "TRUE", "BOOLEAN"))

        curr_rec = next((r for r in records if r.is_current), None) or highest_rec
        if curr_rec:
            desired.append(("CURRENT_EDUCATION_LEVEL", curr_rec.level, "STRING"))
            details = curr_rec.details or {}
            degree = details.get("degree") or details.get("course_name") or details.get("course_trade")
            if degree:
                desired.append(("CURRENT_DEGREE", str(degree), "STRING"))
            course = details.get("course") or details.get("course_name") or details.get("course_trade") or degree
            if course:
                desired.append(("COURSE", str(course), "STRING"))
            branch = details.get("branch") or details.get("stream") or details.get("specialization")
            if branch:
                desired.append(("CURRENT_BRANCH", str(branch), "STRING"))
            curr_year = details.get("current_year") or details.get("year_of_study")
            if curr_year:
                desired.append(("CURRENT_YEAR", str(curr_year), "STRING"))
            semester = details.get("current_semester")
            if semester:
                desired.append(("CURRENT_SEMESTER", str(semester), "STRING"))
            if curr_rec.percentage is not None:
                desired.append(("GRADUATION_PERCENTAGE", str(float(curr_rec.percentage)), "DECIMAL"))
            cgpa = details.get("cgpa")
            if cgpa is not None:
                desired.append(("GRADUATION_CGPA", str(cgpa), "DECIMAL"))

        await self._apply_desired_facts(
            citizen.citizen_id, desired, summary, new_fact_rows, pending_by_code, source="USER_INPUT"
        )

    async def _apply_desired_facts(
        self,
        citizen_id: uuid.UUID,
        desired: Sequence[tuple[str, str, str]],
        summary: dict[str, Any],
        new_fact_rows: list[dict[str, Any]],
        pending_by_code: dict[str, dict[str, Any]],
        source: str,
    ) -> None:
        """Get-or-update a batch of facts with ONE SELECT for the whole group.

        New rows are appended to ``new_fact_rows`` for the caller's single
        bulk INSERT; mutations happen in place on loaded instances."""
        codes = [code for code, _, _ in desired]
        open_facts = await self.profiles.get_open_facts(citizen_id, codes)

        for code, value, data_type in desired:
            existing = open_facts.get(code)
            if existing is None:
                pending = pending_by_code.get(code)
                if pending is not None:
                    # Phase 1 already queued this code — update the pending
                    # row in place instead of queueing a duplicate (the
                    # partial unique index on (citizen, code) would reject it).
                    if pending["fact_value"] != value:
                        pending["fact_value"] = value
                        pending["data_type"] = data_type
                        if code not in summary["facts_updated"]:
                            summary["facts_updated"].append(code)
                    continue
                new_fact_rows.append(
                    {
                        "citizen_id": citizen_id,
                        "fact_code": code,
                        "fact_value": value,
                        "data_type": data_type,
                        "source": source,
                        "verified": False,
                    }
                )
                if code not in summary["facts_updated"]:
                    summary["facts_updated"].append(code)
                pending_by_code[code] = new_fact_rows[-1]
            elif existing.fact_value != value and not existing.verified:
                existing.fact_value = value
                existing.data_type = data_type
                if code not in summary["facts_updated"]:
                    summary["facts_updated"].append(code)

    async def _rerun_derivations(
        self,
        citizen_id: uuid.UUID,
        summary: dict[str, Any],
        facts_by_code: dict[str, ProfileFact],
        new_fact_rows: list[dict[str, Any]],
    ) -> None:
        """Re-apply DERIVATION_RULES so chained facts track their sources —
        e.g. DOB changed → AGE and SENIOR_CITIZEN must move with it.

        Reads every source/derived fact from the pre-loaded ``facts_by_code``
        map (no per-rule SELECT); new derived facts are appended to
        ``new_fact_rows`` for the caller's single bulk INSERT."""
        # A fact row needs provenance only once; derivations reference the
        # deterministic rule, and re-runs are deduplicated on the reference.
        needed: set[str] = set()
        for rule in DERIVATION_RULES:
            needed.update(rule.source_facts)
            needed.add(rule.derived_fact)
        missing = needed - set(facts_by_code)
        if missing:
            facts_by_code.update(await self.profiles.get_open_facts(citizen_id, list(missing)))

        derived_rows: list[dict[str, Any]] = []
        for rule in DERIVATION_RULES:
            facts: dict[str, str | None] = {}
            ok = True
            for code in rule.source_facts:
                fact = facts_by_code.get(code)
                if fact is None or not fact.fact_value:
                    ok = False
                    break
                facts[code] = fact.fact_value
            if not ok:
                continue
            try:
                value = rule.compute(facts)
            except (ValueError, KeyError, TypeError):
                continue
            if value is None:
                continue
            serialized = canonical_fact_value(rule.data_type, value)
            existing = facts_by_code.get(rule.derived_fact)
            if existing is None:
                derived_rows.append(
                    {
                        "citizen_id": citizen_id,
                        "fact_code": rule.derived_fact,
                        "fact_value": serialized,
                        "data_type": rule.data_type,
                        "source": "SYSTEM_DERIVED",
                        "verified": False,
                    }
                )
                if rule.derived_fact not in summary["facts_updated"]:
                    summary["facts_updated"].append(rule.derived_fact)
            elif existing.fact_value != serialized and not existing.verified:
                existing.fact_value = serialized
                existing.data_type = rule.data_type
                if rule.derived_fact not in summary["facts_updated"]:
                    summary["facts_updated"].append(rule.derived_fact)
            elif existing.verified:
                if rule.derived_fact not in summary["skipped_verified"]:
                    summary["skipped_verified"].append(rule.derived_fact)

        new_fact_rows.extend(derived_rows)

    async def _load_citizen(self, citizen_id: uuid.UUID) -> CitizenMaster | None:
        """Eager-load the citizen with all three profile singletons — lazy
        loading is illegal inside an AsyncSession (MissingGreenlet), and the
        sync path reads demographic/financial/location attributes directly."""
        return await self._load_citizen_full(citizen_id)

    # ------------------------------------------------------------------
    # Prefill (read path)
    # ------------------------------------------------------------------

    async def compute_prefill(
        self, citizen_id: uuid.UUID, questions: Sequence[Any]
    ) -> dict[str, Any]:
        """
        Map question_code -> value for every question whose profile_field
        resolves to a canonical profile location the citizen's tables hold.

        Values come from the profile singletons and citizen master only —
        the same authority the fact sync writes from. Read-only.
        """
        citizen = await self._load_citizen_full(citizen_id)
        if citizen is None:
            return {"values": {}, "unavailable": []}

        values: dict[str, Any] = {}
        unavailable: list[str] = []
        extracted_codes: list[str] = []

        # Lazy read of extracted document prefill for missing/multi-row/document fields
        from app.services.document_provenance_service import DocumentProvenanceService

        extracted_bundle = await DocumentProvenanceService(self.db).build_extracted_prefill(citizen_id)
        ext_fields: dict[str, Any] = extracted_bundle.get("form_fields") or {}

        # Derive saved education record fallbacks from citizen.education_records
        saved_edu_fields: dict[str, Any] = {}
        edu_recs = list(getattr(citizen, "education_records", None) or [])
        if edu_recs:
            level_rank = {
                "POSTGRADUATE": 5, "PHD": 6, "UNDERGRADUATE": 4,
                "DIPLOMA": 3, "ITI": 3, "12TH_HSC": 2, "10TH_SSC": 1,
            }
            best_edu = max(edu_recs, key=lambda r: level_rank.get((r.level or "").upper(), 0))
            lvl_map = {
                "10TH_SSC": "SECONDARY",
                "12TH_HSC": "HIGHER_SECONDARY",
                "DIPLOMA": "HIGHER_SECONDARY",
                "ITI": "HIGHER_SECONDARY",
                "UNDERGRADUATE": "GRADUATE",
                "POSTGRADUATE": "POST_GRADUATE",
                "PHD": "POST_GRADUATE",
            }
            mapped_lvl = lvl_map.get((best_edu.level or "").upper())
            if mapped_lvl:
                saved_edu_fields["education_level"] = mapped_lvl
            if best_edu.is_current:
                saved_edu_fields["currently_studying"] = True
            det = best_edu.details or {}
            if det.get("institute"):
                saved_edu_fields["institution_name"] = det["institute"]
            if det.get("degree") or det.get("stream"):
                saved_edu_fields["course_name"] = det.get("degree") or det.get("stream")
            if best_edu.percentage is not None:
                saved_edu_fields["marks_percentage"] = float(best_edu.percentage)

        for question in questions:
            profile_field = getattr(question, "profile_field", None)
            if not profile_field:
                continue
            entry = resolve_profile_field(profile_field)
            if entry is None:
                continue

            # Identity fields live on the citizen master row.
            identity_value = self._identity_value(citizen, profile_field)
            if identity_value is not None:
                values[question.question_code] = identity_value
                continue

            found_val: Any = None
            from_extracted = False

            if entry.column is not None and entry.domain in SINGLETON_DOMAINS:
                row = getattr(citizen, f"{entry.domain}_profile", None)
                if row is not None:
                    raw = getattr(row, entry.column)
                    if raw is not None:
                        found_val = self._serialize(raw)
                        # Normalize citizen demographic.social_category "OPEN" -> form code "GEN"
                        if entry.column == "social_category" and str(found_val).upper() in ("OPEN", "GENERAL"):
                            found_val = "GEN"

            if found_val is None:
                norm_pf = profile_field.strip().lower()
                # Check saved education records first, then extracted document prefill
                for candidate_key in (
                    norm_pf,
                    entry.column or "",
                    (entry.fact_code or "").lower(),
                ):
                    if candidate_key and candidate_key in saved_edu_fields:
                        found_val = saved_edu_fields[candidate_key]
                        break
                if found_val is None:
                    for candidate_key in (
                        norm_pf,
                        f"{entry.domain}.{entry.column}" if entry.column else "",
                        entry.column or "",
                        (entry.fact_code or "").lower(),
                    ):
                        if candidate_key and candidate_key in ext_fields:
                            found_val = ext_fields[candidate_key]
                            from_extracted = True
                            break

            if found_val is None:
                unavailable.append(question.question_code)
                continue

            values[question.question_code] = self._serialize(found_val)
            if from_extracted:
                extracted_codes.append(question.question_code)

        return {
            "values": values,
            "unavailable": unavailable,
            "extracted_prefilled_codes": extracted_codes,
            "sources": extracted_bundle.get("sources", []),
        }

    def _identity_value(self, citizen: CitizenMaster, profile_field: str) -> Any:
        # Bare names for identity (the form never asks these; prefill only
        # mirrors them when a legacy question still exists).
        for bare, getter in _PREFILL_IDENTITY_BARE.items():
            if profile_field == bare or profile_field in (
                f"citizen.{bare}",
                f"demographic.{bare}" if bare != "date_of_birth" else "demographic.date_of_birth",
            ):
                value = getter(citizen)
                if value is not None:
                    return self._serialize(value)
        return None

    async def _load_citizen_full(self, citizen_id: uuid.UUID) -> CitizenMaster | None:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        result = await self.db.execute(
            select(CitizenMaster)
            .options(
                selectinload(CitizenMaster.demographic_profile),
                selectinload(CitizenMaster.financial_profile),
                selectinload(CitizenMaster.location_profile),
                selectinload(CitizenMaster.education_records),
            )
            .where(CitizenMaster.citizen_id == citizen_id)
        )
        return result.scalar_one_or_none()

    def _serialize(self, raw: Any) -> Any:
        if isinstance(raw, (date, datetime)):
            return raw.isoformat()
        if hasattr(raw, "quantize"):  # Decimal
            return float(raw)
        return raw

    def _read_value(self, citizen: CitizenMaster, key: str, entry: ProfileField) -> Any:
        if key in _IDENTITY_KEYS:
            return _IDENTITY_KEYS[key](citizen)
        if entry.domain == "citizen":
            return getattr(citizen, entry.column, None) if entry.column else None
        if entry.column is None or entry.domain not in SINGLETON_DOMAINS:
            return None
        row = getattr(citizen, f"{entry.domain}_profile", None)
        if row is None:
            return None
        return getattr(row, entry.column, None)


def _iter_syncable_entries():
    """All registry entries with both a fact_code and a canonical column or identity mapping, deduplicated by fact_code."""
    from app.services.profile_mapping import REGISTRY

    seen_facts = set()
    syncable_domains = set(SINGLETON_DOMAINS) | {"citizen"}
    for key, entry in REGISTRY.items():
        if entry.fact_code and entry.fact_code not in seen_facts:
            if (entry.column or key in _IDENTITY_KEYS) and entry.domain in syncable_domains:
                seen_facts.add(entry.fact_code)
                yield key, entry
