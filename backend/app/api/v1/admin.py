"""
Admin API routes.

Every route in this router depends on require_admin (backend-authoritative
authorization). The frontend AdminGate is UX only.

Groups:
  GET   /admin/stats                      overview counts + recent activity
  GET   /admin/users                      user list (never exposes credentials)
  PATCH /admin/users/{user_id}/roles      add/remove ADMIN
  GET   /admin/schemes                    scheme list with rule counts
  PATCH /admin/schemes/{scheme_id}        metadata-only edit (rules read-only)
  GET   /admin/submissions                submission monitoring list
  GET   /admin/submissions/{id}           read-only detail with answers
  PATCH /admin/citizens/{citizen_id}/verification   PENDING/VERIFIED
  GET/POST/PATCH /admin/sources[...]      source registry CRUD
  GET   /admin/sources/{id}               source detail summary
  GET   /admin/sources/{id}/snapshots     paged snapshots for a source
  POST  /admin/sources/{id}/fetch         manual ingestion (one item per resource)
  GET/POST/PATCH /admin/resources[...]    resource registry CRUD (paged list)
  POST  /admin/resources/{id}/retire      deactivate a resource (audited)
  GET   /admin/resources/{id}/snapshots   paged snapshots for a resource
  GET   /admin/ingestion-runs             paged run history
  GET   /admin/ingestion-runs/{id}        run detail (run-scoped evidence)
  GET   /admin/ingestion-runs/{id}/items  paged per-resource items
  GET   /admin/snapshots/{id}[/content]   snapshot metadata + raw content
  GET   /admin/schemes/{id}/rules-with-provenance   rules + citations
  GET   /admin/schemes/{id}/rule-groups[...]       scheme rule groups (read)
  POST/PATCH/DELETE /admin/schemes/{id}/rule-groups[...]  group management
  GET   /admin/schemes/{id}/rules[...]             scheme rules (read)
  POST/PATCH/DELETE /admin/schemes/{id}/rules[...]  rule management
  PATCH /admin/schemes/{id}/group-combining-operator  explicit AND<->OR change
  GET/POST /admin/schemes/{id}/documents[...]      required-document CRUD
  PATCH/DELETE /admin/schemes/{id}/documents/{id}  required-document edit/remove
  GET/PUT/DELETE /admin/schemes/{id}/source-documents[...]  source-doc link/unlink
  POST  /admin/schemes/{id}/verify                 record last-verified date
  GET   /admin/provenance/schemes/{id}/latest-document-sentences  scheme's latest snapshot sentences
  GET   /admin/provenance/documents/{id}/sentences  browse/search sentences
  POST  /admin/provenance/rules/{id}/link           cite a source sentence
  DELETE /admin/provenance/rules/{id}/links/{pid}   remove a citation
  POST  /admin/provenance/rules/{id}/links/{pid}/verify   verify citation
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy import String, cast, exists, func, inspect as sa_inspect, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert

from app.api.v1.deps import require_admin
from app.cache import (
    ADMIN_STATS_CACHE_TTL_SECONDS,
    ADMIN_STATS_CACHE_VERSION,
    KEY_ADMIN_STATS_EPOCH,
    admin_stats_key,
    cache,
    defer_all_recommendations_invalidation,
    defer_schemes_invalidation,
    invalidate_admin_stats,
    invalidate_citizen,
    invalidate_form,
    invalidate_schemes,
)
from app.config import get_settings
from app.database import get_db, release_read_only_session, session_has_uncommitted_writes
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.admin_access_request import AdminAccessRequest
from app.models.background_job import BackgroundJob
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.models.scheme_intelligence_run import SchemeIntelligenceRun
from app.models.citizen import CitizenMaster
from app.models.assessment import EligibilityAssessment
from app.models.form import FormDefinition, FormQuestion, FormSection
from app.models.scheme import (
    SchemeDocumentMaster,
    SchemeEligibilityRule,
    SchemeMaster,
    SchemeRuleGroup,
)
from app.models.submission import FormAnswer, FormSubmission
from app.models.scheme_source import (
    RESOURCE_STATUSES,
    RESOURCE_TYPES,
    INGESTION_ITEM_STATUSES,
    SCHEME_SOURCE_ORG_TYPES,
    SCHEME_SOURCE_TYPES,
    SchemeIngestionItem,
    SchemeIngestionRun,
    SchemeRuleProvenance,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)
from app.models.scheme_source_monitoring import SchemeSourceChange, SchemeSourceMonitorState
from app.repositories.auth_repository import KNOWN_ROLES
from app.services.auth_service import AuthService
from app.services.admin_audit_service import (
    OUTCOME_DENIED,
    OUTCOME_FAILED,
    OUTCOME_SUCCESS,
    AdminAuditService,
    citizen_verification_state,
    document_state,
    form_question_state,
    profile_fact_state,
    provenance_state,
    resource_state,
    roles_state,
    rule_group_state,
    rule_state,
    scheme_state,
    source_document_state,
    source_state,
)
from app.services.background_job_service import enqueue_ingestion_job, job_out
from app.utils.query_helpers import ilike_pattern
from app.services.document_admin_service import (
    DocumentAdminError,
    DocumentAdminService,
)
from app.services.document_extraction_service import (
    DocumentExtractionError,
    extract_snapshot_document,
)
from app.services.document_language_service import (
    DocumentLanguageError,
    detect_snapshot_language,
    get_snapshot_translation_view,
    override_snapshot_language,
    translate_snapshot_document,
)
from app.services.document_service import (
    delete_physical_file,
    resolve_safe_storage_path,
    sanitize_filename,
)
from app.services.ingestion_service import (
    MAX_CONTENT_BYTES,
    IngestionError,
    ingest_manual_official_text,
    ingest_manual_pdf_upload,
    run_manual_fetch,
)
from app.services.resource_service import (
    ResourceError,
    ResourceService,
    canonicalize_source_url,
    find_domain_warnings,
    normalize_resource_url,
)
from app.services.rule_admin_service import RuleAdminError, RuleAdminService
from app.services.rule_provenance_service import (
    ProvenanceError,
    RuleProvenanceService,
    is_spa_error_shell,
)
from app.services.scheme_admin_service import SchemeAdminError, SchemeAdminService
from app.services.scheme_source_link_service import (
    SchemeSourceLinkError,
    SchemeSourceLinkService,
)
from app.models.scheme_rule_candidate import (
    CANDIDATE_STATUSES,
    EXTRACTION_METHODS,
    SchemeRuleCandidate,
)
from app.models.scheme_metadata_candidate import (
    METADATA_EXTRACTION_METHODS,
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.schemas.scheme_metadata_candidate import (
    CandidateReviewDecisionRequest,
    DocumentCandidateOut,
    DocumentCandidateUpdate,
    MetadataCandidateDetailOut,
    MetadataCandidateSummaryOut,
    MetadataCandidateUpdate,
    MetadataExtractionRequest,
    MetadataExtractionResponse,
)
from app.services.scheme_metadata_extraction_service import (
    SchemeMetadataExtractionError,
    SchemeMetadataExtractionService,
)
from app.schemas.rule_candidate import (
    AstCandidateOut,
    AstCandidateUpdateRequest,
    AstExtractionRequest,
    AstExtractionResponse,
    CandidateGroup,
    RuleCandidateOut,
    RuleCandidateReviewDecision,
    RuleCandidateUpdate,
    RuleExtractionRequest,
    RuleExtractionSummary,
)
from app.services.eligibility_ast_extraction_service import (
    EligibilityAstExtractionError,
    EligibilityAstExtractionService,
)
from app.services.rule_extraction_service import (
    ExtractionError,
    RuleExtractionService,
)
from app.models.scheme_rule_version import SchemeRuleVersion
from app.schemas.rule_version import (
    RuleCandidatePublishRequest,
    RuleTreeDiffOut,
    RuleVersionListItem,
    RuleVersionOut,
    RuleVersionRollbackRequest,
)
from app.services.rule_diff_service import (
    RuleDiffError,
    RuleDiffService,
    _collect_leaf_conditions,
)
from app.services.rule_publishing_service import (
    RulePublishingError,
    RulePublishingService,
)
from app.schemas.scheme_review_bundle import (
    BundleReviewDecisionRequest,
    SchemeCandidateLinkRequest,
    SchemeCandidateLinkResponse,
    SchemeCandidateUnlinkRequest,
    SchemeReviewBundleDetailOut,
)
from app.services.scheme_candidate_linking_service import (
    SchemeCandidateLinkingError,
    SchemeCandidateLinkingService,
)
from app.schemas.scheme_publication import (
    BundlePublishPreviewRequest,
    BundlePublishRequest,
    SchemePublicationPreviewOut,
    SchemePublicationRollbackRequest,
    SchemePublicationVersionOut,
)
from app.services.scheme_publishing_service import (
    SchemePublishingError,
    SchemePublishingService,
)
from app.schemas.fact_review import (
    AdminFactActionResponse,
    AdminFactConflictResolveRequest,
    AdminFactRejectRequest,
    AdminFactReviewItemOut,
    AdminFactVerifyRequest,
)
from app.services.document_provenance_service import (
    DocumentProvenanceService,
    FactReviewError,
)

router = APIRouter(dependencies=[Depends(require_admin)])


# ------------------------------------------------------------------
# Shared list-page contract (server-side pagination for admin lists)
# ------------------------------------------------------------------

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 25


class Paged(BaseModel):
    """Uniform list envelope for admin list endpoints: one page of items
    plus enough metadata for the frontend to render a pager."""

    items: list[Any]
    total: int
    page: int
    page_size: int
    total_pages: int


def _resolve_paging(page: Any, page_size: Any) -> tuple[int, int]:
    """Validate page/page_size query params (backend-enforced maximum)."""
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="page and page_size must be integers"
        )
    if page < 1:
        raise HTTPException(status_code=400, detail="page must be >= 1")
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"page_size must be between 1 and {MAX_PAGE_SIZE}",
        )
    return page, page_size


def _total_pages(total: int, page_size: int) -> int:
    return (total + page_size - 1) // page_size


def _resolve_order(
    sort_by: str | None,
    sort_order: str | None,
    mapping: dict[str, Any],
    default_key: str,
    default_order: str,
) -> Any:
    """Whitelist check for sort params. Arbitrary column names from the
    query string are refused with a clean 400, never passed through."""
    order = (sort_order or default_order).lower()
    if order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="sort_order must be 'asc' or 'desc'")
    key = sort_by or default_key
    if key not in mapping:
        raise HTTPException(
            status_code=400,
            detail=f"sort_by must be one of: {', '.join(mapping)}",
        )
    column = mapping[key]
    return column.desc() if order == "desc" else column.asc()


# ------------------------------------------------------------------
# Overview
# ------------------------------------------------------------------


@router.get("/stats")
async def admin_stats(db: AsyncSession = Depends(get_db)) -> Any:
    """Headline counts + scheme status/verification breakdown + short
    recent-activity feeds for the overview page.

    Consolidated into 3 SQL queries (one combined aggregate query across counts
    and scheme breakdown, plus top-5 users and top-8 audit logs) and backed by a
    short-lived 20s Redis cache invalidated after committed mutations.
    """
    import logging
    logger = logging.getLogger(__name__)
    try:
        can_use_cache = (
            isinstance(db, AsyncSession)
            and not session_has_uncommitted_writes(db)
        )
        cache_key = admin_stats_key()

        def _valid_stats_envelope(cached_val: Any) -> bool:
            return (
                isinstance(cached_val, dict)
                and cached_val.get("cache_version") == ADMIN_STATS_CACHE_VERSION
                and isinstance(cached_val.get("payload"), dict)
            )

        async def _compute_stats_envelope() -> dict[str, Any]:
            rule_exists = exists().where(
                SchemeEligibilityRule.scheme_id == SchemeMaster.scheme_id
            )
            scheme_agg = (
                select(
                    func.count().label("schemes_total"),
                    func.count()
                    .filter(SchemeMaster.status == "ACTIVE")
                    .label("schemes_active"),
                    func.count()
                    .filter(SchemeMaster.status.in_(("INACTIVE", "EXPIRED")))
                    .label("schemes_inactive"),
                    func.count()
                    .filter(SchemeMaster.last_verified_at.is_not(None))
                    .label("schemes_verified"),
                    func.count()
                    .filter(SchemeMaster.status == "ACTIVE", ~rule_exists)
                    .label("schemes_active_without_rules"),
                )
                .select_from(SchemeMaster)
                .subquery()
            )
            counts_stmt = select(
                select(func.count()).select_from(UserAccount).scalar_subquery().label("users"),
                select(func.count()).select_from(CitizenMaster).scalar_subquery().label("citizens"),
                select(func.count()).select_from(FormSubmission).scalar_subquery().label("submissions"),
                select(func.count()).select_from(EligibilityAssessment).scalar_subquery().label("assessments"),
                scheme_agg.c.schemes_total,
                scheme_agg.c.schemes_active,
                scheme_agg.c.schemes_inactive,
                scheme_agg.c.schemes_verified,
                scheme_agg.c.schemes_active_without_rules,
            )
            counts_row = (await db.execute(counts_stmt)).one()

            users = int(counts_row.users or 0)
            citizens = int(counts_row.citizens or 0)
            submissions = int(counts_row.submissions or 0)
            assessments = int(counts_row.assessments or 0)
            schemes = int(counts_row.schemes_total or 0)
            schemes_active = int(counts_row.schemes_active or 0)
            schemes_inactive = int(counts_row.schemes_inactive or 0)
            verified_schemes = int(counts_row.schemes_verified or 0)
            active_without_rules = int(counts_row.schemes_active_without_rules or 0)

            recent_users = await db.execute(
                select(UserAccount.email, UserAccount.created_at)
                .order_by(UserAccount.created_at.desc())
                .limit(5)
            )
            recent_registrations = [
                {"email": row.email, "created_at": row.created_at}
                for row in recent_users.all()
            ]

            recent_audits = await db.execute(
                select(
                    AdminAuditLog.action,
                    AdminAuditLog.entity_type,
                    AdminAuditLog.outcome,
                    AdminAuditLog.actor_email,
                    AdminAuditLog.created_at,
                )
                .order_by(AdminAuditLog.created_at.desc())
                .limit(8)
            )
            recent_activity = [
                {
                    "action": row.action,
                    "entity_type": row.entity_type,
                    "outcome": row.outcome,
                    "actor_email": row.actor_email,
                    "created_at": row.created_at,
                }
                for row in recent_audits.all()
            ]
            await release_read_only_session(db)

            raw_payload = {
                "counts": {
                    "users": users,
                    "citizens": citizens,
                    "schemes": schemes,
                    "submissions": submissions,
                "assessments": assessments,
                },
                "schemes": {
                    "total": schemes,
                    "active": schemes_active,
                    "inactive": schemes_inactive,
                    "verified": verified_schemes,
                    "unverified": max(schemes - verified_schemes, 0),
                    "active_without_rules": active_without_rules,
                },
                "recent_registrations": recent_registrations,
                "recent_activity": recent_activity,
            }
            if not can_use_cache:
                return {"cache_version": ADMIN_STATS_CACHE_VERSION, "payload": raw_payload}
            from pydantic_core import to_jsonable_python

            return {
                "cache_version": ADMIN_STATS_CACHE_VERSION,
                "payload": to_jsonable_python(raw_payload),
            }

        if not can_use_cache:
            return (await _compute_stats_envelope())["payload"]

        envelope = await cache.singleflight_get_or_set(
            cache_key,
            _compute_stats_envelope,
            ttl=ADMIN_STATS_CACHE_TTL_SECONDS,
            validate_cached=_valid_stats_envelope,
            epoch_keys=(KEY_ADMIN_STATS_EPOCH,),
        )
        await release_read_only_session(db)
        return envelope["payload"]
    except Exception:
        # The real error (SQL, driver, configuration) is logged server-side
        # only; the response must never expose internal exception text.
        logger.exception("admin_stats failed")
        raise HTTPException(
            status_code=500,
            detail="Platform statistics could not be loaded.",
        ) from None


@router.get("/analytics")
async def admin_intelligence_analytics(db: AsyncSession = Depends(get_db)) -> Any:
    """Operational counts and recent records for the redesigned admin dashboard."""
    row = (await db.execute(select(
        select(func.count()).select_from(SchemeSource).where(SchemeSource.status == "ACTIVE").scalar_subquery().label("active_sources"),
        select(func.count()).select_from(SchemeSourceDocument).scalar_subquery().label("snapshots"),
        select(func.count()).select_from(SchemeDiscoveryCandidate).scalar_subquery().label("discovery_candidates"),
        select(func.count()).select_from(SchemeMetadataCandidate).where(SchemeMetadataCandidate.status.in_(("EXTRACTED", "IN_REVIEW", "CHANGES_REQUESTED"))).scalar_subquery().label("pending_metadata_reviews"),
        select(func.count()).select_from(SchemeRuleCandidate).where(SchemeRuleCandidate.status.in_(("EXTRACTED", "IN_REVIEW", "CHANGES_REQUESTED"))).scalar_subquery().label("pending_rule_reviews"),
        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status.in_(("QUEUED", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING"))).scalar_subquery().label("active_jobs"),
        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status == "FAILED").scalar_subquery().label("failed_jobs"),
        select(func.count()).select_from(SchemeIntelligenceRun).where(SchemeIntelligenceRun.status == "REVIEW_REQUIRED").scalar_subquery().label("pending_extraction_reviews"),
    ))).one()
    recent_schemes = (await db.execute(
        select(SchemeMaster.scheme_id, SchemeMaster.scheme_name, SchemeMaster.status,
               SchemeMaster.last_updated_at.label("updated_at"))
        .order_by(SchemeMaster.last_updated_at.desc().nullslast()).limit(5)
    )).all()
    recent_runs = (await db.execute(
        select(SchemeIntelligenceRun.run_id, SchemeIntelligenceRun.discovery_candidate_id,
               SchemeIntelligenceRun.status, SchemeIntelligenceRun.created_at,
               SchemeDiscoveryCandidate.scheme_name)
        .join(SchemeDiscoveryCandidate, SchemeDiscoveryCandidate.candidate_id == SchemeIntelligenceRun.discovery_candidate_id)
        .order_by(SchemeIntelligenceRun.created_at.desc()).limit(5)
    )).all()
    await release_read_only_session(db)
    return {
        "active_sources": row.active_sources or 0,
        "snapshots": row.snapshots or 0,
        "discovery_candidates": row.discovery_candidates or 0,
        "pending_metadata_reviews": row.pending_metadata_reviews or 0,
        "pending_rule_reviews": row.pending_rule_reviews or 0,
        "pending_extraction_reviews": row.pending_extraction_reviews or 0,
        "active_jobs": row.active_jobs or 0,
        "failed_jobs": row.failed_jobs or 0,
        "recent_scheme_updates": [{"scheme_id": item.scheme_id, "scheme_name": item.scheme_name,
            "status": item.status, "updated_at": item.updated_at} for item in recent_schemes],
        "recent_extraction_activity": [{"run_id": item.run_id, "candidate_id": item.discovery_candidate_id,
            "scheme_name": item.scheme_name, "status": item.status, "created_at": item.created_at}
            for item in recent_runs],
    }


# ------------------------------------------------------------------
# Users
# ------------------------------------------------------------------


class UserOut(BaseModel):
    user_id: uuid.UUID
    email: str
    roles: list[str]
    created_at: Any
    citizen_id: uuid.UUID | None = None


class RolesUpdate(BaseModel):
    roles: list[str]


class AdminAccessDecision(BaseModel):
    decision: str
    review_notes: str | None = None


class AdminAccessRequestOut(BaseModel):
    request_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str | None = None
    reason: str
    status: str
    requested_at: Any


def admin_revocation_denial(
    actor_user_id: uuid.UUID,
    target_user_id: uuid.UUID,
    admin_count: int,
) -> str | None:
    """Return a denial reason code when ADMIN may not be revoked, else None.

    Pure and deliberately testable in isolation (the live database always has
    more than one administrator, so the last-admin branch cannot be reached
    through HTTP without deleting real accounts):

      - ``SELF_DEMOTION`` — an admin may never strip their own ADMIN role;
      - ``LAST_ADMIN``    — the final administrator may never be revoked.
    """
    if actor_user_id == target_user_id:
        return "SELF_DEMOTION"
    if admin_count <= 1:
        return "LAST_ADMIN"
    return None


_REVOCATION_DENIALS = {
    "SELF_DEMOTION": (
        400,
        "You cannot remove your own administrator role.",
    ),
    "LAST_ADMIN": (
        409,
        "The last administrator cannot be revoked. Grant ADMIN to another "
        "account first.",
    ),
}


@router.get("/users/admin-access-requests", response_model=list[AdminAccessRequestOut])
async def admin_list_access_requests(
    status_filter: str = Query("PENDING", alias="status"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    if status_filter not in {"PENDING", "APPROVED", "REJECTED", "ALL"}:
        raise HTTPException(status_code=400, detail="status must be PENDING, APPROVED, REJECTED, or ALL")
    stmt = select(AdminAccessRequest, UserAccount).join(
        UserAccount, UserAccount.user_id == AdminAccessRequest.user_id
    )
    if status_filter != "ALL":
        stmt = stmt.where(AdminAccessRequest.status == status_filter)
    rows = (await db.execute(stmt.order_by(AdminAccessRequest.requested_at.desc()))).all()
    return [
        AdminAccessRequestOut(
            request_id=request.request_id,
            user_id=user.user_id,
            email=user.email,
            full_name=user.full_name,
            reason=request.reason,
            status=request.status,
            requested_at=request.requested_at,
        )
        for request, user in rows
    ]


@router.post("/users/admin-access-requests/{request_id}/decision")
async def admin_decide_access_request(
    request_id: uuid.UUID,
    body: AdminAccessDecision,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    decision = body.decision.upper()
    if decision not in {"APPROVED", "REJECTED"}:
        raise HTTPException(status_code=400, detail="decision must be APPROVED or REJECTED")
    request = (await db.execute(
        select(AdminAccessRequest).where(AdminAccessRequest.request_id == request_id).with_for_update()
    )).scalar_one_or_none()
    if request is None:
        raise HTTPException(status_code=404, detail="Administrator access request not found")
    if request.status != "PENDING":
        raise HTTPException(status_code=409, detail="This request has already been reviewed")

    current_roles = await db.execute(select(UserRole).where(UserRole.user_id == request.user_id))
    memberships = list(current_roles.scalars().all())
    before = {"status": request.status, "roles": sorted(role.role for role in memberships)}
    if decision == "APPROVED":
        for membership in memberships:
            await db.delete(membership)
        db.add(UserRole(user_id=request.user_id, role="ADMIN"))
        await db.execute(delete(UserSession).where(UserSession.user_id == request.user_id))
    request.status = decision
    request.reviewed_by_user_id = admin.user_id
    request.reviewed_at = datetime.now(timezone.utc)
    request.review_notes = body.review_notes
    await db.flush()
    await AdminAuditService(db).record(
        actor=admin,
        action=f"ADMIN_ACCESS_REQUEST_{decision}",
        entity_type="ADMIN_ACCESS_REQUEST",
        entity_id=request.request_id,
        before=before,
        after={"status": decision, "roles": ["ADMIN"] if decision == "APPROVED" else before["roles"]},
        context={"requesting_user_id": str(request.user_id), "review_notes": body.review_notes},
    )
    return {"request_id": request.request_id, "status": request.status, "roles": ["ADMIN"] if decision == "APPROVED" else before["roles"]}


@router.get("/users", response_model=Paged)
async def admin_list_users(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    search: str | None = None,
    role: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of user accounts with roles and linked citizen profiles.

    Backed by SQL pagination (page/page_size, max page size enforced), a
    trimmed email search, a validated role filter, and a whitelisted sort
    (created_at | email). Three queries total, no per-user N+1. Never
    exposes password hashes or tokens.
    """
    from sqlalchemy import case, exists

    page, size = _resolve_paging(page, page_size)

    filters = []
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(UserAccount.email.ilike(pattern, escape="\\"))
    if role is not None:
        if role not in KNOWN_ROLES:
            raise HTTPException(
                status_code=400,
                detail=f"role filter must be one of: {', '.join(KNOWN_ROLES)}",
            )
        filters.append(
            exists().where(
                UserRole.user_id == UserAccount.user_id, UserRole.role == role
            )
        )

    total = (
        await db.execute(select(func.count()).select_from(UserAccount).where(*filters))
    ).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {"created_at": UserAccount.created_at, "email": UserAccount.email},
        "created_at",
        "desc",
    )
    user_rows = (
        await db.execute(
            select(UserAccount)
            .where(*filters)
            .order_by(order, UserAccount.email)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    user_ids = [user.user_id for user in user_rows]
    roles_map: dict[uuid.UUID, list[str]] = {}
    citizens_map: dict[uuid.UUID, uuid.UUID] = {}
    if user_ids:
        role_rows = await db.execute(
            select(UserRole.user_id, UserRole.role)
            .where(UserRole.user_id.in_(user_ids))
            .order_by(case((UserRole.role == "ADMIN", 0), else_=1), UserRole.role)
        )
        for owner, role_name in role_rows.all():
            roles_map.setdefault(owner, []).append(role_name)
        citizen_rows = await db.execute(
            select(CitizenMaster.owning_user_id, CitizenMaster.citizen_id).where(
                CitizenMaster.owning_user_id.in_(user_ids)
            )
        )
        citizens_map = {owner: cid for owner, cid in citizen_rows.all()}

    items = [
        UserOut(
            user_id=user.user_id,
            email=user.email,
            roles=roles_map.get(user.user_id, []),
            created_at=user.created_at,
            citizen_id=citizens_map.get(user.user_id),
        )
        for user in user_rows
    ]
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.patch("/users/{user_id}/roles")
async def admin_update_roles(
    user_id: uuid.UUID,
    body: RolesUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Replace the user's role set with the supplied list (grant/revoke ADMIN).

    Backend-enforced safeguards (never the UI's):
      - an admin cannot remove their own ADMIN role;
      - the last remaining administrator cannot be revoked;
      - role lists are de-duplicated and validated against KNOWN_ROLES;
      - ADMIN grants/revokes and denied attempts are written to the audit trail.
    """
    audit = AdminAuditService(db)
    requested = list(dict.fromkeys(body.roles))
    unknown = [r for r in requested if r not in KNOWN_ROLES]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown roles: {unknown}")
    if len(requested) > 1:
        raise HTTPException(status_code=400, detail="An account can have only one access role: CITIZEN or ADMIN.")

    target = await db.get(UserAccount, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    current = await db.execute(select(UserRole).where(UserRole.user_id == user_id))
    existing = {row.role: row for row in current.scalars().all()}
    had_admin = "ADMIN" in existing
    wants_admin = "ADMIN" in requested
    before = roles_state(target, existing.keys())

    if had_admin and not wants_admin:
        admin_count = (
            await db.execute(
                select(func.count())
                .select_from(UserRole)
                .where(UserRole.role == "ADMIN")
            )
        ).scalar_one()
        reason = admin_revocation_denial(admin.user_id, user_id, admin_count)
        if reason is not None:
            status_code, detail = _REVOCATION_DENIALS[reason]
            # A denied attempt is a security event worth keeping even though
            # the request fails: record it and commit before raising.
            await audit.record(
                actor=admin,
                action="ADMIN_ROLE_CHANGE_DENIED",
                entity_type="USER_ROLE",
                entity_id=user_id,
                before=before,
                after=roles_state(target, requested),
                context={"reason": reason, "requested_roles": requested},
                outcome=OUTCOME_DENIED,
            )
            await db.commit()
            db.info.pop("_post_commit_admin_stats", None)
            await invalidate_admin_stats()
            raise HTTPException(status_code=status_code, detail=detail)

    for role_name, membership in existing.items():
        if role_name not in requested:
            await db.delete(membership)
    for role_name in requested:
        if role_name not in existing:
            db.add(UserRole(user_id=user_id, role=role_name))

    await db.flush()

    if set(existing) != set(requested):
        await db.execute(delete(UserSession).where(UserSession.user_id == user_id))

    after = roles_state(target, requested)
    if wants_admin != had_admin:
        await audit.record(
            actor=admin,
            action="ADMIN_GRANTED" if wants_admin else "ADMIN_REVOKED",
            entity_type="USER_ROLE",
            entity_id=user_id,
            before=before,
            after=after,
        )
    elif set(existing) != set(requested):
        await audit.record(
            actor=admin,
            action="USER_ROLES_UPDATED",
            entity_type="USER_ROLE",
            entity_id=user_id,
            before=before,
            after=after,
        )

    return {"user_id": user_id, "roles": requested}


# ------------------------------------------------------------------
# Schemes
# ------------------------------------------------------------------


class SchemeOut(BaseModel):
    scheme_id: uuid.UUID
    scheme_name: str
    department_name: str | None = None
    scheme_category: str | None = None
    description: str | None = None
    benefit_description: str | None = None
    status: str
    official_source_url: str | None = None
    application_url: str | None = None
    target_persona: str | None = None
    rule_count: int = 0
    # Additive count for the admin table; existing consumers are unaffected.
    document_count: int = 0


class SchemeUpdate(BaseModel):
    """Metadata-only update. Eligibility rules / rule groups are intentionally
    NOT editable here; required documents are not touched either.

    All fields optional — only supplied fields change.
    """
    scheme_name: str | None = None
    department_name: str | None = None
    scheme_category: str | None = None  # AGRICULTURE|EDUCATION|... (validated)
    description: str | None = None
    benefit_description: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    # ACTIVE|INACTIVE only — EXPIRED is derived state, never set directly.
    status: str | None = None
    official_source_url: str | None = None
    application_url: str | None = None
    target_persona: str | None = None
    official_scheme_identifier: str | None = None
    source_type: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    application_window_type: str | None = None
    # Date eligibility rules were last verified against official sources.
    # Only set this when the admin has actually verified — never fabricated.
    last_verified_at: str | None = None


@router.get("/schemes", response_model=Paged)
async def admin_list_schemes(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    search: str | None = None,
    status: str | None = None,
    category: str | None = None,
    verified: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of the full scheme catalogue (active AND inactive) for the
    admin table, with rule and document counts per scheme.

    Server-side search (name / department / category), validated status and
    category filters, an honest verified/unverified filter, whitelisted
    sorting and SQL pagination. Rule contents stay read-only here (admin
    rule view: GET /schemes/{id}/rules-with-provenance).
    """
    page, size = _resolve_paging(page, page_size)
    verified_flag: bool | None = None
    if verified is not None and verified != "":
        v = verified.lower()
        if v in ("true", "1", "yes"):
            verified_flag = True
        elif v in ("false", "0", "no"):
            verified_flag = False
        else:
            raise HTTPException(
                status_code=400,
                detail="verified filter must be true or false",
            )
    try:
        items, total = await SchemeAdminService(db).list_paged(
            page=page,
            page_size=size,
            search=search,
            status=status.upper() if isinstance(status, str) and status else None,
            category=category,
            verified=verified_flag,
            sort_by=sort_by or "name",
            sort_order=sort_order or "asc",
        )
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


class SchemeCreate(BaseModel):
    """Create a scheme (catalogue + curated metadata only, no rules yet)."""
    scheme_name: str
    department_name: str | None = None
    scheme_category: str | None = None
    description: str | None = None
    benefit_description: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    status: str = "ACTIVE"
    official_source_url: str | None = None
    application_url: str | None = None
    group_combining_operator: str = "AND"
    target_persona: str | None = None
    official_scheme_identifier: str | None = None
    source_type: str | None = None  # defaults to MANUAL_SEED (honest provenance)
    source_name: str | None = None
    source_url: str | None = None
    application_window_type: str | None = None


class AdminSchemeDetailOut(SchemeOut):
    """Scheme detail with the full master record fields plus rule-group,
    rule, and document counts (rule/document contents are read via the
    dedicated endpoints; not duplicated here)."""
    start_date: Any | None = None
    end_date: Any | None = None
    last_verified_at: Any | None = None
    official_scheme_identifier: str | None = None
    source_type: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    application_window_type: str | None = None
    group_combining_operator: str = "AND"
    scheme_version: int = 1
    last_updated_at: Any | None = None
    rule_group_count: int = 0
    document_count: int = 0
    active_rule_version_id: uuid.UUID | None = None


@router.patch("/schemes/{scheme_id}", response_model=SchemeOut)
async def admin_update_scheme(
    scheme_id: uuid.UUID,
    body: SchemeUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update permitted scheme metadata. Rule tables are never touched here.

    All mutable master fields are validated server-side (vocabularies,
    http(s) URLs, name, date consistency). group_combining_operator is
    intentionally NOT editable through this endpoint — changing it changes
    eligibility outcomes and belongs to the reviewed rule-management flow.

    Verification integrity: `last_verified_at` is NOT writable here. Recording
    a verification is a deliberate, dated claim owned solely by
    POST /admin/schemes/{id}/verify (which also sets last_verified_at_ts).
    A request supplying it is rejected rather than silently ignored.

    Invalidates the scheme reference-data cache and writes a SCHEME_UPDATED
    audit record in the same transaction as the mutation.
    """
    if "last_verified_at" in body.model_fields_set:
        raise HTTPException(
            status_code=400,
            detail=(
                "last_verified_at cannot be set through a metadata update; "
                "record a verification via POST /admin/schemes/{scheme_id}/verify."
            ),
        )

    service = SchemeAdminService(db)
    try:
        before = scheme_state(await service.get(scheme_id))
        scheme = await service.update(
            scheme_id,
            scheme_name=body.scheme_name,
            department_name=body.department_name,
            scheme_category=body.scheme_category,
            description=body.description,
            benefit_description=body.benefit_description,
            start_date=_to_date("start_date", body.start_date),
            end_date=_to_date("end_date", body.end_date),
            status=body.status,
            official_source_url=body.official_source_url,
            application_url=body.application_url,
            target_persona=body.target_persona,
            official_scheme_identifier=body.official_scheme_identifier,
            source_type=body.source_type,
            source_name=body.source_name,
            source_url=body.source_url,
            application_window_type=body.application_window_type,
        )
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc

    # The scheme catalogue/detail served to citizens changed.
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_UPDATED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        after=scheme_state(scheme),
    )
    defer_all_recommendations_invalidation(db)

    rule_count_result = await db.execute(
        select(func.count())
        .select_from(SchemeEligibilityRule)
        .where(SchemeEligibilityRule.scheme_id == scheme_id)
    )
    return await _scheme_out(db, scheme_id, rule_count_result.scalar_one())


# ---------------------------
# Scheme create / detail / archive / restore / delete
# (see SchemeAdminService for validation and reference protection)
# ---------------------------


def _scheme_admin_error(exc: SchemeAdminError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _to_date(field: str, value: str | None) -> Optional[date]:
    """Parse an ISO date string (YYYY-MM-DD); None passes through."""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be an ISO date (YYYY-MM-DD), got '{value}'",
        ) from exc


async def _scheme_out(
    db: AsyncSession, scheme_id: uuid.UUID, rule_count: int = 0
) -> SchemeOut:
    scheme = await db.get(SchemeMaster, scheme_id)
    return SchemeOut(
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        department_name=scheme.department_name,
        scheme_category=scheme.scheme_category,
        description=scheme.description,
        benefit_description=scheme.benefit_description,
        status=scheme.status,
        official_source_url=scheme.official_source_url,
        application_url=scheme.application_url,
        target_persona=scheme.target_persona,
        rule_count=rule_count,
    )


@router.post("/schemes", response_model=SchemeOut, status_code=201)
async def admin_create_scheme(
    body: SchemeCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create a scheme. Catalogue/metadata only — the scheme is created
    WITHOUT eligibility rules/document definitions; an admin adds rules in
    the separate reviewed rule-management flow before citizens can be
    evaluated against it (an empty rule graph is never auto-eligible)."""
    service = SchemeAdminService(db)
    try:
        scheme = await service.create(
            scheme_name=body.scheme_name,
            department_name=body.department_name,
            scheme_category=body.scheme_category,
            description=body.description,
            benefit_description=body.benefit_description,
            start_date=_to_date("start_date", body.start_date),
            end_date=_to_date("end_date", body.end_date),
            status=body.status,
            official_source_url=body.official_source_url,
            application_url=body.application_url,
            group_combining_operator=body.group_combining_operator,
            target_persona=body.target_persona,
            official_scheme_identifier=body.official_scheme_identifier,
            source_type=body.source_type,
            source_name=body.source_name,
            source_url=body.source_url,
            application_window_type=body.application_window_type,
        )
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc

    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_CREATED",
        entity_type="SCHEME",
        entity_id=scheme.scheme_id,
        after=scheme_state(scheme),
    )
    defer_all_recommendations_invalidation(db)
    return await _scheme_out(db, scheme.scheme_id, 0)


@router.get("/schemes/{scheme_id}", response_model=AdminSchemeDetailOut)
async def admin_get_scheme(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Admin detail for one scheme (any status), always read fresh — never
    from the citizen-facing reference-data cache."""
    service = SchemeAdminService(db)
    try:
        scheme = await service.get(scheme_id)
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc

    # Groups + their rules + documents are eagerly loaded by the repository;
    # count from those to avoid an async lazy-load (would raise MissingGreenlet).
    rule_group_count = len(scheme.rule_groups)
    rule_count = sum(len(group.rules) for group in scheme.rule_groups)
    document_count = len(scheme.documents)

    return AdminSchemeDetailOut(
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        department_name=scheme.department_name,
        scheme_category=scheme.scheme_category,
        description=scheme.description,
        benefit_description=scheme.benefit_description,
        status=scheme.status,
        official_source_url=scheme.official_source_url,
        application_url=scheme.application_url,
        target_persona=scheme.target_persona,
        rule_count=rule_count,
        start_date=scheme.start_date,
        end_date=scheme.end_date,
        last_verified_at=scheme.last_verified_at,
        official_scheme_identifier=scheme.official_scheme_identifier,
        source_type=scheme.source_type,
        source_name=scheme.source_name,
        source_url=scheme.source_url,
        application_window_type=scheme.application_window_type,
        group_combining_operator=scheme.group_combining_operator,
        scheme_version=scheme.scheme_version,
        last_updated_at=scheme.last_updated_at,
        rule_group_count=rule_group_count,
        document_count=document_count,
        active_rule_version_id=scheme.active_rule_version_id,
    )


@router.post("/schemes/{scheme_id}/archive", response_model=SchemeOut)
async def admin_archive_scheme(
    scheme_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Deactivate the scheme (status -> INACTIVE). Idempotent. History,
    assessments, and provenance are never modified. Invalidates the citizen
    scheme cache (an INACTIVE scheme vanishes from citizen lists)."""
    service = SchemeAdminService(db)
    try:
        before = scheme_state(await service.get(scheme_id))
        scheme = await service.archive(scheme_id)
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_ARCHIVED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        after=scheme_state(scheme),
    )
    defer_all_recommendations_invalidation(db)
    return await _scheme_out(db, scheme.scheme_id)


@router.post("/schemes/{scheme_id}/restore", response_model=SchemeOut)
async def admin_restore_scheme(
    scheme_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Reactivate an archived scheme (status -> ACTIVE). Idempotent."""
    service = SchemeAdminService(db)
    try:
        before = scheme_state(await service.get(scheme_id))
        scheme = await service.restore(scheme_id)
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_RESTORED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        after=scheme_state(scheme),
    )
    defer_all_recommendations_invalidation(db)
    return await _scheme_out(db, scheme.scheme_id)


@router.delete("/schemes/{scheme_id}")
async def admin_delete_scheme(
    scheme_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Hard-delete a scheme ONLY when it is not referenced by assessments,
    source documents, or rule provenance (409 otherwise — archive instead).
    Invalidates the citizen scheme cache; a stale cached entry could offer a
    deleted scheme to citizens. The pre-delete record is preserved in the
    audit trail because the row itself is gone afterwards."""
    service = SchemeAdminService(db)
    try:
        before = scheme_state(await service.get(scheme_id))
        await service.delete(scheme_id)
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_DELETED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        context={"deleted": True},
    )
    defer_all_recommendations_invalidation(db)
    return {"deleted": True, "scheme_id": str(scheme_id)}


class SchemeVerify(BaseModel):
    """Explicit verification recording. Deliberately separate from the
    generic PATCH: editing scheme metadata must never silently claim the
    scheme was verified."""
    verified_on: str  # ISO date (YYYY-MM-DD)


@router.post("/schemes/{scheme_id}/verify", response_model=SchemeOut)
async def admin_verify_scheme(
    scheme_id: uuid.UUID,
    body: SchemeVerify,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Record that an admin verified the scheme's rules/metadata against
    official sources on `verified_on` (validated ISO date, not in the
    future). Sets BOTH last_verified_at and last_verified_at_ts; ordinary
    metadata edits never touch either field. Invalidates the citizen scheme
    cache (last_verified_at is shown on scheme detail) and audits the claim."""
    service = SchemeAdminService(db)
    try:
        before = scheme_state(await service.get(scheme_id))
        scheme = await service.verify(
            scheme_id, verified_on=_to_date("verified_on", body.verified_on)
        )
    except SchemeAdminError as exc:
        raise _scheme_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_VERIFIED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        after=scheme_state(scheme),
        context={"verified_on": body.verified_on},
    )
    defer_all_recommendations_invalidation(db)
    return await _scheme_out(db, scheme.scheme_id)


# ------------------------------------------------------------------
# Eligibility rule groups + rules (validated write layer in
# RuleAdminService; reads here are always fresh, never cache-served)
# ------------------------------------------------------------------


class RuleOut(BaseModel):
    rule_id: uuid.UUID
    scheme_id: uuid.UUID
    group_id: uuid.UUID
    parameter_name: str
    operator: str
    required_value: str
    rule_description: str | None = None
    rule_priority: int = 1
    failure_stage_code: str | None = None
    remedy_template: str | None = None


class RuleGroupOut(BaseModel):
    group_id: uuid.UUID
    scheme_id: uuid.UUID
    group_name: str
    intra_group_operator: str
    group_priority: int
    rules: list[RuleOut] = []


class RuleGroupCreate(BaseModel):
    group_name: str
    intra_group_operator: str = "AND"
    group_priority: int = 1


class RuleGroupUpdate(BaseModel):
    """All optional; only supplied fields change."""
    group_name: str | None = None
    intra_group_operator: str | None = None
    group_priority: int | None = None


class RuleCreate(BaseModel):
    group_id: uuid.UUID
    parameter_name: str
    operator: str
    required_value: str
    rule_description: str | None = None
    rule_priority: int = 1
    failure_stage_code: str | None = None
    remedy_template: str | None = None


class RuleUpdate(BaseModel):
    """All optional; only supplied fields change."""
    group_id: uuid.UUID | None = None
    parameter_name: str | None = None
    operator: str | None = None
    required_value: str | None = None
    rule_description: str | None = None
    rule_priority: int | None = None
    failure_stage_code: str | None = None
    remedy_template: str | None = None


class GroupCombiningOperatorUpdate(BaseModel):
    """Explicit AND<->OR switch for how the scheme's rule groups combine.
    Deliberately separate from the generic scheme PATCH (material
    eligibility change)."""
    group_combining_operator: str


def _rule_admin_error(exc: RuleAdminError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _rule_out(rule) -> RuleOut:
    return RuleOut(
        rule_id=rule.rule_id,
        scheme_id=rule.scheme_id,
        group_id=rule.group_id,
        parameter_name=rule.parameter_name,
        operator=rule.operator,
        required_value=rule.required_value,
        rule_description=rule.rule_description,
        rule_priority=rule.rule_priority,
        failure_stage_code=rule.failure_stage_code,
        remedy_template=rule.remedy_template,
    )


def _group_out(group) -> RuleGroupOut:
    return RuleGroupOut(
        group_id=group.group_id,
        scheme_id=group.scheme_id,
        group_name=group.group_name,
        intra_group_operator=group.intra_group_operator,
        group_priority=group.group_priority,
        rules=[_rule_out(r) for r in group.rules],
    )


@router.get("/schemes/{scheme_id}/rule-groups", response_model=list[RuleGroupOut])
async def admin_list_rule_groups(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List the scheme's rule groups (priority-ordered) with their nested rules."""
    service = RuleAdminService(db)
    try:
        groups = await service.list_groups(scheme_id)  # scheme validated; rules eager
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    return [_group_out(g) for g in groups]


@router.get("/schemes/{scheme_id}/rule-groups/{group_id}", response_model=RuleGroupOut)
async def admin_get_rule_group(
    scheme_id: uuid.UUID,
    group_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = RuleAdminService(db)
    try:
        group = await service.get_group(scheme_id, group_id)
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    return _group_out(group)


@router.post("/schemes/{scheme_id}/rule-groups", response_model=RuleGroupOut, status_code=201)
async def admin_create_rule_group(
    scheme_id: uuid.UUID,
    body: RuleGroupCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = RuleAdminService(db)
    try:
        group = await service.create_group(
            scheme_id,
            group_name=body.group_name,
            intra_group_operator=body.intra_group_operator,
            group_priority=body.group_priority,
        )
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_GROUP_CREATED",
        entity_type="RULE_GROUP",
        entity_id=group.group_id,
        after=rule_group_state(group),
    )
    defer_all_recommendations_invalidation(db)
    return _group_out(group)


@router.patch("/schemes/{scheme_id}/rule-groups/{group_id}", response_model=RuleGroupOut)
async def admin_update_rule_group(
    scheme_id: uuid.UUID,
    group_id: uuid.UUID,
    body: RuleGroupUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Edit a group. Changing intra_group_operator is an explicit
    eligibility-affecting change (AND <-> OR of the group's rules) —
    validated against the frozen AND|OR vocabulary."""
    service = RuleAdminService(db)
    try:
        before = rule_group_state(await service.get_group(scheme_id, group_id))
        group = await service.update_group(
            scheme_id,
            group_id,
            group_name=body.group_name,
            intra_group_operator=body.intra_group_operator,
            group_priority=body.group_priority,
        )
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_GROUP_UPDATED",
        entity_type="RULE_GROUP",
        entity_id=group_id,
        before=before,
        after=rule_group_state(group),
    )
    defer_all_recommendations_invalidation(db)
    return _group_out(group)


@router.delete("/schemes/{scheme_id}/rule-groups/{group_id}")
async def admin_delete_rule_group(
    scheme_id: uuid.UUID,
    group_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Hard-delete a group + its rules ONLY when none of its rules carries
    source provenance (409 otherwise — the citation chain must survive)."""
    service = RuleAdminService(db)
    try:
        before = rule_group_state(await service.get_group(scheme_id, group_id))
        await service.delete_group(scheme_id, group_id)
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_GROUP_DELETED",
        entity_type="RULE_GROUP",
        entity_id=group_id,
        before=before,
        context={"scheme_id": str(scheme_id)},
    )
    defer_all_recommendations_invalidation(db)
    return {"deleted": True, "group_id": str(group_id)}


@router.patch("/schemes/{scheme_id}/group-combining-operator", response_model=SchemeOut)
async def admin_set_group_combining_operator(
    scheme_id: uuid.UUID,
    body: GroupCombiningOperatorUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Switch how the scheme's groups combine (AND | OR). This is a MATERIAL
    eligibility change (every group vs any group) and lives here — never in
    the generic scheme PATCH — so it is always deliberate and vocabulary-
    validated. Invalidates the citizen scheme cache immediately."""
    existing = await db.get(SchemeMaster, scheme_id)
    before = (
        {"group_combining_operator": existing.group_combining_operator}
        if existing is not None
        else None
    )
    service = RuleAdminService(db)
    try:
        scheme = await service.set_group_combining_operator(
            scheme_id, body.group_combining_operator
        )
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="SCHEME_GROUP_OPERATOR_CHANGED",
        entity_type="SCHEME",
        entity_id=scheme_id,
        before=before,
        after={"group_combining_operator": scheme.group_combining_operator},
    )
    defer_all_recommendations_invalidation(db)
    return await _scheme_out(db, scheme.scheme_id)


@router.get("/schemes/{scheme_id}/rules", response_model=list[RuleOut])
async def admin_list_rules(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = RuleAdminService(db)
    try:
        rules = await service.list_rules(scheme_id)
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    return [_rule_out(r) for r in rules]


@router.post("/schemes/{scheme_id}/rules", response_model=RuleOut, status_code=201)
async def admin_create_rule(
    scheme_id: uuid.UUID,
    body: RuleCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create one mandatory eligibility rule inside the scheme. The rule
    becomes a hard gate the very next eligibility evaluation consumes."""
    service = RuleAdminService(db)
    try:
        rule = await service.create_rule(
            scheme_id,
            group_id=body.group_id,
            parameter_name=body.parameter_name,
            operator=body.operator,
            required_value=body.required_value,
            rule_description=body.rule_description,
            rule_priority=body.rule_priority,
            failure_stage_code=body.failure_stage_code,
            remedy_template=body.remedy_template,
        )
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_CREATED",
        entity_type="RULE",
        entity_id=rule.rule_id,
        after=rule_state(rule),
    )
    defer_all_recommendations_invalidation(db)
    return _rule_out(rule)


@router.get("/schemes/{scheme_id}/rules/{rule_id}", response_model=RuleOut)
async def admin_get_rule(
    scheme_id: uuid.UUID,
    rule_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = RuleAdminService(db)
    try:
        rule = await service.get_rule(scheme_id, rule_id)
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    return _rule_out(rule)


@router.patch("/schemes/{scheme_id}/rules/{rule_id}", response_model=RuleOut)
async def admin_update_rule(
    scheme_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: RuleUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Edit a rule. Validation runs against the EFFECTIVE (new-or-existing)
    parameter/operator/value triple, so a partial update cannot leave an
    invalid rule behind. Provenance routes are never touched."""
    service = RuleAdminService(db)
    try:
        before = rule_state(await service.get_rule(scheme_id, rule_id))
        rule = await service.update_rule(
            scheme_id,
            rule_id,
            group_id=body.group_id,
            parameter_name=body.parameter_name,
            operator=body.operator,
            required_value=body.required_value,
            rule_description=body.rule_description,
            rule_priority=body.rule_priority,
            failure_stage_code=body.failure_stage_code,
            remedy_template=body.remedy_template,
        )
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_UPDATED",
        entity_type="RULE",
        entity_id=rule_id,
        before=before,
        after=rule_state(rule),
    )
    defer_all_recommendations_invalidation(db)
    return _rule_out(rule)


@router.delete("/schemes/{scheme_id}/rules/{rule_id}")
async def admin_delete_rule(
    scheme_id: uuid.UUID,
    rule_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Hard-delete a rule ONLY when it has no source provenance (409
    otherwise). Assessment history is unaffected: past assessments snapshot
    their evidence against the scheme."""
    service = RuleAdminService(db)
    try:
        before = rule_state(await service.get_rule(scheme_id, rule_id))
        await service.delete_rule(scheme_id, rule_id)
    except RuleAdminError as exc:
        raise _rule_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="RULE_DELETED",
        entity_type="RULE",
        entity_id=rule_id,
        before=before,
        context={"scheme_id": str(scheme_id)},
    )
    defer_all_recommendations_invalidation(db)
    return {"deleted": True, "rule_id": str(rule_id)}


# ------------------------------------------------------------------
# Required documents (required-document admin over the EXISTING
# tbl_scheme_document_master, validated in DocumentAdminService)
# ------------------------------------------------------------------


class DocumentOut(BaseModel):
    document_id: uuid.UUID
    scheme_id: uuid.UUID
    document_type: str
    mandatory_flag: bool
    description: str | None = None


class DocumentCreate(BaseModel):
    document_type: str
    mandatory_flag: bool = True
    description: str | None = None


class DocumentUpdate(BaseModel):
    """All optional; only supplied fields change."""
    document_type: str | None = None
    mandatory_flag: bool | None = None
    description: str | None = None


def _document_admin_error(exc: DocumentAdminError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _document_out(document: SchemeDocumentMaster) -> DocumentOut:
    return DocumentOut(
        document_id=document.document_id,
        scheme_id=document.scheme_id,
        document_type=document.document_type,
        mandatory_flag=document.mandatory_flag,
        description=document.description,
    )


@router.get("/schemes/{scheme_id}/documents", response_model=list[DocumentOut])
async def admin_list_documents(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Required documents of the scheme (same records the citizen checklist
    reads). Reads are always fresh — never cache-served."""
    service = DocumentAdminService(db)
    try:
        documents = await service.list_documents(scheme_id)
    except DocumentAdminError as exc:
        raise _document_admin_error(exc) from exc
    return [_document_out(d) for d in documents]


@router.get("/schemes/{scheme_id}/documents/{document_id}", response_model=DocumentOut)
async def admin_get_document(
    scheme_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = DocumentAdminService(db)
    try:
        document = await service.get_document(scheme_id, document_id)
    except DocumentAdminError as exc:
        raise _document_admin_error(exc) from exc
    return _document_out(document)


@router.post(
    "/schemes/{scheme_id}/documents", response_model=DocumentOut, status_code=201
)
async def admin_create_document(
    scheme_id: uuid.UUID,
    body: DocumentCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Add a required-document requirement to the scheme. document_type is
    validated against the EXISTING type vocabulary (no invented categories),
    duplicates per (scheme, type) are refused. Changing the citizen-facing
    document checklist invalidates the scheme reference-data cache."""
    service = DocumentAdminService(db)
    try:
        document = await service.create_document(
            scheme_id,
            document_type=body.document_type,
            mandatory_flag=body.mandatory_flag,
            description=body.description,
        )
    except DocumentAdminError as exc:
        raise _document_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="DOCUMENT_CREATED",
        entity_type="DOCUMENT",
        entity_id=document.document_id,
        after=document_state(document),
    )
    defer_all_recommendations_invalidation(db)
    return _document_out(document)


@router.patch(
    "/schemes/{scheme_id}/documents/{document_id}", response_model=DocumentOut
)
async def admin_update_document(
    scheme_id: uuid.UUID,
    document_id: uuid.UUID,
    body: DocumentUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = DocumentAdminService(db)
    try:
        before = document_state(
            await service.get_document(scheme_id, document_id)
        )
        document = await service.update_document(
            scheme_id,
            document_id,
            document_type=body.document_type,
            mandatory_flag=body.mandatory_flag,
            description=body.description,
        )
    except DocumentAdminError as exc:
        raise _document_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="DOCUMENT_UPDATED",
        entity_type="DOCUMENT",
        entity_id=document_id,
        before=before,
        after=document_state(document),
    )
    defer_all_recommendations_invalidation(db)
    return _document_out(document)


@router.delete("/schemes/{scheme_id}/documents/{document_id}")
async def admin_delete_document(
    scheme_id: uuid.UUID,
    document_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Remove a required-document requirement (hard delete — the service
    documents why no persisted record references it). Invalidates the
    citizen scheme cache; a stale cached detail could keep demanding a
    document the scheme no longer requires."""
    service = DocumentAdminService(db)
    try:
        before = document_state(
            await service.get_document(scheme_id, document_id)
        )
        await service.delete_document(scheme_id, document_id)
    except DocumentAdminError as exc:
        raise _document_admin_error(exc) from exc
    defer_schemes_invalidation(db)
    await AdminAuditService(db).record(
        actor=admin,
        action="DOCUMENT_DELETED",
        entity_type="DOCUMENT",
        entity_id=document_id,
        before=before,
        context={"scheme_id": str(scheme_id)},
    )
    defer_all_recommendations_invalidation(db)
    return {"deleted": True, "document_id": str(document_id)}


# ------------------------------------------------------------------
# Scheme <-> source-document association (the EXISTING
# SchemeSourceDocument.scheme_id column, administered in
# SchemeSourceLinkService — no new table, no second source system)
# ------------------------------------------------------------------


class SourceDocumentOut(BaseModel):
    source_document_id: uuid.UUID
    source_id: uuid.UUID
    scheme_id: uuid.UUID | None = None
    document_name: str
    document_url: str
    document_type: str | None = None
    version: int
    processing_status: str | None = None
    retrieved_at: Any | None = None
    content_hash: str | None = None

    @classmethod
    def from_model(cls, d: SchemeSourceDocument) -> "SourceDocumentOut":
        return cls(
            source_document_id=d.source_document_id,
            source_id=d.source_id,
            scheme_id=d.scheme_id,
            document_name=d.document_name,
            document_url=d.document_url,
            document_type=d.document_type,
            version=d.version,
            processing_status=d.processing_status,
            retrieved_at=d.retrieved_at,
            content_hash=d.content_hash,
        )


def _scheme_source_link_error(
    exc: SchemeSourceLinkError,
) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get(
    "/schemes/{scheme_id}/source-documents",
    response_model=list[SourceDocumentOut],
)
async def admin_list_scheme_source_documents(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Source snapshot documents linked to the scheme (the association the
    provenance citation flow reads, newest first)."""
    service = SchemeSourceLinkService(db)
    try:
        documents = await service.list_for_scheme(scheme_id)
    except SchemeSourceLinkError as exc:
        raise _scheme_source_link_error(exc) from exc
    return [SourceDocumentOut.from_model(d) for d in documents]


@router.put(
    "/schemes/{scheme_id}/source-documents/{source_document_id}",
    response_model=SourceDocumentOut,
)
async def admin_link_source_document(
    scheme_id: uuid.UUID,
    source_document_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Link an existing source snapshot document to the scheme (idempotent).
    Pure association — no content, provenance, or scheme data is copied or
    changed. The association is admin-only monitoring/provenance data, not
    part of the citizen scheme catalogue, so no cache invalidation here."""
    service = SchemeSourceLinkService(db)
    try:
        before = source_document_state(
            await db.get(SchemeSourceDocument, source_document_id)
        )
        document = await service.link(scheme_id, source_document_id)
    except SchemeSourceLinkError as exc:
        raise _scheme_source_link_error(exc) from exc
    after = source_document_state(document)
    # Idempotent re-link of the same scheme is not a state change.
    if before is None or before.get("scheme_id") != after.get("scheme_id"):
        await AdminAuditService(db).record(
            actor=admin,
            action="SNAPSHOT_LINKED",
            entity_type="SCHEME_SOURCE_DOCUMENT",
            entity_id=source_document_id,
            before=before,
            after=after,
            context={"scheme_id": str(scheme_id)},
        )
    return SourceDocumentOut.from_model(document)


@router.delete(
    "/schemes/{scheme_id}/source-documents/{source_document_id}",
    response_model=SourceDocumentOut,
)
async def admin_unlink_source_document(
    scheme_id: uuid.UUID,
    source_document_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Detach a source snapshot document from the scheme. The snapshot and
    its provenance are never deleted — only the association is cleared —
    and the call is refused unless the document is currently linked to THIS
    scheme (another scheme's evidence cannot be detached through here)."""
    service = SchemeSourceLinkService(db)
    try:
        before = source_document_state(
            await db.get(SchemeSourceDocument, source_document_id)
        )
        document = await service.unlink(scheme_id, source_document_id)
    except SchemeSourceLinkError as exc:
        raise _scheme_source_link_error(exc) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="SNAPSHOT_UNLINKED",
        entity_type="SCHEME_SOURCE_DOCUMENT",
        entity_id=source_document_id,
        before=before,
        after=source_document_state(document),
        context={"scheme_id": str(scheme_id)},
    )
    return SourceDocumentOut.from_model(document)


class SubmissionOut(BaseModel):
    submission_id: uuid.UUID
    citizen_id: uuid.UUID
    citizen_name: str | None = None
    form_code: str | None = None
    form_version: int
    status: str
    completion_percentage: int
    started_at: Any
    completed_at: Any | None = None
    updated_at: Any


class AnswerOut(BaseModel):
    question_code: str | None = None
    question_text: str | None = None
    question_type: str | None = None
    value: Any = None
    source: str


class SubmissionDetailOut(BaseModel):
    submission_id: uuid.UUID
    citizen_id: uuid.UUID
    citizen_name: str | None = None
    form_code: str | None = None
    form_version: int
    status: str
    completion_percentage: int
    started_at: Any
    completed_at: Any | None = None
    updated_at: Any
    answers: list[AnswerOut] = []


@router.get("/submissions", response_model=Paged)
async def admin_list_submissions(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Read-only submission monitoring list, paginated server-side.

    Supported: validated status filter, name search (citizen full_name —
    the model has no other consistently-searchable safe field), whitelisted
    sort (updated_at | started_at | completed_at | status). Answers are
    never edited from here.
    """
    SUBMISSION_STATUSES = ("COMPLETED", "IN_PROGRESS", "DRAFT", "ABANDONED")

    page, size = _resolve_paging(page, page_size)

    filters = []
    if status is not None and status != "":
        s = status.upper()
        if s not in SUBMISSION_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status filter must be one of: " + ", ".join(SUBMISSION_STATUSES),
            )
        filters.append(FormSubmission.status == s)
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(CitizenMaster.full_name.ilike(pattern, escape="\\"))

    base = (
        select(FormSubmission, CitizenMaster, FormDefinition.form_code)
        .join(CitizenMaster, CitizenMaster.citizen_id == FormSubmission.citizen_id)
        .join(FormDefinition, FormDefinition.form_id == FormSubmission.form_id)
        .where(*filters)
    )
    total = (
        await db.execute(
            select(func.count())
            .select_from(FormSubmission)
            .join(CitizenMaster, CitizenMaster.citizen_id == FormSubmission.citizen_id)
            .join(FormDefinition, FormDefinition.form_id == FormSubmission.form_id)
            .where(*filters)
        )
    ).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {
            "updated_at": FormSubmission.updated_at,
            "started_at": FormSubmission.started_at,
            "completed_at": FormSubmission.completed_at,
            "status": FormSubmission.status,
        },
        "updated_at",
        "desc",
    )
    rows = (
        await db.execute(
            base.order_by(order, FormSubmission.submission_id)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    items = [
        SubmissionOut(
            submission_id=sub.submission_id,
            citizen_id=sub.citizen_id,
            citizen_name=citizen.full_name,
            form_code=form_code,
            form_version=sub.form_version,
            status=sub.status,
            completion_percentage=sub.completion_percentage,
            started_at=sub.started_at,
            completed_at=sub.completed_at,
            updated_at=sub.updated_at,
        )
        for sub, citizen, form_code in rows
    ]
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/submissions/{submission_id}", response_model=SubmissionDetailOut)
async def admin_submission_detail(
    submission_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Read-only detail: submission → answers, with question text for context."""
    sub_result = await db.execute(
        select(FormSubmission, CitizenMaster.full_name, FormDefinition.form_code)
        .join(CitizenMaster, CitizenMaster.citizen_id == FormSubmission.citizen_id)
        .join(FormDefinition, FormDefinition.form_id == FormSubmission.form_id)
        .where(FormSubmission.submission_id == submission_id)
    )
    row = sub_result.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    sub, citizen_name, form_code = row

    answer_result = await db.execute(
        select(FormAnswer, FormQuestion)
        .join(FormQuestion, FormQuestion.question_id == FormAnswer.question_id)
        .where(FormAnswer.submission_id == submission_id)
        .order_by(FormQuestion.display_order)
    )

    def answer_value(answer: FormAnswer, question: FormQuestion) -> Any:
        if answer.answer_text is not None:
            return answer.answer_text
        if answer.answer_number is not None:
            return answer.answer_number
        if answer.answer_decimal is not None:
            return float(answer.answer_decimal)
        if answer.answer_boolean is not None:
            return answer.answer_boolean
        if answer.answer_date is not None:
            return answer.answer_date.isoformat()
        if answer.answer_json is not None:
            return answer.answer_json
        return None

    answers = [
        AnswerOut(
            question_code=question.question_code,
            question_text=question.question_text,
            question_type=question.question_type,
            value=answer_value(answer, question),
            source=answer.source,
        )
        for answer, question in answer_result.all()
    ]

    return SubmissionDetailOut(
        submission_id=sub.submission_id,
        citizen_id=sub.citizen_id,
        citizen_name=citizen_name,
        form_code=form_code,
        form_version=sub.form_version,
        status=sub.status,
        completion_percentage=sub.completion_percentage,
        started_at=sub.started_at,
        completed_at=sub.completed_at,
        updated_at=sub.updated_at,
        answers=answers,
    )


# ------------------------------------------------------------------
# Citizen verification
# ------------------------------------------------------------------


class VerificationUpdate(BaseModel):
    # PENDING | VERIFIED — matches the citizen model's canonical statuses.
    verification_status: str


@router.patch("/citizens/{citizen_id}/verification")
async def admin_update_verification(
    citizen_id: uuid.UUID,
    body: VerificationUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Set a citizen's verification status (PENDING or VERIFIED)."""
    status = body.verification_status.upper()
    if status not in ("PENDING", "VERIFIED"):
        raise HTTPException(status_code=400, detail="verification_status must be PENDING or VERIFIED")

    citizen = await db.get(CitizenMaster, citizen_id)
    if citizen is None:
        raise HTTPException(status_code=404, detail="Citizen not found")

    before = citizen_verification_state(citizen)
    citizen.verification_status = status
    await db.flush()
    await AdminAuditService(db).record(
        actor=admin,
        action="CITIZEN_VERIFICATION_UPDATED",
        entity_type="CITIZEN",
        entity_id=citizen_id,
        before=before,
        after=citizen_verification_state(citizen),
    )
    # Commit before invalidating cache so a rolled-back transaction never evicts Redis.
    await db.commit()
    db.info.pop("_post_commit_admin_stats", None)
    await invalidate_citizen(citizen_id)
    await invalidate_admin_stats()
    return {
        "citizen_id": citizen_id,
        "verification_status": status,
    }


# ------------------------------------------------------------------
# Sources (Phase C: registry)
# ------------------------------------------------------------------


class SourceCreate(BaseModel):
    source_name: str
    source_type: str
    base_url: str
    authority_name: str | None = None
    status: str = "ACTIVE"
    org_type: str | None = None
    precedence_rank: int | None = None
    fetch_policy: str | None = None
    source_kind: str = "PORTAL"
    seed_scheme_name: str | None = None
    allowed_domains: list[str] | None = None
    monitor_interval_hours: int = 168
    crawl_max_depth: int = 3
    crawl_page_limit: int = 250


class SourceUpdate(BaseModel):
    source_name: str | None = None
    source_type: str | None = None
    base_url: str | None = None
    authority_name: str | None = None
    status: str | None = None
    org_type: str | None = None
    precedence_rank: int | None = None
    fetch_policy: str | None = None
    source_kind: str | None = None
    seed_scheme_name: str | None = None
    allowed_domains: list[str] | None = None
    monitor_interval_hours: int | None = None
    crawl_max_depth: int | None = None
    crawl_page_limit: int | None = None


class SourceOut(BaseModel):
    source_id: uuid.UUID
    source_name: str
    source_type: str
    base_url: str | None = None
    canonical_base_url: str | None = None
    authority_name: str | None = None
    org_type: str | None = None
    precedence_rank: int | None = None
    fetch_policy: str | None = None
    source_kind: str = "PORTAL"
    seed_scheme_name: str | None = None
    allowed_domains: list[str] = []
    monitor_interval_hours: int = 168
    crawl_max_depth: int = 3
    crawl_page_limit: int = 250
    status: str
    created_at: Any
    updated_at: Any | None = None
    # document_count is the snapshot count (each SchemeSourceDocument row is
    # one retrieved snapshot). resource_count is the registry size.
    document_count: int = 0
    resource_count: int = 0
    last_run_status: str | None = None
    last_run_at: Any | None = None
    last_success_at: Any | None = None
    last_failed_at: Any | None = None
    domain_warnings: list[dict[str, str]] = []
    initial_discovery_job_id: uuid.UUID | None = None


class SourceDetailOut(SourceOut):
    run_count: int = 0
    last_run_id: uuid.UUID | None = None


class DiscoveryReviewRequest(BaseModel):
    review_status: str


class SchemeIntelligenceRequest(BaseModel):
    provider: str | None = None
    force: bool = False

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, value):
        if value is not None and value.upper() not in {"GEMINI", "GROQ"}:
            raise ValueError("provider must be GEMINI or GROQ")
        return value.upper() if value else None


def _require_source_type(value: str) -> str:
    if value not in SCHEME_SOURCE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"source_type must be one of: {', '.join(SCHEME_SOURCE_TYPES)}",
        )
    return value


def _require_source_kind(value: str | None) -> str:
    kind = (value or "PORTAL").strip().upper()
    if kind not in {"PORTAL", "SCHEME_PAGE", "GR_PDF", "NOTIFICATION"}:
        raise HTTPException(status_code=400, detail="source_kind must be PORTAL, SCHEME_PAGE, GR_PDF, or NOTIFICATION")
    return kind


def _normalize_allowed_domains(base_url: str, values: list[str] | None) -> list[str]:
    base_host = (urlparse(base_url).hostname or "").lower().rstrip(".")
    domains = {base_host}
    for raw in values or []:
        value = raw.strip().lower().rstrip(".")
        try:
            ascii_value = value.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise HTTPException(status_code=400, detail="Allowed domains must be valid hostnames") from exc
        labels = ascii_value.split(".")
        valid_labels = all(
            1 <= len(label) <= 63
            and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
            for label in labels
        )
        if not ascii_value or len(ascii_value) > 253 or not valid_labels:
            raise HTTPException(status_code=400, detail="Allowed domains must be plain hostnames without schemes, paths, ports, or wildcards")
        if ascii_value.startswith(".") or ascii_value.endswith(".") or ".." in ascii_value:
            raise HTTPException(status_code=400, detail="Allowed domains must be valid hostnames")
        domains.add(ascii_value)
    if len(domains) > 50:
        raise HTTPException(status_code=400, detail="At most 50 allowed domains may be registered")
    return sorted(domains)


def _validate_discovery_limits(interval: int | None, depth: int | None, page_limit: int | None) -> None:
    if interval is not None and not 1 <= interval <= 720:
        raise HTTPException(status_code=400, detail="monitor_interval_hours must be between 1 and 720")
    if depth is not None and not 0 <= depth <= 5:
        raise HTTPException(status_code=400, detail="crawl_max_depth must be between 0 and 5")
    if page_limit is not None and not 1 <= page_limit <= 300:
        raise HTTPException(status_code=400, detail="crawl_page_limit must be between 1 and 300")


def _require_org_type(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in SCHEME_SOURCE_ORG_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"org_type must be one of: {', '.join(SCHEME_SOURCE_ORG_TYPES)}",
        )
    return value


def _require_source_name(value: str | None) -> str:
    if value is None or not value.strip():
        raise HTTPException(status_code=400, detail="source_name is required")
    name = value.strip()
    if len(name) > 255:
        raise HTTPException(
            status_code=400, detail="source_name must be at most 255 characters"
        )
    return name


def _require_http_url(field: str, value: str | None) -> str:
    """Absolute http(s) URL validation shared by source create AND update.

    Extracted so the two paths cannot diverge again (the audit found PATCH
    accepting values that POST rejected).
    """
    if value is None:
        raise HTTPException(status_code=400, detail=f"{field} is required")
    value = value.strip()
    if not value.lower().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400, detail=f"{field} must be an absolute http(s) URL"
        )
    parsed = urlparse(value)
    if parsed.username is not None or parsed.password is not None:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must not contain embedded credentials",
        )
    if not parsed.hostname:
        raise HTTPException(
            status_code=400, detail=f"{field} must contain a valid hostname"
        )
    if len(value) > 500:
        raise HTTPException(
            status_code=400, detail=f"{field} must be at most 500 characters"
        )
    return value


async def _source_name_conflict(
    db: AsyncSession,
    name: str,
    exclude_id: uuid.UUID | None = None,
) -> bool:
    query = select(SchemeSource.source_id).where(SchemeSource.source_name == name)
    if exclude_id is not None:
        query = query.where(SchemeSource.source_id != exclude_id)
    return (await db.execute(query)).scalar_one_or_none() is not None


@router.get("/sources/{source_id}", response_model=SourceDetailOut)
async def admin_source_detail(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One source with the registry/run counts the detail page needs.

    Small, fixed number of aggregate queries (4) instead of loading child
    collections; the detail page pages resources, runs and snapshots
    separately through their own endpoints.
    """
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")

    resource_count = (
        await db.execute(
            select(func.count())
            .select_from(SchemeSourceResource)
            .where(SchemeSourceResource.source_id == source_id)
        )
    ).scalar_one()
    document_count = (
        await db.execute(
            select(func.count())
            .select_from(SchemeSourceDocument)
            .where(SchemeSourceDocument.source_id == source_id)
        )
    ).scalar_one()
    run_count = (
        await db.execute(
            select(func.count())
            .select_from(SchemeIngestionRun)
            .where(SchemeIngestionRun.source_id == source_id)
        )
    ).scalar_one()

    last_run = (
        await db.execute(
            select(
                SchemeIngestionRun.ingestion_run_id,
                SchemeIngestionRun.status,
                func.coalesce(
                    SchemeIngestionRun.started_at, SchemeIngestionRun.created_at
                ),
            )
            .where(SchemeIngestionRun.source_id == source_id)
            .order_by(
                func.coalesce(
                    SchemeIngestionRun.started_at, SchemeIngestionRun.created_at
                ).desc()
            )
            .limit(1)
        )
    ).first()

    outcomes = {
        status: at
        for status, at in (
            await db.execute(
                select(
                    SchemeIngestionRun.status,
                    func.max(
                        func.coalesce(
                            SchemeIngestionRun.started_at,
                            SchemeIngestionRun.created_at,
                        )
                    ),
                )
                .where(
                    SchemeIngestionRun.source_id == source_id,
                    SchemeIngestionRun.status.in_(("COMPLETED", "FAILED")),
                )
                .group_by(SchemeIngestionRun.status)
            )
        ).all()
    }

    domain_warnings = await find_domain_warnings(
        db, source.canonical_base_url or source.base_url, exclude_source_id=source_id
    )

    return SourceDetailOut(
        source_id=source.source_id,
        source_name=source.source_name,
        source_type=source.source_type,
        base_url=source.base_url,
        canonical_base_url=source.canonical_base_url,
        authority_name=source.authority_name,
        org_type=source.org_type,
        precedence_rank=source.precedence_rank,
        fetch_policy=source.fetch_policy,
        source_kind=source.source_kind,
        seed_scheme_name=source.seed_scheme_name,
        allowed_domains=source.allowed_domains or [],
        monitor_interval_hours=source.monitor_interval_hours,
        crawl_max_depth=source.crawl_max_depth,
        crawl_page_limit=source.crawl_page_limit,
        status=source.status,
        created_at=source.created_at,
        updated_at=source.updated_at,
        document_count=document_count,
        resource_count=resource_count,
        run_count=run_count,
        last_run_id=last_run[0] if last_run else None,
        last_run_status=last_run[1] if last_run else None,
        last_run_at=last_run[2] if last_run else None,
        last_success_at=outcomes.get("COMPLETED"),
        last_failed_at=outcomes.get("FAILED"),
        domain_warnings=domain_warnings,
    )


@router.get("/sources", response_model=Paged)
async def admin_list_sources(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    search: str | None = None,
    status: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of the source registry with document counts and the latest
    run outcome. Server-side search (name + base_url), validated status
    filter, whitelisted sort. Document counts and last-run lookups are one
    grouped query each, restricted to the page's source ids (no N+1, no
    full-table loads)."""
    SOURCE_STATUSES = ("ACTIVE", "INACTIVE", "RETIRED")

    page, size = _resolve_paging(page, page_size)

    filters = []
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(
                or_(
                    SchemeSource.source_name.ilike(pattern, escape="\\"),
                    SchemeSource.base_url.ilike(pattern, escape="\\"),
                )
            )
    if status is not None and status != "":
        s = status.upper()
        if s not in SOURCE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status filter must be one of: " + ", ".join(SOURCE_STATUSES),
            )
        filters.append(SchemeSource.status == s)

    total = (
        await db.execute(select(func.count()).select_from(SchemeSource).where(*filters))
    ).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {
            "name": SchemeSource.source_name,
            "created_at": SchemeSource.created_at,
            "updated_at": SchemeSource.updated_at,
            "status": SchemeSource.status,
        },
        "created_at",
        "desc",
    )
    sources = (
        await db.execute(
            select(SchemeSource)
            .where(*filters)
            .order_by(order, SchemeSource.source_name)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).scalars().all()

    ids = [source.source_id for source in sources]
    doc_count_map: dict[uuid.UUID, int] = {}
    resource_count_map: dict[uuid.UUID, int] = {}
    last_run_times: dict[uuid.UUID, Any] = {}
    last_status_map: dict[uuid.UUID, str] = {}
    last_success_map: dict[uuid.UUID, Any] = {}
    last_failed_map: dict[uuid.UUID, Any] = {}
    if ids:
        doc_counts = await db.execute(
            select(
                SchemeSourceDocument.source_id,
                func.count(SchemeSourceDocument.source_document_id),
            )
            .where(SchemeSourceDocument.source_id.in_(ids))
            .group_by(SchemeSourceDocument.source_id)
        )
        doc_count_map = dict(doc_counts.all())

        resource_counts = await db.execute(
            select(
                SchemeSourceResource.source_id,
                func.count(SchemeSourceResource.resource_id),
            )
            .where(SchemeSourceResource.source_id.in_(ids))
            .group_by(SchemeSourceResource.source_id)
        )
        resource_count_map = dict(resource_counts.all())

        # Latest run per source (one window query, no full-table scan).
        run_ranked = (
            select(
                SchemeIngestionRun.source_id,
                SchemeIngestionRun.started_at,
                SchemeIngestionRun.created_at,
                SchemeIngestionRun.status,
                func.row_number()
                .over(
                    partition_by=SchemeIngestionRun.source_id,
                    order_by=func.coalesce(
                        SchemeIngestionRun.started_at,
                        SchemeIngestionRun.created_at,
                    ).desc(),
                )
                .label("rn"),
            )
            .where(SchemeIngestionRun.source_id.in_(ids))
            .subquery()
        )
        for row in await db.execute(
            select(
                run_ranked.c.source_id,
                run_ranked.c.started_at,
                run_ranked.c.created_at,
                run_ranked.c.status,
            ).where(run_ranked.c.rn == 1)
        ):
            source_id, started_at, created_at, run_status = row
            last_run_times[source_id] = started_at or created_at
            last_status_map[source_id] = run_status

        # Last successful / last failed attempt per source, one grouped query.
        outcome_rows = await db.execute(
            select(
                SchemeIngestionRun.source_id,
                SchemeIngestionRun.status,
                func.max(
                    func.coalesce(
                        SchemeIngestionRun.started_at, SchemeIngestionRun.created_at
                    )
                ),
            )
            .where(
                SchemeIngestionRun.source_id.in_(ids),
                SchemeIngestionRun.status.in_(("COMPLETED", "FAILED")),
            )
            .group_by(SchemeIngestionRun.source_id, SchemeIngestionRun.status)
        )
        for source_id, run_status, at in outcome_rows:
            if run_status == "COMPLETED":
                last_success_map[source_id] = at
            else:
                last_failed_map[source_id] = at

    items = [
        SourceOut(
            source_id=source.source_id,
            source_name=source.source_name,
            source_type=source.source_type,
            base_url=source.base_url,
            canonical_base_url=source.canonical_base_url,
            authority_name=source.authority_name,
            org_type=source.org_type,
            precedence_rank=source.precedence_rank,
            fetch_policy=source.fetch_policy,
            source_kind=source.source_kind,
            seed_scheme_name=source.seed_scheme_name,
            allowed_domains=source.allowed_domains or [],
            monitor_interval_hours=source.monitor_interval_hours,
            crawl_max_depth=source.crawl_max_depth,
            crawl_page_limit=source.crawl_page_limit,
            status=source.status,
            created_at=source.created_at,
            updated_at=source.updated_at,
            document_count=doc_count_map.get(source.source_id, 0),
            resource_count=resource_count_map.get(source.source_id, 0),
            last_run_status=last_status_map.get(source.source_id),
            last_run_at=last_run_times.get(source.source_id),
            last_success_at=last_success_map.get(source.source_id),
            last_failed_at=last_failed_map.get(source.source_id),
        )
        for source in sources
    ]
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.post("/sources", response_model=SourceOut)
async def admin_create_source(
    body: SourceCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Register a new scheme source.

    Name and URL validation are shared with PATCH (one validator, two paths),
    and an expected duplicate name becomes a clean 409 rather than an
    unhandled database integrity error.
    """
    name = _require_source_name(body.source_name)
    base_url = _require_http_url("base_url", body.base_url)
    try:
        canonical_base_url = canonicalize_source_url(base_url)
    except ResourceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    _require_source_type(body.source_type)
    source_kind = _require_source_kind(body.source_kind)
    _validate_discovery_limits(body.monitor_interval_hours, body.crawl_max_depth, body.crawl_page_limit)
    allowed_domains = _normalize_allowed_domains(base_url, body.allowed_domains)
    org_type = _require_org_type(body.org_type)
    if body.status not in ("ACTIVE", "INACTIVE", "RETIRED"):
        raise HTTPException(status_code=400, detail="status must be ACTIVE, INACTIVE, or RETIRED")
    if await _source_name_conflict(db, name):
        raise HTTPException(
            status_code=409,
            detail=f"A source named '{name}' already exists",
        )

    source = SchemeSource(
        source_name=name,
        source_type=body.source_type,
        base_url=base_url,
        canonical_base_url=canonical_base_url,
        authority_name=body.authority_name,
        org_type=org_type,
        precedence_rank=body.precedence_rank,
        fetch_policy=body.fetch_policy,
        source_kind=source_kind,
        seed_scheme_name=(body.seed_scheme_name or "").strip()[:255] or None,
        allowed_domains=allowed_domains,
        monitor_interval_hours=body.monitor_interval_hours,
        crawl_max_depth=body.crawl_max_depth,
        crawl_page_limit=body.crawl_page_limit,
        status=body.status,
    )
    db.add(source)
    try:
        await db.flush()
    except IntegrityError:
        # Race-safe fallback: the unique constraint is the final authority.
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A source with this name already exists",
        ) from None

    initial_discovery_job_id = None
    if source.status == "ACTIVE":
        discovery_payload = {
            "source_id": str(source.source_id),
            "max_depth": source.crawl_max_depth,
            "max_pages": source.crawl_page_limit,
            "monitoring": True,
        }
        initial_discovery_job_id = uuid.uuid4()
        db.add(BackgroundJob(
            job_id=initial_discovery_job_id,
            job_type="SOURCE_DISCOVERY",
            status="QUEUED",
            payload_json=discovery_payload,
            idempotency_key=f"source-registration:{source.source_id}",
            requested_by_user_id=admin.user_id,
            attempt_count=0,
            max_attempts=3,
        ))
        await db.flush()

    domain_warnings = await find_domain_warnings(
        db, canonical_base_url, exclude_source_id=source.source_id
    )

    await AdminAuditService(db).record(
        actor=admin,
        action="SOURCE_CREATED",
        entity_type="SOURCE",
        entity_id=source.source_id,
        after=source_state(source),
    )
    if initial_discovery_job_id:
        await AdminAuditService(db).record(
            actor=admin,
            action="SOURCE_DISCOVERY_QUEUED",
            entity_type="SOURCE",
            entity_id=source.source_id,
            after={"job_id": str(initial_discovery_job_id), "trigger": "SOURCE_REGISTERED"},
        )
    return SourceOut(
        source_id=source.source_id,
        source_name=source.source_name,
        source_type=source.source_type,
        base_url=source.base_url,
        canonical_base_url=source.canonical_base_url,
        authority_name=source.authority_name,
        org_type=source.org_type,
        precedence_rank=source.precedence_rank,
        fetch_policy=source.fetch_policy,
        source_kind=source.source_kind,
        seed_scheme_name=source.seed_scheme_name,
        allowed_domains=source.allowed_domains or [],
        monitor_interval_hours=source.monitor_interval_hours,
        crawl_max_depth=source.crawl_max_depth,
        crawl_page_limit=source.crawl_page_limit,
        status=source.status,
        created_at=source.created_at,
        updated_at=source.updated_at,
        document_count=0,
        resource_count=0,
        domain_warnings=domain_warnings,
        initial_discovery_job_id=initial_discovery_job_id,
    )


@router.patch("/sources/{source_id}", response_model=SourceOut)
async def admin_update_source(
    source_id: uuid.UUID,
    body: SourceUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update a registered source (name, URL, type, authority, status).

    The URL goes through the same absolute-http(s) validator as creation, so
    an edit can no longer store a base_url that a fetch cannot use. Existing
    snapshots keep their own document_url and are deliberately untouched.
    """
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    before = source_state(source)
    status_changed = body.status is not None and body.status != source.status

    if body.source_type is not None:
        source.source_type = _require_source_type(body.source_type)
    if body.status is not None and body.status not in ("ACTIVE", "INACTIVE", "RETIRED"):
        raise HTTPException(status_code=400, detail="status must be ACTIVE, INACTIVE, or RETIRED")

    if body.source_name is not None:
        name = _require_source_name(body.source_name)
        if name != source.source_name and await _source_name_conflict(
            db, name, exclude_id=source_id
        ):
            raise HTTPException(
                status_code=409,
                detail=f"A source named '{name}' already exists",
            )
        source.source_name = name
    if body.base_url is not None:
        source.base_url = _require_http_url("base_url", body.base_url)
        try:
            source.canonical_base_url = canonicalize_source_url(source.base_url)
        except ResourceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if body.authority_name is not None:
        source.authority_name = body.authority_name
    if body.org_type is not None:
        source.org_type = _require_org_type(body.org_type)
    if body.precedence_rank is not None:
        source.precedence_rank = body.precedence_rank
    if body.fetch_policy is not None:
        source.fetch_policy = body.fetch_policy
    if body.source_kind is not None:
        source.source_kind = _require_source_kind(body.source_kind)
    if body.seed_scheme_name is not None:
        source.seed_scheme_name = body.seed_scheme_name.strip()[:255] or None
    if body.allowed_domains is not None or body.base_url is not None:
        source.allowed_domains = _normalize_allowed_domains(source.base_url or "", body.allowed_domains if body.allowed_domains is not None else source.allowed_domains)
    _validate_discovery_limits(
        body.monitor_interval_hours if body.monitor_interval_hours is not None else source.monitor_interval_hours,
        body.crawl_max_depth if body.crawl_max_depth is not None else source.crawl_max_depth,
        body.crawl_page_limit if body.crawl_page_limit is not None else source.crawl_page_limit,
    )
    if body.monitor_interval_hours is not None:
        source.monitor_interval_hours = body.monitor_interval_hours
    if body.crawl_max_depth is not None:
        source.crawl_max_depth = body.crawl_max_depth
    if body.crawl_page_limit is not None:
        source.crawl_page_limit = body.crawl_page_limit
    if body.status is not None:
        source.status = body.status

    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A source with this name already exists",
        ) from None
    # updated_at is server-generated (onupdate); reload it inside the async
    # session so response serialization never triggers a lazy load.
    await db.refresh(source)

    domain_warnings = await find_domain_warnings(
        db, source.canonical_base_url or source.base_url, exclude_source_id=source_id
    )

    # Status transitions get their own audit action; every other edit stays
    # SOURCE_UPDATED with a full before/after snapshot either way.
    if status_changed and source.status == "ACTIVE":
        audit_action = "SOURCE_ACTIVATED"
    elif status_changed:
        audit_action = "SOURCE_DEACTIVATED"
    else:
        audit_action = "SOURCE_UPDATED"
    await AdminAuditService(db).record(
        actor=admin,
        action=audit_action,
        entity_type="SOURCE",
        entity_id=source_id,
        before=before,
        after=source_state(source),
    )
    return SourceOut(
        source_id=source.source_id,
        source_name=source.source_name,
        source_type=source.source_type,
        base_url=source.base_url,
        canonical_base_url=source.canonical_base_url,
        authority_name=source.authority_name,
        org_type=source.org_type,
        precedence_rank=source.precedence_rank,
        fetch_policy=source.fetch_policy,
        source_kind=source.source_kind,
        seed_scheme_name=source.seed_scheme_name,
        allowed_domains=source.allowed_domains or [],
        monitor_interval_hours=source.monitor_interval_hours,
        crawl_max_depth=source.crawl_max_depth,
        crawl_page_limit=source.crawl_page_limit,
        status=source.status,
        created_at=source.created_at,
        updated_at=source.updated_at,
        domain_warnings=domain_warnings,
    )


# ------------------------------------------------------------------
# Resources (Phase 3B / Task 1G) — registry metadata only.
# No fetching/crawling: snapshots are created only by the ingestion layer.
# ------------------------------------------------------------------


class ResourceCreate(BaseModel):
    resource_name: str
    resource_url: str
    resource_type: str
    language: str | None = None
    status: str = "ACTIVE"
    fetch_method: str | None = None
    is_application_portal: bool = False
    notes: str | None = None


class ResourceCreateGlobal(ResourceCreate):
    """Resource creation from the global Resources page (source chosen in
    the form) rather than from a source-scoped screen."""

    source_id: uuid.UUID


class ResourceUpdate(BaseModel):
    resource_name: str | None = None
    resource_url: str | None = None
    resource_type: str | None = None
    language: str | None = None
    status: str | None = None
    fetch_method: str | None = None
    is_application_portal: bool | None = None
    notes: str | None = None


class ResourceOut(BaseModel):
    resource_id: uuid.UUID
    source_id: uuid.UUID
    resource_name: str
    resource_url: str
    raw_resource_url: str | None = None
    resource_type: str
    language: str | None = None
    status: str | None = None
    fetch_method: str | None = None
    is_application_portal: bool | None = None
    discovered_at: Any | None = None
    last_checked_at: Any | None = None
    notes: str | None = None
    created_at: Any
    updated_at: Any | None = None
    # Joined for list/detail convenience; never exposes credentials.
    source_name: str | None = None

    @classmethod
    def from_model(
        cls, r: SchemeSourceResource, source_name: str | None = None
    ) -> "ResourceOut":
        return cls(
            resource_id=r.resource_id,
            source_id=r.source_id,
            source_name=source_name,
            resource_name=r.resource_name,
            resource_url=r.resource_url,
            raw_resource_url=r.raw_resource_url,
            resource_type=r.resource_type,
            language=r.language,
            status=r.status,
            fetch_method=r.fetch_method,
            is_application_portal=r.is_application_portal,
            discovered_at=r.discovered_at,
            last_checked_at=r.last_checked_at,
            notes=r.notes,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )


class ResourceDetailOut(ResourceOut):
    snapshot_count: int = 0
    run_count: int = 0
    last_snapshot_at: Any | None = None


def _resource_error(exc: ResourceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _create_resource(
    db: AsyncSession,
    admin: UserAccount,
    source_id: uuid.UUID,
    body: ResourceCreate,
) -> ResourceOut:
    """Shared implementation for source-scoped and global resource creation."""
    service = ResourceService(db)
    try:
        resource = await service.create(
            source_id,
            resource_name=body.resource_name,
            resource_url=body.resource_url,
            resource_type=body.resource_type,
            language=body.language,
            status=body.status,
            fetch_method=body.fetch_method,
            is_application_portal=body.is_application_portal,
            notes=body.notes,
        )
    except ResourceError as exc:
        raise _resource_error(exc) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="RESOURCE_CREATED",
        entity_type="SOURCE_RESOURCE",
        entity_id=resource.resource_id,
        after=resource_state(resource),
    )
    return ResourceOut.from_model(resource)


@router.post(
    "/sources/{source_id}/resources",
    response_model=ResourceOut,
    status_code=201,
)
async def admin_create_resource(
    source_id: uuid.UUID,
    body: ResourceCreate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Register a logical resource (catalogue page, PDF, portal, ...) under a source."""
    return await _create_resource(db, admin, source_id, body)


@router.post("/resources", response_model=ResourceOut, status_code=201)
async def admin_create_resource_global(
    body: ResourceCreateGlobal,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Register a resource from the global Resources page (explicit source_id)."""
    return await _create_resource(db, admin, body.source_id, body)


@router.get("/resources", response_model=Paged)
async def admin_list_resources(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    search: str | None = None,
    source_id: uuid.UUID | None = None,
    status: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of the resource registry with its parent source name.

    Server-side page/search/filter/sort; the source name comes from a join
    (no per-row lookup), and nothing content-bearing is selected.
    """
    page, size = _resolve_paging(page, page_size)

    filters = []
    if source_id is not None:
        # A filter naming a source that does not exist is an invalid
        # relationship, not an empty page (matches the pre-Chunk-3 contract).
        if await db.get(SchemeSource, source_id) is None:
            raise HTTPException(status_code=404, detail="Source not found")
        filters.append(SchemeSourceResource.source_id == source_id)
    if status is not None and status != "":
        s = status.upper()
        if s not in RESOURCE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status filter must be one of: " + ", ".join(RESOURCE_STATUSES),
            )
        filters.append(SchemeSourceResource.status == s)
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(
                or_(
                    SchemeSourceResource.resource_name.ilike(pattern, escape="\\"),
                    SchemeSourceResource.resource_url.ilike(pattern, escape="\\"),
                )
            )

    total = (
        await db.execute(
            select(func.count()).select_from(SchemeSourceResource).where(*filters)
        )
    ).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {
            "name": SchemeSourceResource.resource_name,
            "created_at": SchemeSourceResource.created_at,
            "status": SchemeSourceResource.status,
        },
        "created_at",
        "desc",
    )
    rows = (
        await db.execute(
            select(SchemeSourceResource, SchemeSource.source_name)
            .join(SchemeSource, SchemeSource.source_id == SchemeSourceResource.source_id)
            .where(*filters)
            .order_by(order, SchemeSourceResource.resource_name)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    items = [
        ResourceOut.from_model(resource, source_name)
        for resource, source_name in rows
    ]
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/resources/{resource_id}", response_model=ResourceDetailOut)
async def admin_get_resource(
    resource_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Resource metadata + snapshot/run counts for the detail page."""
    row = (
        await db.execute(
            select(SchemeSourceResource, SchemeSource.source_name)
            .join(SchemeSource, SchemeSource.source_id == SchemeSourceResource.source_id)
            .where(SchemeSourceResource.resource_id == resource_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    resource, source_name = row

    snapshot_count, last_snapshot_at = (
        await db.execute(
            select(
                func.count(SchemeSourceDocument.source_document_id),
                func.max(SchemeSourceDocument.retrieved_at),
            ).where(SchemeSourceDocument.resource_id == resource_id)
        )
    ).one()
    run_count = (
        await db.execute(
            select(func.count(func.distinct(SchemeIngestionItem.ingestion_run_id))).where(
                SchemeIngestionItem.resource_id == resource_id
            )
        )
    ).scalar_one()

    base = ResourceOut.from_model(resource, source_name)
    return ResourceDetailOut(
        **base.model_dump(),
        snapshot_count=snapshot_count or 0,
        run_count=run_count or 0,
        last_snapshot_at=last_snapshot_at,
    )


@router.patch("/resources/{resource_id}", response_model=ResourceOut)
async def admin_update_resource(
    resource_id: uuid.UUID,
    body: ResourceUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update resource metadata (name, URL, type, language, status, notes).

    Setting status=INACTIVE is the supported way to pause a resource;
    retiring has its own audited action. Physical deletion is deliberately
    not exposed because snapshots/items reference the resource.
    """
    service = ResourceService(db)
    try:
        before = resource_state(await service.get(resource_id))
        resource = await service.update(
            resource_id,
            resource_name=body.resource_name,
            resource_url=body.resource_url,
            resource_type=body.resource_type,
            language=body.language,
            status=body.status,
            fetch_method=body.fetch_method,
            is_application_portal=body.is_application_portal,
            notes=body.notes,
        )
    except ResourceError as exc:
        raise _resource_error(exc) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="RESOURCE_UPDATED",
        entity_type="SOURCE_RESOURCE",
        entity_id=resource_id,
        before=before,
        after=resource_state(resource),
    )
    source_name = (
        await db.execute(
            select(SchemeSource.source_name).where(
                SchemeSource.source_id == resource.source_id
            )
        )
    ).scalar_one_or_none()
    return ResourceOut.from_model(resource, source_name)


@router.post("/resources/{resource_id}/retire", response_model=ResourceOut)
async def admin_retire_resource(
    resource_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Retire a resource (status=RETIRED). Idempotent: retiring an already
    retired resource changes nothing and writes no duplicate audit row.

    History is preserved: existing snapshots keep their resource link and
    items keep pointing at the resource.
    """
    service = ResourceService(db)
    try:
        resource = await service.get(resource_id)
        before = resource_state(resource)
        if resource.status == "RETIRED":
            return ResourceOut.from_model(resource)
        resource = await service.update(resource_id, status="RETIRED")
    except ResourceError as exc:
        raise _resource_error(exc) from exc

    await AdminAuditService(db).record(
        actor=admin,
        action="RESOURCE_RETIRED",
        entity_type="SOURCE_RESOURCE",
        entity_id=resource_id,
        before=before,
        after=resource_state(resource),
    )
    source_name = (
        await db.execute(
            select(SchemeSource.source_name).where(
                SchemeSource.source_id == resource.source_id
            )
        )
    ).scalar_one_or_none()
    return ResourceOut.from_model(resource, source_name)


# ------------------------------------------------------------------
# Manual ingestion (Phase C2)
# ------------------------------------------------------------------


@router.post("/sources/{source_id}/fetch")
async def admin_fetch_source(
    source_id: uuid.UUID,
    force: bool = Query(default=False),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Trigger one manual ingestion run.

    One ingestion ITEM per ACTIVE resource (or the source base_url when the
    registry has no active resources yet). Each item stores status, HTTP
    evidence and the snapshot it produced; run counters aggregate them.
    Unchanged snapshots (matching SHA-256) are skipped unless ``force=true``.
    Never modifies scheme or rule data — the run stops at the raw snapshot
    layer by design. The attempt (including a failed fetch) is audited with
    its outcome and run summary.
    """
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")

    has_active_resource = (
        await db.execute(
            select(SchemeSourceResource.resource_id)
            .where(
                SchemeSourceResource.source_id == source_id,
                SchemeSourceResource.status == "ACTIVE",
            )
            .limit(1)
        )
    ).scalar_one_or_none() is not None
    if not has_active_resource and not source.base_url:
        raise HTTPException(
            status_code=400,
            detail="Source has no base_url and no ACTIVE resources to fetch",
        )

    before = source_state(source)
    try:
        run = await run_manual_fetch(db, source, force=force)
    except IngestionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    skipped_unchanged = getattr(run, "_skipped_unchanged", 0)
    await AdminAuditService(db).record(
        actor=admin,
        action="SOURCE_FETCHED",
        entity_type="SOURCE",
        entity_id=source_id,
        before=before,
        after={
            "ingestion_run_id": str(run.ingestion_run_id),
            "status": run.status,
            "records_created": run.records_created,
            "skipped_unchanged": skipped_unchanged,
            "force": force,
            "error_summary": run.error_summary,
        },
        outcome=OUTCOME_SUCCESS if run.status == "COMPLETED" else OUTCOME_FAILED,
    )

    return {
        "ingestion_run_id": run.ingestion_run_id,
        "source_id": source.source_id,
        "status": run.status,
        "error_summary": run.error_summary,
        "records_discovered": run.records_discovered,
        "records_created": run.records_created,
        "records_failed": run.records_failed,
        "skipped_unchanged": skipped_unchanged,
        "completed_at": run.completed_at,
    }


@router.post("/resources/{resource_id}/fetch")
async def admin_fetch_resource(
    resource_id: uuid.UUID,
    force: bool = Query(default=False),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Trigger one manual ingestion run scoped to a single ACTIVE resource.

    Reuses ``run_manual_fetch`` so SSRF/DNS-rebinding checks, size limits,
    SHA-256 idempotency, and audit evidence behave identically to source-wide
    fetches without duplicating ingestion logic.
    """
    resource = await db.get(SchemeSourceResource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    source = await db.get(SchemeSource, resource.source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if resource.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Resource is not ACTIVE")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")

    before = resource_state(resource)
    try:
        run = await run_manual_fetch(db, source, resources=[resource], force=force)
    except IngestionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    skipped_unchanged = getattr(run, "_skipped_unchanged", 0)
    await AdminAuditService(db).record(
        actor=admin,
        action="RESOURCE_FETCHED",
        entity_type="SOURCE_RESOURCE",
        entity_id=resource_id,
        before=before,
        after={
            "ingestion_run_id": str(run.ingestion_run_id),
            "source_id": str(source.source_id),
            "status": run.status,
            "records_created": run.records_created,
            "skipped_unchanged": skipped_unchanged,
            "force": force,
            "error_summary": run.error_summary,
        },
        outcome=OUTCOME_SUCCESS if run.status == "COMPLETED" else OUTCOME_FAILED,
    )

    return {
        "ingestion_run_id": run.ingestion_run_id,
        "source_id": source.source_id,
        "resource_id": resource.resource_id,
        "status": run.status,
        "error_summary": run.error_summary,
        "records_discovered": run.records_discovered,
        "records_created": run.records_created,
        "records_failed": run.records_failed,
        "skipped_unchanged": skipped_unchanged,
        "completed_at": run.completed_at,
    }


@router.post("/sources/{source_id}/fetch-jobs", status_code=202)
async def admin_enqueue_source_fetch(
    source_id: uuid.UUID,
    force: bool = Query(default=False),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Queue the existing manual source fetch pipeline; snapshots remain unchanged."""
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")
    has_resource = (await db.execute(select(SchemeSourceResource.resource_id).where(
        SchemeSourceResource.source_id == source_id, SchemeSourceResource.status == "ACTIVE"
    ).limit(1))).scalar_one_or_none() is not None
    if not has_resource and not source.base_url:
        raise HTTPException(status_code=400, detail="Source has no base_url and no ACTIVE resources to fetch")
    key = (idempotency_key or str(uuid.uuid4())).strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=400, detail="Idempotency-Key must be 1-160 characters")
    if not has_resource:
        # A registered website with no catalogue resources must be discovered
        # first. SOURCE_FETCH on an empty resource set only creates a zero-item
        # ingestion run, which looked like Fetch now had done nothing.
        payload = {"source_id": str(source_id), "max_depth": source.crawl_max_depth,
                   "max_pages": source.crawl_page_limit}
        inserted = await db.execute(
            insert(BackgroundJob)
            .values(job_id=uuid.uuid4(), job_type="SOURCE_DISCOVERY", status="QUEUED",
                    payload_json=payload, idempotency_key=key, requested_by_user_id=admin.user_id,
                    attempt_count=0, max_attempts=3)
            .on_conflict_do_nothing(index_elements=[BackgroundJob.idempotency_key])
            .returning(BackgroundJob.job_id)
        )
        created_id = inserted.scalar_one_or_none()
        if created_id is None:
            job = (await db.execute(select(BackgroundJob).where(
                BackgroundJob.idempotency_key == key
            ))).scalar_one_or_none()
            if (job is None or job.requested_by_user_id != admin.user_id
                    or job.job_type != "SOURCE_DISCOVERY" or job.payload_json != payload):
                raise HTTPException(status_code=409, detail="Idempotency key was used for a different request")
        else:
            job = await db.get(BackgroundJob, created_id)
        await AdminAuditService(db).record(
            actor=admin, action="SOURCE_DISCOVERY_QUEUED", entity_type="SOURCE",
            entity_id=source_id, after={"job_id": str(job.job_id), "trigger": "FETCH_NOW_NO_RESOURCES", **payload})
        return job_out(job)
    try:
        job = await enqueue_ingestion_job(db, job_type="SOURCE_FETCH", source_id=source_id, resource_id=None,
                                          force=force, requester=admin, idempotency_key=key)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await AdminAuditService(db).record(actor=admin, action="SOURCE_FETCH_QUEUED", entity_type="SOURCE",
                                       entity_id=source_id, after={"job_id": str(job.job_id), "force": force})
    return job_out(job)


@router.post("/resources/{resource_id}/fetch-jobs", status_code=202)
async def admin_enqueue_resource_fetch(
    resource_id: uuid.UUID,
    force: bool = Query(default=False),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    resource = await db.get(SchemeSourceResource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    source = await db.get(SchemeSource, resource.source_id)
    if source is None or source.status != "ACTIVE" or resource.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source and resource must be ACTIVE")
    key = (idempotency_key or str(uuid.uuid4())).strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=400, detail="Idempotency-Key must be 1-160 characters")
    try:
        job = await enqueue_ingestion_job(db, job_type="RESOURCE_FETCH", source_id=source.source_id,
                                          resource_id=resource_id, force=force, requester=admin,
                                          idempotency_key=key)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await AdminAuditService(db).record(actor=admin, action="RESOURCE_FETCH_QUEUED", entity_type="SOURCE_RESOURCE",
                                       entity_id=resource_id, after={"job_id": str(job.job_id), "force": force})
    return job_out(job)


@router.post("/sources/{source_id}/discover", status_code=202)
async def admin_enqueue_source_discovery(
    source_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Queue bounded source discovery; crawling and downloads happen in workers."""
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")
    if not source.base_url:
        raise HTTPException(status_code=400, detail="Source has no official base_url")
    key = (idempotency_key or str(uuid.uuid4())).strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=400, detail="Idempotency-Key must be 1-160 characters")
    payload = {"source_id": str(source_id), "max_depth": source.crawl_max_depth, "max_pages": source.crawl_page_limit}
    insert_result = await db.execute(
        insert(BackgroundJob)
        .values(job_id=uuid.uuid4(), job_type="SOURCE_DISCOVERY", status="QUEUED", payload_json=payload,
                idempotency_key=key, requested_by_user_id=admin.user_id, attempt_count=0, max_attempts=3)
        .on_conflict_do_nothing(index_elements=[BackgroundJob.idempotency_key])
        .returning(BackgroundJob.job_id)
    )
    created_id = insert_result.scalar_one_or_none()
    if created_id is None:
        job = (await db.execute(select(BackgroundJob).where(BackgroundJob.idempotency_key == key))).scalar_one_or_none()
        if job is None or job.requested_by_user_id != admin.user_id or job.job_type != "SOURCE_DISCOVERY" or job.payload_json != payload:
            raise HTTPException(status_code=409, detail="Idempotency key was used for a different request")
    else:
        job = await db.get(BackgroundJob, created_id)
    await AdminAuditService(db).record(actor=admin, action="SOURCE_DISCOVERY_QUEUED", entity_type="SOURCE",
                                       entity_id=source_id, after={"job_id": str(job.job_id), **payload})
    return job_out(job)


@router.get("/discovery-candidates")
async def admin_list_discovery_candidates(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    review_status: str | None = None,
    candidate_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    from sqlalchemy.orm import selectinload
    page, size = _resolve_paging(page, page_size)
    stmt = select(SchemeDiscoveryCandidate, SchemeSource.source_name).join(
        SchemeSource, SchemeSource.source_id == SchemeDiscoveryCandidate.source_id
    ).options(selectinload(SchemeDiscoveryCandidate.documents))
    count_stmt = select(func.count()).select_from(SchemeDiscoveryCandidate)
    if candidate_id is not None:
        stmt = stmt.where(SchemeDiscoveryCandidate.candidate_id == candidate_id)
        count_stmt = count_stmt.where(SchemeDiscoveryCandidate.candidate_id == candidate_id)
    if review_status:
        if review_status not in {"DISCOVERED", "SELECTED", "EXCLUDED"}:
            raise HTTPException(status_code=400, detail="Unsupported discovery review status")
        stmt = stmt.where(SchemeDiscoveryCandidate.review_status == review_status)
        count_stmt = count_stmt.where(SchemeDiscoveryCandidate.review_status == review_status)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (await db.execute(stmt.order_by(SchemeDiscoveryCandidate.discovery_timestamp.desc())
                             .offset((page - 1) * size).limit(size))).all()
    items = []
    for candidate, source_name in rows:
        items.append({
            "candidate_id": candidate.candidate_id, "source_id": candidate.source_id,
            "discovery_job_id": candidate.discovery_job_id,
            "source_name": source_name, "scheme_name": candidate.scheme_name,
            "department_name": candidate.department_name, "scheme_url": candidate.scheme_url,
            "source_url": candidate.source_url, "discovery_timestamp": candidate.discovery_timestamp,
            "processing_status": candidate.processing_status, "review_status": candidate.review_status,
            "match_status": candidate.match_status, "match_confidence": candidate.match_confidence,
            "matched_scheme_id": candidate.matched_scheme_id, "error_detail": candidate.error_detail,
            "documents": [{"discovery_document_id": doc.discovery_document_id, "document_url": doc.document_url,
                           "document_title": doc.document_title, "document_type": doc.document_type,
                           "status": doc.status, "error_detail": doc.error_detail,
                           "source_document_id": doc.source_document_id, "resource_id": doc.resource_id}
                          for doc in candidate.documents],
        })
    return Paged(items=items, total=total, page=page, page_size=size, total_pages=_total_pages(total, size))


@router.patch("/discovery-candidates/{candidate_id}")
async def admin_review_discovery_candidate(
    candidate_id: uuid.UUID,
    body: DiscoveryReviewRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    if body.review_status not in {"SELECTED", "EXCLUDED"}:
        raise HTTPException(status_code=400, detail="review_status must be SELECTED or EXCLUDED")
    candidate = await db.get(SchemeDiscoveryCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Discovery candidate not found")
    before = {"review_status": candidate.review_status}
    candidate.review_status = body.review_status
    await AdminAuditService(db).record(actor=admin, action=f"DISCOVERY_CANDIDATE_{body.review_status}",
                                       entity_type="SCHEME_DISCOVERY_CANDIDATE", entity_id=candidate_id,
                                       before=before, after={"review_status": candidate.review_status})
    return {"candidate_id": candidate_id, "review_status": candidate.review_status}


@router.post("/discovery-candidates/{candidate_id}/extract-intelligence", status_code=202)
async def admin_queue_scheme_intelligence(
    candidate_id: uuid.UUID,
    body: SchemeIntelligenceRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    candidate = await db.get(SchemeDiscoveryCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Discovery candidate not found")
    from app.services.scheme_intelligence_queue_service import queue_candidate_intelligence
    try:
        run, job, reused = await queue_candidate_intelligence(
            db, candidate, requester_user_id=admin.user_id,
            provider=body.provider, force=body.force,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reused:
        return {"run_id": run.run_id, "job": job_out(job), "status": run.status, "reused": True}
    await AdminAuditService(db).record(actor=admin, action="SCHEME_INTELLIGENCE_QUEUED",
        entity_type="SCHEME_DISCOVERY_CANDIDATE", entity_id=candidate_id,
        after={"job_id": str(job.job_id), "run_id": str(run.run_id), "provider": body.provider})
    return {"run_id": run.run_id, "job": job_out(job), "status": run.status}


@router.get("/scheme-intelligence/runs")
async def admin_list_scheme_intelligence_runs(
    candidate_id: uuid.UUID | None = None, limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> Any:
    stmt = select(SchemeIntelligenceRun).order_by(SchemeIntelligenceRun.created_at.desc()).limit(limit)
    if candidate_id:
        stmt = stmt.where(SchemeIntelligenceRun.discovery_candidate_id == candidate_id)
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [{"run_id": r.run_id, "candidate_id": r.discovery_candidate_id,
        "job_id": r.background_job_id, "status": r.status, "provider": r.provider_preference,
        "progress": r.progress_json, "result": r.result_json, "error": r.error_detail,
        "created_at": r.created_at, "completed_at": r.completed_at} for r in rows]}


@router.get("/scheme-intelligence/runs/{run_id}")
async def admin_get_scheme_intelligence_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> Any:
    run = await db.get(SchemeIntelligenceRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Scheme intelligence run not found")
    return {"run_id": run.run_id, "candidate_id": run.discovery_candidate_id,
        "job_id": run.background_job_id, "status": run.status, "schema_version": run.schema_version,
        "provider": run.provider_preference, "progress": run.progress_json,
        "result": run.result_json, "error": run.error_detail,
        "created_at": run.created_at, "started_at": run.started_at, "completed_at": run.completed_at}


@router.post("/scheme-intelligence/runs/{run_id}/retry", status_code=202)
async def admin_retry_scheme_intelligence_run(
    run_id: uuid.UUID, admin: UserAccount = Depends(require_admin), db: AsyncSession = Depends(get_db),
) -> Any:
    prior = await db.get(SchemeIntelligenceRun, run_id)
    if prior is None:
        raise HTTPException(status_code=404, detail="Scheme intelligence run not found")
    job = await db.get(BackgroundJob, prior.background_job_id)
    if prior.status != "FAILED" or job is None:
        raise HTTPException(status_code=409, detail="Only failed extraction runs can be retried")
    new_job_id, new_run_id = uuid.uuid4(), uuid.uuid4()
    payload = {"run_id": str(new_run_id)}
    new_job = BackgroundJob(job_id=new_job_id, job_type="SCHEME_INTELLIGENCE", status="QUEUED",
        payload_json=payload, idempotency_key=f"scheme-intelligence-retry:{run_id}:{uuid.uuid4()}",
        requested_by_user_id=admin.user_id, retry_parent_job_id=job.job_id,
        attempt_count=0, max_attempts=3, progress_json={"stage": "queued"})
    db.add(new_job)
    await db.flush()
    new_run = SchemeIntelligenceRun(run_id=new_run_id, discovery_candidate_id=prior.discovery_candidate_id,
        background_job_id=new_job_id, requested_by_user_id=admin.user_id,
        provider_preference=prior.provider_preference, status="QUEUED",
        progress_json={"stage": "queued"})
    db.add(new_run)
    await AdminAuditService(db).record(actor=admin, action="SCHEME_INTELLIGENCE_RETRIED",
        entity_type="SCHEME_INTELLIGENCE_RUN", entity_id=run_id,
        before={"run_id": str(run_id)}, after={"run_id": str(new_run_id), "job_id": str(new_job_id)})
    return {"run_id": new_run_id, "job": job_out(new_job), "status": new_run.status}


@router.get("/jobs")
async def admin_list_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> Any:
    stmt = select(BackgroundJob).order_by(BackgroundJob.created_at.desc()).limit(limit)
    if status_filter:
        if status_filter not in {"QUEUED", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING", "RETRY_WAIT", "SUCCEEDED", "FAILED"}:
            raise HTTPException(status_code=400, detail="Unsupported job status")
        stmt = stmt.where(BackgroundJob.status == status_filter)
    jobs = (await db.execute(stmt)).scalars().all()
    return {"items": [job_out(job) for job in jobs], "count": len(jobs)}


@router.get("/jobs/{job_id}")
async def admin_get_job(job_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> Any:
    from sqlalchemy.orm import selectinload
    job = (await db.execute(select(BackgroundJob).options(selectinload(BackgroundJob.attempts))
                            .where(BackgroundJob.job_id == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job_out(job, include_attempts=True)


@router.post("/jobs/{job_id}/retry", status_code=202)
async def admin_retry_discovery_job(
    job_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    job = await db.get(BackgroundJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.job_type != "SOURCE_DISCOVERY" or job.status != "FAILED":
        raise HTTPException(status_code=400, detail="Only failed source discovery jobs can be retried")
    new_job = BackgroundJob(job_id=uuid.uuid4(), job_type=job.job_type, status="QUEUED",
                           payload_json=job.payload_json, idempotency_key=f"retry:{uuid.uuid4()}",
                           requested_by_user_id=admin.user_id, retry_parent_job_id=job.job_id,
                           attempt_count=0, max_attempts=3)
    db.add(new_job)
    await db.flush()
    await AdminAuditService(db).record(actor=admin, action="SOURCE_DISCOVERY_RETRIED", entity_type="BACKGROUND_JOB",
                                       entity_id=new_job.job_id, before={"job_id": str(job.job_id)},
                                       after={"job_id": str(new_job.job_id), "source_id": job.payload_json.get("source_id")})
    return job_out(new_job)


async def _validate_optional_source_links(
    db: AsyncSession,
    source_id: uuid.UUID,
    scheme_id: uuid.UUID | None,
    resource_id: uuid.UUID | None,
) -> None:
    if scheme_id is not None and await db.get(SchemeMaster, scheme_id) is None:
        raise HTTPException(status_code=404, detail="Scheme not found")
    if resource_id is not None:
        res = await db.get(SchemeSourceResource, resource_id)
        if res is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        if res.source_id != source_id:
            raise HTTPException(
                status_code=400, detail="Resource does not belong to this source"
            )


class ManualTextSubmissionRequest(BaseModel):
    document_name: str
    raw_text: str
    language: str = "en"
    scheme_id: uuid.UUID | None = None
    resource_id: uuid.UUID | None = None
    document_type: str | None = None
    reference_url: str | None = None
    published_at: date | None = None


@router.post("/sources/{source_id}/upload-pdf", status_code=201)
async def admin_upload_source_pdf(
    source_id: uuid.UUID,
    file: UploadFile = File(...),
    scheme_id: uuid.UUID | None = Form(default=None),
    resource_id: uuid.UUID | None = Form(default=None),
    document_name: str | None = Form(default=None),
    scheme_name: str | None = Form(default=None),
    document_type: str | None = Form(default=None),
    language: str = Form(default="en"),
    document_url: str | None = Form(default=None),
    published_at: date | None = Form(default=None),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Upload an official government PDF directly under an ACTIVE source."""
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")
    if document_url:
        document_url = _require_http_url("document_url", document_url)
    await _validate_optional_source_links(db, source_id, scheme_id, resource_id)
    candidate_url = document_url or source.base_url or source.canonical_base_url
    if candidate_url is None and resource_id is not None:
        linked_resource = await db.get(SchemeSourceResource, resource_id)
        candidate_url = linked_resource.resource_url if linked_resource else None
    if not candidate_url:
        raise HTTPException(status_code=400, detail="Register an official source URL or select a source resource before uploading a discovery PDF")

    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_CONTENT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded PDF exceeds maximum size ({MAX_CONTENT_BYTES} bytes)",
            )
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)

    try:
        document = await ingest_manual_pdf_upload(
            db,
            source=source,
            raw_bytes=raw_bytes,
            filename=file.filename or "uploaded.pdf",
            document_name=document_name,
            document_type=document_type,
            language=language,
            scheme_id=scheme_id,
            resource_id=resource_id,
            document_url=document_url,
            published_at=published_at,
        )
    except IngestionError as exc:
        raise HTTPException(
            status_code=exc.http_status or 400,
            detail=exc.detail,
        ) from exc

    candidate_name = (scheme_name or document_name or file.filename or source.source_name).strip()[:255] or source.source_name
    normalized_candidate_url = (
        normalize_resource_url(candidate_url)[:900]
        + f"#manual-upload-{uuid.uuid5(uuid.NAMESPACE_URL, candidate_name.casefold()).hex}"
    )[:1000]
    candidate = (await db.execute(select(SchemeDiscoveryCandidate).where(
        SchemeDiscoveryCandidate.source_id == source_id,
        SchemeDiscoveryCandidate.normalized_url == normalized_candidate_url,
    ))).scalar_one_or_none()
    if candidate is None:
        from app.services.scheme_source_discovery_service import _existing_scheme_match

        matched_id, match_status, match_confidence = await _existing_scheme_match(db, candidate_name)
        candidate = SchemeDiscoveryCandidate(
            source_id=source_id,
            source_resource_id=resource_id,
            matched_scheme_id=matched_id,
            scheme_name=candidate_name,
            department_name=source.authority_name,
            scheme_url=candidate_url[:1000],
            normalized_url=normalized_candidate_url,
            source_url=(source.base_url or source.canonical_base_url or candidate_url)[:1000],
            processing_status="READY_FOR_EXTRACTION",
            review_status="DISCOVERED",
            match_status=match_status,
            match_confidence=match_confidence,
            evidence_json={"method": "ADMIN_UPLOADED_OFFICIAL_PDF", "source_document_id": str(document.source_document_id)},
        )
        db.add(candidate)
        await db.flush()
    existing_discovery_doc = (await db.execute(select(SchemeDiscoveryDocument).where(
        SchemeDiscoveryDocument.candidate_id == candidate.candidate_id,
        SchemeDiscoveryDocument.document_url == document.document_url,
    ))).scalar_one_or_none()
    if existing_discovery_doc is None:
        db.add(SchemeDiscoveryDocument(
            candidate_id=candidate.candidate_id,
            resource_id=document.resource_id,
            source_document_id=document.source_document_id,
            document_url=document.document_url[:1000],
            document_title=document.document_name[:500],
            document_type=document.document_type or "RESOLUTION",
            status="DOWNLOADED",
        ))
        await db.flush()
    else:
        existing_discovery_doc.source_document_id = document.source_document_id
        existing_discovery_doc.document_title = document.document_name[:500]
        existing_discovery_doc.status = "DOWNLOADED"
        existing_discovery_doc.error_detail = None
        await db.flush()

    try:
        extracted_len = (
            await db.execute(
                select(func.length(SchemeSourceContent.raw_content))
                .where(
                    SchemeSourceContent.source_document_id == document.source_document_id,
                    SchemeSourceContent.content_type == "EXTRACTED_TEXT",
                )
                .limit(1)
            )
        ).scalar_one_or_none()

        await AdminAuditService(db).record(
            actor=admin,
            action="SOURCE_PDF_UPLOADED",
            entity_type="SCHEME_SOURCE_DOCUMENT",
            entity_id=document.source_document_id,
            after={
                **(source_document_state(document) or {}),
                "storage_path": document.storage_path,
                "source_filename": document.source_filename,
                "ingestion_mode": document.ingestion_mode,
            },
        )
        await AdminAuditService(db).record(
            actor=admin,
            action="SOURCE_PDF_ADDED_TO_DISCOVERY",
            entity_type="SCHEME_DISCOVERY_CANDIDATE",
            entity_id=candidate.candidate_id,
            after={"source_document_id": str(document.source_document_id), "scheme_name": candidate.scheme_name},
        )
    except Exception:
        if getattr(document, "_created_physical_file", False) and document.storage_path:
            from app.utils.async_offload import run_io_bound

            await run_io_bound(
                delete_physical_file,
                get_settings().document_storage_path,
                document.storage_path,
            )
        raise

    return {
        "source_document_id": document.source_document_id,
        "source_id": document.source_id,
        "scheme_id": document.scheme_id,
        "resource_id": document.resource_id,
        "document_name": document.document_name,
        "document_url": document.document_url,
        "document_type": document.document_type,
        "language": document.language,
        "version": document.version,
        "source_filename": document.source_filename,
        "storage_path": document.storage_path,
        "content_hash": document.content_hash,
        "content_type": document.content_type,
        "content_length": document.content_length,
        "ingestion_mode": document.ingestion_mode,
        "processing_status": document.processing_status,
        "has_extracted_text": extracted_len is not None and extracted_len > 0,
        "extracted_char_length": extracted_len or 0,
        "retrieved_at": document.retrieved_at,
    }


@router.post("/sources/{source_id}/manual-text", status_code=201)
async def admin_submit_manual_official_text(
    source_id: uuid.UUID,
    body: ManualTextSubmissionRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create a curated RAW snapshot from official policy/GR text submitted by an admin."""
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="Source is not ACTIVE")
    await _validate_optional_source_links(db, source_id, body.scheme_id, body.resource_id)

    try:
        document = await ingest_manual_official_text(
            db,
            source=source,
            document_name=body.document_name,
            raw_text=body.raw_text,
            language=body.language,
            scheme_id=body.scheme_id,
            resource_id=body.resource_id,
            document_type=body.document_type,
            reference_url=body.reference_url,
            published_at=body.published_at,
        )
    except IngestionError as exc:
        raise HTTPException(
            status_code=exc.http_status or 400,
            detail=exc.detail,
        ) from exc

    await AdminAuditService(db).record(
        actor=admin,
        action="SOURCE_MANUAL_TEXT_SUBMITTED",
        entity_type="SCHEME_SOURCE_DOCUMENT",
        entity_id=document.source_document_id,
        after={
            **(source_document_state(document) or {}),
            "ingestion_mode": document.ingestion_mode,
        },
    )

    return {
        "source_document_id": document.source_document_id,
        "source_id": document.source_id,
        "scheme_id": document.scheme_id,
        "resource_id": document.resource_id,
        "document_name": document.document_name,
        "document_url": document.document_url,
        "document_type": document.document_type,
        "language": document.language,
        "version": document.version,
        "content_hash": document.content_hash,
        "content_type": document.content_type,
        "content_length": document.content_length,
        "ingestion_mode": document.ingestion_mode,
        "processing_status": document.processing_status,
        "char_length": len(body.raw_text.strip()),
        "retrieved_at": document.retrieved_at,
        "discovery_candidate_id": None,
    }


# ------------------------------------------------------------------
# Ingestion run monitoring (Phase C3)
# ------------------------------------------------------------------


class RunOut(BaseModel):
    ingestion_run_id: uuid.UUID
    source_id: uuid.UUID
    source_name: str | None = None
    status: str
    started_at: Any
    completed_at: Any | None = None
    duration_seconds: float | None = None
    records_discovered: int = 0
    records_created: int = 0
    records_updated: int = 0
    records_failed: int = 0
    # Item-derived counters (single grouped query per page).
    item_count: int = 0
    succeeded_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    pending_count: int = 0
    running_count: int = 0
    snapshot_count: int = 0
    error_summary: str | None = None


class ContentOut(BaseModel):
    content_id: uuid.UUID
    content_type: str
    language: str | None = None
    processing_status: str
    retrieved_at: Any | None = None
    # Character count only: raw content is fetched from /snapshots/{id}/content
    # so a run/snapshot listing never ships megabytes of document text.
    char_length: int = 0


class RunDetailOut(RunOut):
    documents: list[dict[str, Any]] = []
    contents: list[ContentOut] = []


def _duration_seconds(started_at: Any, completed_at: Any) -> float | None:
    if started_at is None or completed_at is None:
        return None
    return max(0.0, (completed_at - started_at).total_seconds())


async def _run_counters(
    db: AsyncSession, run_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, int]]:
    """Per-run item counts, grouped in one query (no N+1).

    ``snapshot_count`` counts items that produced a snapshot; it is the
    accurate, item-backed number. Run-level records_created remains the value
    the ingestion service wrote at execution time.
    """
    counters: dict[uuid.UUID, dict[str, int]] = {
        run_id: {
            "item_count": 0,
            "succeeded_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "pending_count": 0,
            "running_count": 0,
            "snapshot_count": 0,
        }
        for run_id in run_ids
    }
    if not run_ids:
        return counters
    rows = await db.execute(
        select(
            SchemeIngestionItem.ingestion_run_id,
            SchemeIngestionItem.status,
            func.count(),
            func.count(SchemeIngestionItem.source_document_id),
        )
        .where(SchemeIngestionItem.ingestion_run_id.in_(run_ids))
        .group_by(
            SchemeIngestionItem.ingestion_run_id, SchemeIngestionItem.status
        )
    )
    for run_id, item_status, count, snapshot_count in rows:
        target = counters.get(run_id)
        if target is None:
            continue
        target["item_count"] += count
        target["snapshot_count"] += snapshot_count
        key = {
            "SUCCEEDED": "succeeded_count",
            "FAILED": "failed_count",
            "SKIPPED": "skipped_count",
            "PENDING": "pending_count",
            "RUNNING": "running_count",
        }.get(item_status)
        if key:
            target[key] += count
    return counters


def _run_out(
    run: SchemeIngestionRun,
    source_name: str | None,
    counters: dict[str, int] | None,
) -> RunOut:
    counters = counters or {}
    return RunOut(
        ingestion_run_id=run.ingestion_run_id,
        source_id=run.source_id,
        source_name=source_name,
        status=run.status,
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_seconds=_duration_seconds(run.started_at, run.completed_at),
        records_discovered=run.records_discovered or 0,
        records_created=run.records_created or 0,
        records_updated=run.records_updated or 0,
        records_failed=run.records_failed or 0,
        item_count=counters.get("item_count", 0),
        succeeded_count=counters.get("succeeded_count", 0),
        failed_count=counters.get("failed_count", 0),
        skipped_count=counters.get("skipped_count", 0),
        pending_count=counters.get("pending_count", 0),
        running_count=counters.get("running_count", 0),
        snapshot_count=counters.get("snapshot_count", 0),
        error_summary=run.error_summary,
    )


@router.get("/ingestion-runs", response_model=Paged)
async def admin_list_runs(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    source_id: uuid.UUID | None = None,
    status: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of the ingestion run history.

    Server-side page/source/status filter, source-name search, whitelisted
    sort, and item counters computed by one grouped query for the page only.
    """
    RUN_STATUSES = ("RUNNING", "COMPLETED", "FAILED", "CANCELLED")

    page, size = _resolve_paging(page, page_size)

    filters = []
    if source_id is not None:
        if await db.get(SchemeSource, source_id) is None:
            raise HTTPException(status_code=404, detail="Source not found")
        filters.append(SchemeIngestionRun.source_id == source_id)
    if status is not None and status != "":
        s = status.upper()
        if s not in RUN_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status filter must be one of: " + ", ".join(RUN_STATUSES),
            )
        filters.append(SchemeIngestionRun.status == s)
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(SchemeSource.source_name.ilike(pattern, escape="\\"))

    total = (
        await db.execute(
            select(func.count())
            .select_from(SchemeIngestionRun)
            .join(SchemeSource, SchemeSource.source_id == SchemeIngestionRun.source_id)
            .where(*filters)
        )
    ).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {
            "started_at": SchemeIngestionRun.started_at,
            "completed_at": SchemeIngestionRun.completed_at,
            "status": SchemeIngestionRun.status,
        },
        "started_at",
        "desc",
    )
    rows = (
        await db.execute(
            select(SchemeIngestionRun, SchemeSource.source_name)
            .join(SchemeSource, SchemeSource.source_id == SchemeIngestionRun.source_id)
            .where(*filters)
            .order_by(order, SchemeIngestionRun.created_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    counters = await _run_counters(db, [run.ingestion_run_id for run, _ in rows])
    items = [
        _run_out(run, source_name, counters.get(run.ingestion_run_id))
        for run, source_name in rows
    ]
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


def _run_snapshot_ids(run_id: uuid.UUID) -> Any:
    """Subquery of snapshots produced by this run's items (run scoping)."""
    return select(SchemeIngestionItem.source_document_id).where(
        SchemeIngestionItem.ingestion_run_id == run_id,
        SchemeIngestionItem.source_document_id.is_not(None),
    )


async def _run_documents(
    db: AsyncSession, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    snapshot_ids = _run_snapshot_ids(run_id)
    rows = (
        await db.execute(
            select(
                SchemeSourceDocument,
                SchemeSourceResource.resource_name,
                SchemeSourceResource.resource_type,
            )
            .outerjoin(
                SchemeSourceResource,
                SchemeSourceResource.resource_id == SchemeSourceDocument.resource_id,
            )
            .where(SchemeSourceDocument.source_document_id.in_(snapshot_ids))
            .order_by(SchemeSourceDocument.retrieved_at.desc())
        )
    ).all()
    return [
        {
            "source_document_id": doc.source_document_id,
            "document_name": doc.document_name,
            "document_url": doc.document_url,
            "version": doc.version,
            "content_hash": doc.content_hash,
            "retrieved_at": doc.retrieved_at,
            "processing_status": doc.processing_status,
            "resource_id": doc.resource_id,
            "resource_name": resource_name,
            "resource_type": resource_type,
            "http_status": doc.http_status,
            "final_url": doc.final_url,
            "content_type": doc.content_type,
            "content_length": doc.content_length,
            "error_detail": doc.error_detail,
        }
        for doc, resource_name, resource_type in rows
    ]


@router.get("/ingestion-runs/{run_id}", response_model=RunDetailOut)
async def admin_run_detail(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Run header + counters + ONLY this run's snapshots.

    Scoping is by ingestion item: a run's snapshots are exactly those rows
    referenced by items whose ingestion_run_id is this run. Documents from a
    previous or later run of the same source never leak in (Chunk 3's core
    fix — the previous implementation listed every document for the source).
    """
    row = (
        await db.execute(
            select(SchemeIngestionRun, SchemeSource.source_name)
            .join(SchemeSource, SchemeSource.source_id == SchemeIngestionRun.source_id)
            .where(SchemeIngestionRun.ingestion_run_id == run_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Ingestion run not found")
    run, source_name = row

    counters = await _run_counters(db, [run_id])
    documents = await _run_documents(db, run_id)

    document_ids = [doc["source_document_id"] for doc in documents]
    contents: list[ContentOut] = []
    if document_ids:
        content_rows = await db.execute(
            select(
                SchemeSourceContent.content_id,
                SchemeSourceContent.content_type,
                SchemeSourceContent.language,
                SchemeSourceContent.processing_status,
                SchemeSourceContent.retrieved_at,
                func.length(SchemeSourceContent.raw_content),
            )
            .where(SchemeSourceContent.source_document_id.in_(document_ids))
            .order_by(SchemeSourceContent.retrieved_at.desc())
        )
        contents = [
            ContentOut(
                content_id=content_id,
                content_type=content_type,
                language=language,
                processing_status=processing_status,
                retrieved_at=retrieved_at,
                char_length=char_length or 0,
            )
            for (
                content_id,
                content_type,
                language,
                processing_status,
                retrieved_at,
                char_length,
            ) in content_rows
        ]

    base = _run_out(run, source_name, counters.get(run_id))
    return RunDetailOut(
        **base.model_dump(),
        documents=documents,
        contents=contents,
    )


@router.get("/ingestion-runs/{run_id}/items", response_model=Paged)
async def admin_run_items(
    run_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """One page of items belonging to exactly this run.

    Every filter starts from ``ingestion_run_id == run_id``; resource and
    snapshot details arrive through LEFT JOINs, so there is no per-row query
    and no cross-run leakage.
    """
    run_exists = (
        await db.execute(
            select(SchemeIngestionRun.ingestion_run_id).where(
                SchemeIngestionRun.ingestion_run_id == run_id
            )
        )
    ).scalar_one_or_none()
    if run_exists is None:
        raise HTTPException(status_code=404, detail="Ingestion run not found")

    page, size = _resolve_paging(page, page_size)

    filters = [SchemeIngestionItem.ingestion_run_id == run_id]
    if status is not None and status != "":
        s = status.upper()
        if s not in INGESTION_ITEM_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status filter must be one of: "
                + ", ".join(INGESTION_ITEM_STATUSES),
            )
        filters.append(SchemeIngestionItem.status == s)
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            filters.append(
                or_(
                    SchemeSourceResource.resource_name.ilike(pattern, escape="\\"),
                    SchemeSourceResource.resource_url.ilike(pattern, escape="\\"),
                )
            )

    count_stmt = (
        select(func.count())
        .select_from(SchemeIngestionItem)
        .outerjoin(
            SchemeSourceResource,
            SchemeSourceResource.resource_id == SchemeIngestionItem.resource_id,
        )
        .where(*filters)
    )
    total = (await db.execute(count_stmt)).scalar_one()

    order = _resolve_order(
        sort_by,
        sort_order,
        {
            "started_at": SchemeIngestionItem.started_at,
            "completed_at": SchemeIngestionItem.completed_at,
            "status": SchemeIngestionItem.status,
        },
        "started_at",
        "asc",
    )
    rows = (
        await db.execute(
            select(SchemeIngestionItem, SchemeSourceResource, SchemeSourceDocument)
            .outerjoin(
                SchemeSourceResource,
                SchemeSourceResource.resource_id == SchemeIngestionItem.resource_id,
            )
            .outerjoin(
                SchemeSourceDocument,
                SchemeSourceDocument.source_document_id
                == SchemeIngestionItem.source_document_id,
            )
            .where(*filters)
            .order_by(order, SchemeIngestionItem.created_at)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    items = []
    for item, resource, document in rows:
        items.append(
            {
                "item_id": item.item_id,
                "ingestion_run_id": item.ingestion_run_id,
                "resource_id": item.resource_id,
                "resource_name": resource.resource_name if resource else None,
                "resource_url": resource.resource_url if resource else None,
                "status": item.status,
                "http_status": item.http_status,
                "error_detail": item.error_detail,
                "started_at": item.started_at,
                "completed_at": item.completed_at,
                "duration_seconds": _duration_seconds(
                    item.started_at, item.completed_at
                ),
                "source_document_id": item.source_document_id,
                "snapshot": (
                    {
                        "source_document_id": document.source_document_id,
                        "document_name": document.document_name,
                        "document_url": document.document_url,
                        "version": document.version,
                        "content_hash": document.content_hash,
                        "content_type": document.content_type,
                        "content_length": document.content_length,
                        "final_url": document.final_url,
                        "retrieved_at": document.retrieved_at,
                        "processing_status": document.processing_status,
                    }
                    if document is not None
                    else None
                ),
            }
        )

    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


# ------------------------------------------------------------------
# Snapshots (browsable source → resource → run → snapshot → content)
# ------------------------------------------------------------------


async def _snapshot_page(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    source_id: uuid.UUID | None = None,
    resource_id: uuid.UUID | None = None,
) -> Any:
    """Paged snapshots (SchemeSourceDocument rows) with resource + run refs.

    Two queries total: the page itself, then one item lookup for the page's
    snapshot ids to attach the producing run. Raw content is never selected.
    """
    page, size = _resolve_paging(page, page_size)

    filters = []
    if source_id is not None:
        filters.append(SchemeSourceDocument.source_id == source_id)
    if resource_id is not None:
        filters.append(SchemeSourceDocument.resource_id == resource_id)

    total = (
        await db.execute(
            select(func.count())
            .select_from(SchemeSourceDocument)
            .where(*filters)
        )
    ).scalar_one()

    rows = (
        await db.execute(
            select(
                SchemeSourceDocument,
                SchemeSourceResource.resource_name,
                SchemeSourceResource.resource_type,
            )
            .outerjoin(
                SchemeSourceResource,
                SchemeSourceResource.resource_id == SchemeSourceDocument.resource_id,
            )
            .where(*filters)
            .order_by(
                SchemeSourceDocument.retrieved_at.desc().nulls_last(),
                SchemeSourceDocument.created_at.desc(),
            )
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    document_ids = [doc.source_document_id for doc, _, _ in rows]
    run_map: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}
    if document_ids:
        item_rows = await db.execute(
            select(
                SchemeIngestionItem.source_document_id,
                SchemeIngestionItem.ingestion_run_id,
                SchemeIngestionRun.status,
            )
            .join(
                SchemeIngestionRun,
                SchemeIngestionRun.ingestion_run_id
                == SchemeIngestionItem.ingestion_run_id,
            )
            .where(SchemeIngestionItem.source_document_id.in_(document_ids))
            .order_by(SchemeIngestionItem.created_at.desc())
        )
        for document_id, run_id, run_status in item_rows:
            # setdefault keeps the newest item if a snapshot is ever referenced
            # by more than one item.
            run_map.setdefault(document_id, (run_id, run_status))

    items = []
    for doc, resource_name, resource_type in rows:
        run_id, run_status = run_map.get(
            doc.source_document_id, (None, None)
        )
        items.append(
            {
                "source_document_id": doc.source_document_id,
                "source_id": doc.source_id,
                "scheme_id": doc.scheme_id,
                "document_name": doc.document_name,
                "document_url": doc.document_url,
                "version": doc.version,
                "resource_id": doc.resource_id,
                "resource_name": resource_name,
                "resource_type": resource_type,
                "ingestion_run_id": run_id,
                "run_status": run_status,
                "http_status": doc.http_status,
                "final_url": doc.final_url,
                "content_type": doc.content_type,
                "content_length": doc.content_length,
                "retrieved_at": doc.retrieved_at,
                "processing_status": doc.processing_status,
                "language": doc.language,
                "detected_language": doc.detected_language,
                "translation_status": doc.translation_status,
                "content_hash": doc.content_hash,
                "storage_path": doc.storage_path,
                "source_filename": doc.source_filename,
                "ingestion_mode": doc.ingestion_mode,
                "has_file": bool(doc.storage_path),
                "error_detail": doc.error_detail,
            }
        )

    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/sources/{source_id}/snapshots", response_model=Paged)
async def admin_source_snapshots(
    source_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Paged snapshots belonging to one source."""
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return await _snapshot_page(
        db, page=page, page_size=page_size, source_id=source_id
    )


@router.get("/resources/{resource_id}/snapshots", response_model=Paged)
async def admin_resource_snapshots(
    resource_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Paged snapshots produced by one resource."""
    resource = await db.get(SchemeSourceResource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return await _snapshot_page(
        db, page=page, page_size=page_size, resource_id=resource_id
    )


@router.get("/snapshots/{source_document_id}")
async def admin_snapshot_detail(
    source_document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Snapshot metadata, its resource/run provenance and content variants.

    Deliberately excludes request credentials: only URL/status/content-type/
    size evidence that the ingestion service actually stored is returned.
    """
    row = (
        await db.execute(
            select(
                SchemeSourceDocument,
                SchemeSource.source_name,
                SchemeSourceResource.resource_name,
            )
            .join(SchemeSource, SchemeSource.source_id == SchemeSourceDocument.source_id)
            .outerjoin(
                SchemeSourceResource,
                SchemeSourceResource.resource_id == SchemeSourceDocument.resource_id,
            )
            .where(
                SchemeSourceDocument.source_document_id == source_document_id
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    document, source_name, resource_name = row

    run_row = (
        await db.execute(
            select(SchemeIngestionItem.ingestion_run_id, SchemeIngestionRun.status)
            .join(
                SchemeIngestionRun,
                SchemeIngestionRun.ingestion_run_id
                == SchemeIngestionItem.ingestion_run_id,
            )
            .where(SchemeIngestionItem.source_document_id == source_document_id)
            .order_by(SchemeIngestionItem.created_at.desc())
            .limit(1)
        )
    ).first()

    content_rows = await db.execute(
        select(
            SchemeSourceContent.content_id,
            SchemeSourceContent.content_type,
            SchemeSourceContent.language,
            SchemeSourceContent.processing_status,
            SchemeSourceContent.extraction_version,
            SchemeSourceContent.ocr_engine,
            SchemeSourceContent.confidence,
            SchemeSourceContent.page_map_json,
            SchemeSourceContent.source_content_id,
            SchemeSourceContent.source_text_hash,
            SchemeSourceContent.translation_provider,
            SchemeSourceContent.translation_model,
            SchemeSourceContent.translation_warnings,
            SchemeSourceContent.normalized_at,
            SchemeSourceContent.retrieved_at,
            func.length(SchemeSourceContent.raw_content),
        )
        .where(SchemeSourceContent.source_document_id == source_document_id)
        .order_by(SchemeSourceContent.created_at)
    )

    return {
        "source_document_id": document.source_document_id,
        "source_id": document.source_id,
        "source_name": source_name,
        "scheme_id": document.scheme_id,
        "document_name": document.document_name,
        "document_url": document.document_url,
        "document_type": document.document_type,
        "language": document.language,
        "detected_language": document.detected_language,
        "language_detection_method": document.language_detection_method,
        "language_confidence": document.language_confidence,
        "language_overridden": bool(document.language_overridden),
        "translation_status": document.translation_status,
        "translation_error": document.translation_error,
        "version": document.version,
        "retrieved_at": document.retrieved_at,
        "content_hash": document.content_hash,
        "processing_status": document.processing_status,
        "resource_id": document.resource_id,
        "resource_name": resource_name,
        "ingestion_run_id": run_row[0] if run_row else None,
        "run_status": run_row[1] if run_row else None,
        "http_status": document.http_status,
        "final_url": document.final_url,
        "content_type": document.content_type,
        "content_length": document.content_length,
        "storage_path": document.storage_path,
        "source_filename": document.source_filename,
        "ingestion_mode": document.ingestion_mode,
        "has_file": bool(document.storage_path),
        "error_detail": document.error_detail,
        "contents": [
            {
                "content_id": content_id,
                "content_type": content_type,
                "language": language,
                "processing_status": processing_status,
                "extraction_version": extraction_version,
                "ocr_engine": ocr_engine,
                "confidence": confidence,
                "page_map_json": page_map_json,
                "source_content_id": source_content_id,
                "source_text_hash": source_text_hash,
                "translation_provider": translation_provider,
                "translation_model": translation_model,
                "translation_warnings": translation_warnings,
                "normalized_at": normalized_at,
                "retrieved_at": retrieved_at,
                "char_length": char_length or 0,
            }
            for (
                content_id,
                content_type,
                language,
                processing_status,
                extraction_version,
                ocr_engine,
                confidence,
                page_map_json,
                source_content_id,
                source_text_hash,
                translation_provider,
                translation_model,
                translation_warnings,
                normalized_at,
                retrieved_at,
                char_length,
            ) in content_rows
        ],
    }


@router.get("/snapshots/{source_document_id}/content")
async def admin_snapshot_content(
    source_document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Raw and extracted snapshot text, fetched only when an admin asks to view it."""
    exists = (
        await db.execute(
            select(SchemeSourceDocument.source_document_id).where(
                SchemeSourceDocument.source_document_id == source_document_id
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")

    rows = (
        await db.execute(
            select(SchemeSourceContent)
            .where(SchemeSourceContent.source_document_id == source_document_id)
            .order_by(SchemeSourceContent.created_at)
        )
    ).scalars().all()
    return {
        "source_document_id": source_document_id,
        "contents": [
            {
                "content_id": content.content_id,
                "content_type": content.content_type,
                "language": content.language,
                "processing_status": content.processing_status,
                "extraction_version": content.extraction_version,
                "ocr_engine": content.ocr_engine,
                "confidence": content.confidence,
                "page_map_json": content.page_map_json,
                "source_content_id": content.source_content_id,
                "source_text_hash": content.source_text_hash,
                "translation_provider": content.translation_provider,
                "translation_model": content.translation_model,
                "translation_warnings": content.translation_warnings,
                "normalized_at": content.normalized_at,
                "retrieved_at": content.retrieved_at,
                "raw_content": content.raw_content,
            }
            for content in rows
        ],
    }


@router.post("/snapshots/{source_document_id}/extract")
async def admin_extract_snapshot(
    source_document_id: uuid.UUID,
    force: bool = Query(default=False),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Trigger or retry structured extraction for a snapshot (HTML, PDF, OCR, or text)."""
    try:
        result = await extract_snapshot_document(
            db,
            source_document_id,
            force=force,
            commit_state_transitions=True,
        )
    except DocumentExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if not result.reused:
        await AdminAuditService(db).record(
            actor=admin,
            action="SNAPSHOT_EXTRACTED",
            entity_type="SCHEME_SOURCE_DOCUMENT",
            entity_id=source_document_id,
            after={
                **(source_document_state(result.document) or {}),
                "content_id": str(result.content.content_id),
                "extraction_version": result.content.extraction_version,
                "ocr_engine": result.content.ocr_engine,
                "confidence": result.content.confidence,
                "page_count": (
                    len(result.content.page_map_json)
                    if result.content.page_map_json
                    else 0
                ),
            },
        )

    return {
        "source_document_id": result.document.source_document_id,
        "processing_status": result.document.processing_status,
        "content_id": result.content.content_id,
        "extraction_version": result.content.extraction_version,
        "reused": result.reused,
        "ocr_engine": result.content.ocr_engine,
        "confidence": result.content.confidence,
        "page_map_json": result.content.page_map_json,
        "char_length": len(result.content.raw_content or ""),
    }


class SnapshotLanguageOverrideRequest(BaseModel):
    language: str
    reason: str | None = None


@router.post("/snapshots/{source_document_id}/detect-language")
async def admin_detect_snapshot_language(
    source_document_id: uuid.UUID,
    force: bool = Query(default=False),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Detect the primary/mixed language of an extracted snapshot."""
    doc_before = await db.get(SchemeSourceDocument, source_document_id)
    if doc_before is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    before = source_document_state(doc_before)

    try:
        res = await detect_snapshot_language(
            db,
            source_document_id,
            force=force,
            commit_state_transitions=True,
        )
    except DocumentLanguageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await AdminAuditService(db).record(
        actor=admin,
        action="SNAPSHOT_LANGUAGE_DETECTED",
        entity_type="SCHEME_SOURCE_DOCUMENT",
        entity_id=source_document_id,
        before=before,
        after=source_document_state(res.document),
        context={"detection": res.detection.to_dict(), "force": force},
    )
    return {
        "source_document_id": res.document.source_document_id,
        "language": res.document.language,
        "detected_language": res.document.detected_language,
        "language_detection_method": res.document.language_detection_method,
        "language_confidence": res.document.language_confidence,
        "language_overridden": bool(res.document.language_overridden),
        "updated_language": res.updated_language,
        **res.detection.to_dict(),
    }


@router.patch("/snapshots/{source_document_id}/language")
async def admin_override_snapshot_language(
    source_document_id: uuid.UUID,
    body: SnapshotLanguageOverrideRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Explicitly override a snapshot's language (audited)."""
    doc_before = await db.get(SchemeSourceDocument, source_document_id)
    if doc_before is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    before = source_document_state(doc_before)

    try:
        updated = await override_snapshot_language(
            db,
            source_document_id,
            language=body.language,
        )
    except DocumentLanguageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await AdminAuditService(db).record(
        actor=admin,
        action="SNAPSHOT_LANGUAGE_OVERRIDDEN",
        entity_type="SCHEME_SOURCE_DOCUMENT",
        entity_id=source_document_id,
        before=before,
        after=source_document_state(updated),
        context={"reason": body.reason},
    )
    return {
        "source_document_id": updated.source_document_id,
        "language": updated.language,
        "detected_language": updated.detected_language,
        "language_detection_method": updated.language_detection_method,
        "language_confidence": updated.language_confidence,
        "language_overridden": bool(updated.language_overridden),
    }


@router.post("/snapshots/{source_document_id}/translate")
async def admin_translate_snapshot(
    source_document_id: uuid.UUID,
    force: bool = Query(default=False),
    provider: str | None = Query(default=None),
    target_language: str = Query(default="en"),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Translate/normalize a snapshot to English NORMALIZED text with parity validation."""
    doc_before = await db.get(SchemeSourceDocument, source_document_id)
    if doc_before is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    before = source_document_state(doc_before)

    try:
        res = await translate_snapshot_document(
            db,
            source_document_id,
            force=force,
            target_language=target_language,
            provider_name=provider,
            commit_state_transitions=True,
        )
    except DocumentLanguageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if not res.reused:
        await AdminAuditService(db).record(
            actor=admin,
            action="SNAPSHOT_TRANSLATED",
            entity_type="SCHEME_SOURCE_DOCUMENT",
            entity_id=source_document_id,
            before=before,
            after={
                **(source_document_state(res.document) or {}),
                "normalized_content_id": str(res.content.content_id),
                "translation_provider": res.content.translation_provider,
                "translation_model": res.content.translation_model,
                "warning_count": len(res.warnings),
            },
            context={"force": force, "requested_provider": provider},
        )

    return {
        "source_document_id": res.document.source_document_id,
        "language": res.document.language,
        "detected_language": res.document.detected_language,
        "language_detection_method": res.document.language_detection_method,
        "language_confidence": res.document.language_confidence,
        "translation_status": res.document.translation_status,
        "content_id": res.content.content_id,
        "source_content_id": res.content.source_content_id,
        "translation_provider": res.content.translation_provider,
        "translation_model": res.content.translation_model,
        "translation_warnings": res.warnings,
        "normalized_at": res.content.normalized_at,
        "reused": res.reused,
        "char_length": len(res.content.raw_content or ""),
        "page_map_json": res.content.page_map_json,
    }


@router.post("/snapshots/{source_document_id}/translate/retry")
async def admin_retry_snapshot_translation(
    source_document_id: uuid.UUID,
    provider: str | None = Query(default=None),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Safely retry translation after failure without destroying prior valid evidence."""
    doc_before = await db.get(SchemeSourceDocument, source_document_id)
    if doc_before is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    before = source_document_state(doc_before)

    try:
        res = await translate_snapshot_document(
            db,
            source_document_id,
            force=True,
            provider_name=provider,
            commit_state_transitions=True,
        )
    except DocumentLanguageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    await AdminAuditService(db).record(
        actor=admin,
        action="SNAPSHOT_TRANSLATION_RETRIED",
        entity_type="SCHEME_SOURCE_DOCUMENT",
        entity_id=source_document_id,
        before=before,
        after={
            **(source_document_state(res.document) or {}),
            "normalized_content_id": str(res.content.content_id),
            "translation_provider": res.content.translation_provider,
            "translation_model": res.content.translation_model,
            "warning_count": len(res.warnings),
        },
        context={"requested_provider": provider},
    )
    return {
        "source_document_id": res.document.source_document_id,
        "language": res.document.language,
        "detected_language": res.document.detected_language,
        "language_detection_method": res.document.language_detection_method,
        "language_confidence": res.document.language_confidence,
        "translation_status": res.document.translation_status,
        "content_id": res.content.content_id,
        "source_content_id": res.content.source_content_id,
        "translation_provider": res.content.translation_provider,
        "translation_model": res.content.translation_model,
        "translation_warnings": res.warnings,
        "normalized_at": res.content.normalized_at,
        "reused": res.reused,
        "char_length": len(res.content.raw_content or ""),
        "page_map_json": res.content.page_map_json,
    }


@router.get("/snapshots/{source_document_id}/translation")
async def admin_snapshot_translation_detail(
    source_document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """View original RAW/EXTRACTED_TEXT alongside English NORMALIZED & parity warnings."""
    try:
        return await get_snapshot_translation_view(db, source_document_id)
    except DocumentLanguageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/snapshots/{source_document_id}/file")
async def admin_snapshot_file_download(
    source_document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Download the persisted binary PDF stored for a snapshot, if present."""
    document = await db.get(SchemeSourceDocument, source_document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    if not document.storage_path:
        raise HTTPException(
            status_code=404, detail="Snapshot has no stored binary file"
        )
    try:
        resolved = resolve_safe_storage_path(
            get_settings().document_storage_path, document.storage_path
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not resolved.is_file():
        raise HTTPException(
            status_code=404, detail="Stored file not found on disk"
        )
    download_name = sanitize_filename(
        document.source_filename or f"{document.document_name}.pdf"
    )
    return FileResponse(
        path=str(resolved),
        media_type=document.content_type or "application/pdf",
        filename=download_name,
    )


# ------------------------------------------------------------------
# Rule provenance (snapshot → sentence → cited rule)
# ------------------------------------------------------------------


class SentenceSearchQuery(BaseModel):
    query: str | None = None


@router.get("/schemes/{scheme_id}/rules-with-provenance")
async def admin_rules_with_provenance(
    scheme_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Every rule of the scheme with its source citation, if linked."""
    scheme = await db.get(SchemeMaster, scheme_id)
    if scheme is None:
        raise HTTPException(status_code=404, detail="Scheme not found")
    service = RuleProvenanceService(db)
    return {"scheme_id": scheme_id, "rules": await service.provenance_for_scheme(scheme_id)}


@router.get("/provenance/schemes/{scheme_id}/latest-document-sentences")
async def admin_latest_document_sentences(
    scheme_id: uuid.UUID,
    query: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Sentences of the scheme's latest explicitly linked snapshot document,
    optionally filtered by an all-terms query. Feeds the citation picker."""
    scheme = await db.get(SchemeMaster, scheme_id)
    if scheme is None:
        raise HTTPException(status_code=404, detail="Scheme not found")
    service = RuleProvenanceService(db)
    document = await service.latest_document_for_scheme(scheme_id)
    if document is None:
        raise HTTPException(
            status_code=404,
            detail="No snapshot document linked to this scheme. Link a source document first.",
        )
    try:
        result = await service.document_sentences(document.source_document_id, query)
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {
        **result,
        "document_name": document.document_name,
        "document_url": document.document_url,
        "retrieved_at": document.retrieved_at,
    }


@router.get("/provenance/documents/{source_document_id}/sentences")
async def admin_document_sentences(
    source_document_id: uuid.UUID,
    query: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Sentences extracted from a snapshot document (deterministic
    segmentation), optionally filtered by an all-terms query."""
    service = RuleProvenanceService(db)
    try:
        return await service.document_sentences(source_document_id, query)
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/provenance/documents/{source_document_id}/search")
async def admin_search_document_sentences(
    source_document_id: uuid.UUID,
    body: SentenceSearchQuery,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Term-overlap search over the document's sentences (for the citation
    picker; GET with ?query= is equivalent)."""
    service = RuleProvenanceService(db)
    try:
        return await service.document_sentences(source_document_id, body.query)
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/provenance/rules/{rule_id}/link")
async def admin_link_rule_provenance(
    rule_id: uuid.UUID,
    body: SentenceSearchQuery,
    source_document_id: uuid.UUID,
    sentence_index: int,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Cite a snapshot sentence as the source of a rule (MANUAL, PENDING)."""
    service = RuleProvenanceService(db)
    existing = (
        (
            await db.execute(
                select(SchemeRuleProvenance).where(
                    SchemeRuleProvenance.rule_id == rule_id,
                    SchemeRuleProvenance.source_document_id
                    == source_document_id,
                )
            )
        )
        .scalars()
        .first()
    )
    before = provenance_state(existing)
    try:
        provenance = await service.link_rule(
            rule_id, source_document_id, sentence_index
        )
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="CITATION_LINKED",
        entity_type="RULE_PROVENANCE",
        entity_id=provenance.rule_provenance_id,
        before=before,
        after=provenance_state(provenance),
        context={
            "rule_id": str(rule_id),
            "source_document_id": str(source_document_id),
            "sentence_index": sentence_index,
        },
    )
    return {
        "rule_provenance_id": provenance.rule_provenance_id,
        "rule_id": rule_id,
        "source_document_id": source_document_id,
        "sentence_index": sentence_index,
        "source_text": provenance.source_text,
        "verification_status": provenance.verification_status,
    }


@router.delete("/provenance/rules/{rule_id}/links/{provenance_id}")
async def admin_unlink_rule_provenance(
    rule_id: uuid.UUID,
    provenance_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = RuleProvenanceService(db)
    before = provenance_state(await db.get(SchemeRuleProvenance, provenance_id))
    try:
        await service.unlink_rule(rule_id, provenance_id)
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="CITATION_UNLINKED",
        entity_type="RULE_PROVENANCE",
        entity_id=provenance_id,
        before=before,
        context={"rule_id": str(rule_id)},
    )
    return {"unlinked": True, "rule_id": rule_id, "provenance_id": provenance_id}


@router.post("/provenance/rules/{rule_id}/links/{provenance_id}/verify")
async def admin_verify_rule_provenance(
    rule_id: uuid.UUID,
    provenance_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Mark a citation as admin-verified (timestamped)."""
    service = RuleProvenanceService(db)
    before = provenance_state(await db.get(SchemeRuleProvenance, provenance_id))
    try:
        provenance = await service.verify_rule_link(rule_id, provenance_id)
    except ProvenanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await AdminAuditService(db).record(
        actor=admin,
        action="CITATION_VERIFIED",
        entity_type="RULE_PROVENANCE",
        entity_id=provenance_id,
        before=before,
        after=provenance_state(provenance),
        context={"rule_id": str(rule_id)},
    )
    return {
        "rule_provenance_id": provenance.rule_provenance_id,
        "verification_status": provenance.verification_status,
        "verified_at": provenance.verified_at,
    }


# ------------------------------------------------------------------
# Form Question Configuration (Placeholders & Field Metadata)
# ------------------------------------------------------------------


class FormQuestionConfigUpdate(BaseModel):
    question_text: str | None = None
    placeholder: str | None = None
    help_text: str | None = None
    required: bool | None = None


@router.patch("/forms/questions/{question_id}")
async def admin_update_form_question(
    question_id: uuid.UUID,
    data: FormQuestionConfigUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Configure a question's label, placeholder, help_text, or required flag."""
    res = await db.execute(
        select(FormQuestion, FormDefinition)
        .join(FormSection, FormSection.section_id == FormQuestion.section_id)
        .join(FormDefinition, FormDefinition.form_id == FormSection.form_id)
        .where(FormQuestion.question_id == question_id)
    )
    row = res.first()
    if not row:
        raise HTTPException(status_code=404, detail="Form question not found")
    question, form = row

    # Immutability check: Historical, published, active, or retired forms cannot be modified.
    newer_version_res = await db.execute(
        select(FormDefinition.form_id).where(
            FormDefinition.form_code == form.form_code,
            FormDefinition.version > form.version,
        ).limit(1)
    )
    is_historical = newer_version_res.scalar_one_or_none() is not None

    if form.status == "RETIRED" or is_historical or form.status != "DRAFT":
        reason = "retired" if form.status == "RETIRED" else ("historical" if is_historical else form.status.lower())
        raise HTTPException(
            status_code=400,
            detail=f"Cannot modify question on {reason} form '{form.form_code}' v{form.version}. Forms must be in DRAFT status to be modified.",
        )

    before = form_question_state(question)
    update_dict = data.model_dump(exclude_unset=True)
    for field, value in update_dict.items():
        setattr(question, field, value)

    # This route commits itself, so the audit row is flushed before that commit.
    await AdminAuditService(db).record(
        actor=admin,
        action="FORM_QUESTION_UPDATED",
        entity_type="FORM_QUESTION",
        entity_id=question_id,
        before=before,
        after=form_question_state(question),
    )
    await db.commit()
    await db.refresh(question)
    await invalidate_form()

    return {
        "question_id": question.question_id,
        "question_code": question.question_code,
        "question_text": question.question_text,
        "placeholder": question.placeholder,
        "help_text": question.help_text,
        "required": question.required,
    }


# ------------------------------------------------------------------
# Audit Log Explorer (Chunk 5)
# ------------------------------------------------------------------


_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "token",
    "secret",
    "api_key",
    "apikey",
    "credential",
    "authorization",
    "private_key",
)


def _sanitize_audit_payload(data: Any) -> Any:
    """Recursively mask sensitive values in audit snapshots and metadata."""
    if isinstance(data, dict):
        sanitized = {}
        for key, value in data.items():
            key_str = str(key).lower()
            if any(sub in key_str for sub in _SENSITIVE_KEY_SUBSTRINGS):
                sanitized[key] = "[REDACTED]"
            else:
                sanitized[key] = _sanitize_audit_payload(value)
        return sanitized
    elif isinstance(data, list):
        return [_sanitize_audit_payload(item) for item in data]
    return data


class AdminAuditLogOut(BaseModel):
    audit_id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    actor_email: str | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    outcome: str
    created_at: datetime
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    context: dict[str, Any] | None = None


class AdminAuditLogDetailOut(BaseModel):
    audit_id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    actor_email: str | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    outcome: str
    created_at: datetime
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    context: dict[str, Any] | None = None


AUDIT_SORT_COLUMNS = {
    "created_at": AdminAuditLog.created_at,
    "action": AdminAuditLog.action,
    "entity_type": AdminAuditLog.entity_type,
    "actor_email": AdminAuditLog.actor_email,
    "outcome": AdminAuditLog.outcome,
}


@router.get("/audit-logs", response_model=Paged)
async def admin_list_audit_logs(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    search: Optional[str] = None,
    action: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[uuid.UUID] = None,
    actor_email: Optional[str] = None,
    actor_user_id: Optional[uuid.UUID] = None,
    outcome: Optional[str] = None,
    from_date: Optional[datetime] = None,
    to_date: Optional[datetime] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Server-side paged audit trail for the Admin Audit Log Explorer.

    Supports whitelisted sorting, server-side filtering across action, entity,
    outcome, actor, and date ranges, plus search over action/entity/actor/id/context.
    Payloads are sanitized at the response layer.
    """
    page, size = _resolve_paging(page, page_size)
    order_clause = _resolve_order(
        sort_by, sort_order, AUDIT_SORT_COLUMNS, "created_at", "desc"
    )

    filters = []
    if action is not None and action.strip() and action.strip().upper() != "ALL":
        filters.append(func.upper(AdminAuditLog.action) == action.strip().upper())
    if entity_type is not None and entity_type.strip() and entity_type.strip().upper() != "ALL":
        filters.append(func.upper(AdminAuditLog.entity_type) == entity_type.strip().upper())
    if outcome is not None and outcome.strip() and outcome.strip().upper() != "ALL":
        filters.append(func.upper(AdminAuditLog.outcome) == outcome.strip().upper())
    if actor_email is not None and actor_email.strip() and actor_email.strip() != "ALL":
        pattern = ilike_pattern(actor_email)
        if pattern:
            filters.append(AdminAuditLog.actor_email.ilike(pattern, escape="\\"))
    if actor_user_id is not None:
        filters.append(AdminAuditLog.actor_user_id == actor_user_id)
    if entity_id is not None:
        filters.append(AdminAuditLog.entity_id == entity_id)

    start_dt = from_date or date_from
    end_dt = to_date or date_to
    if start_dt is not None:
        filters.append(AdminAuditLog.created_at >= start_dt)
    if end_dt is not None:
        filters.append(AdminAuditLog.created_at <= end_dt)

    if search is not None:
        search_pattern = ilike_pattern(str(search))
        if search_pattern:
            filters.append(
                or_(
                    AdminAuditLog.action.ilike(search_pattern, escape="\\"),
                    AdminAuditLog.entity_type.ilike(search_pattern, escape="\\"),
                    AdminAuditLog.actor_email.ilike(search_pattern, escape="\\"),
                    cast(AdminAuditLog.entity_id, String).ilike(search_pattern, escape="\\"),
                    cast(AdminAuditLog.context, String).ilike(search_pattern, escape="\\"),
                )
            )

    count_stmt = select(func.count(AdminAuditLog.audit_id))
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = (await db.execute(count_stmt)).scalar() or 0

    query = (
        select(AdminAuditLog)
        .where(*filters)
        .order_by(order_clause)
        .offset((page - 1) * size)
        .limit(size)
    )
    result = await db.execute(query)
    rows = result.scalars().all()

    items = [
        AdminAuditLogOut(
            audit_id=row.audit_id,
            actor_user_id=row.actor_user_id,
            actor_email=row.actor_email,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            outcome=row.outcome,
            created_at=row.created_at,
            before_state=_sanitize_audit_payload(row.before_state),
            after_state=_sanitize_audit_payload(row.after_state),
            context=_sanitize_audit_payload(row.context),
        )
        for row in rows
    ]

    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/audit-logs/{audit_id}", response_model=AdminAuditLogDetailOut)
async def admin_get_audit_log(
    audit_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Fetch an individual audit log entry with complete before/after/context data."""
    stmt = select(AdminAuditLog).where(AdminAuditLog.audit_id == audit_id)
    result = await db.execute(stmt)
    entry = result.scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="Audit log entry not found")

    return AdminAuditLogDetailOut(
        audit_id=entry.audit_id,
        actor_user_id=entry.actor_user_id,
        actor_email=entry.actor_email,
        action=entry.action,
        entity_type=entry.entity_type,
        entity_id=entry.entity_id,
        outcome=entry.outcome,
        created_at=entry.created_at,
        before_state=_sanitize_audit_payload(entry.before_state),
        after_state=_sanitize_audit_payload(entry.after_state),
        context=_sanitize_audit_payload(entry.context),
    )


# ------------------------------------------------------------------
# Reference-data cache ops
# ------------------------------------------------------------------


@router.get("/cache/stats")
async def admin_cache_stats() -> Any:
    """Hit/miss/entries snapshot of the Redis reference-data cache."""
    return await cache.stats()


@router.post("/cache/clear")
async def admin_cache_clear(
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Drop all cached reference data (schemes, forms). Next reads repopulate
    from PostgreSQL. Use after out-of-band data changes or for debugging."""
    schemes_removed = await invalidate_schemes()
    forms_removed = await invalidate_form()
    await AdminAuditService(db).record(
        actor=admin,
        action="CACHE_CLEARED",
        entity_type="CACHE",
        context={
            "schemes_keys_removed": schemes_removed,
            "forms_keys_removed": forms_removed,
        },
    )
    defer_all_recommendations_invalidation(db)
    return {
        "cleared": True,
        "schemes_keys_removed": schemes_removed,
        "forms_keys_removed": forms_removed,
    }


# ------------------------------------------------------------------
# Rule Candidate Extraction & Candidate Review Workflow (Phase 3C)
# ------------------------------------------------------------------

_RULE_CANDIDATE_SORT_FIELDS = {
    "created_at": SchemeRuleCandidate.created_at,
    "confidence": SchemeRuleCandidate.confidence,
    "parameter_name": SchemeRuleCandidate.parameter_name,
    "status": SchemeRuleCandidate.status,
    "group_priority": SchemeRuleCandidate.group_priority,
}


async def _ensure_candidate_loaded(candidate: SchemeRuleCandidate, db: AsyncSession) -> None:
    """Refresh server-computed attributes (e.g. updated_at after flush) inside async IO."""
    if not isinstance(db, AsyncSession):
        return
    try:
        insp = sa_inspect(candidate)
        if insp.persistent and insp.expired_attributes:
            await db.refresh(candidate)
    except Exception:
        pass


async def _serialize_rule_candidate(
    candidate: SchemeRuleCandidate,
    db: AsyncSession,
    *,
    docs_by_id: dict[uuid.UUID, SchemeSourceDocument] | None = None,
    schemes_by_id: dict[uuid.UUID, SchemeMaster] | None = None,
    resources_by_id: dict[uuid.UUID, SchemeSourceResource] | None = None,
    discovery_names_by_document_id: dict[uuid.UUID, str] | None = None,
    discovery_ids_by_document_id: dict[uuid.UUID, uuid.UUID] | None = None,
    extraction_service: RuleExtractionService | None = None,
) -> RuleCandidateOut:
    """Enrich candidate with associated document, scheme, and resource names."""
    await _ensure_candidate_loaded(candidate, db)
    doc_name = None
    doc_url = None
    if candidate.source_document_id:
        doc = (
            docs_by_id.get(candidate.source_document_id)
            if docs_by_id is not None
            else await db.get(SchemeSourceDocument, candidate.source_document_id)
        )
        if doc:
            doc_name = doc.document_name
            doc_url = doc.document_url

    scheme_name = None
    if candidate.scheme_id:
        scheme = (
            schemes_by_id.get(candidate.scheme_id)
            if schemes_by_id is not None
            else await db.get(SchemeMaster, candidate.scheme_id)
        )
        if scheme:
            scheme_name = scheme.scheme_name

    source_discovery_candidate_id = None
    if candidate.source_document_id:
        if discovery_names_by_document_id is not None:
            scheme_name = scheme_name or discovery_names_by_document_id.get(candidate.source_document_id)
            source_discovery_candidate_id = (discovery_ids_by_document_id or {}).get(candidate.source_document_id)
        else:
            discovery_rows = (await db.execute(
                select(SchemeDiscoveryCandidate.candidate_id, SchemeDiscoveryCandidate.scheme_name)
                .join(SchemeDiscoveryDocument, SchemeDiscoveryDocument.candidate_id == SchemeDiscoveryCandidate.candidate_id)
                .where(SchemeDiscoveryDocument.source_document_id == candidate.source_document_id)
            )).all()
            discovered_names = {name for _candidate_id, name in discovery_rows if name}
            if len(discovered_names) == 1:
                scheme_name = scheme_name or next(iter(discovered_names))
                if len(discovery_rows) == 1:
                    source_discovery_candidate_id = discovery_rows[0][0]

    resource_name = None
    if candidate.resource_id:
        resource = (
            resources_by_id.get(candidate.resource_id)
            if resources_by_id is not None
            else await db.get(SchemeSourceResource, candidate.resource_id)
        )
        if resource:
            resource_name = resource.resource_name

    service = extraction_service or RuleExtractionService(db)
    rule_tree = service.build_candidate_tree(candidate)
    human_explanation = service.generate_tree_explanation(rule_tree)

    return RuleCandidateOut(
        candidate_id=candidate.candidate_id,
        source_document_id=candidate.source_document_id,
        scheme_id=candidate.scheme_id,
        source_discovery_candidate_id=source_discovery_candidate_id,
        resource_id=candidate.resource_id,
        group_name=candidate.group_name,
        group_operator=candidate.group_operator,
        group_priority=candidate.group_priority,
        parameter_name=candidate.parameter_name,
        operator=candidate.operator,
        required_value=candidate.required_value,
        unit=candidate.unit,
        rule_description=candidate.rule_description,
        rule_priority=candidate.rule_priority,
        failure_stage_code=candidate.failure_stage_code,
        remedy_template=candidate.remedy_template,
        source_text=candidate.source_text,
        source_span=candidate.source_span,
        source_page=candidate.source_page,
        source_section=candidate.source_section,
        source_reference=candidate.source_reference,
        extraction_method=candidate.extraction_method,
        model_provider=candidate.model_provider,
        model_version=candidate.model_version,
        confidence=float(candidate.confidence) if candidate.confidence is not None else None,
        status=candidate.status,
        reviewed_by_user_id=candidate.reviewed_by_user_id,
        reviewed_at=candidate.reviewed_at,
        review_notes=candidate.review_notes,
        extracted_at=candidate.extracted_at,
        created_at=candidate.created_at,
        updated_at=candidate.updated_at,
        document_name=doc_name,
        document_url=doc_url,
        scheme_name=scheme_name,
        resource_name=resource_name,
        rule_tree=rule_tree,
        human_explanation=human_explanation,
    )


async def _serialize_rule_candidates_batch(
    candidates: list[SchemeRuleCandidate], db: AsyncSession
) -> list[RuleCandidateOut]:
    """Batch-load related document, scheme, and resource entities to avoid N+1 round-trips."""
    if not candidates:
        return []

    doc_ids = {c.source_document_id for c in candidates if c.source_document_id}
    scheme_ids = {c.scheme_id for c in candidates if c.scheme_id}
    resource_ids = {c.resource_id for c in candidates if c.resource_id}

    docs_by_id: dict[uuid.UUID, SchemeSourceDocument] = {}
    if doc_ids:
        res = await db.execute(
            select(SchemeSourceDocument).where(SchemeSourceDocument.source_document_id.in_(doc_ids))
        )
        docs_by_id = {d.source_document_id: d for d in res.scalars().all()}

    schemes_by_id: dict[uuid.UUID, SchemeMaster] = {}
    if scheme_ids:
        res = await db.execute(
            select(SchemeMaster).where(SchemeMaster.scheme_id.in_(scheme_ids))
        )
        schemes_by_id = {s.scheme_id: s for s in res.scalars().all()}

    resources_by_id: dict[uuid.UUID, SchemeSourceResource] = {}
    if resource_ids:
        res = await db.execute(
            select(SchemeSourceResource).where(SchemeSourceResource.resource_id.in_(resource_ids))
        )
        resources_by_id = {r.resource_id: r for r in res.scalars().all()}

    discovery_names_by_document_id: dict[uuid.UUID, str] = {}
    discovery_name_sets: dict[uuid.UUID, set[str]] = {}
    discovery_id_sets: dict[uuid.UUID, set[uuid.UUID]] = {}
    if doc_ids:
        discovery_rows = await db.execute(
            select(
                SchemeDiscoveryDocument.source_document_id,
                SchemeDiscoveryCandidate.candidate_id,
                SchemeDiscoveryCandidate.scheme_name,
            )
            .join(SchemeDiscoveryCandidate, SchemeDiscoveryCandidate.candidate_id == SchemeDiscoveryDocument.candidate_id)
            .where(SchemeDiscoveryDocument.source_document_id.in_(doc_ids))
        )
        for document_id, discovery_id, discovered_name in discovery_rows:
            if document_id and discovered_name:
                discovery_name_sets.setdefault(document_id, set()).add(discovered_name)
                discovery_id_sets.setdefault(document_id, set()).add(discovery_id)
        discovery_names_by_document_id = {
            document_id: next(iter(names))
            for document_id, names in discovery_name_sets.items()
            if len(names) == 1
        }
    discovery_ids_by_document_id = {
        document_id: next(iter(candidate_ids))
        for document_id, candidate_ids in discovery_id_sets.items()
        if len(candidate_ids) == 1
    }

    service = RuleExtractionService(db)
    return [
        await _serialize_rule_candidate(
            c,
            db,
            docs_by_id=docs_by_id,
            schemes_by_id=schemes_by_id,
            resources_by_id=resources_by_id,
            discovery_names_by_document_id=discovery_names_by_document_id,
            discovery_ids_by_document_id=discovery_ids_by_document_id,
            extraction_service=service,
        )
        for c in candidates
    ]


@router.post(
    "/snapshots/{source_document_id}/extract-rules",
    response_model=RuleExtractionSummary,
)
async def admin_extract_rules_from_snapshot(
    source_document_id: uuid.UUID,
    body: RuleExtractionRequest = RuleExtractionRequest(),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Start structured eligibility rule extraction from snapshot text."""
    logger = logging.getLogger(__name__)
    service = RuleExtractionService(db)
    try:
        doc, full_text, sentences = await service.get_snapshot_content(source_document_id)
        candidates = await service.extract_rules_from_snapshot(
            source_document_id,
            scheme_id=body.scheme_id,
            force_strategy=body.force_strategy,
            admin_user=admin,
        )
        method = candidates[0].extraction_method if candidates else (body.force_strategy or "auto")
        provider = candidates[0].model_provider if candidates else None
        version = candidates[0].model_version if candidates else None

        out_candidates = await _serialize_rule_candidates_batch(list(candidates), db)
        await db.commit()
    except ExtractionError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception(
            "Rule extraction failed for source_document_id=%s", source_document_id
        )
        raise HTTPException(
            status_code=500,
            detail="Rule extraction failed unexpectedly while processing snapshot content.",
        ) from exc

    diagnostic_message: str | None = None
    if len(out_candidates) == 0:
        if is_spa_error_shell(full_text, sentences):
            diagnostic_message = (
                "This webpage returned a client-rendered JavaScript/error shell with no readable eligibility text "
                "(common for portals like MyScheme). Please upload the scheme's official PDF or Government Resolution (GR) instead."
            )
        else:
            diagnostic_message = (
                f"Segmented {len(sentences)} sentence(s) from this snapshot, but no structured eligibility criteria matched. "
                "Inspect 'Stored Content Variants' below or upload the official scheme PDF / GR."
            )

    return RuleExtractionSummary(
        source_document_id=source_document_id,
        scheme_id=doc.scheme_id if doc else body.scheme_id,
        extraction_method=method,
        model_provider=provider,
        model_version=version,
        extracted_count=len(out_candidates),
        sentence_count=len(sentences),
        diagnostic_message=diagnostic_message,
        extracted_at=datetime.now(timezone.utc),
        candidates=out_candidates,
    )


@router.get(
    "/snapshots/{source_document_id}/candidates",
    response_model=Paged,
)
async def admin_list_snapshot_candidates(
    source_document_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List extracted rule candidates for a specific snapshot document."""
    page, size = _resolve_paging(page, page_size)

    clauses = [SchemeRuleCandidate.source_document_id == source_document_id]
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeRuleCandidate.status == status.upper())

    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            clauses.append(
                or_(
                    SchemeRuleCandidate.parameter_name.ilike(pattern, escape="\\"),
                    SchemeRuleCandidate.rule_description.ilike(pattern, escape="\\"),
                    SchemeRuleCandidate.source_text.ilike(pattern, escape="\\"),
                )
            )

    order_col = _resolve_order(
        sort_by, sort_order, _RULE_CANDIDATE_SORT_FIELDS, default_key="created_at", default_order="desc"
    )

    total_query = select(func.count()).select_from(SchemeRuleCandidate).where(*clauses)
    total = (await db.execute(total_query)).scalar_one()

    query = (
        select(SchemeRuleCandidate)
        .where(*clauses)
        .order_by(order_col, SchemeRuleCandidate.candidate_id)
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.execute(query)).scalars().all())
    enriched_items = await _serialize_rule_candidates_batch(items, db)
    await release_read_only_session(db)

    return Paged(
        items=enriched_items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/rule-candidates", response_model=Paged)
async def admin_list_rule_candidates(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    scheme_id: uuid.UUID | None = None,
    source_document_id: uuid.UUID | None = None,
    extraction_method: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Global paged review queue for candidate eligibility rules."""
    page, size = _resolve_paging(page, page_size)

    clauses = []
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeRuleCandidate.status == status.upper())

    if scheme_id is not None:
        clauses.append(SchemeRuleCandidate.scheme_id == scheme_id)

    if source_document_id is not None:
        clauses.append(SchemeRuleCandidate.source_document_id == source_document_id)

    if extraction_method is not None and extraction_method.upper() != "ALL":
        if extraction_method.upper() not in EXTRACTION_METHODS:
            raise HTTPException(
                status_code=400,
                detail=f"extraction_method must be one of: {', '.join(EXTRACTION_METHODS)}",
            )
        clauses.append(SchemeRuleCandidate.extraction_method == extraction_method.upper())

    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            clauses.append(
                or_(
                    SchemeRuleCandidate.parameter_name.ilike(pattern, escape="\\"),
                    SchemeRuleCandidate.rule_description.ilike(pattern, escape="\\"),
                    SchemeRuleCandidate.source_text.ilike(pattern, escape="\\"),
                )
            )

    order_col = _resolve_order(
        sort_by, sort_order, _RULE_CANDIDATE_SORT_FIELDS, default_key="created_at", default_order="desc"
    )

    total_query = select(func.count()).select_from(SchemeRuleCandidate).where(*clauses)
    total = (await db.execute(total_query)).scalar_one()

    query = (
        select(SchemeRuleCandidate)
        .where(*clauses)
        .order_by(order_col, SchemeRuleCandidate.candidate_id)
        .offset((page - 1) * size)
        .limit(size)
    )
    items = list((await db.execute(query)).scalars().all())
    enriched_items = await _serialize_rule_candidates_batch(items, db)
    await release_read_only_session(db)

    return Paged(
        items=enriched_items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/rule-candidates/{candidate_id}", response_model=RuleCandidateOut)
async def admin_get_rule_candidate(
    candidate_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """View candidate rule details, exact source span evidence, and review status."""
    candidate = await db.get(SchemeRuleCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Rule candidate not found")
    return await _serialize_rule_candidate(candidate, db)


@router.patch("/rule-candidates/{candidate_id}", response_model=RuleCandidateOut)
async def admin_update_rule_candidate(
    candidate_id: uuid.UUID,
    body: RuleCandidateUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Modify parameters of an extracted candidate rule prior to final review."""
    service = RuleExtractionService(db)
    try:
        updated = await service.update_candidate(
            candidate_id,
            body.model_dump(exclude_unset=True),
            admin,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return await _serialize_rule_candidate(updated, db)


@router.post("/rule-candidates/{candidate_id}/review", response_model=RuleCandidateOut)
async def admin_review_rule_candidate(
    candidate_id: uuid.UUID,
    body: RuleCandidateReviewDecision,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Submit a review decision (IN_REVIEW, APPROVED, REJECTED, CHANGES_REQUESTED)."""
    service = RuleExtractionService(db)
    try:
        reviewed = await service.review_candidate(
            candidate_id,
            admin,
            body.decision,
            review_notes=body.review_notes,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return await _serialize_rule_candidate(reviewed, db)


# ------------------------------------------------------------------
# Rule Versioning, Diff Preview & Publishing Governance (Phase 3D.3)
# ------------------------------------------------------------------

async def _serialize_rule_version(
    version: SchemeRuleVersion, db: AsyncSession
) -> RuleVersionOut:
    unloaded = sa_inspect(version).unloaded

    publisher_email = None
    if version.published_by_user_id:
        if "published_by" not in unloaded:
            publisher_email = getattr(version.published_by, "email", None)
        else:
            user = await db.get(UserAccount, version.published_by_user_id)
            if user:
                publisher_email = user.email

    approver_email = None
    if version.approved_by_user_id:
        if "approved_by" not in unloaded:
            approver_email = getattr(version.approved_by, "email", None)
        else:
            approver = await db.get(UserAccount, version.approved_by_user_id)
            if approver:
                approver_email = approver.email

    scheme_name = None
    if version.scheme_id:
        if "scheme" not in unloaded:
            scheme_name = getattr(version.scheme, "scheme_name", None)
        else:
            scheme = await db.get(SchemeMaster, version.scheme_id)
            if scheme:
                scheme_name = scheme.scheme_name

    explanation = RuleExtractionService(db).generate_tree_explanation(version.rule_tree)

    return RuleVersionOut(
        version_id=version.version_id,
        scheme_id=version.scheme_id,
        version_number=version.version_number,
        status=version.status,
        rule_tree=version.rule_tree,
        tree_hash=version.tree_hash,
        change_summary=version.change_summary,
        candidate_id=version.candidate_id,
        published_by_user_id=version.published_by_user_id,
        approved_by_user_id=version.approved_by_user_id,
        published_at=version.published_at,
        created_at=version.created_at,
        publisher_email=publisher_email,
        approver_email=approver_email,
        scheme_name=scheme_name,
        human_explanation=explanation,
    )


async def _serialize_rule_version_list_item(
    version: SchemeRuleVersion,
    db: AsyncSession,
    *,
    users_by_id: dict[uuid.UUID, UserAccount] | None = None,
) -> RuleVersionListItem:
    unloaded = sa_inspect(version).unloaded

    pub_email = None
    if version.published_by_user_id:
        if "published_by" not in unloaded:
            pub_email = getattr(version.published_by, "email", None)
        elif users_by_id is not None:
            u = users_by_id.get(version.published_by_user_id)
            pub_email = u.email if u else None
        else:
            u = await db.get(UserAccount, version.published_by_user_id)
            pub_email = u.email if u else None

    app_email = None
    if version.approved_by_user_id:
        if "approved_by" not in unloaded:
            app_email = getattr(version.approved_by, "email", None)
        elif users_by_id is not None:
            u = users_by_id.get(version.approved_by_user_id)
            app_email = u.email if u else None
        else:
            u = await db.get(UserAccount, version.approved_by_user_id)
            app_email = u.email if u else None

    leaves = _collect_leaf_conditions(version.rule_tree)

    return RuleVersionListItem(
        version_id=version.version_id,
        scheme_id=version.scheme_id,
        version_number=version.version_number,
        status=version.status,
        tree_hash=version.tree_hash,
        change_summary=version.change_summary,
        candidate_id=version.candidate_id,
        published_by_user_id=version.published_by_user_id,
        approved_by_user_id=version.approved_by_user_id,
        published_at=version.published_at,
        publisher_email=pub_email,
        approver_email=app_email,
        criteria_count=len(leaves),
    )


async def _serialize_rule_version_list_items_batch(
    versions: list[SchemeRuleVersion], db: AsyncSession
) -> list[RuleVersionListItem]:
    """Batch-load any unloaded publisher/approver UserAccounts across paged versions."""
    if not versions:
        return []

    missing_user_ids: set[uuid.UUID] = set()
    for v in versions:
        unloaded = sa_inspect(v).unloaded
        if v.published_by_user_id and "published_by" in unloaded:
            missing_user_ids.add(v.published_by_user_id)
        if v.approved_by_user_id and "approved_by" in unloaded:
            missing_user_ids.add(v.approved_by_user_id)

    users_by_id: dict[uuid.UUID, UserAccount] = {}
    if missing_user_ids:
        res = await db.execute(
            select(UserAccount).where(UserAccount.user_id.in_(missing_user_ids))
        )
        users_by_id = {u.user_id: u for u in res.scalars().all()}

    return [
        await _serialize_rule_version_list_item(v, db, users_by_id=users_by_id)
        for v in versions
    ]


@router.get(
    "/rule-candidates/{candidate_id}/diff",
    response_model=RuleTreeDiffOut,
)
async def admin_get_rule_candidate_diff(
    candidate_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Preview semantic and structural differences between candidate rule tree and active version."""
    service = RuleDiffService(db)
    try:
        return await service.get_candidate_diff(candidate_id)
    except RuleDiffError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post(
    "/rule-candidates/{candidate_id}/publish",
    response_model=RuleVersionOut,
)
async def admin_publish_rule_candidate(
    candidate_id: uuid.UUID,
    body: RuleCandidatePublishRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Publish an approved candidate rule tree into an immutable SchemeRuleVersion.
    Supersedes previous active version and updates SchemeMaster.active_rule_version_id atomically.
    """
    service = RulePublishingService(db)
    try:
        version = await service.publish_candidate(
            candidate_id=candidate_id,
            publisher=admin,
            change_summary=body.change_summary,
            expected_active_version_id=body.expected_active_version_id,
        )
    except RulePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    # Invalidate scheme reference cache gracefully
    defer_schemes_invalidation(db)
    defer_all_recommendations_invalidation(db)

    return await _serialize_rule_version(version, db)


@router.get(
    "/schemes/{scheme_id}/rule-versions",
    response_model=Paged,
)
async def admin_list_scheme_rule_versions(
    scheme_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List historical published rule versions for a specific scheme."""
    page, size = _resolve_paging(page, page_size)
    service = RulePublishingService(db)
    items, total = await service.list_scheme_versions(scheme_id, page=page, page_size=size)
    serialized_items = await _serialize_rule_version_list_items_batch(list(items), db)

    return Paged(
        items=serialized_items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get(
    "/schemes/{scheme_id}/rule-versions/{version_id}",
    response_model=RuleVersionOut,
)
async def admin_get_scheme_rule_version(
    scheme_id: uuid.UUID,
    version_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Retrieve full canonical AST and metadata for a specific published rule version."""
    service = RulePublishingService(db)
    version = await service.get_version_by_id(scheme_id, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Rule version not found")
    return await _serialize_rule_version(version, db)


@router.post(
    "/schemes/{scheme_id}/rule-versions/{version_id}/rollback",
    response_model=RuleVersionOut,
)
async def admin_rollback_scheme_rule_version(
    scheme_id: uuid.UUID,
    version_id: uuid.UUID,
    body: RuleVersionRollbackRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Safely roll back a scheme to a previous immutable SchemeRuleVersion.
    Marks the current active version as ROLLED_BACK (never deleting history)
    and appends a new ACTIVE version restoring the target version's canonical AST.
    """
    service = RulePublishingService(db)
    try:
        version = await service.rollback_to_version(
            scheme_id=scheme_id,
            target_version_id=version_id,
            actor=admin,
            reason=body.reason,
            expected_active_version_id=body.expected_active_version_id,
        )
    except RulePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    defer_schemes_invalidation(db)
    defer_all_recommendations_invalidation(db)

    return await _serialize_rule_version(version, db)


# ------------------------------------------------------------------
# Batch 3A: Scheme Metadata & Required-Document Extraction & Review
# ------------------------------------------------------------------

_METADATA_CANDIDATE_SORT_FIELDS = {
    "created_at": SchemeMetadataCandidate.created_at,
    "extracted_at": SchemeMetadataCandidate.extracted_at,
    "scheme_name": SchemeMetadataCandidate.scheme_name,
    "status": SchemeMetadataCandidate.status,
    "confidence": SchemeMetadataCandidate.confidence,
}


async def _serialize_metadata_summary(
    cand: SchemeMetadataCandidate, db: AsyncSession
) -> MetadataCandidateSummaryOut:
    doc = await db.get(SchemeSourceDocument, cand.source_document_id)
    scheme = await db.get(SchemeMaster, cand.scheme_id) if cand.scheme_id else None
    doc_count = (
        await db.execute(
            select(func.count())
            .select_from(SchemeDocumentCandidate)
            .where(SchemeDocumentCandidate.metadata_candidate_id == cand.candidate_id)
        )
    ).scalar_one()
    return MetadataCandidateSummaryOut(
        candidate_id=cand.candidate_id,
        source_document_id=cand.source_document_id,
        normalized_content_id=cand.normalized_content_id,
        extracted_content_id=cand.extracted_content_id,
        scheme_id=cand.scheme_id,
        resource_id=cand.resource_id,
        scheme_name=cand.scheme_name,
        official_scheme_identifier=cand.official_scheme_identifier,
        department_name=cand.department_name,
        scheme_category=cand.scheme_category,
        target_persona=cand.target_persona,
        application_mode=cand.application_mode,
        application_url=cand.application_url,
        application_window_type=cand.application_window_type,
        start_date=cand.start_date,
        end_date=cand.end_date,
        extraction_method=cand.extraction_method,
        model_provider=cand.model_provider,
        model_version=cand.model_version,
        confidence=cand.confidence,
        status=cand.status,
        reviewed_by_user_id=cand.reviewed_by_user_id,
        reviewed_at=cand.reviewed_at,
        review_notes=cand.review_notes,
        extracted_at=cand.extracted_at,
        created_at=cand.created_at,
        updated_at=cand.updated_at,
        document_count=int(doc_count),
        conflict_count=len(cand.conflicts_json or []),
        missing_fields_count=len(cand.missing_fields_json or []),
        document_name=doc.document_name if doc else None,
        scheme_name_linked=scheme.scheme_name if scheme else None,
    )


async def _serialize_metadata_detail(
    cand: SchemeMetadataCandidate, db: AsyncSession
) -> MetadataCandidateDetailOut:
    summary = await _serialize_metadata_summary(cand, db)
    docs_res = await db.execute(
        select(SchemeDocumentCandidate)
        .where(SchemeDocumentCandidate.metadata_candidate_id == cand.candidate_id)
        .order_by(SchemeDocumentCandidate.created_at, SchemeDocumentCandidate.doc_candidate_id)
    )
    doc_items = [DocumentCandidateOut.model_validate(d) for d in docs_res.scalars().all()]
    return MetadataCandidateDetailOut(
        **summary.model_dump(exclude={"document_count"}),
        document_count=len(doc_items),
        description=cand.description,
        objectives=cand.objectives,
        plain_language_explanation=cand.plain_language_explanation,
        application_procedure=cand.application_procedure,
        benefit_description=cand.benefit_description,
        benefits_json=cand.benefits_json,
        official_source_url=cand.official_source_url,
        deadlines_json=cand.deadlines_json,
        contact_details_json=cand.contact_details_json,
        field_evidence_json=cand.field_evidence_json,
        conflicts_json=cand.conflicts_json,
        missing_fields_json=cand.missing_fields_json,
        documents=doc_items,
    )


@router.post(
    "/snapshots/{source_document_id}/extract-metadata",
    response_model=MetadataExtractionResponse,
)
async def admin_extract_metadata_from_snapshot(
    source_document_id: uuid.UUID,
    body: MetadataExtractionRequest = MetadataExtractionRequest(),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Extract structured government scheme metadata and required document
    candidates from NORMALIZED English content into reviewable candidate tables.
    Never modifies live tbl_scheme_master or tbl_scheme_document_master.
    """
    service = SchemeMetadataExtractionService(db)
    try:
        cand, reused = await service.extract_metadata_from_snapshot(
            source_document_id,
            scheme_id=body.scheme_id,
            force_strategy=body.force_strategy,
            preferred_provider=body.preferred_provider,
            force=body.force,
            auto_normalize=body.auto_normalize,
            admin_user=admin,
        )
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return MetadataExtractionResponse(
        candidate=await _serialize_metadata_detail(cand, db),
        reused=reused,
    )


@router.get(
    "/snapshots/{source_document_id}/metadata-candidates",
    response_model=Paged,
)
async def admin_list_snapshot_metadata_candidates(
    source_document_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List reviewable scheme metadata candidates for a snapshot."""
    page, size = _resolve_paging(page, page_size)
    clauses = [SchemeMetadataCandidate.source_document_id == source_document_id]
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeMetadataCandidate.status == status.upper())

    order_col = _resolve_order(
        sort_by,
        sort_order,
        _METADATA_CANDIDATE_SORT_FIELDS,
        default_key="created_at",
        default_order="desc",
    )
    total = (
        await db.execute(
            select(func.count()).select_from(SchemeMetadataCandidate).where(*clauses)
        )
    ).scalar_one()
    items = list(
        (
            await db.execute(
                select(SchemeMetadataCandidate)
                .where(*clauses)
                .order_by(order_col, SchemeMetadataCandidate.candidate_id)
                .offset((page - 1) * size)
                .limit(size)
            )
        )
        .scalars()
        .all()
    )
    serialized = [await _serialize_metadata_summary(c, db) for c in items]
    await release_read_only_session(db)
    return Paged(
        items=serialized,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/metadata-candidates", response_model=Paged)
async def admin_list_metadata_candidates(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    scheme_id: uuid.UUID | None = None,
    extraction_method: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Global paged review queue for extracted scheme metadata candidates."""
    page, size = _resolve_paging(page, page_size)
    clauses = []
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeMetadataCandidate.status == status.upper())
    if scheme_id is not None:
        clauses.append(SchemeMetadataCandidate.scheme_id == scheme_id)
    if extraction_method is not None and extraction_method.upper() != "ALL":
        if extraction_method.upper() not in METADATA_EXTRACTION_METHODS:
            raise HTTPException(
                status_code=400,
                detail=f"extraction_method must be one of: {', '.join(METADATA_EXTRACTION_METHODS)}",
            )
        clauses.append(
            SchemeMetadataCandidate.extraction_method == extraction_method.upper()
        )
    if search is not None:
        pattern = ilike_pattern(str(search))
        if pattern:
            clauses.append(
                or_(
                    SchemeMetadataCandidate.scheme_name.ilike(pattern, escape="\\"),
                    SchemeMetadataCandidate.department_name.ilike(pattern, escape="\\"),
                    SchemeMetadataCandidate.official_scheme_identifier.ilike(
                        pattern, escape="\\"
                    ),
                )
            )

    order_col = _resolve_order(
        sort_by,
        sort_order,
        _METADATA_CANDIDATE_SORT_FIELDS,
        default_key="created_at",
        default_order="desc",
    )
    total = (
        await db.execute(
            select(func.count()).select_from(SchemeMetadataCandidate).where(*clauses)
        )
    ).scalar_one()
    items = list(
        (
            await db.execute(
                select(SchemeMetadataCandidate)
                .where(*clauses)
                .order_by(order_col, SchemeMetadataCandidate.candidate_id)
                .offset((page - 1) * size)
                .limit(size)
            )
        )
        .scalars()
        .all()
    )
    serialized = [await _serialize_metadata_summary(c, db) for c in items]
    await release_read_only_session(db)
    return Paged(
        items=serialized,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get(
    "/metadata-candidates/{candidate_id}",
    response_model=MetadataCandidateDetailOut,
)
async def admin_get_metadata_candidate(
    candidate_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Inspect a metadata candidate with full evidence, conflicts, and document candidates."""
    service = SchemeMetadataExtractionService(db)
    try:
        cand = await service.get_metadata_candidate(candidate_id)
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    out = await _serialize_metadata_detail(cand, db)
    await release_read_only_session(db)
    return out


@router.patch(
    "/metadata-candidates/{candidate_id}",
    response_model=MetadataCandidateDetailOut,
)
async def admin_update_metadata_candidate(
    candidate_id: uuid.UUID,
    body: MetadataCandidateUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update extracted metadata candidate fields prior to review approval."""
    service = SchemeMetadataExtractionService(db)
    try:
        updated = await service.update_metadata_candidate(
            candidate_id, body.model_dump(exclude_unset=True), admin
        )
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return await _serialize_metadata_detail(updated, db)


@router.post(
    "/metadata-candidates/{candidate_id}/review",
    response_model=MetadataCandidateDetailOut,
)
async def admin_review_metadata_candidate(
    candidate_id: uuid.UUID,
    body: CandidateReviewDecisionRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Submit a review decision on a metadata candidate (never auto-publishes live scheme)."""
    service = SchemeMetadataExtractionService(db)
    try:
        reviewed = await service.review_metadata_candidate(
            candidate_id,
            decision=body.decision,
            admin_user=admin,
            review_notes=body.review_notes,
        )
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return await _serialize_metadata_detail(reviewed, db)


@router.patch(
    "/document-candidates/{doc_candidate_id}",
    response_model=DocumentCandidateOut,
)
async def admin_update_document_candidate(
    doc_candidate_id: uuid.UUID,
    body: DocumentCandidateUpdate,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Edit an extracted required-document candidate prior to approval."""
    service = SchemeMetadataExtractionService(db)
    try:
        updated = await service.update_document_candidate(
            doc_candidate_id, body.model_dump(exclude_unset=True), admin
        )
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DocumentCandidateOut.model_validate(updated)


@router.post(
    "/document-candidates/{doc_candidate_id}/review",
    response_model=DocumentCandidateOut,
)
async def admin_review_document_candidate(
    doc_candidate_id: uuid.UUID,
    body: CandidateReviewDecisionRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Submit a review decision on an extracted required-document candidate."""
    service = SchemeMetadataExtractionService(db)
    try:
        reviewed = await service.review_document_candidate(
            doc_candidate_id,
            decision=body.decision,
            admin_user=admin,
            review_notes=body.review_notes,
        )
    except SchemeMetadataExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return DocumentCandidateOut.model_validate(reviewed)


# ------------------------------------------------------------------
# Batch 3B: Eligibility Condition & AST Extraction & Review
# ------------------------------------------------------------------


async def _serialize_ast_candidate(
    cand: SchemeRuleCandidate, db: AsyncSession
) -> AstCandidateOut:
    doc = await db.get(SchemeSourceDocument, cand.source_document_id)
    scheme = await db.get(SchemeMaster, cand.scheme_id) if cand.scheme_id else None
    rule_tree = (
        cand.raw_extraction_payload
        if isinstance(cand.raw_extraction_payload, dict) and cand.raw_extraction_payload.get("type") == "group"
        else RuleExtractionService(db).build_candidate_tree(cand).model_dump()
    )
    explanation = RuleExtractionService(db).generate_tree_explanation(rule_tree)
    val_status = cand.validation_status or "VALID"
    readiness = (
        "BLOCKED_INVALID"
        if val_status == "INVALID"
        else ("REQUIRES_HUMAN_REVIEW" if val_status == "NEEDS_REVIEW" else "READY_FOR_REVIEW")
    )
    publishable = bool(
        cand.status == "APPROVED"
        and val_status != "INVALID"
        and cand.scheme_id is not None
    )
    return AstCandidateOut(
        candidate_id=cand.candidate_id,
        source_document_id=cand.source_document_id,
        normalized_content_id=cand.normalized_content_id,
        extracted_content_id=cand.extracted_content_id,
        metadata_candidate_id=cand.metadata_candidate_id,
        scheme_id=cand.scheme_id,
        resource_id=cand.resource_id,
        group_name=cand.group_name,
        group_operator=cand.group_operator,
        parameter_name=cand.parameter_name,
        operator=cand.operator,
        required_value=cand.required_value,
        rule_description=cand.rule_description,
        extraction_method=cand.extraction_method,
        extraction_version=cand.extraction_version,
        ast_schema_version=cand.ast_schema_version,
        model_provider=cand.model_provider,
        model_version=cand.model_version,
        confidence=float(cand.confidence) if cand.confidence is not None else None,
        status=cand.status,
        validation_status=cand.validation_status,
        review_readiness=readiness,
        is_publishable=publishable,
        validation_warnings=list(cand.validation_warnings or []),
        condition_provenance_json=dict(cand.condition_provenance_json or {}),
        rule_tree=rule_tree,
        human_explanation=explanation,
        candidate_version=int(cand.candidate_version or 1),
        ast_history_json=list(cand.ast_history_json or []),
        source_text=cand.source_text,
        original_source_text=cand.original_source_text,
        source_page=cand.source_page,
        source_section=cand.source_section,
        reviewed_by_user_id=cand.reviewed_by_user_id,
        reviewed_at=cand.reviewed_at,
        review_notes=cand.review_notes,
        extracted_at=cand.extracted_at,
        created_at=cand.created_at,
        updated_at=cand.updated_at,
        document_name=doc.document_name if doc else None,
        scheme_name=scheme.scheme_name if scheme else None,
    )


@router.post(
    "/snapshots/{source_document_id}/extract-eligibility-ast",
    response_model=AstExtractionResponse,
)
async def admin_extract_eligibility_ast_from_snapshot(
    source_document_id: uuid.UUID,
    body: AstExtractionRequest = AstExtractionRequest(),
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Extract an evidence-grounded nested eligibility AST bundle from NORMALIZED
    English snapshot content into a draft SchemeRuleCandidate (never publishes).
    """
    service = EligibilityAstExtractionService(db)
    try:
        cand, reused = await service.extract_ast_from_snapshot(
            source_document_id,
            scheme_id=body.scheme_id,
            metadata_candidate_id=body.metadata_candidate_id,
            force_strategy=body.force_strategy,
            preferred_provider=body.preferred_provider,
            force=body.force,
            auto_normalize=body.auto_normalize,
            admin_user=admin,
        )
    except EligibilityAstExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return AstExtractionResponse(
        candidate=await _serialize_ast_candidate(cand, db),
        reused=reused,
    )


@router.get(
    "/snapshots/{source_document_id}/eligibility-candidates",
    response_model=Paged,
)
async def admin_list_snapshot_eligibility_ast_candidates(
    source_document_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    validation_status: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List extracted eligibility AST candidates for a snapshot."""
    page, size = _resolve_paging(page, page_size)
    clauses = [
        SchemeRuleCandidate.source_document_id == source_document_id,
        SchemeRuleCandidate.ast_schema_version.is_not(None),
    ]
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeRuleCandidate.status == status.upper())
    if validation_status is not None:
        clauses.append(SchemeRuleCandidate.validation_status == validation_status.upper())

    total = (
        await db.execute(select(func.count()).select_from(SchemeRuleCandidate).where(*clauses))
    ).scalar_one()
    items = list(
        (
            await db.execute(
                select(SchemeRuleCandidate)
                .where(*clauses)
                .order_by(SchemeRuleCandidate.created_at.desc(), SchemeRuleCandidate.candidate_id)
                .offset((page - 1) * size)
                .limit(size)
            )
        )
        .scalars()
        .all()
    )
    serialized = [await _serialize_ast_candidate(c, db) for c in items]
    await release_read_only_session(db)
    return Paged(
        items=serialized,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/eligibility-candidates", response_model=Paged)
async def admin_list_eligibility_ast_candidates(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    status: str | None = None,
    scheme_id: uuid.UUID | None = None,
    validation_status: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Global paged list of extracted Batch 3B eligibility AST candidates."""
    page, size = _resolve_paging(page, page_size)
    clauses = [SchemeRuleCandidate.ast_schema_version.is_not(None)]
    if status is not None and status.upper() != "ALL":
        if status.upper() not in CANDIDATE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of: {', '.join(CANDIDATE_STATUSES)}",
            )
        clauses.append(SchemeRuleCandidate.status == status.upper())
    if scheme_id is not None:
        clauses.append(SchemeRuleCandidate.scheme_id == scheme_id)
    if validation_status is not None:
        clauses.append(SchemeRuleCandidate.validation_status == validation_status.upper())

    total = (
        await db.execute(select(func.count()).select_from(SchemeRuleCandidate).where(*clauses))
    ).scalar_one()
    items = list(
        (
            await db.execute(
                select(SchemeRuleCandidate)
                .where(*clauses)
                .order_by(SchemeRuleCandidate.created_at.desc(), SchemeRuleCandidate.candidate_id)
                .offset((page - 1) * size)
                .limit(size)
            )
        )
        .scalars()
        .all()
    )
    serialized = [await _serialize_ast_candidate(c, db) for c in items]
    await release_read_only_session(db)
    return Paged(
        items=serialized,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/eligibility-candidates/{candidate_id}", response_model=AstCandidateOut)
async def admin_get_eligibility_ast_candidate(
    candidate_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Retrieve complete AST, condition-level evidence, warnings, and history."""
    service = EligibilityAstExtractionService(db)
    try:
        cand = await service.get_ast_candidate(candidate_id)
    except EligibilityAstExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    out = await _serialize_ast_candidate(cand, db)
    await release_read_only_session(db)
    return out


@router.patch("/eligibility-candidates/{candidate_id}/ast", response_model=AstCandidateOut)
async def admin_update_eligibility_ast_candidate(
    candidate_id: uuid.UUID,
    body: AstCandidateUpdateRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Edit & re-validate a draft eligibility AST candidate, preserving version history."""
    service = EligibilityAstExtractionService(db)
    try:
        updated = await service.update_ast_candidate(
            candidate_id,
            rule_tree=body.rule_tree,
            admin_user=admin,
            scheme_id=body.scheme_id,
            review_notes=body.review_notes,
        )
    except EligibilityAstExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return await _serialize_ast_candidate(updated, db)


@router.post("/eligibility-candidates/{candidate_id}/validate", response_model=AstCandidateOut)
async def admin_revalidate_eligibility_ast_candidate(
    candidate_id: uuid.UUID,
    strict_evidence: bool = True,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Re-run strict Batch 3C evidence, contradiction, and confidence validation cleanly."""
    service = EligibilityAstExtractionService(db)
    try:
        revalidated = await service.revalidate_ast_candidate(
            candidate_id, admin_user=admin, strict_evidence=strict_evidence
        )
    except EligibilityAstExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return await _serialize_ast_candidate(revalidated, db)


@router.post("/eligibility-candidates/{candidate_id}/review", response_model=AstCandidateOut)
async def admin_review_eligibility_ast_candidate(
    candidate_id: uuid.UUID,
    body: RuleCandidateReviewDecision,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Review/approve/reject a draft eligibility AST candidate (does not publish live rules)."""
    service = EligibilityAstExtractionService(db)
    try:
        reviewed = await service.review_ast_candidate(
            candidate_id,
            decision=body.decision,
            admin_user=admin,
            review_notes=body.review_notes,
        )
    except EligibilityAstExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return await _serialize_ast_candidate(reviewed, db)


# ------------------------------------------------------------------
# Batch 4A: Scheme Candidate Linking & Unified Review Aggregation
# ------------------------------------------------------------------


@router.post(
    "/scheme-review-bundles/link",
    response_model=SchemeCandidateLinkResponse,
)
async def admin_link_scheme_candidates(
    body: SchemeCandidateLinkRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Associate metadata, required-document, and eligibility AST candidates with a
    common logical scheme workspace (idempotent, cross-scheme safe, never publishes).
    """
    service = SchemeCandidateLinkingService(db)
    try:
        return await service.link_candidates(body, admin_user=admin)
    except SchemeCandidateLinkingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/scheme-review-bundles", response_model=Paged)
async def admin_list_scheme_review_bundles(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    review_status: str | None = None,
    validation_status: str | None = None,
    scheme_id: uuid.UUID | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List unified scheme review bundles filtered by review & validation status."""
    page, size = _resolve_paging(page, page_size)
    service = SchemeCandidateLinkingService(db)
    try:
        items, total = await service.list_bundles(
            page=page,
            page_size=size,
            review_status=review_status,
            validation_status=validation_status,
            scheme_id=scheme_id,
            search=search,
        )
    except SchemeCandidateLinkingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get(
    "/scheme-review-bundles/{bundle_id}",
    response_model=SchemeReviewBundleDetailOut,
)
async def admin_get_scheme_review_bundle(
    bundle_id: uuid.UUID,
    review_status: str | None = None,
    validation_status: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Retrieve a unified scheme review record aggregating scheme identity, metadata,
    required documents, eligibility ASTs, source provenance, conflicts, and audits.
    """
    service = SchemeCandidateLinkingService(db)
    try:
        detail = await service.get_bundle_detail(
            bundle_id,
            review_status=review_status,
            validation_status=validation_status,
        )
    except SchemeCandidateLinkingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return detail


@router.post(
    "/scheme-review-bundles/{bundle_id}/unlink",
    response_model=SchemeReviewBundleDetailOut,
)
async def admin_unlink_scheme_candidates(
    bundle_id: uuid.UUID,
    body: SchemeCandidateUnlinkRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Safely detach candidates from a review bundle while preserving history & audit logs."""
    service = SchemeCandidateLinkingService(db)
    try:
        return await service.unlink_candidates(bundle_id, body, admin_user=admin)
    except SchemeCandidateLinkingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/scheme-review-bundles/{bundle_id}/review",
    response_model=SchemeReviewBundleDetailOut,
)
async def admin_review_scheme_bundle(
    bundle_id: uuid.UUID,
    body: BundleReviewDecisionRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Record a parent-bundle review decision (never silently approves child
    candidates, blocks approving INVALID bundles, and never auto-publishes).
    """
    service = SchemeCandidateLinkingService(db)
    try:
        return await service.review_bundle(
            bundle_id,
            decision=body.decision,
            admin_user=admin,
            review_notes=body.review_notes,
        )
    except SchemeCandidateLinkingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


# ------------------------------------------------------------------
# Batch 4B: Controlled Scheme Publishing & Version Management
# ------------------------------------------------------------------


@router.post(
    "/scheme-review-bundles/{bundle_id}/publish-preview",
    response_model=SchemePublicationPreviewOut,
)
async def admin_preview_scheme_bundle_publication(
    bundle_id: uuid.UUID,
    body: BundlePublishPreviewRequest = BundlePublishPreviewRequest(),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Read-only preview of coordinated or selective scheme bundle publication."""
    service = SchemePublishingService(db)
    try:
        preview = await service.preview_publish(bundle_id, body)
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return preview


@router.post(
    "/scheme-review-bundles/{bundle_id}/publish",
    response_model=SchemePublicationVersionOut,
)
@router.post(
    "/scheme-review-bundles/{bundle_id}/publish-components",
    response_model=SchemePublicationVersionOut,
)
async def admin_publish_scheme_bundle(
    bundle_id: uuid.UUID,
    body: BundlePublishRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Atomically publish approved metadata, required documents, and/or eligibility
    AST rules from a scheme review bundle into live governed scheme tables.
    """
    service = SchemePublishingService(db)
    try:
        pub = await service.publish_bundle(bundle_id, body, publisher=admin)
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    defer_schemes_invalidation(db)
    defer_all_recommendations_invalidation(db)
    return await service.serialize_publication(pub)


@router.get("/scheme-review-bundles/{bundle_id}/publications", response_model=Paged)
async def admin_list_bundle_publications(
    bundle_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List immutable publication history and audit events for a review bundle."""
    page, size = _resolve_paging(page, page_size)
    service = SchemePublishingService(db)
    try:
        items, total = await service.list_bundle_publications(
            bundle_id, page=page, page_size=size
        )
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/schemes/{scheme_id}/publications", response_model=Paged)
async def admin_list_scheme_publications(
    scheme_id: uuid.UUID,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List immutable coordinated publication history and audit events for a scheme."""
    page, size = _resolve_paging(page, page_size)
    service = SchemePublishingService(db)
    try:
        items, total = await service.list_scheme_publications(
            scheme_id, page=page, page_size=size
        )
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get(
    "/schemes/{scheme_id}/publications/{publication_id}",
    response_model=SchemePublicationVersionOut,
)
async def admin_get_scheme_publication(
    scheme_id: uuid.UUID,
    publication_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Retrieve a specific immutable coordinated publication version snapshot."""
    service = SchemePublishingService(db)
    try:
        out = await service.get_publication(scheme_id, publication_id)
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return out


@router.post(
    "/schemes/{scheme_id}/publications/{publication_id}/rollback",
    response_model=SchemePublicationVersionOut,
)
async def admin_rollback_scheme_publication(
    scheme_id: uuid.UUID,
    publication_id: uuid.UUID,
    body: SchemePublicationRollbackRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Safely roll back scheme metadata, required documents, and active eligibility
    rule version to a previous immutable SchemePublicationVersion snapshot.
    """
    service = SchemePublishingService(db)
    try:
        pub = await service.rollback_publication(
            scheme_id, publication_id, body, actor=admin
        )
    except SchemePublishingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    defer_schemes_invalidation(db)
    defer_all_recommendations_invalidation(db)
    return await service.serialize_publication(pub)


# ------------------------------------------------------------------
# Admin Profile Fact Verification & Conflict Resolution (Phase 5B-2)
# ------------------------------------------------------------------


@router.get("/facts/review-queue", response_model=Paged)
async def admin_list_fact_review_queue(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    citizen_id: uuid.UUID | None = None,
    status: str | None = None,
    has_conflict: bool | None = None,
    fact_code: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Paginated admin queue of extracted/conflicting citizen profile facts needing review."""
    page, size = _resolve_paging(page, page_size)
    service = DocumentProvenanceService(db)
    try:
        items, total = await service.admin_list_fact_review_queue(
            page=page,
            page_size=size,
            citizen_id=citizen_id,
            status=status,
            has_conflict=has_conflict,
            fact_code=fact_code,
        )
    except FactReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return Paged(
        items=items,
        total=total,
        page=page,
        page_size=size,
        total_pages=_total_pages(total, size),
    )


@router.get("/facts/{fact_id}", response_model=AdminFactReviewItemOut)
async def admin_get_fact_review_detail(
    fact_id: uuid.UUID,
    citizen_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Inspect a single citizen profile fact with provenance, evidence, and conflict info."""
    service = DocumentProvenanceService(db)
    try:
        detail = await service.admin_get_fact_review_detail(
            fact_id, expected_citizen_id=citizen_id
        )
    except FactReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await release_read_only_session(db)
    return detail


@router.get("/citizens/{citizen_id}/facts", response_model=list[AdminFactReviewItemOut])
async def admin_list_citizen_facts(
    citizen_id: uuid.UUID,
    conflicts_only: bool = False,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Retrieve open profile facts (or only active conflicts) and provenance for a citizen."""
    citizen = await db.get(CitizenMaster, citizen_id)
    if citizen is None:
        raise HTTPException(status_code=404, detail="Citizen not found")
    service = DocumentProvenanceService(db)
    facts = (
        await service.get_conflicting_facts(citizen_id)
        if conflicts_only
        else await service.get_citizen_facts_with_provenance(citizen_id)
    )
    await release_read_only_session(db)
    return facts


@router.post("/facts/{fact_id}/verify", response_model=AdminFactActionResponse)
async def admin_verify_citizen_fact(
    fact_id: uuid.UUID,
    body: AdminFactVerifyRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Approve/verify a profile fact, optionally sync canonical singleton fields, and audit atomically."""
    import logging

    logger = logging.getLogger(__name__)
    service = DocumentProvenanceService(db)
    try:
        fact = await service.admin_verify_fact(
            fact_id=fact_id,
            admin_user_id=admin.user_id,
            approved_value=body.approved_value,
            reason=body.reason,
            commit=False,
            expected_citizen_id=body.expected_citizen_id,
        )
        before_state = getattr(fact, "_audit_before", None)
        canonical_sync: dict[str, Any] | None = None
        if body.sync_to_profile:
            canonical_sync = await service.sync_verified_fact_to_profile(fact)

        audit = AdminAuditService(db)
        await audit.record(
            actor=admin,
            action="PROFILE_FACT_VERIFIED",
            entity_type="PROFILE_FACT",
            entity_id=fact.fact_id,
            before=before_state,
            after=profile_fact_state(fact),
            context={
                "citizen_id": str(fact.citizen_id),
                "reason": body.reason,
                "sync_to_profile": body.sync_to_profile,
                "canonical_sync": canonical_sync,
            },
        )
        if canonical_sync and canonical_sync.get("synced"):
            await audit.record(
                actor=admin,
                action="CANONICAL_PROFILE_SYNCED_FROM_FACT",
                entity_type="CITIZEN",
                entity_id=fact.citizen_id,
                before={canonical_sync["domain"]: {canonical_sync["column"]: canonical_sync.get("previous_value")}},
                after={canonical_sync["domain"]: {canonical_sync["column"]: canonical_sync.get("new_value")}},
                context={"fact_id": str(fact.fact_id), "fact_code": fact.fact_code},
            )

        detail = await service.admin_get_fact_review_detail(fact.fact_id)
        await db.commit()
    except FactReviewError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("Admin fact verification failed for fact_id=%s", fact_id)
        raise HTTPException(
            status_code=500, detail="Could not verify profile fact right now."
        ) from exc

    db.info.pop("_post_commit_admin_stats", None)
    await service.invalidate_fact_caches(fact.citizen_id)
    await invalidate_admin_stats()
    return {"fact": detail, "canonical_sync": canonical_sync}


@router.post("/facts/{fact_id}/reject", response_model=AdminFactActionResponse)
async def admin_reject_citizen_fact(
    fact_id: uuid.UUID,
    body: AdminFactRejectRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Reject a candidate profile fact with mandatory reason, preserving provenance & auditing."""
    import logging

    logger = logging.getLogger(__name__)
    service = DocumentProvenanceService(db)
    try:
        fact = await service.admin_reject_fact(
            fact_id=fact_id,
            admin_user_id=admin.user_id,
            reason=body.reason,
            commit=False,
            expected_citizen_id=body.expected_citizen_id,
            require_reason=True,
        )
        before_state = getattr(fact, "_audit_before", None)
        await AdminAuditService(db).record(
            actor=admin,
            action="PROFILE_FACT_REJECTED",
            entity_type="PROFILE_FACT",
            entity_id=fact.fact_id,
            before=before_state,
            after=profile_fact_state(fact),
            context={
                "citizen_id": str(fact.citizen_id),
                "reason": body.reason,
            },
        )
        detail = await service.admin_get_fact_review_detail(fact.fact_id)
        await db.commit()
    except FactReviewError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("Admin fact rejection failed for fact_id=%s", fact_id)
        raise HTTPException(
            status_code=500, detail="Could not reject profile fact right now."
        ) from exc

    db.info.pop("_post_commit_admin_stats", None)
    await service.invalidate_fact_caches(fact.citizen_id)
    await invalidate_admin_stats()
    return {"fact": detail, "canonical_sync": None}


@router.post("/facts/{fact_id}/resolve-conflict", response_model=AdminFactActionResponse)
async def admin_resolve_citizen_fact_conflict(
    fact_id: uuid.UUID,
    body: AdminFactConflictResolveRequest,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Resolve an active conflict between profile data and extracted document evidence."""
    import logging

    logger = logging.getLogger(__name__)
    service = DocumentProvenanceService(db)
    try:
        fact = await service.admin_resolve_fact_conflict(
            fact_id=fact_id,
            admin_user_id=admin.user_id,
            decision=body.decision,
            reason=body.reason,
            document_id=body.document_id,
            provenance_id=body.provenance_id,
            commit=False,
            expected_citizen_id=body.expected_citizen_id,
        )
        before_state = getattr(fact, "_audit_before", None)
        canonical_sync: dict[str, Any] | None = None
        if body.sync_to_profile and fact.verification_status == "VERIFIED":
            canonical_sync = await service.sync_verified_fact_to_profile(fact)

        audit = AdminAuditService(db)
        await audit.record(
            actor=admin,
            action="PROFILE_FACT_CONFLICT_RESOLVED",
            entity_type="PROFILE_FACT",
            entity_id=fact.fact_id,
            before=before_state,
            after=profile_fact_state(fact),
            context={
                "citizen_id": str(fact.citizen_id),
                "decision": body.decision,
                "reason": body.reason,
                "document_id": str(body.document_id) if body.document_id else None,
                "provenance_id": str(body.provenance_id) if body.provenance_id else None,
                "canonical_sync": canonical_sync,
            },
        )
        if canonical_sync and canonical_sync.get("synced"):
            await audit.record(
                actor=admin,
                action="CANONICAL_PROFILE_SYNCED_FROM_FACT",
                entity_type="CITIZEN",
                entity_id=fact.citizen_id,
                before={canonical_sync["domain"]: {canonical_sync["column"]: canonical_sync.get("previous_value")}},
                after={canonical_sync["domain"]: {canonical_sync["column"]: canonical_sync.get("new_value")}},
                context={"fact_id": str(fact.fact_id), "fact_code": fact.fact_code},
            )

        detail = await service.admin_get_fact_review_detail(fact.fact_id)
        await db.commit()
    except FactReviewError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("Admin conflict resolution failed for fact_id=%s", fact_id)
        raise HTTPException(
            status_code=500, detail="Could not resolve fact conflict right now."
        ) from exc

    db.info.pop("_post_commit_admin_stats", None)
    await service.invalidate_fact_caches(fact.citizen_id)
    await invalidate_admin_stats()
    return {"fact": detail, "canonical_sync": canonical_sync}


# ------------------------------------------------------------------
# Scheduled government source monitoring (Phase 5)
# ------------------------------------------------------------------

class SourceChangeReviewRequest(BaseModel):
    status: str


@router.post("/sources/{source_id}/monitor")
async def admin_queue_source_monitoring(
    source_id: uuid.UUID,
    admin: UserAccount = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    source = await db.get(SchemeSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.status != "ACTIVE":
        raise HTTPException(status_code=409, detail="Only active sources can be monitored")
    active = (await db.execute(select(BackgroundJob).where(
        BackgroundJob.job_type == "SOURCE_DISCOVERY",
        BackgroundJob.status.in_(["QUEUED", "RETRY_WAIT", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES"]),
        BackgroundJob.payload_json["source_id"].astext == str(source_id),
    ).limit(1))).scalar_one_or_none()
    if active is not None:
        if not (active.payload_json or {}).get("monitoring"):
            raise HTTPException(status_code=409, detail="A regular source discovery job is already running. Try monitoring again after it completes.")
        return job_out(active)
    job = BackgroundJob(
        job_id=uuid.uuid4(),
        job_type="SOURCE_DISCOVERY", status="QUEUED",
        payload_json={"source_id": str(source_id), "resource_id": None, "force": False,
                      "max_depth": source.crawl_max_depth, "max_pages": source.crawl_page_limit,
                      "monitoring": True},
        idempotency_key=f"source-manual-monitor:{source_id}:{uuid.uuid4()}",
        requested_by_user_id=admin.user_id, attempt_count=0, max_attempts=3,
    )
    state = await db.get(SchemeSourceMonitorState, source_id, with_for_update=True)
    if state is None:
        state = SchemeSourceMonitorState(source_id=source_id)
        db.add(state)
    state.last_status = "QUEUED"
    state.last_job_id = job.job_id
    db.add(job)
    await AdminAuditService(db).record(actor=admin, action="SOURCE_MONITOR_QUEUED", entity_type="SOURCE", entity_id=source_id,
                                       context={"job_id": str(job.job_id), "manual": True})
    await db.commit()
    return job_out(job)


@router.get("/monitoring/summary")
async def admin_source_monitoring_summary(db: AsyncSession = Depends(get_db)) -> Any:
    sources = (await db.execute(select(SchemeSource, SchemeSourceMonitorState).outerjoin(
        SchemeSourceMonitorState, SchemeSourceMonitorState.source_id == SchemeSource.source_id
    ).where(SchemeSource.status == "ACTIVE"))).all()
    counts = (await db.execute(select(SchemeSourceChange.review_status, func.count()).group_by(SchemeSourceChange.review_status))).all()
    changes = {str(key): int(value) for key, value in counts}
    return {
        "active_sources": len(sources),
        "never_checked": sum(1 for _source, state in sources if state is None or state.last_checked_at is None),
        "sources_queued_or_running": sum(1 for _source, state in sources if state and state.last_status in {"QUEUED", "RUNNING"}),
        "sources_failed": sum(1 for _source, state in sources if state and state.last_status == "FAILED"),
        "new_changes": changes.get("NEW", 0), "reviewed_changes": changes.get("REVIEWED", 0),
        "ignored_changes": changes.get("IGNORED", 0),
        "recent_sources": [{"source_id": str(source.source_id), "source_name": source.source_name,
                             "monitor_interval_hours": source.monitor_interval_hours,
                             "last_checked_at": state.last_checked_at if state else None,
                             "next_check_at": state.next_check_at if state else None,
                             "status": state.last_status if state else "NEVER",
                             "last_job_id": str(state.last_job_id) if state and state.last_job_id else None}
                            for source, state in sources[:50]],
    }


@router.get("/monitoring/changes")
async def admin_source_monitoring_changes(
    status: str | None = None, page: int = 1, page_size: int = 25,
    db: AsyncSession = Depends(get_db),
) -> Any:
    page, page_size = _resolve_paging(page, page_size)
    stmt = select(SchemeSourceChange, SchemeSource.source_name).join(
        SchemeSource, SchemeSource.source_id == SchemeSourceChange.source_id)
    total_stmt = select(func.count()).select_from(SchemeSourceChange)
    if status:
        if status not in {"NEW", "REVIEWED", "IGNORED"}:
            raise HTTPException(status_code=400, detail="Invalid change review status")
        stmt = stmt.where(SchemeSourceChange.review_status == status)
        total_stmt = total_stmt.where(SchemeSourceChange.review_status == status)
    total = int((await db.execute(total_stmt)).scalar_one())
    rows = (await db.execute(stmt.order_by(SchemeSourceChange.detected_at.desc())
                            .offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [{"change_id": str(change.change_id), "source_id": str(change.source_id),
        "source_name": source_name, "resource_id": str(change.resource_id) if change.resource_id else None,
        "previous_document_id": str(change.previous_document_id) if change.previous_document_id else None,
        "current_document_id": str(change.current_document_id), "candidate_id": str(change.candidate_id) if change.candidate_id else None,
        "change_type": change.change_type, "materiality": change.materiality,
        "review_status": change.review_status, "summary": change.summary,
        "comparison": change.comparison_json, "detected_at": change.detected_at}
        for change, source_name in rows], "total": total, "page": page, "page_size": page_size,
        "total_pages": _total_pages(total, page_size)}


@router.get("/monitoring/changes/{change_id}/comparison")
async def admin_source_change_comparison(change_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> Any:
    change = await db.get(SchemeSourceChange, change_id)
    if change is None:
        raise HTTPException(status_code=404, detail="Source change not found")
    snapshots = []
    for doc_id in (change.previous_document_id, change.current_document_id):
        if doc_id is None:
            snapshots.append(None)
            continue
        doc = await db.get(SchemeSourceDocument, doc_id)
        if doc is None:
            snapshots.append(None)
            continue
        text = (await db.execute(select(SchemeSourceContent.raw_content).where(
            SchemeSourceContent.source_document_id == doc_id,
            SchemeSourceContent.content_type.in_(["EXTRACTED_TEXT", "NORMALIZED", "RAW"]),
        ).order_by(SchemeSourceContent.content_type))).scalars().first() or ""
        snapshots.append({"source_document_id": str(doc.source_document_id), "document_name": doc.document_name,
            "document_url": doc.document_url, "version": doc.version, "content_hash": doc.content_hash,
            "retrieved_at": doc.retrieved_at, "excerpt": text[:12000]})
    return {"change_id": str(change_id), "change_type": change.change_type,
            "summary": change.summary, "materiality": change.materiality,
            "previous": snapshots[0], "current": snapshots[1], "comparison": change.comparison_json,
            "automatically_published": False}


@router.patch("/monitoring/changes/{change_id}")
async def admin_review_source_change(change_id: uuid.UUID, body: SourceChangeReviewRequest,
                                     admin: UserAccount = Depends(require_admin),
                                     db: AsyncSession = Depends(get_db)) -> Any:
    if body.status not in {"REVIEWED", "IGNORED"}:
        raise HTTPException(status_code=400, detail="status must be REVIEWED or IGNORED")
    change = await db.get(SchemeSourceChange, change_id, with_for_update=True)
    if change is None:
        raise HTTPException(status_code=404, detail="Source change not found")
    before = {"review_status": change.review_status}
    change.review_status = body.status
    change.reviewed_by_user_id = admin.user_id
    change.reviewed_at = datetime.now(timezone.utc)
    await AdminAuditService(db).record(actor=admin, action=f"SOURCE_CHANGE_{body.status}", entity_type="SOURCE_CHANGE",
                                       entity_id=change_id, before=before, after={"review_status": body.status})
    await db.commit()
    return {"change_id": str(change_id), "review_status": change.review_status,
            "reviewed_at": change.reviewed_at}
