import uuid
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import (
    get_authenticated_user,
    require_same_citizen,
)
from app.cache import defer_admin_stats_invalidation, defer_recommendations_invalidation
from app.database import commit_and_release_session, get_db
from app.models.auth import UserAccount
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.citizen_repository import CitizenRepository
from app.repositories.profile_repository import ProfileRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.assessment import AssessmentResponse
from app.schemas.simulation import SimulationInput, SimulationResponse
from app.services.citizen_service import compute_profile_completeness
from app.services.eligibility_engine import EligibilityEngine

router = APIRouter()


@router.post("/evaluate/{citizen_id}", response_model=List[AssessmentResponse])
async def evaluate_citizen_eligibility(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Evaluates the citizen against ALL active schemes and stores the assessments.
    Enforces authentication, ownership, and profile completeness gates.
    """
    # 1. Authenticated callers may only evaluate their own profile (403 if mismatch)
    verified_citizen = await require_same_citizen(user, citizen_id, db, full_profile=True)

    citizen_repo = CitizenRepository(db)
    profile_repo = ProfileRepository(db)
    scheme_repo = SchemeRepository(db)
    assessment_repo = AssessmentRepository(db)
    engine = EligibilityEngine()

    from app.models.citizen import CitizenMaster

    citizen = (
        verified_citizen
        if isinstance(verified_citizen, CitizenMaster) and verified_citizen.citizen_id == citizen_id
        else await citizen_repo.get_by_id(citizen_id)
    )
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")

    # 2. Gate: Authoritative Profile Completeness Check (422 if incomplete)
    profile_status, profile_completion, missing_fields = compute_profile_completeness(citizen)
    if profile_status != "COMPLETE":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "Profile is incomplete for eligibility evaluation. Please complete required profile fields.",
                "profile_status": profile_status,
                "profile_completion": profile_completion,
                "missing_fields": missing_fields,
                "missing_field_labels": missing_fields,
            },
        )

    # 3. Bulk-load all active profile facts in a single cached query
    facts_dict = await profile_repo.load_all_active_facts(citizen_id)

    # 2. Fetch all active schemes with their rules
    schemes = await scheme_repo.get_all_active_for_evaluation()
    assessment_rows = []

    # 3. Evaluate schemes in-memory with O(1) fact lookups
    for scheme in schemes:
        overall_result, evaluation_details, reason = engine.evaluate_scheme(
            citizen, scheme, facts_dict=facts_dict
        )
        match_score = evaluation_details.get("match_score", 100.0)
        eligibility_status = evaluation_details.get(
            "eligibility_status", "ELIGIBLE" if overall_result else "NOT_ELIGIBLE"
        )
        missing_critical_facts = evaluation_details.get("missing_critical_facts", [])

        rule_version_id = None
        raw_rv = evaluation_details.get("rule_version_id")
        if raw_rv:
            try:
                rule_version_id = uuid.UUID(str(raw_rv))
            except (ValueError, TypeError):
                rule_version_id = None

        raw_sv = evaluation_details.get("scheme_version") or getattr(scheme, "scheme_version", 1)
        scheme_version_number = None
        if raw_sv is not None:
            try:
                scheme_version_number = int(raw_sv)
            except (ValueError, TypeError):
                scheme_version_number = 1

        assessment_rows.append(
            {
                "citizen_id": citizen.citizen_id,
                "scheme_id": scheme.scheme_id,
                "eligibility_result": overall_result,
                "eligibility_status": eligibility_status,
                "missing_facts": missing_critical_facts,
                "missing_documents": [],
                "confidence_score": round(match_score / 100.0, 3),
                "reason": reason,
                "evaluation_details": evaluation_details,
                "rule_version_id": rule_version_id,
                "scheme_version_number": scheme_version_number,
            }
        )

    # 4. Batch persist all assessments in a single upsert, commit and release DB conn before JSON serialization
    assessments = await assessment_repo.upsert_assessments(assessment_rows)
    response_items = [AssessmentResponse.model_validate(a) for a in assessments]
    defer_recommendations_invalidation(db, citizen_id)
    defer_admin_stats_invalidation(db)
    await commit_and_release_session(db)
    return response_items

@router.post("/simulate/{citizen_id}", response_model=SimulationResponse)
async def simulate_citizen_eligibility(
    citizen_id: uuid.UUID,
    payload: SimulationInput,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Simulates what-if profile changes for a citizen against all active schemes.
    Does NOT save changes to the citizen profile, facts, or assessment database.
    """
    await require_same_citizen(user, citizen_id, db)
    citizen_repo = CitizenRepository(db)
    scheme_repo = SchemeRepository(db)

    citizen = await citizen_repo.get_full_profile(citizen_id)
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")

    profile_repo = ProfileRepository(db)
    facts_dict = await profile_repo.load_all_active_facts(citizen_id)
    schemes = await scheme_repo.get_all_active_for_evaluation()

    from app.services.simulation_service import SimulationService
    return SimulationService.simulate_citizen_eligibility(
        citizen=citizen,
        schemes=schemes,
        simulation_input=payload,
        facts_dict=facts_dict,
    )
