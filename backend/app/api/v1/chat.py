"""RAG Chatbot API endpoints."""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_optional
from app.api.v1.deps import require_admin, require_same_citizen
from app.config import get_settings
from app.database import checkpoint_managed_session, get_db, release_managed_session
from app.models.auth import UserAccount
from app.services.auth_service import AuthService
from app.services.rag_service import (
    extract_text_from_upload,
    generate_chat_response,
    sync_schemes_to_rag,
)
from app.utils.async_offload import ConcurrencyLimitExceededError

logger = logging.getLogger(__name__)
router = APIRouter()
logger = logging.getLogger(__name__)

_ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}


class ChatTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: List[ChatTurn] = Field(default_factory=list)
    citizen_id: Optional[uuid.UUID] = None


class ChatSource(BaseModel):
    scheme_id: Optional[str] = None
    scheme_name: str
    official_url: str = ""
    chunk_type: str


class ChatResponse(BaseModel):
    answer: str
    provider: str
    rewritten_query: str
    sources: List[ChatSource]
    attachment_name: Optional[str] = None


async def _resolve_chat_citizen_id(
    raw_citizen_id: uuid.UUID | str | None,
    current_user: Optional[UserAccount],
    db: AsyncSession,
) -> Optional[uuid.UUID]:
    """Resolve optional citizen context safely without trusting unverified citizen_ids."""
    requested_id: Optional[uuid.UUID] = None
    if isinstance(raw_citizen_id, uuid.UUID):
        requested_id = raw_citizen_id
    elif isinstance(raw_citizen_id, str):
        cleaned = raw_citizen_id.strip()
        if cleaned and cleaned not in {"null", "undefined"}:
            try:
                requested_id = uuid.UUID(cleaned)
            except ValueError as exc:
                raise HTTPException(
                    status_code=422, detail="Invalid citizen_id format"
                ) from exc

    if requested_id is not None:
        # Anonymous callers -> 401; non-matching/unlinked non-admin -> 403; owner/admin -> allowed
        await require_same_citizen(current_user, requested_id, db)
        return requested_id

    if current_user is not None:
        citizen_id = getattr(current_user, "citizen_id", None)
        if citizen_id is not None:
            return citizen_id
        citizen = await AuthService(db).get_citizen_for_user(current_user)
        return citizen.citizen_id if citizen is not None else None
    return None


def _has_valid_upload_signature(ext: str, data: bytes) -> bool:
    if ext == ".pdf":
        return data.startswith(b"%PDF-")
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


@router.post("", response_model=ChatResponse)
async def chat_with_assistant(
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[UserAccount] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    """Answer citizen questions using Hybrid RAG + authorized citizen eligibility context."""
    resolved_citizen_id = await _resolve_chat_citizen_id(
        payload.citizen_id, current_user, db
    )

    # Checkpoint/release auth DB connection before query-rewrite/LLM waits while keeping
    # the session usable for RAG retrieval + citizen context.
    await checkpoint_managed_session(db)

    try:
        result = await generate_chat_response(
            db=db,
            message=payload.message.strip(),
            history=[t.model_dump() for t in payload.history],
            citizen_id=resolved_citizen_id,
        )
        return result
    except ConcurrencyLimitExceededError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "2"},
        ) from exc
    except Exception:
        logger.exception("Assistant chat request failed")
        raise HTTPException(
            status_code=503,
            detail="Assistant temporarily unavailable. Please try again later.",
        ) from None


@router.post("/upload", response_model=ChatResponse)
async def chat_with_document(
    file: UploadFile = File(...),
    message: str = Form(default="Analyze this document and tell me which schemes or scholarships match it."),
    history: str = Form(default="[]"),
    citizen_id: Optional[str] = Form(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[UserAccount] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    """Store an uploaded PDF/image, extract its text, and answer using Hybrid RAG."""
    settings = get_settings()
    filename = file.filename or "document"
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type. Please upload PDF, PNG, JPG, JPEG, or WebP.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > settings.MAX_DOCUMENT_FILE_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit.")
    if not _has_valid_upload_signature(ext, file_bytes):
        raise HTTPException(
            status_code=400,
            detail=f"File signature does not match extension '{ext}'.",
        )

    resolved_citizen_id = await _resolve_chat_citizen_id(citizen_id, current_user, db)

    try:
        parsed_history = json.loads(history) if history else []
        if not isinstance(parsed_history, list):
            parsed_history = []
    except json.JSONDecodeError:
        parsed_history = []

    # Checkpoint/release auth DB connection before slow disk/OCR/Vision/rewrite work.
    await checkpoint_managed_session(db)

    try:
        extracted_text, _saved_path = await extract_text_from_upload(
            file_bytes=file_bytes,
            filename=filename,
            content_type=file.content_type or "",
            citizen_id=resolved_citizen_id,
        )
        if not extracted_text:
            await release_managed_session(db)
            raise HTTPException(
                status_code=422,
                detail="Could not extract readable text from the uploaded file. Please upload a clearer image or PDF.",
            )

        user_msg = message.strip() or "Analyze this document and tell me which schemes or scholarships match it."
        result = await generate_chat_response(
            db=db,
            message=user_msg,
            history=parsed_history,
            citizen_id=resolved_citizen_id,
            attachment_text=extracted_text,
            attachment_name=filename,
        )
        result["attachment_name"] = filename
        return result
    except HTTPException:
        raise
    except ConcurrencyLimitExceededError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "2"},
        ) from exc
    except Exception:
        logger.exception("Chat document processing failed")
        raise HTTPException(
            status_code=503,
            detail="Could not process the uploaded document right now. Please try again later.",
        ) from None


@router.post("/sync")
async def sync_rag_knowledge_base(
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    _: UserAccount = Depends(require_admin),
) -> Dict[str, Any]:
    """Admin endpoint to re-index active/updated schemes into pgvector."""
    return await sync_schemes_to_rag(db=db, force=force)
