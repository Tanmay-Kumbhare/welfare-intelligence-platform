import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_authenticated_user, require_same_citizen
from app.database import get_db
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.education_record import EducationRecord
from app.models.profile_fact import ProfileFact
from app.models.scheme import SchemeMaster
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.citizen_repository import CitizenRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.assessment import RecommendationsResponse, RecommendationItem

router = APIRouter()


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@router.get("/{citizen_id}", response_model=RecommendationsResponse)
async def get_citizen_recommendations(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Returns the previously stored eligibility assessments formatted as recommendations.
    Call POST /eligibility/evaluate/{citizen_id} first to generate these.
    """
    # Authenticated callers may only read their own recommendations.
    verified_citizen = await require_same_citizen(user, citizen_id, db)
    citizen_repo = CitizenRepository(db)
    citizen = (
        verified_citizen
        if isinstance(verified_citizen, CitizenMaster) and verified_citizen.citizen_id == citizen_id
        else await citizen_repo.get_identity_by_id(citizen_id)
    )
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")

    assessment_repo = AssessmentRepository(db)
    assessments = await assessment_repo.get_citizen_assessments(citizen_id, active_only=True)

    ref_date = datetime.now(timezone.utc).date()
    ts_row = (
        await db.execute(
            select(
                select(
                    func.max(func.greatest(ProfileFact.created_at, ProfileFact.updated_at))
                )
                .where(
                    ProfileFact.citizen_id == citizen_id,
                    ProfileFact.effective_until.is_(None),
                )
                .scalar_subquery(),
                select(func.max(EducationRecord.updated_at))
                .where(EducationRecord.citizen_id == citizen_id)
                .scalar_subquery(),
            )
        )
    ).one()
    profile_timestamps = [
        t
        for t in (_to_utc(citizen.updated_at), _to_utc(ts_row[0]), _to_utc(ts_row[1]))
        if t is not None
    ]
    latest_profile_ts = max(profile_timestamps) if profile_timestamps else None

    active_scheme_ids = set(
        (
            await db.execute(
                select(SchemeMaster.scheme_id).where(
                    *SchemeRepository.active_and_valid_criterion(ref_date)
                )
            )
        )
        .scalars()
        .all()
    )

    from app.services.document_service import DocumentService, find_matching_citizen_document
    doc_service = DocumentService(db)
    citizen_docs = await doc_service.get_citizen_documents(citizen_id)

    eligible = []
    ineligible = []
    information_needed = []
    any_scheme_stale = False
    any_profile_stale = False
    evaluated_scheme_ids: set[uuid.UUID] = set()

    for a in assessments:
        scheme = a.scheme
        if not scheme:
            continue

        # Redundant safety guard: verify status and validity dates
        if scheme.status != "ACTIVE":
            continue
        if scheme.start_date and scheme.start_date > ref_date:
            continue
        if scheme.end_date and scheme.end_date < ref_date:
            continue

        evaluated_scheme_ids.add(scheme.scheme_id)

        eval_time = _to_utc(getattr(a, "updated_at", None) or getattr(a, "created_at", None))
        scheme_is_stale = False
        s_time = _to_utc(scheme.last_updated_at)
        if s_time and eval_time and s_time > eval_time:
            scheme_is_stale = True
        if (
            getattr(scheme, "active_rule_version_id", None) is not None
            and getattr(a, "rule_version_id", None) != scheme.active_rule_version_id
        ):
            scheme_is_stale = True

        profile_is_stale = bool(
            latest_profile_ts and eval_time and latest_profile_ts > eval_time
        )
        is_stale = scheme_is_stale or profile_is_stale
        if scheme_is_stale:
            any_scheme_stale = True
        if profile_is_stale:
            any_profile_stale = True

        reason = a.reason
        if scheme_is_stale:
            reason = "Scheme rules changed since your last evaluation. Re-evaluation recommended."
        elif profile_is_stale:
            reason = "Your profile changed since your last evaluation. Re-evaluation recommended."
        scheme_documents = []
        is_complete = True
        
        for req in a.scheme.documents:
            c_doc = find_matching_citizen_document(req.document_type, citizen_docs)
            
            if not c_doc:
                status = "MISSING"
                msg = None
            else:
                status = c_doc.validation_status
                msg = c_doc.validation_message
                
            if req.mandatory_flag and status != "VALID":
                is_complete = False
                
            scheme_documents.append(
                {
                    "document_type": req.document_type,
                    "name": req.document_type.replace("_", " ").title(),
                    "required": req.mandatory_flag,
                    "status": status,
                    "validation_message": msg
                }
            )
            
        doc_status = "NOT_APPLICABLE"
        if len(a.scheme.documents) > 0:
            doc_status = "COMPLETE" if is_complete else "MISSING_DOCUMENTS"

        eval_details = a.evaluation_details or {}
        rule_match_score = eval_details.get("rule_match_score")
        match_score = eval_details.get("match_score")
        if match_score is None:
            # Fallback derivation directly from rules structure
            total_r = 0
            passed_r = 0
            m_rules = []
            f_rules = []
            for g in eval_details.get("groups", []):
                for r in g.get("rules", []):
                    total_r += 1
                    desc = r.get("description") or r.get("parameter", "")
                    if r.get("passed"):
                        passed_r += 1
                        m_rules.append(desc)
                    else:
                        f_rules.append(desc)
            match_score = (
                round((passed_r / total_r) * 100.0, 1)
                if total_r > 0
                else (100.0 if a.eligibility_result else 0.0)
            )
            matched_rules = m_rules
            failed_rules = f_rules
        else:
            matched_rules = eval_details.get("matched_rules", [])
            failed_rules = eval_details.get("failed_rules", [])

        unknown_rules = eval_details.get("unknown_rules", [])
        failed_mandatory_rules = eval_details.get("failed_mandatory_rules", [])

        from app.services.gap_analysis_service import GapAnalysisService
        gap_analysis = GapAnalysisService.analyze_gaps(
            evaluation_details=a.evaluation_details,
            scheme_documents=scheme_documents,
            eligibility_result=a.eligibility_result,
        )

        status = a.eligibility_status or eval_details.get("eligibility_status")
        if not status:
            status = "ELIGIBLE" if a.eligibility_result else "NOT_ELIGIBLE"

        missing_critical_facts = (
            getattr(a, "missing_facts", None)
            or eval_details.get("missing_critical_facts")
            or []
        )

        item = RecommendationItem(
            scheme=a.scheme,
            eligibility_result=a.eligibility_result,
            eligibility_status=status,
            rule_version_id=getattr(a, "rule_version_id", None),
            scheme_version_number=getattr(a, "scheme_version_number", None),
            missing_critical_facts=missing_critical_facts,
            is_stale=is_stale,
            rule_match_score=rule_match_score,
            match_score=float(match_score) if match_score is not None else None,
            matched_rules=matched_rules,
            failed_rules=failed_rules,
            unknown_rules=unknown_rules,
            failed_mandatory_rules=failed_mandatory_rules,
            reason=reason,
            evaluation_details=a.evaluation_details,
            assessment_date=a.assessment_date,
            documents=a.scheme.documents,
            document_status=doc_status,
            scheme_documents=scheme_documents,
            gap_analysis=gap_analysis,
        )
        if status == "ELIGIBLE":
            eligible.append(item)
        elif status == "INSUFFICIENT_INFORMATION":
            information_needed.append(item)
        else:
            ineligible.append(item)

    from app.services.recommendation_service import rank_recommendations
    from app.services.alternative_scheme_service import AlternativeSchemeService

    eligible_ranked = rank_recommendations(eligible, citizen=citizen)
    information_needed_ranked = rank_recommendations(information_needed, citizen=citizen)
    ineligible_ranked = rank_recommendations(ineligible, citizen=citizen)

    # Attach alternative scheme suggestions to ineligible schemes
    AlternativeSchemeService.attach_alternatives_to_recommendations(
        eligible_items=eligible_ranked,
        ineligible_items=ineligible_ranked,
    )

    any_stale = any_scheme_stale or any_profile_stale
    unassessed_active = bool(active_scheme_ids - evaluated_scheme_ids)
    if not evaluated_scheme_ids:
        requires_reevaluation = True
        reevaluation_reason = "no_assessments"
    elif any_scheme_stale:
        requires_reevaluation = True
        reevaluation_reason = "scheme_rules_updated"
    elif any_profile_stale:
        requires_reevaluation = True
        reevaluation_reason = "profile_updated"
    elif unassessed_active:
        requires_reevaluation = True
        reevaluation_reason = "new_schemes_available"
    else:
        requires_reevaluation = False
        reevaluation_reason = None

    return RecommendationsResponse(
        citizen_id=citizen_id,
        total_schemes_evaluated=len(evaluated_scheme_ids),
        eligible_count=len(eligible_ranked),
        ineligible_count=len(ineligible_ranked),
        information_needed_count=len(information_needed_ranked),
        is_stale=any_stale,
        requires_reevaluation=requires_reevaluation,
        reevaluation_reason=reevaluation_reason,
        eligible_schemes=eligible_ranked,
        ineligible_schemes=ineligible_ranked,
        information_needed_schemes=information_needed_ranked,
    )

