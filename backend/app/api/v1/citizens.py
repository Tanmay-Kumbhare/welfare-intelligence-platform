import uuid
from typing import Any, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_optional
from app.api.v1.deps import get_authenticated_user, require_same_citizen
from app.cache import defer_admin_stats_invalidation, defer_recommendations_invalidation
from app.database import get_db, release_read_only_session
from app.models.auth import UserAccount
from app.schemas.citizen import (
    CitizenCreate,
    CitizenResponse,
    CitizenUpdate,
    CitizenUpdateResponse,
)
from app.schemas.profile_audit import ProfileAuditResponse
from app.schemas.education import (
    EducationRecordCreate,
    EducationRecordResponse,
    EducationRecordUpdate,
)
from app.services.citizen_service import CitizenService
from app.services.profile_sync_service import ProfileSyncService

router = APIRouter()


@router.post("/", response_model=CitizenResponse, status_code=status.HTTP_201_CREATED)
async def register_citizen(
    data: CitizenCreate,
    current_user: Optional[UserAccount] = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = CitizenService(db)
    user_id = current_user.user_id if current_user else None
    created = await service.register_citizen(data, user_id=user_id)
    defer_admin_stats_invalidation(db)
    return created


@router.get("/{citizen_id}", response_model=CitizenResponse)
async def get_citizen(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    # Ownership first: reject anonymous and non-owner callers before resource lookup.
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    citizen = await service.get_citizen(citizen_id)
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")
    await release_read_only_session(db)
    return citizen


@router.put("/{citizen_id}", response_model=CitizenUpdateResponse)
async def update_citizen(
    citizen_id: uuid.UUID,
    data: CitizenUpdate,
    skip_fact_sync: bool = False,
    sync_if_changed_only: bool = False,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    # Ownership first: an authenticated user must not edit another citizen.
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    citizen = await service.update_citizen(
        citizen_id,
        data,
        skip_fact_sync=skip_fact_sync,
        sync_if_changed_only=sync_if_changed_only,
    )
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")
    defer_recommendations_invalidation(db, citizen_id)
    return citizen


# ----------------------------------------------------------------------
# Repeatable Education Records Endpoints
# ----------------------------------------------------------------------

@router.get("/{citizen_id}/education", response_model=list[EducationRecordResponse])
async def list_education_records(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Sequence[EducationRecordResponse]:
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    return await service.list_education_records(citizen_id)


@router.post(
    "/{citizen_id}/education",
    response_model=EducationRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_education_record(
    citizen_id: uuid.UUID,
    data: EducationRecordCreate,
    skip_fact_sync: bool = False,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> EducationRecordResponse:
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    record = await service.add_education_record(
        citizen_id, data, skip_fact_sync=skip_fact_sync
    )
    defer_recommendations_invalidation(db, citizen_id)
    return record


@router.put(
    "/{citizen_id}/education/{record_id}",
    response_model=EducationRecordResponse,
)
async def update_education_record(
    citizen_id: uuid.UUID,
    record_id: uuid.UUID,
    data: EducationRecordUpdate,
    skip_fact_sync: bool = False,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> EducationRecordResponse:
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    updated = await service.update_education_record(
        record_id, citizen_id, data, skip_fact_sync=skip_fact_sync
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Education record not found")
    defer_recommendations_invalidation(db, citizen_id)
    return updated


@router.delete(
    "/{citizen_id}/education/{record_id}",
    status_code=status.HTTP_200_OK,
)
async def delete_education_record(
    citizen_id: uuid.UUID,
    record_id: uuid.UUID,
    skip_fact_sync: bool = False,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    await require_same_citizen(user, citizen_id, db)
    service = CitizenService(db)
    deleted = await service.delete_education_record(
        record_id, citizen_id, skip_fact_sync=skip_fact_sync
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Education record not found")
    defer_recommendations_invalidation(db, citizen_id)
    return {"deleted": True, "record_id": str(record_id)}


def _citizen_response_dict(citizen) -> dict:
    return CitizenResponse.model_validate(citizen).model_dump()


@router.get("/audit/{citizen_id}", response_model=ProfileAuditResponse)
async def audit_citizen_profile(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Audits a citizen profile for conflicting facts, stale records,
    document mismatches, and missing information. Read-only.
    """
    await require_same_citizen(user, citizen_id, db)

    from app.repositories.citizen_repository import CitizenRepository
    from app.repositories.scheme_repository import SchemeRepository
    from app.services.document_service import DocumentService
    from app.services.profile_audit_service import ProfileAuditService

    citizen_repo = CitizenRepository(db)
    citizen = await citizen_repo.get_full_profile(citizen_id)
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")

    scheme_repo = SchemeRepository(db)
    schemes = await scheme_repo.get_all_active_for_evaluation()

    doc_service = DocumentService(db)
    documents = await doc_service.get_citizen_documents(citizen_id)

    return ProfileAuditService.audit_citizen_profile(
        citizen=citizen,
        schemes=schemes,
        documents=documents,
    )


# ----------------------------------------------------------------------
# Profile Facts & Provenance Endpoints (Phase 4)
# ----------------------------------------------------------------------


@router.get("/{citizen_id}/facts")
async def get_citizen_profile_facts(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve all active profile facts for a citizen with complete provenance records,
    verification statuses, source documents, and conflict indicators.
    """
    await require_same_citizen(user, citizen_id, db)
    from app.services.document_provenance_service import DocumentProvenanceService

    service = DocumentProvenanceService(db)
    facts = await service.get_citizen_facts_with_provenance(citizen_id)
    await release_read_only_session(db)
    return facts


@router.get("/{citizen_id}/facts/conflicts")
async def get_citizen_conflicting_facts(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve only active profile facts that have detected conflicts between
    user-provided data and document-extracted candidate values.
    """
    await require_same_citizen(user, citizen_id, db)
    from app.services.document_provenance_service import DocumentProvenanceService

    service = DocumentProvenanceService(db)
    conflicts = await service.get_conflicting_facts(citizen_id)
    await release_read_only_session(db)
    return conflicts


@router.get("/{citizen_id}/extracted-prefill")
async def get_citizen_extracted_prefill(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Read-only prefill suggestions derived from the citizen's uploaded & extracted
    documents for Profile editing and Eligibility questionnaire autofill.
    """
    await require_same_citizen(user, citizen_id, db)
    from app.services.document_provenance_service import DocumentProvenanceService

    service = DocumentProvenanceService(db)
    prefill = await service.build_extracted_prefill(citizen_id)
    await release_read_only_session(db)
    return prefill


@router.get("/{citizen_id}/facts/{fact_id}/history")
async def get_fact_provenance_history(
    citizen_id: uuid.UUID,
    fact_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve full chronological audit trail and provenance history for a single fact.
    """
    await require_same_citizen(user, citizen_id, db)
    from app.services.document_provenance_service import DocumentProvenanceService

    service = DocumentProvenanceService(db)
    history = await service.get_fact_history(fact_id, citizen_id)
    await release_read_only_session(db)
    if not history:
        raise HTTPException(status_code=404, detail="Profile fact not found")
    return history
