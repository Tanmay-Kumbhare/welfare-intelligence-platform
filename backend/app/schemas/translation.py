"""
Pydantic schemas for the controlled multilingual translation API.

All request payloads forbid extra fields (`extra="forbid"`) and accept only
server-controlled UI keys and allowlisted public scheme/form identifiers.
Arbitrary user-supplied strings are never accepted for translation.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

SupportedLanguageCode = Literal[
    "en", "hi", "mr", "gu", "bn", "as", "kn", "ml", "or", "pa", "ta", "te", "ur"
]


class LanguageInfo(BaseModel):
    code: SupportedLanguageCode
    name: str
    native_name: str
    dir: Literal["ltr", "rtl"]


class LanguagesResponse(BaseModel):
    languages: List[LanguageInfo]
    default_language: SupportedLanguageCode = "en"
    provider: str
    provider_configured: bool
    available_ui_keys_count: int


class TranslationResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_lang: SupportedLanguageCode
    keys: List[str] = Field(
        default_factory=list,
        max_length=1500,
        description="Server-controlled UI translation keys from SERVER_UI_CATALOG.",
    )
    scheme_ids: List[uuid.UUID] = Field(
        default_factory=list,
        max_length=50,
        description="Allowlisted ACTIVE public scheme IDs to translate server-side.",
    )
    include_all_active_schemes: bool = Field(
        default=False,
        description="When true, translates allowlisted public fields for ACTIVE schemes.",
    )
    form_code: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Allowlisted public form code (e.g. GENERAL_CITIZEN_PROFILE).",
    )


class TranslationResolveResponse(BaseModel):
    target_lang: SupportedLanguageCode
    direction: Literal["ltr", "rtl"]
    provider: str
    fallback_used: bool = False
    fallback_reason: Optional[str] = None
    cache_hits: int = 0
    cache_misses: int = 0
    translations: Dict[str, str] = Field(default_factory=dict)
    schemes: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    form: Optional[Dict[str, Any]] = None
