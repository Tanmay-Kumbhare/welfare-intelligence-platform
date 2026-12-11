import base64
import gzip
import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import String, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_authenticated_user, require_same_citizen
from app.cache import (
    KEY_RECOMMENDATIONS_GLOBAL_EPOCH,
    RECOMMENDATIONS_CACHE_TTL_SECONDS,
    RECOMMENDATIONS_CACHE_VERSION,
    cache,
    recommendations_citizen_epoch_key,
    recommendations_key,
)
from app.database import get_db, release_read_only_session, session_has_uncommitted_writes
from app.models.assessment import EligibilityAssessment
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.models.education_record import EducationRecord
from app.models.profile_fact import ProfileFact
from app.models.scheme import SchemeDocumentMaster, SchemeMaster
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.citizen_repository import CitizenRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.assessment import RecommendationsResponse, RecommendationItem

router = APIRouter()

RECOMMENDATIONS_GZIP_COMPRESSLEVEL = 4


def _accepts_gzip(request: Request | None) -> bool:
    """Return True if the request Accept-Encoding header allows gzip (q > 0)."""
    if request is None:
        return False
    header = request.headers.get("accept-encoding", "")
    if not header:
        return False
    for raw_part in header.split(","):
        part = raw_part.strip()
        if not part:
            continue
        encoding, *params = [p.strip().lower() for p in part.split(";")]
        if encoding != "gzip":
            continue
        for param in params:
            if param.startswith("q="):
                try:
                    return float(param[2:]) > 0.0
                except ValueError:
                    return True
        return True
    return False


def _build_recommendations_http_response(
    *,
    raw_json_bytes: bytes | None = None,
    gz_bytes: bytes | None = None,
    accepts_gzip: bool,
) -> Response:
    """Serve pre-serialized JSON or pre-compressed gzip without Pydantic re-encoding."""
    if accepts_gzip:
        compressed = gz_bytes
        if compressed is None:
            if raw_json_bytes is None:
                raise ValueError("Either raw_json_bytes or gz_bytes must be provided")
            compressed = gzip.compress(
                raw_json_bytes, compresslevel=RECOMMENDATIONS_GZIP_COMPRESSLEVEL
            )
        return Response(
            content=compressed,
            media_type="application/json",
            headers={
                "Content-Encoding": "gzip",
                "Vary": "Accept-Encoding",
            },
        )
    plain = raw_json_bytes
    if plain is None:
        if gz_bytes is None:
            raise ValueError("Either raw_json_bytes or gz_bytes must be provided")
        plain = gzip.decompress(gz_bytes)
    return Response(
        content=plain,
        media_type="application/json",
        headers={"Vary": "Accept-Encoding"},
    )


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_utc(dt: datetime | None) -> str | None:
    normalized = _to_utc(dt)
    return normalized.isoformat() if normalized is not None else None


async def _compute_recommendations_freshness_fingerprint(
    db: AsyncSession,
    citizen: CitizenMaster,
    ref_date: date,
) -> str:
    """Compute a lightweight, authoritative freshness digest for cached recommendations.

    Uses one aggregate SQL round-trip covering all database dependencies plus
    the already-loaded citizen identity row so stale or mutated data is never
    served from Redis.
    """
    cid = citizen.citizen_id
    stmt = select(
        select(func.count())
        .select_from(ProfileFact)
        .where(ProfileFact.citizen_id == cid, ProfileFact.effective_until.is_(None))
        .scalar_subquery(),
        select(func.max(func.greatest(ProfileFact.created_at, ProfileFact.updated_at)))
        .where(ProfileFact.citizen_id == cid, ProfileFact.effective_until.is_(None))
        .scalar_subquery(),
        select(func.count())
        .select_from(EducationRecord)
        .where(EducationRecord.citizen_id == cid)
        .scalar_subquery(),
        select(func.max(EducationRecord.updated_at))
        .where(EducationRecord.citizen_id == cid)
        .scalar_subquery(),
        select(func.count())
        .select_from(EligibilityAssessment)
        .where(EligibilityAssessment.citizen_id == cid)
        .scalar_subquery(),
        select(func.max(func.greatest(EligibilityAssessment.created_at, EligibilityAssessment.updated_at)))
        .where(EligibilityAssessment.citizen_id == cid)
        .scalar_subquery(),
        select(
            func.md5(
                func.coalesce(
                    func.string_agg(
                        func.concat(
                            cast(EligibilityAssessment.scheme_id, String),
                            ":",
                            cast(EligibilityAssessment.eligibility_result, String),
                            ":",
                            func.coalesce(EligibilityAssessment.eligibility_status, ""),
                            ":",
                            func.coalesce(cast(EligibilityAssessment.rule_version_id, String), ""),
                        ),
                        aggregate_order_by(",", EligibilityAssessment.scheme_id),
                    ),
                    "",
                )
            )
        )
        .where(EligibilityAssessment.citizen_id == cid)
        .scalar_subquery(),
        select(func.count())
        .select_from(CitizenDocument)
        .where(CitizenDocument.citizen_id == cid)
        .scalar_subquery(),
        select(func.max(CitizenDocument.uploaded_at))
        .where(CitizenDocument.citizen_id == cid)
        .scalar_subquery(),
        select(
            func.md5(
                func.coalesce(
                    func.string_agg(
                        func.concat(
                            cast(CitizenDocument.document_id, String),
                            ":",
                            CitizenDocument.requirement_type,
                            ":",
                            func.coalesce(CitizenDocument.detected_type, ""),
                            ":",
                            func.coalesce(CitizenDocument.validation_status, ""),
                        ),
                        aggregate_order_by(",", CitizenDocument.document_id),
                    ),
                    "",
                )
            )
        )
        .where(CitizenDocument.citizen_id == cid)
        .scalar_subquery(),
        select(func.count())
        .select_from(SchemeMaster)
        .where(*SchemeRepository.active_and_valid_criterion(ref_date))
        .scalar_subquery(),
        select(func.max(SchemeMaster.last_updated_at))
        .where(*SchemeRepository.active_and_valid_criterion(ref_date))
        .scalar_subquery(),
        select(
            func.md5(
                func.coalesce(
                    func.string_agg(
                        func.concat(
                            cast(SchemeMaster.scheme_id, String),
                            ":",
                            func.coalesce(cast(SchemeMaster.active_rule_version_id, String), ""),
                            ":",
                            func.coalesce(cast(SchemeMaster.last_updated_at, String), ""),
                            ":",
                            cast(SchemeMaster.scheme_version, String),
                            ":",
                            SchemeMaster.scheme_name,
                            ":",
                            func.coalesce(SchemeMaster.target_persona, ""),
                            ":",
                            func.coalesce(SchemeMaster.group_combining_operator, ""),
                        ),
                        aggregate_order_by(",", SchemeMaster.scheme_id),
                    ),
                    "",
                )
            )
        )
        .where(*SchemeRepository.active_and_valid_criterion(ref_date))
        .scalar_subquery(),
        select(func.count())
        .select_from(SchemeDocumentMaster)
        .scalar_subquery(),
        select(
            func.md5(
                func.coalesce(
                    func.string_agg(
                        func.concat(
                            cast(SchemeDocumentMaster.document_id, String),
                            ":",
                            cast(SchemeDocumentMaster.scheme_id, String),
                            ":",
                            SchemeDocumentMaster.document_type,
                            ":",
                            cast(SchemeDocumentMaster.mandatory_flag, String),
                            ":",
                            func.coalesce(SchemeDocumentMaster.description, ""),
                        ),
                        aggregate_order_by(",", SchemeDocumentMaster.document_id),
                    ),
                    "",
                )
            )
        )
        .scalar_subquery(),
    )
    row = (await db.execute(stmt)).one()

    payload = {
        "v": RECOMMENDATIONS_CACHE_VERSION,
        "ref_date": ref_date.isoformat(),
        "citizen": {
            "id": str(cid),
            "updated_at": _iso_utc(getattr(citizen, "updated_at", None)),
            "profile_version": getattr(citizen, "profile_version", 1),
            "citizen_type": getattr(citizen, "citizen_type", None),
            "profile_types": list(getattr(citizen, "profile_types", None) or []),
        },
        "facts": [row[0], _iso_utc(row[1])],
        "education": [row[2], _iso_utc(row[3])],
        "assessments": [row[4], _iso_utc(row[5]), row[6]],
        "citizen_docs": [row[7], _iso_utc(row[8]), row[9]],
        "schemes": [row[10], _iso_utc(row[11]), row[12]],
        "scheme_docs": [row[13], row[14]],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@router.get("/{citizen_id}", response_model=RecommendationsResponse)
async def get_citizen_recommendations(
    citizen_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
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

    accepts_gzip = _accepts_gzip(request)
    ref_date = datetime.now(timezone.utc).date()
    can_use_cache = not session_has_uncommitted_writes(db)
    cache_key = recommendations_key(citizen_id)
    citizen_epoch_key = recommendations_citizen_epoch_key(citizen_id)
    verified_fingerprint: str | None = None

    async def _validate_cached_rec(cached: Any) -> bool:
        if not (
            isinstance(cached, dict)
            and cached.get("cache_version") == RECOMMENDATIONS_CACHE_VERSION
            and cached.get("citizen_id") == str(citizen_id)
            and (
                isinstance(cached.get("response_gzip_b64"), str)
                or isinstance(cached.get("response_json"), str)
                or isinstance(cached.get("response"), dict)
            )
        ):
            return False
        nonlocal verified_fingerprint
        verified_fingerprint = await _compute_recommendations_freshness_fingerprint(
            db, citizen, ref_date
        )
        return cached.get("freshness_fingerprint") == verified_fingerprint

    async def _compute_recommendations_response() -> RecommendationsResponse:
        assessment_repo = AssessmentRepository(db)
        assessments = await assessment_repo.get_citizen_assessments(citizen_id, active_only=True)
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

    if not can_use_cache:
        computed = await _compute_recommendations_response()
        if request is None:
            return computed
        await release_read_only_session(db)
        return _build_recommendations_http_response(
            raw_json_bytes=computed.model_dump_json().encode("utf-8"),
            accepts_gzip=accepts_gzip,
        )

    async def _compute_envelope() -> dict[str, Any]:
        nonlocal verified_fingerprint
        response = await _compute_recommendations_response()
        if verified_fingerprint is None:
            verified_fingerprint = await _compute_recommendations_freshness_fingerprint(
                db, citizen, ref_date
            )
        await release_read_only_session(db)
        raw_json_bytes = response.model_dump_json().encode("utf-8")
        gz_bytes = gzip.compress(
            raw_json_bytes, compresslevel=RECOMMENDATIONS_GZIP_COMPRESSLEVEL
        )
        return {
            "cache_version": RECOMMENDATIONS_CACHE_VERSION,
            "citizen_id": str(citizen_id),
            "freshness_fingerprint": verified_fingerprint,
            "response_gzip_b64": base64.b64encode(gz_bytes).decode("ascii"),
        }

    envelope = await cache.singleflight_get_or_set(
        cache_key,
        _compute_envelope,
        ttl=RECOMMENDATIONS_CACHE_TTL_SECONDS,
        validate_cached=_validate_cached_rec,
        epoch_keys=(citizen_epoch_key, KEY_RECOMMENDATIONS_GLOBAL_EPOCH),
    )

    if isinstance(envelope, dict):
        if isinstance(envelope.get("response_gzip_b64"), str):
            try:
                gz_bytes = base64.b64decode(envelope["response_gzip_b64"])
                await release_read_only_session(db)
                if request is None:
                    return RecommendationsResponse.model_validate_json(
                        gzip.decompress(gz_bytes)
                    )
                return _build_recommendations_http_response(
                    gz_bytes=gz_bytes, accepts_gzip=accepts_gzip
                )
            except Exception:
                pass
        if isinstance(envelope.get("response_json"), str):
            await release_read_only_session(db)
            if request is None:
                return RecommendationsResponse.model_validate_json(envelope["response_json"])
            return _build_recommendations_http_response(
                raw_json_bytes=envelope["response_json"].encode("utf-8"),
                accepts_gzip=accepts_gzip,
            )
        if isinstance(envelope.get("response"), dict):
            fallback_model = RecommendationsResponse.model_validate(envelope["response"])
            await release_read_only_session(db)
            if request is None:
                return fallback_model
            return _build_recommendations_http_response(
                raw_json_bytes=fallback_model.model_dump_json().encode("utf-8"),
                accepts_gzip=accepts_gzip,
            )

    computed = await _compute_recommendations_response()
    await release_read_only_session(db)
    if request is None:
        return computed
    return _build_recommendations_http_response(
        raw_json_bytes=computed.model_dump_json().encode("utf-8"),
        accepts_gzip=accepts_gzip,
    )

