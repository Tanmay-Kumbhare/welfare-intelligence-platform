from collections import deque
from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
import threading
import time
import uuid
from typing import Any
from pydantic import BaseModel
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_authenticated_user, require_same_citizen
from app.auth.crypto import decrypt_file_bytes, is_encrypted_blob
from app.cache import cache_service
from app.config import get_settings
from app.database import get_db, release_read_only_session
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.repositories.citizen_repository import CitizenRepository
from app.services.citizen_document_extraction_service import DocumentExtractionService
from app.services.document_comparison_service import DocumentComparisonService
from app.services.document_provenance_service import DocumentProvenanceService
from app.services.document_service import DocumentService
from app.services.ocr_service import OCRService
from app.services.rag_service import extract_structured_profile_fields
from app.utils.async_offload import (
    ConcurrencyLimitExceededError,
    ocr_workload_gate,
    run_cpu_bound,
    run_io_bound,
)

logger = logging.getLogger(__name__)
router = APIRouter()

_PREVIEW_ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
_ocr_preview_rate_lock = threading.Lock()
_ocr_preview_rate_buckets: dict[str, deque[float]] = {}


def _reset_ocr_preview_rate_limits() -> None:
    """Test helper to clear in-memory OCR preview rate limit buckets."""
    with _ocr_preview_rate_lock:
        _ocr_preview_rate_buckets.clear()


async def _enforce_ocr_preview_rate_limit(actor_key: str) -> None:
    """Enforce per-user sliding/fixed window limit on /documents/ocr-preview."""
    settings = get_settings()
    limit = max(1, int(settings.OCR_PREVIEW_RATE_LIMIT_REQUESTS))
    window = max(1, int(settings.OCR_PREVIEW_RATE_LIMIT_WINDOW_SECONDS))
    safe_key = hashlib.sha256((actor_key or "anonymous").encode("utf-8")).hexdigest()[:16]

    client = await cache_service.get_client()
    if client is not None:
        try:
            redis_key = f"vidyasetu:ocr_preview:ratelimit:{safe_key}"
            count = await client.incr(redis_key)
            if count == 1:
                await client.expire(redis_key, window)
            if count > limit:
                raise HTTPException(
                    status_code=429,
                    detail="Too many OCR preview requests. Please wait before retrying.",
                    headers={"Retry-After": str(window)},
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Redis OCR preview rate limit failed, using memory fallback: %s", exc)

    now = time.monotonic()
    with _ocr_preview_rate_lock:
        bucket = _ocr_preview_rate_buckets.setdefault(safe_key, deque())
        while bucket and now - bucket[0] >= window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=429,
                detail="Too many OCR preview requests. Please wait before retrying.",
                headers={"Retry-After": str(window)},
            )
        bucket.append(now)


def _has_valid_preview_signature(ext: str, data: bytes) -> bool:
    if ext == ".pdf":
        return data.startswith(b"%PDF-")
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


@router.post("/ocr-preview")
async def ocr_preview_for_profile(
    file: UploadFile = File(...),
    doc_type: str = Form(default="auto"),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """Authenticated stateless OCR + structured field extraction for auto-filling /profile."""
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
    if not _has_valid_preview_signature(ext, file_bytes):
        raise HTTPException(
            status_code=400,
            detail=f"File signature does not match file extension '{ext}'.",
        )

    if isinstance(user, UserAccount):
        await _enforce_ocr_preview_rate_limit(str(user.user_id))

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
        logger.exception("OCR preview processing failed")
        raise HTTPException(
            status_code=503,
            detail="Document OCR preview failed. Please try again later.",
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


async def _get_citizen_scoped_document(
    doc_service: DocumentService,
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
) -> CitizenDocument:
    """Load a document and ensure it belongs to the specified citizen_id without disclosing other citizens' records."""
    doc = await doc_service.get_document(document_id)
    if not doc or doc.citizen_id != citizen_id:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


async def _trigger_document_ocr_for_doc(
    doc: CitizenDocument,
    doc_service: DocumentService,
    db: AsyncSession,
) -> dict[str, Any]:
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
                citizen_id=doc.citizen_id,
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
    return await _trigger_document_ocr_for_doc(doc, doc_service, db)


async def _get_document_ocr_response(
    doc: CitizenDocument,
    db: AsyncSession,
) -> dict[str, Any]:
    payload = {
        "document_id": str(doc.document_id),
        "ocr_status": doc.ocr_status,
        "ocr_error": doc.ocr_error,
        "ocr_processed_at": (
            doc.ocr_processed_at.isoformat() if doc.ocr_processed_at else None
        ),
        "extracted_text": doc.extracted_text,
        "has_text": bool(doc.extracted_text and doc.extracted_text.strip()),
    }
    await release_read_only_session(db)
    return payload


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
    return await _get_document_ocr_response(doc, db)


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
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _trigger_document_ocr_for_doc(doc, doc_service, db)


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
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _get_document_ocr_response(doc, db)


# ---------------------------------------------------------------------------
# Phase 3: Structured Data Extraction Endpoints
# ---------------------------------------------------------------------------


async def _extract_document_data_for_doc(
    doc: CitizenDocument,
    db: AsyncSession,
    user: UserAccount,
) -> dict[str, Any]:
    if not doc.extracted_text or not doc.extracted_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Document OCR text has not been extracted yet. Please extract text first.",
        )

    doc.extraction_status = "PROCESSING"
    await db.commit()

    extractor = DocumentExtractionService()
    result = extractor.extract_structured_data(
        doc.extracted_text,
        detected_type=doc.detected_type,
        requirement_type=doc.requirement_type,
    )

    doc.extraction_status = result.status
    doc.extracted_data = result.data if result.is_success else None
    doc.extraction_error = result.error_message if not result.is_success else None
    doc.extracted_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(doc)

    # Automatically integrate document candidate facts into profile facts & provenance
    integration_info = None
    if result.is_success and result.data:
        prov_service = DocumentProvenanceService(db)
        try:
            integration_info = await prov_service.integrate_document_facts(
                doc, acting_user_id=user.user_id
            )
        except Exception:
            await db.rollback()
            logger.exception("Document fact integration failed for document_id=%s", doc.document_id)
            integration_info = {"error": "Profile fact integration failed"}

    return {
        "document_id": str(doc.document_id),
        "extraction_status": doc.extraction_status,
        "extraction_error": doc.extraction_error,
        "extracted_at": doc.extracted_at.isoformat() if doc.extracted_at else None,
        "extracted_data": doc.extracted_data,
        "fact_integration": integration_info,
    }


@router.post("/{document_id}/extract")
async def extract_document_data(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Extract structured fields from OCR text of a citizen document.
    Requires prior OCR text extraction.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)
    return await _extract_document_data_for_doc(doc, db, user)


async def _get_document_extraction_response(
    doc: CitizenDocument,
    db: AsyncSession,
) -> dict[str, Any]:
    payload = {
        "document_id": str(doc.document_id),
        "extraction_status": doc.extraction_status,
        "extraction_error": doc.extraction_error,
        "extracted_at": doc.extracted_at.isoformat() if doc.extracted_at else None,
        "extracted_data": doc.extracted_data,
    }
    await release_read_only_session(db)
    return payload


@router.get("/{document_id}/extraction")
async def get_document_extraction(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve structured extraction results for a document.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)
    return await _get_document_extraction_response(doc, db)


@router.post("/{citizen_id}/{document_id}/extract")
async def extract_citizen_document_data(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Extract structured data scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _extract_document_data_for_doc(doc, db, user)


@router.get("/{citizen_id}/{document_id}/extraction")
async def get_citizen_document_extraction(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve structured extraction scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _get_document_extraction_response(doc, db)


# ---------------------------------------------------------------------------
# Phase 3: Profile Comparison Endpoints
# ---------------------------------------------------------------------------


async def _compare_document_with_profile_for_doc(
    doc: CitizenDocument,
    db: AsyncSession,
) -> dict[str, Any]:
    if not doc.extracted_text or not doc.extracted_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Document OCR text has not been extracted yet. Please extract text first.",
        )

    # Auto-run structured extraction if not completed
    if doc.extraction_status != "COMPLETED" or not doc.extracted_data:
        extractor = DocumentExtractionService()
        result = extractor.extract_structured_data(
            doc.extracted_text,
            detected_type=doc.detected_type,
            requirement_type=doc.requirement_type,
        )
        doc.extraction_status = result.status
        doc.extracted_data = result.data if result.is_success else None
        doc.extraction_error = result.error_message if not result.is_success else None
        doc.extracted_at = datetime.now(timezone.utc)
        await db.commit()

    citizen_repo = CitizenRepository(db)
    citizen = await citizen_repo.get_by_id(doc.citizen_id)
    if not citizen:
        raise HTTPException(status_code=404, detail="Citizen profile not found")

    comparator = DocumentComparisonService()
    report = comparator.compare_document_with_profile(doc, citizen)

    doc.comparison_data = report.to_dict()
    doc.comparison_status = report.overall_status
    doc.compared_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(doc)

    return {
        "document_id": str(doc.document_id),
        "citizen_id": str(doc.citizen_id),
        "comparison_status": doc.comparison_status,
        "overall_status": report.overall_status,
        "compared_at": doc.compared_at.isoformat() if doc.compared_at else None,
        "comparison_data": doc.comparison_data,
    }


@router.post("/{document_id}/compare")
async def compare_document_with_profile(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Compare structured document extraction against the citizen's profile.
    Auto-extracts structured fields if not already done.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)
    return await _compare_document_with_profile_for_doc(doc, db)


async def _get_document_comparison_response(
    doc: CitizenDocument,
    db: AsyncSession,
) -> dict[str, Any]:
    payload = {
        "document_id": str(doc.document_id),
        "citizen_id": str(doc.citizen_id),
        "comparison_status": doc.comparison_status or "NOT_COMPARED",
        "compared_at": doc.compared_at.isoformat() if doc.compared_at else None,
        "comparison_data": doc.comparison_data,
    }
    await release_read_only_session(db)
    return payload


@router.get("/{document_id}/comparison")
async def get_document_comparison(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve profile comparison results for a document.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)
    return await _get_document_comparison_response(doc, db)


@router.post("/{citizen_id}/{document_id}/compare")
async def compare_citizen_document_with_profile(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Compare document with profile scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _compare_document_with_profile_for_doc(doc, db)


@router.get("/{citizen_id}/{document_id}/comparison")
async def get_citizen_document_comparison(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Retrieve comparison results scoped to a citizen profile and document.
    """
    await require_same_citizen(user, citizen_id, db)
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _get_document_comparison_response(doc, db)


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


def _decrypted_document_response(
    file_path: Path,
    content_type: str,
    filename: str,
    disposition: str,
    citizen_id: uuid.UUID,
) -> Response:
    raw_bytes = file_path.read_bytes()
    plain_bytes = (
        decrypt_file_bytes(raw_bytes, aad=f"citizen:{citizen_id}".encode("utf-8"))
        if is_encrypted_blob(raw_bytes)
        else raw_bytes
    )
    return Response(
        content=plain_bytes,
        media_type=content_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{document_id}")
async def get_document_file(
    document_id: uuid.UUID,
    disposition: str = Query("inline", pattern="^(inline|attachment)$"),
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Response:
    """
    Securely retrieve, decrypt in memory, and stream an uploaded document file by document ID.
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

    try:
        return _decrypted_document_response(
            file_path, content_type, filename, disposition, doc.citizen_id
        )
    except ValueError:
        raise HTTPException(status_code=500, detail="Document decryption failed")


# ---------------------------------------------------------------------------
# Phase 4: Document Fact Integration Endpoints
# ---------------------------------------------------------------------------


async def _integrate_document_facts_for_doc(
    doc: CitizenDocument,
    db: AsyncSession,
    user: UserAccount,
) -> dict[str, Any]:
    provenance_service = DocumentProvenanceService(db)
    return await provenance_service.integrate_document_facts(
        doc, acting_user_id=user.user_id
    )


@router.post("/{document_id}/integrate-facts")
async def integrate_document_facts_endpoint(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Explicitly trigger integration of document-extracted candidate facts
    into canonical profile facts and provenance audit tables.
    """
    doc_service = DocumentService(db)
    doc = await doc_service.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await require_same_citizen(user, doc.citizen_id, db)
    return await _integrate_document_facts_for_doc(doc, db, user)


@router.post("/{citizen_id}/{document_id}/integrate-facts")
async def integrate_citizen_document_facts_endpoint(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Any:
    """
    Citizen-scoped endpoint to trigger integration of document candidate facts.
    """
    await require_same_citizen(user, citizen_id, db)
    doc_service = DocumentService(db)
    doc = await _get_citizen_scoped_document(doc_service, citizen_id, document_id)
    return await _integrate_document_facts_for_doc(doc, db, user)


@router.get("/{citizen_id}/{document_id}")
async def get_citizen_document_file(
    citizen_id: uuid.UUID,
    document_id: uuid.UUID,
    disposition: str = Query("inline", pattern="^(inline|attachment)$"),
    db: AsyncSession = Depends(get_db),
    user: UserAccount = Depends(get_authenticated_user),
) -> Response:
    """
    Securely retrieve, decrypt in memory, and stream an uploaded document file scoped to a citizen profile.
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

    try:
        return _decrypted_document_response(
            file_path, content_type, filename, disposition, citizen_id
        )
    except ValueError:
        raise HTTPException(status_code=500, detail="Document decryption failed")
