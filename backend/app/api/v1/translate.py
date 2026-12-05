"""
Controlled multilingual translation API endpoints.

Endpoints:
  GET  /api/v1/translate/languages  — List supported languages and capability status.
  POST /api/v1/translate/resolve    — Translate server-controlled UI keys and
                                      allowlisted public scheme/form content only.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.schemas.translation import (
    LanguagesResponse,
    TranslationResolveRequest,
    TranslationResolveResponse,
)
from app.services.translation_catalog import (
    SERVER_UI_CATALOG,
    SUPPORTED_LANGUAGES,
)
from app.services.translation_service import (
    TranslationRateLimitError,
    TranslationService,
    TranslationServiceError,
    build_translation_provider,
)

router = APIRouter()


def _client_rate_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "anonymous"


@router.get("/languages", response_model=LanguagesResponse)
async def list_supported_languages(response: Response) -> Any:
    """Return all 13 supported UI languages and safe provider configuration status."""
    response.headers["Cache-Control"] = "public, max-age=3600"
    settings = get_settings()
    provider = build_translation_provider(settings)
    return {
        "languages": list(SUPPORTED_LANGUAGES),
        "default_language": "en",
        "provider": provider.name,
        "provider_configured": bool(
            settings.TRANSLATION_ENABLED and provider.is_configured
        ),
        "available_ui_keys_count": len(SERVER_UI_CATALOG),
    }


@router.post("/resolve", response_model=TranslationResolveResponse)
async def resolve_translations(
    payload: TranslationResolveRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Resolve translations for server-controlled UI keys and allowlisted ACTIVE
    public schemes/forms. Never accepts arbitrary caller text or PII.
    """
    service = TranslationService(db=db)
    try:
        return await service.resolve_translations(
            target_lang=payload.target_lang,
            keys=payload.keys,
            scheme_ids=payload.scheme_ids,
            include_all_active_schemes=payload.include_all_active_schemes,
            form_code=payload.form_code,
            client_key=_client_rate_key(request),
        )
    except TranslationRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.message,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    except TranslationServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
