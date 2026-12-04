import uuid
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.scheme import SchemeDetailResponse, SchemeResponse
from app.services.scheme_service import SchemeService

router = APIRouter()


@router.get("/", response_model=List[SchemeResponse])
@router.get("/explore", response_model=List[SchemeResponse])
async def list_schemes(
    response: Response,
    q: Optional[str] = Query(None, description="Search keyword in scheme name, description, benefits, or department"),
    search: Optional[str] = Query(None, description="Alias for search query keyword"),
    persona: Optional[str] = Query(None, description="Target persona, e.g. FARMER, STUDENT, SENIOR, GENERAL"),
    income: Optional[float] = Query(None, ge=0, description="Applicant annual income (INR)"),
    state: Optional[str] = Query(None, description="Applicant state of residence"),
    age: Optional[int] = Query(None, ge=0, le=130, description="Applicant age in years"),
    category: Optional[str] = Query(None, description="Scheme category (e.g. AGRICULTURE, EDUCATION)"),
    skip: int = Query(0, ge=0, description="Number of schemes to skip"),
    limit: Optional[int] = Query(None, ge=1, le=100, description="Maximum number of schemes to return"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    response.headers["Cache-Control"] = "public, max-age=300, stale-while-revalidate=600"
    service = SchemeService(db)
    effective_q = (q or search or "").strip() or None
    return await service.get_all_schemes(
        q=effective_q,
        persona=persona,
        income=income,
        state=state,
        age=age,
        category=category,
        skip=skip,
        limit=limit,
    )


@router.get("/{scheme_id}", response_model=SchemeDetailResponse)
async def get_scheme(
    scheme_id: uuid.UUID,
    response: Response,
    db: AsyncSession = Depends(get_db)
) -> Any:
    response.headers["Cache-Control"] = "public, max-age=300, stale-while-revalidate=600"
    service = SchemeService(db)
    scheme = await service.get_scheme(scheme_id)
    if not scheme:
        raise HTTPException(status_code=404, detail="Scheme not found")
    return scheme
