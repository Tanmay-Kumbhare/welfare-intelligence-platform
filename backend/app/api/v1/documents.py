from datetime import datetime, timezone
from pathlib import Path
import uuid
from typing import Any
from pydantic import BaseModel
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_authenticated_user, require_same_citizen
from app.config import get_settings
from app.database import get_db, release_read_only_session
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.repositories.citizen_repository import CitizenRepository
from app.services.document_service import DocumentService
from app.services.ocr_service import OCRService
from app.services.rag_service import extract_structured_profile_fields
from app.utils.async_offload import (
    ConcurrencyLimitExceededError,
    ocr_workload_gate,
    run_cpu_bound,
    run_io_bound,
)

router = APIRouter()

_PREVIEW_ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}


@router.post("/ocr-preview")
async def ocr_preview_for_profile(
    file: UploadFile = File(...),
    doc_type: str = Form(default="auto"),
) -> Any:
    """Stateless OCR + structured field extraction for auto-filling /profile."""
    settings = get_settings()
    filename = file.filename or "document"
    ext = Path(filename).suffix.lower()
    if ext not in _PREVIEW_ALLOWED_EXTS:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type. Upload PDF, PNG, JPG, JPEG, or WebP.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > settings.MAX_DOCUMENT_FILE_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit.")

    try:
        return await extract_structured_profile_fields(
            file_bytes=file_bytes,
            filename=filename,
            content_type=file.content_type or "",
            doc_type=doc_type,
        )
    except ConcurrencyLimitExceededError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "2"},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"OCR preview failed: {exc}",
        ) from exc


class DocumentUploadRequest(BaseModel):
    requirement_type: str
    filename: str
    content_type: str
    content_base64: str


@router.get("/requirements/{citizen_id}")
async def get_document_requirements(
    citizen_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """Returns domain-level document requirements and current upload status."""
    verified_citizen = await require_same_citizen(user, citizen_id, db)

    if isinstance(verified_citizen, CitizenMaster) and verified_citizen.citizen_id == citizen_id:
        citizen = verified_citizen
    else:
        citizen_repo = CitizenRepository(db)
        citizen = await citizen_repo.get_identity_by_id(citizen_id)
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen not found")

    doc_service = DocumentService(db)
    requirements = await doc_service.get_requirements_for_citizen(citizen)
    await release_read_only_session(db)
    return requirements


@router.post("/upload/{citizen_id}")
async def upload_document(
    citizen_id: uuid.UUID,
    payload: DocumentUploadRequest,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """Uploads a document (base64 encoded), validates signature, saves to secure storage, and returns status."""
    verified_citizen = await require_same_citizen(user, citizen_id, db)

    if not (isinstance(verified_citizen, CitizenMaster) and verified_citizen.citizen_id == citizen_id):
        citizen_repo = CitizenRepository(db)
        if not await citizen_repo.exists(citizen_id):
            raise HTTPException(status_code=404, detail="Citizen not found")

    doc_service = DocumentService(db)
    try:
        doc = await doc_service.upload_document(
            citizen_id=citizen_id,
            requirement_type=payload.requirement_type,
            filename=payload.filename,
            content_type=payload.content_type,
            content_base64=payload.content_base64,
        )
        return {
            "document_id": str(doc.document_id),
            "original_filename": doc.original_filename,
            "detected_type": doc.detected_type,
            "validation_status": doc.validation_status,
            "validation_message": doc.validation_message,
            "file_size": doc.file_size,
            "file_hash": doc.file_hash,
            "storage_path": doc.storage_path,
            "ocr_status": doc.ocr_status,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{document_id}/ocr")
async def trigger_document_ocr(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Trigger OCR and text extraction for an uploaded citizen document.
    Enforces citizen profile ownership or authorized admin permissions.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)

    try:
        file_path, content_type, _ = await run_io_bound(doc_service.resolve_document_file, doc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid storage path")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Physical document file not found")

    settings = get_settings()
    try:
        async with ocr_workload_gate.acquire(
            limit=settings.OCR_MAX_CONCURRENCY,
            max_waiters=settings.OCR_MAX_QUEUE_WAITERS,
            timeout_seconds=settings.OCR_QUEUE_WAIT_TIMEOUT_SECONDS,
        ):
            doc.ocr_status = "PROCESSING"
            await db.commit()

            ocr_service = OCRService()
            result = await run_cpu_bound(
                ocr_service.process_document_file,
                file_path,
                content_type=content_type,
            )

            doc.ocr_status = result.status
            doc.extracted_text = result.extracted_text if result.is_success else None
            doc.ocr_error = result.error_message if not result.is_success else None
            doc.ocr_processed_at = datetime.now(timezone.utc)
            await db.commit()
            await db.refresh(doc)
    except ConcurrencyLimitExceededError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "2"},
        ) from exc

    return {
        "document_id": str(doc.document_id),
        "ocr_status": doc.ocr_status,
        "ocr_error": doc.ocr_error,
        "ocr_processed_at": (
            doc.ocr_processed_at.isoformat() if doc.ocr_processed_at else None
        ),
        "engine_used": result.engine_used,
        "char_count": result.char_count,
        "page_count": result.page_count,
    }


@router.get("/{document_id}/ocr")
async def get_document_ocr(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve OCR text extraction status and extracted text for a document.
    Enforces citizen profile ownership or authorized admin permissions.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)

    return {
        "document_id": str(doc.document_id),
        "ocr_status": doc.ocr_status,
        "ocr_error": doc.ocr_error,
        "ocr_processed_at": (
            doc.ocr_processed_at.isoformat() if doc.ocr_processed_at else None
        ),
        "extracted_text": doc.extracted_text,
        "has_text": bool(doc.extracted_text and doc.extracted_text.strip()),
    }


@router.post("/{citizen_id}/{document_id}/ocr")
async def trigger_citizen_document_ocr(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Trigger OCR scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    return await trigger_document_ocr(document_id=document_id, db=db, user=user)


@router.get("/{citizen_id}/{document_id}/ocr")
async def get_citizen_document_ocr(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve OCR results scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    return await get_document_ocr(document_id=document_id, db=db, user=user)


@router.delete("/{citizen_id}/{document_id}")
async def delete_document(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """Deletes an uploaded document and removes its physical storage file."""
    await require_same_citizen(user, citizen_id, db)

    doc_service = DocumentService(db)
    success = await doc_service.delete_document(citizen_id, document_id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"status": "deleted"}


@router.get("/{document_id}")
async def get_document_file(
    document_id: uuid.UUID,
    disposition: str = Query("inline", pattern="^(inline|attachment)$"),
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> FileResponse:
    """
    Securely retrieve and stream an uploaded document file by document ID.
    Only the document owner or an authorized administrator may access the file.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)

    try:
        file_path, content_type, filename = doc_service.resolve_document_file(doc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid storage path")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Document file not found")

    return FileResponse(
        path=file_path,
        media_type=content_type,
        filename=filename,
        content_disposition_type=disposition,
    )


@router.get("/{citizen_id}/{document_id}")
async def get_citizen_document_file(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    disposition: str = Query("inline", pattern="^(inline|attachment)$"),
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> FileResponse:
    """
    Securely retrieve and stream an uploaded document file scoped to a citizen profile.
    Only the document owner or an authorized administrator may access the file.
    """
    await require_same_citizen(user, citizen_id, db)

    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id, citizen_id=citizen_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        file_path, content_type, filename = doc_service.resolve_document_file(doc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid storage path")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Document file not found")

    return FileResponse(
        path=file_path,
        media_type=content_type,
        filename=filename,
        content_disposition_type=disposition,
    )
