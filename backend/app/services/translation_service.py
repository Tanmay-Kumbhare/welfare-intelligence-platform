"""
Translation provider abstraction, caching, batching, rate-limiting, and
hard-quota enforcement for VidyaSetu's controlled multilingual foundation.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import html
import importlib.util
import json
import logging
import os
import pathlib
import re
import sqlite3
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import cache_service
from app.config import Settings, get_settings
from app.database import release_managed_session
from app.repositories.form_repository import FormRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.form import FormDetail
from app.schemas.scheme import SchemeDetailResponse
from app.utils.http_client import get_shared_async_client
from app.services.form_service import FormService
from app.services.translation_catalog import (
    ALLOWED_PUBLIC_FORM_CODES,
    INDICTRANS2_SOURCE_LANG,
    INDICTRANS2_TARGET_LANG_MAP,
    LANGUAGE_METADATA_BY_CODE,
    SERVER_UI_CATALOG,
    SUPPORTED_LANGUAGE_CODES,
    apply_translations_to_form_extract,
    apply_translations_to_scheme_extract,
    collect_strings_from_form_extract,
    collect_strings_from_scheme_extract,
    extract_form_translatable_fields,
    extract_scheme_translatable_fields,
)

logger = logging.getLogger(__name__)

_MEMORY_CACHE_MAX_ENTRIES = 4096
_memory_translation_cache: OrderedDict[str, str] = OrderedDict()

# Targeted natural-phrasing overrides for critical citizen-facing strings
# where machine translation output can be improved without altering source English.
_UI_TRANSLATION_OVERRIDES: Dict[tuple[str, str], str] = {
    ("hi", "home.hero_title"): "जानें कौन-सी सरकारी योजनाएँ आपके लिए हैं।",
}

_memory_rate_buckets: dict[str, deque[float]] = {}
_memory_usage_counters: dict[str, int] = {}
_redis_backoff_until: float = 0.0
_REDIS_BACKOFF_SECONDS = 30.0


class TranslationServiceError(Exception):
    """Base error for translation API validation/policy failures."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class TranslationRateLimitError(TranslationServiceError):
    def __init__(self, retry_after_seconds: int = 60) -> None:
        super().__init__(
            "Too many translation requests. Please wait before retrying.",
            status_code=429,
        )
        self.retry_after_seconds = retry_after_seconds


class TranslationProviderError(Exception):
    """Raised when an upstream translation provider call fails."""


class TranslationProvider(ABC):
    """Abstract interface for server-side machine translation providers."""

    name: str = "base"

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Whether the provider has required credentials/config."""

    @abstractmethod
    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "en",
    ) -> List[str]:
        """Translate a batch of texts from `source_lang` to `target_lang`."""


class NoOpFallbackProvider(TranslationProvider):
    """Deterministic pass-through provider that returns source texts unchanged."""

    name = "noop"

    @property
    def is_configured(self) -> bool:
        return True

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "en",
    ) -> List[str]:
        return list(texts)


class GoogleCloudTranslationProvider(TranslationProvider):
    """Google Cloud Translation API v2 REST provider (server-side API key)."""

    name = "google_cloud"

    def __init__(
        self,
        api_key: str,
        endpoint: str = "https://translation.googleapis.com/language/translate/v2",
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._endpoint = endpoint
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "en",
    ) -> List[str]:
        if not texts:
            return []
        if not self.is_configured:
            raise TranslationProviderError("Google Cloud Translation API key is not configured.")

        payload = {
            "q": list(texts),
            "source": source_lang,
            "target": target_lang,
            "format": "text",
        }
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Goog-Api-Key": self._api_key,
        }

        try:
            if self._transport is not None:
                async with httpx.AsyncClient(
                    timeout=self._timeout_seconds, transport=self._transport
                ) as client:
                    response = await client.post(self._endpoint, json=payload, headers=headers)
            else:
                client = get_shared_async_client()
                response = await client.post(
                    self._endpoint,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout_seconds,
                )
        except httpx.HTTPError as exc:
            raise TranslationProviderError(f"Translation HTTP error: {exc}") from exc

        if response.status_code != 200:
            raise TranslationProviderError(
                f"Google Translate returned HTTP {response.status_code}."
            )

        try:
            body = response.json()
            items = body["data"]["translations"]
            if not isinstance(items, list) or len(items) != len(texts):
                raise ValueError("Mismatched translation batch length")
            return [html.unescape(str(item["translatedText"])) for item in items]
        except (KeyError, TypeError, ValueError) as exc:
            raise TranslationProviderError(
                "Malformed response from Google Cloud Translation API."
            ) from exc


_PLACEHOLDER_PATTERN = re.compile(r"\{[a-zA-Z0-9_]+\}")
_TECHNICAL_ABBREVIATION_PATTERN = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)*\b")


def _protect_placeholders(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """
    Replace template placeholders and uppercase technical abbreviations with
    unused numeric sentinels before NMT. This preserves items such as DOB, BPL,
    DBT, and PM-KISAN exactly while translating their surrounding explanation.
    """
    matches = sorted(
        [*_PLACEHOLDER_PATTERN.finditer(text), *_TECHNICAL_ABBREVIATION_PATTERN.finditer(text)],
        key=lambda match: match.start(),
    )
    if not matches:
        return text, []

    base = 99100
    while any(str(base + i) in text for i in range(len(matches))):
        base += 100
        if base > 99800:
            base = 91000 + len(matches) * 10
            break

    mappings: List[Tuple[str, str]] = []
    parts: List[str] = []
    last_end = 0
    for idx, match in enumerate(matches):
        sentinel = str(base + idx)
        mappings.append((sentinel, match.group(0)))
        parts.append(text[last_end : match.start()])
        parts.append(sentinel)
        last_end = match.end()
    parts.append(text[last_end:])
    return "".join(parts), mappings


def _restore_placeholders(translated: str, mappings: List[Tuple[str, str]]) -> str:
    """Restore original `{var}` template placeholders from numeric sentinels."""
    if not mappings:
        return translated
    by_value = {int(sentinel): original for sentinel, original in mappings}
    pending = {int(sentinel) for sentinel, _ in mappings}

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"[\s,،]+", "", raw)
        if len(digits) != 5:
            return raw
        try:
            val = int(digits)
        except ValueError:
            return raw
        if val in by_value:
            pending.discard(val)
            return by_value[val]
        return raw

    out = re.sub(r"\d{2}(?:[\s,،]*\d{3}|\d{3})", _repl, translated)
    for sentinel, original in mappings:
        if int(sentinel) in pending:
            out = out.replace(sentinel, original)
    return re.sub(r"\s{2,}", " ", out).strip()


class IndicTrans2TranslationProvider(TranslationProvider):
    """
    Local CPU-optimized AI4Bharat IndicTrans2 provider (`indictrans2-en-indic-dist-200M`).

    Designed for 8 GB RAM / Intel Core i5 CPUs:
      - Lazy model loading (loads only on first cache-missing translation)
      - Single-flight thread lock so concurrent requests never double-load weights
      - Optional PyTorch dynamic qint8 Linear quantization (`quantize_int8=True`)
      - Bounded CPU intra-op threads and small CPU micro-batches
      - Supports all 12 Indic target languages mapped to official FLORES-200 tags
    """

    name = "indictrans2"

    def __init__(
        self,
        model_id: str = "ai4bharat/indictrans2-en-indic-dist-200M",
        model_dir: str = "",
        hf_token: str = "",
        device: str = "cpu",
        quantize_int8: bool = True,
        cpu_threads: int = 4,
        num_beams: int = 1,
        max_batch_size: int = 8,
        max_length: int = 256,
        min_free_ram_mb: int = 1200,
        runtime_loader: Optional[Any] = None,
    ) -> None:
        self._model_id = (model_id or "ai4bharat/indictrans2-en-indic-dist-200M").strip()
        self._model_dir = (model_dir or "").strip()
        self._hf_token = (
            (hf_token or "").strip()
            or os.environ.get("HF_TOKEN", "").strip()
            or os.environ.get("HUGGING_FACE_HUB_TOKEN", "").strip()
        )
        self._device = (device or "cpu").strip().lower()
        self._quantize_int8 = bool(quantize_int8)
        self._cpu_threads = max(1, int(cpu_threads))
        self._num_beams = max(1, int(num_beams))
        self._max_batch_size = max(1, int(max_batch_size))
        self._max_length = max(32, int(max_length))
        self._min_free_ram_mb = max(0, int(min_free_ram_mb))
        self._runtime_loader = runtime_loader

        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._tokenizer: Any = None
        self._model: Any = None
        self._processor: Any = None
        self._torch: Any = None

    @staticmethod
    def get_available_ram_mb() -> Optional[float]:
        """Return available OS physical RAM in MiB (Linux /proc/meminfo or Windows API)."""
        meminfo = pathlib.Path("/proc/meminfo")
        if meminfo.is_file():
            try:
                for line in meminfo.read_text(encoding="utf-8").splitlines():
                    if line.startswith("MemAvailable:"):
                        kb = int(line.split()[1])
                        return round(kb / 1024.0, 1)
            except Exception:
                pass
        if os.name == "nt":
            try:
                import ctypes

                class _MemoryStatusEx(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                stat = _MemoryStatusEx()
                stat.dwLength = ctypes.sizeof(stat)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
                return round(stat.ullAvailPhys / (1024.0 * 1024.0), 1)
            except Exception:
                pass
        return None

    @staticmethod
    def _has_module(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except Exception:
            return False

    def _local_model_dir_ready(self) -> bool:
        if not self._model_dir:
            return False
        p = pathlib.Path(self._model_dir)
        return p.is_dir() and (p / "config.json").is_file()

    def _has_hf_cached_token_or_snapshot(self) -> bool:
        if self._hf_token:
            return True
        home = pathlib.Path.home()
        for token_path in (
            home / ".cache" / "huggingface" / "token",
            home / ".huggingface" / "token",
        ):
            try:
                if token_path.is_file() and token_path.read_text(encoding="utf-8").strip():
                    return True
            except OSError:
                pass
        slug = "models--" + self._model_id.replace("/", "--")
        snap_dir = home / ".cache" / "huggingface" / "hub" / slug / "snapshots"
        try:
            if snap_dir.is_dir() and any(snap_dir.iterdir()):
                return True
        except OSError:
            pass
        return False

    def missing_requirements(self) -> List[str]:
        if self._runtime_loader is not None:
            return []
        missing: List[str] = []
        for pkg in ("torch", "transformers", "IndicTransToolkit"):
            if not self._has_module(pkg):
                missing.append(f"python_package:{pkg}")
        if not self._local_model_dir_ready() and not self._has_hf_cached_token_or_snapshot():
            missing.append("hf_token_or_local_model_dir")
        return missing

    @property
    def is_configured(self) -> bool:
        return len(self.missing_requirements()) == 0

    def _ensure_loaded(self) -> None:
        if self._model is not None and self._tokenizer is not None and self._processor is not None:
            return
        with self._load_lock:
            if self._model is not None and self._tokenizer is not None and self._processor is not None:
                return

            if self._runtime_loader is not None:
                loaded = self._runtime_loader(self)
                self._tokenizer, self._model, self._processor, self._torch = loaded
                return

            missing = self.missing_requirements()
            if missing:
                raise TranslationProviderError(
                    f"IndicTrans2 unavailable ({', '.join(missing)})."
                )

            avail_mb = self.get_available_ram_mb()
            if (
                self._min_free_ram_mb > 0
                and avail_mb is not None
                and avail_mb < self._min_free_ram_mb
            ):
                raise TranslationProviderError(
                    f"Insufficient free RAM for IndicTrans2 ({avail_mb:.0f} MB available < {self._min_free_ram_mb} MB required)."
                )

            try:
                import torch
                from IndicTransToolkit import IndicProcessor
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            except Exception as exc:
                raise TranslationProviderError(
                    f"Failed to import IndicTrans2 runtime dependencies: {exc}"
                ) from exc

            try:
                torch.set_num_threads(self._cpu_threads)
            except Exception:
                pass

            model_source = self._model_dir if self._local_model_dir_ready() else self._model_id
            auth_kwargs: Dict[str, Any] = {"trust_remote_code": True}
            if self._hf_token and not self._local_model_dir_ready():
                auth_kwargs["token"] = self._hf_token

            load_start = time.monotonic()
            try:
                tokenizer = AutoTokenizer.from_pretrained(model_source, **auth_kwargs)
                model = AutoModelForSeq2SeqLM.from_pretrained(
                    model_source,
                    torch_dtype=torch.float32,
                    low_cpu_mem_usage=True,
                    **auth_kwargs,
                )
                model.eval()
                if self._device == "cpu" and self._quantize_int8:
                    model = torch.ao.quantization.quantize_dynamic(
                        model, {torch.nn.Linear}, dtype=torch.qint8
                    )
                model = model.to(self._device)
                gc.collect()
                processor = IndicProcessor(inference=True)
            except Exception as exc:
                raise TranslationProviderError(
                    f"Failed to load IndicTrans2 model '{self._model_id}': {exc}"
                ) from exc

            load_secs = time.monotonic() - load_start
            post_mb = self.get_available_ram_mb()
            logger.info(
                "Loaded IndicTrans2 '%s' on %s (int8=%s) in %.2fs (free RAM: %s -> %s MB)",
                self._model_id,
                self._device,
                self._quantize_int8,
                load_secs,
                avail_mb,
                post_mb,
            )

            self._tokenizer = tokenizer
            self._model = model
            self._processor = processor
            self._torch = torch

    def _translate_sync(
        self, texts: Sequence[str], target_lang: str, source_lang: str = "en"
    ) -> List[str]:
        if source_lang != "en":
            raise TranslationProviderError("IndicTrans2 en-indic provider supports English source only.")
        tgt_flores = INDICTRANS2_TARGET_LANG_MAP.get(target_lang)
        if not tgt_flores:
            raise TranslationProviderError(f"No FLORES-200 mapping for language '{target_lang}'.")
        if target_lang == "en":
            return list(texts)

        self._ensure_loaded()

        protected_pairs = [_protect_placeholders(t) for t in texts]
        order = sorted(range(len(protected_pairs)), key=lambda i: len(protected_pairs[i][0]))
        ordered_outputs: List[Optional[str]] = [None] * len(protected_pairs)

        with self._infer_lock:
            for start in range(0, len(order), self._max_batch_size):
                batch_indices = order[start : start + self._max_batch_size]
                chunk = [protected_pairs[idx][0] for idx in batch_indices]
                preprocessed = self._processor.preprocess_batch(
                    chunk,
                    src_lang=INDICTRANS2_SOURCE_LANG,
                    tgt_lang=tgt_flores,
                )
                encoded = self._tokenizer(
                    preprocessed,
                    truncation=True,
                    padding="longest",
                    return_tensors="pt",
                    return_attention_mask=True,
                )
                if hasattr(encoded, "to"):
                    encoded = encoded.to(self._device)

                input_ids = (
                    encoded.get("input_ids")
                    if isinstance(encoded, dict)
                    else getattr(encoded, "input_ids", None)
                )
                input_seq_len = (
                    int(input_ids.shape[1])
                    if input_ids is not None and hasattr(input_ids, "shape")
                    else 32
                )
                max_new_tokens = max(
                    24, min(self._max_length, int(input_seq_len * 2.5) + 16)
                )

                gen_kwargs: Dict[str, Any] = {
                    "use_cache": True,
                    "min_length": 0,
                    "max_new_tokens": max_new_tokens,
                    "num_beams": self._num_beams,
                    "num_return_sequences": 1,
                }
                if self._torch is not None and hasattr(self._torch, "inference_mode"):
                    with self._torch.inference_mode():
                        generated = self._model.generate(**encoded, **gen_kwargs)
                else:
                    generated = self._model.generate(**encoded, **gen_kwargs)

                decoded = self._tokenizer.batch_decode(
                    generated,
                    skip_special_tokens=True,
                    clean_up_tokenization_spaces=True,
                )
                postprocessed = self._processor.postprocess_batch(
                    decoded, lang=tgt_flores
                )
                for orig_idx, translated_item in zip(batch_indices, postprocessed):
                    ordered_outputs[orig_idx] = translated_item

        return [
            _restore_placeholders(out or "", mappings)
            for out, (_, mappings) in zip(ordered_outputs, protected_pairs)
        ]

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "en",
    ) -> List[str]:
        if not texts:
            return []
        if not self.is_configured:
            raise TranslationProviderError(
                f"IndicTrans2 provider is not configured ({', '.join(self.missing_requirements())})."
            )
        return await asyncio.to_thread(
            self._translate_sync, list(texts), target_lang, source_lang
        )


class IndicTrans2IndicToEnglishProvider(IndicTrans2TranslationProvider):
    """
    Local CPU-optimized AI4Bharat IndicTrans2 Indic -> English provider
    (`indictrans2-indic-en-dist-200M`), reusing IndicTrans2 runtime locks,
    RAM guard, int8 quantization, and bounded CPU executor offload.
    """

    name = "indictrans2_indic_en"

    def __init__(
        self,
        model_id: str = "ai4bharat/indictrans2-indic-en-dist-200M",
        model_dir: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(
            model_id=model_id or "ai4bharat/indictrans2-indic-en-dist-200M",
            model_dir=model_dir or "",
            **kwargs,
        )

    def _translate_sync(
        self, texts: Sequence[str], target_lang: str, source_lang: str = "hi"
    ) -> List[str]:
        if target_lang != "en":
            raise TranslationProviderError(
                "IndicTrans2 indic-en provider supports English target ('en') only."
            )
        if source_lang == "en":
            return list(texts)
        src_flores = INDICTRANS2_TARGET_LANG_MAP.get(source_lang)
        if not src_flores:
            raise TranslationProviderError(
                f"No FLORES-200 mapping for source language '{source_lang}'."
            )

        self._ensure_loaded()

        protected_pairs = [_protect_placeholders(t) for t in texts]
        order = sorted(range(len(protected_pairs)), key=lambda i: len(protected_pairs[i][0]))
        ordered_outputs: List[Optional[str]] = [None] * len(protected_pairs)

        with self._infer_lock:
            for start in range(0, len(order), self._max_batch_size):
                batch_indices = order[start : start + self._max_batch_size]
                chunk = [protected_pairs[idx][0] for idx in batch_indices]
                preprocessed = self._processor.preprocess_batch(
                    chunk,
                    src_lang=src_flores,
                    tgt_lang=INDICTRANS2_SOURCE_LANG,
                )
                encoded = self._tokenizer(
                    preprocessed,
                    truncation=True,
                    padding="longest",
                    return_tensors="pt",
                    return_attention_mask=True,
                )
                if hasattr(encoded, "to"):
                    encoded = encoded.to(self._device)

                input_ids = (
                    encoded.get("input_ids")
                    if isinstance(encoded, dict)
                    else getattr(encoded, "input_ids", None)
                )
                input_seq_len = (
                    int(input_ids.shape[1])
                    if input_ids is not None and hasattr(input_ids, "shape")
                    else 32
                )
                max_new_tokens = max(
                    24, min(self._max_length, int(input_seq_len * 2.5) + 16)
                )

                gen_kwargs: Dict[str, Any] = {
                    "use_cache": True,
                    "min_length": 0,
                    "max_new_tokens": max_new_tokens,
                    "num_beams": self._num_beams,
                    "num_return_sequences": 1,
                }
                if self._torch is not None and hasattr(self._torch, "inference_mode"):
                    with self._torch.inference_mode():
                        generated = self._model.generate(**encoded, **gen_kwargs)
                else:
                    generated = self._model.generate(**encoded, **gen_kwargs)

                decoded = self._tokenizer.batch_decode(
                    generated,
                    skip_special_tokens=True,
                    clean_up_tokenization_spaces=True,
                )
                postprocessed = self._processor.postprocess_batch(
                    decoded, lang=INDICTRANS2_SOURCE_LANG
                )
                for orig_idx, translated_item in zip(batch_indices, postprocessed):
                    ordered_outputs[orig_idx] = translated_item

        return [
            _restore_placeholders(out or "", mappings)
            for out, (_, mappings) in zip(ordered_outputs, protected_pairs)
        ]

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "hi",
    ) -> List[str]:
        if not texts:
            return []
        if not self.is_configured:
            raise TranslationProviderError(
                f"IndicTrans2 indic-en provider is not configured ({', '.join(self.missing_requirements())})."
            )
        from app.utils.async_offload import run_cpu_bound

        return await run_cpu_bound(
            self._translate_sync, list(texts), target_lang, source_lang
        )


def _strip_json_fences(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _extract_placeholders(text: str) -> List[str]:
    return _PLACEHOLDER_PATTERN.findall(text or "")


def _ensure_placeholders_preserved(source_text: str, translated_text: str) -> str:
    """Guarantee that all `{var}` template placeholders survive LLM translation."""
    expected = _extract_placeholders(source_text)
    if not expected:
        return translated_text
    out = translated_text
    for token in expected:
        if token not in out:
            return source_text
    return out


class GeminiGroqTranslationProvider(TranslationProvider):
    """
    Lightweight, zero-RAM REST translation provider using Gemini free tier with
    automatic Groq fallback. Designed for translating newly added DB schemes or
    cache misses without PyTorch/HuggingFace dependencies.
    """

    name = "llm_free"

    def __init__(
        self,
        google_api_key: str = "",
        groq_api_key: str = "",
        gemini_model: str = "gemini-flash-latest",
        groq_model: str = "openai/gpt-oss-20b",
        timeout_seconds: float = 25.0,
        max_items_per_call: int = 35,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._google_api_key = (google_api_key or "").strip()
        self._groq_api_key = (groq_api_key or "").strip()
        self._gemini_model = (gemini_model or "gemini-flash-latest").strip()
        self._groq_model = (groq_model or "openai/gpt-oss-20b").strip()
        self._timeout_seconds = max(5.0, float(timeout_seconds))
        self._max_items_per_call = max(1, int(max_items_per_call))
        self._transport = transport
        self._unavailable_models: set[str] = set()
        self._cooldown_until: Dict[str, float] = {}

    @property
    def is_configured(self) -> bool:
        return bool(self._google_api_key or self._groq_api_key)

    @staticmethod
    def _build_prompts(texts: Sequence[str], target_lang: str) -> Tuple[str, str]:
        meta = LANGUAGE_METADATA_BY_CODE.get(target_lang, {})
        lang_name = meta.get("name", target_lang)
        native_name = meta.get("native_name", "")
        system_prompt = (
            "You are an expert civic & government localization translator for India's "
            "VidyaSetu Welfare Intelligence Platform.\n"
            f"Translate every English item into natural, clear, respectful {lang_name} "
            f"({native_name}, code: {target_lang}) suitable for students, farmers, "
            "and welfare applicants.\n"
            "STRICT RULES:\n"
            "1. Return strictly a JSON object: {\"translations\": [\"...\"]} with the EXACT "
            "same array length and item order as the input array.\n"
            "2. Preserve template placeholders like {name}, {count}, {start}, {end}, "
            "{total}, {pct} VERBATIM (do not translate words inside curly braces).\n"
            "3. Keep VidyaSetu, MahaDBT, PM-KISAN, DBT, BPL, SC, ST, OBC, SEBC, EWS, "
            "PwD, UDID, DOB, OTP, PDF, JPG, PAN, and Aadhaar accurate and clear.\n"
            "4. Keep short UI button/tab labels concise."
        )
        user_prompt = json.dumps({"items": list(texts)}, ensure_ascii=False)
        return system_prompt, user_prompt

    @staticmethod
    def _parse_translations_payload(raw_text: str, expected_len: int) -> List[str]:
        cleaned = _strip_json_fences(raw_text)
        data = json.loads(cleaned)
        if isinstance(data, dict):
            items = data.get("translations")
        elif isinstance(data, list):
            items = data
        else:
            raise ValueError("Response JSON must be an object or array")
        if not isinstance(items, list) or len(items) != expected_len:
            raise ValueError(
                f"Expected {expected_len} translations, got {len(items) if isinstance(items, list) else type(items).__name__}"
            )
        return [str(item).strip() for item in items]

    async def _call_gemini(
        self, model: str, system_prompt: str, user_prompt: str, expected_len: int
    ) -> List[str]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 8192,
                "responseMimeType": "application/json",
            },
        }
        client_kwargs: Dict[str, Any] = {"timeout": self._timeout_seconds}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "X-goog-api-key": self._google_api_key,
                },
                json=payload,
            )
        if resp.status_code != 200:
            raise TranslationProviderError(f"Gemini {model} HTTP {resp.status_code}")
        body = resp.json()
        candidates = body.get("candidates") or []
        if not candidates:
            raise TranslationProviderError(f"Gemini {model} returned no candidates")
        parts = candidates[0].get("content", {}).get("parts", [])
        raw_text = "".join(p.get("text", "") for p in parts).strip()
        return self._parse_translations_payload(raw_text, expected_len)

    async def _call_groq(
        self, model: str, system_prompt: str, user_prompt: str, expected_len: int
    ) -> List[str]:
        client_kwargs: Dict[str, Any] = {"timeout": self._timeout_seconds}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._groq_api_key}",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 8192,
                    "response_format": {"type": "json_object"},
                },
            )
        if resp.status_code != 200:
            raise TranslationProviderError(f"Groq {model} HTTP {resp.status_code}")
        body = resp.json()
        raw_text = (body["choices"][0]["message"]["content"] or "").strip()
        return self._parse_translations_payload(raw_text, expected_len)

    async def _translate_chunk(self, chunk: Sequence[str], target_lang: str) -> List[str]:
        system_prompt, user_prompt = self._build_prompts(chunk, target_lang)
        candidates: List[Tuple[str, Any, str]] = []
        if self._google_api_key:
            seen_g: set[str] = set()
            for gm in (
                self._gemini_model,
                "gemini-flash-lite-latest",
                "gemini-3.5-flash-lite",
                "gemini-3-flash-preview",
            ):
                if gm and gm not in seen_g:
                    seen_g.add(gm)
                    candidates.append(("gemini", self._call_gemini, gm))
        if self._groq_api_key:
            seen_q: set[str] = set()
            for qm in (
                self._groq_model,
                "openai/gpt-oss-120b",
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-20b",
            ):
                if qm and qm not in seen_q:
                    seen_q.add(qm)
                    candidates.append(("groq", self._call_groq, qm))

        now = time.monotonic()
        active = [
            item
            for item in candidates
            if f"{item[0]}:{item[2]}" not in self._unavailable_models
            and self._cooldown_until.get(f"{item[0]}:{item[2]}", 0.0) <= now
        ]
        # If every non-404 model is in temporary cooldown, fall back to trying them anyway
        ordered = active or [
            item
            for item in candidates
            if f"{item[0]}:{item[2]}" not in self._unavailable_models
        ] or candidates

        errors: List[str] = []
        for label, fn, model in ordered:
            model_key = f"{label}:{model}"
            try:
                translated = await fn(model, system_prompt, user_prompt, len(chunk))
                return [
                    _ensure_placeholders_preserved(src, dst) or src
                    for src, dst in zip(chunk, translated)
                ]
            except Exception as exc:
                msg = str(exc) or type(exc).__name__
                if "HTTP 404" in msg or "HTTP 400" in msg:
                    self._unavailable_models.add(model_key)
                else:
                    self._cooldown_until[model_key] = time.monotonic() + 60.0
                errors.append(f"{model_key}={msg}")
        raise TranslationProviderError(
            f"All free LLM translation attempts failed ({'; '.join(errors[:4])})"
        )

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "en",
    ) -> List[str]:
        if not texts:
            return []
        if target_lang == "en" or source_lang != "en":
            return list(texts)
        if not self.is_configured:
            raise TranslationProviderError(
                "Gemini/Groq API key is not configured for llm_free translation."
            )
        outputs: List[str] = []
        for start in range(0, len(texts), self._max_items_per_call):
            chunk = list(texts[start : start + self._max_items_per_call])
            outputs.extend(await self._translate_chunk(chunk, target_lang))
        return outputs


_indictrans2_provider_lock = threading.Lock()
_indictrans2_provider_registry: Dict[Tuple[Any, ...], IndicTrans2TranslationProvider] = {}
_indictrans2_indic_en_registry: Dict[Tuple[Any, ...], IndicTrans2IndicToEnglishProvider] = {}


def build_indic_to_english_provider(
    settings: Settings,
) -> IndicTrans2IndicToEnglishProvider:
    """Return cached local Indic -> English IndicTrans2 provider instance."""
    model_id = (
        getattr(settings, "INDICTRANS2_INDIC_EN_MODEL_ID", "")
        or "ai4bharat/indictrans2-indic-en-dist-200M"
    )
    model_dir = getattr(settings, "INDICTRANS2_INDIC_EN_MODEL_DIR", "") or ""
    cache_key = (
        model_id,
        model_dir,
        settings.HF_TOKEN,
        settings.INDICTRANS2_DEVICE,
        settings.INDICTRANS2_QUANTIZE_INT8,
        settings.INDICTRANS2_CPU_THREADS,
        settings.INDICTRANS2_NUM_BEAMS,
        settings.INDICTRANS2_MAX_BATCH_SIZE,
        settings.INDICTRANS2_MAX_LENGTH,
        settings.INDICTRANS2_MIN_FREE_RAM_MB,
    )
    with _indictrans2_provider_lock:
        existing = _indictrans2_indic_en_registry.get(cache_key)
        if existing is not None:
            return existing
        created = IndicTrans2IndicToEnglishProvider(
            model_id=model_id,
            model_dir=model_dir,
            hf_token=settings.HF_TOKEN,
            device=settings.INDICTRANS2_DEVICE,
            quantize_int8=settings.INDICTRANS2_QUANTIZE_INT8,
            cpu_threads=settings.INDICTRANS2_CPU_THREADS,
            num_beams=settings.INDICTRANS2_NUM_BEAMS,
            max_batch_size=settings.INDICTRANS2_MAX_BATCH_SIZE,
            max_length=settings.INDICTRANS2_MAX_LENGTH,
            min_free_ram_mb=settings.INDICTRANS2_MIN_FREE_RAM_MB,
        )
        _indictrans2_indic_en_registry[cache_key] = created
        return created


def build_translation_provider(settings: Settings) -> TranslationProvider:
    """Factory creating (or reusing singleton for) the configured translation provider."""
    provider_name = (settings.TRANSLATION_PROVIDER or "indictrans2").strip().lower()
    if provider_name == "noop":
        return NoOpFallbackProvider()
    if provider_name in ("llm_free", "gemini_groq", "gemini"):
        return GeminiGroqTranslationProvider(
            google_api_key=settings.GOOGLE_API_KEY,
            groq_api_key=settings.GROQ_API_KEY,
            gemini_model=settings.GEMINI_MODEL,
            groq_model=settings.GROQ_MODEL,
            timeout_seconds=max(20.0, float(settings.TRANSLATION_TIMEOUT_SECONDS)),
        )
    if provider_name == "google_cloud":
        return GoogleCloudTranslationProvider(
            api_key=settings.GOOGLE_TRANSLATE_API_KEY,
            endpoint=settings.GOOGLE_TRANSLATE_ENDPOINT,
            timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
        )
    cache_key = (
        settings.INDICTRANS2_MODEL_ID,
        settings.INDICTRANS2_MODEL_DIR,
        settings.HF_TOKEN,
        settings.INDICTRANS2_DEVICE,
        settings.INDICTRANS2_QUANTIZE_INT8,
        settings.INDICTRANS2_CPU_THREADS,
        settings.INDICTRANS2_NUM_BEAMS,
        settings.INDICTRANS2_MAX_BATCH_SIZE,
        settings.INDICTRANS2_MAX_LENGTH,
        settings.INDICTRANS2_MIN_FREE_RAM_MB,
    )
    with _indictrans2_provider_lock:
        existing = _indictrans2_provider_registry.get(cache_key)
        if existing is not None:
            return existing
        created = IndicTrans2TranslationProvider(
            model_id=settings.INDICTRANS2_MODEL_ID,
            model_dir=settings.INDICTRANS2_MODEL_DIR,
            hf_token=settings.HF_TOKEN,
            device=settings.INDICTRANS2_DEVICE,
            quantize_int8=settings.INDICTRANS2_QUANTIZE_INT8,
            cpu_threads=settings.INDICTRANS2_CPU_THREADS,
            num_beams=settings.INDICTRANS2_NUM_BEAMS,
            max_batch_size=settings.INDICTRANS2_MAX_BATCH_SIZE,
            max_length=settings.INDICTRANS2_MAX_LENGTH,
            min_free_ram_mb=settings.INDICTRANS2_MIN_FREE_RAM_MB,
        )
        _indictrans2_provider_registry[cache_key] = created
        return created


def reset_in_memory_translation_state() -> None:
    """Test helper to clear module-level in-memory caches and limit buckets."""
    global _redis_backoff_until
    _redis_backoff_until = 0.0
    _memory_translation_cache.clear()
    _memory_rate_buckets.clear()
    _memory_usage_counters.clear()
    _sqlite_initialized_paths.clear()
    with _indictrans2_provider_lock:
        _indictrans2_provider_registry.clear()
        _indictrans2_indic_en_registry.clear()


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cache_key(provider_name: str, target_lang: str, text: str) -> str:
    return f"vidyasetu:i18n:v1:{provider_name}:{target_lang}:{_text_hash(text)}"


_memory_cache_lock = threading.Lock()


def _memory_cache_get(key: str) -> Optional[str]:
    with _memory_cache_lock:
        val = _memory_translation_cache.get(key)
        if val is not None:
            _memory_translation_cache.move_to_end(key)
        return val


def _memory_cache_set(key: str, value: str) -> None:
    with _memory_cache_lock:
        _memory_translation_cache[key] = value
        _memory_translation_cache.move_to_end(key)
        while len(_memory_translation_cache) > _MEMORY_CACHE_MAX_ENTRIES:
            _memory_translation_cache.popitem(last=False)


def _memory_cache_get_many(keys: Sequence[str]) -> Dict[str, str]:
    hits: Dict[str, str] = {}
    with _memory_cache_lock:
        for key in keys:
            val = _memory_translation_cache.get(key)
            if val is not None:
                _memory_translation_cache.move_to_end(key)
                hits[key] = val
    return hits


def _memory_cache_set_many(entries: Sequence[Tuple[str, str]]) -> None:
    with _memory_cache_lock:
        for key, value in entries:
            _memory_translation_cache[key] = value
            _memory_translation_cache.move_to_end(key)
            while len(_memory_translation_cache) > _MEMORY_CACHE_MAX_ENTRIES:
                _memory_translation_cache.popitem(last=False)


_sqlite_lock = threading.Lock()
_sqlite_initialized_paths: set[str] = set()
_SQLITE_IN_CHUNK_SIZE = 450


def _ensure_sqlite_table(conn: sqlite3.Connection, path_str: str) -> None:
    if path_str not in _sqlite_initialized_paths:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS translation_cache (
                cache_key TEXT PRIMARY KEY,
                target_lang TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                translated_text TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        _sqlite_initialized_paths.add(path_str)


def _sqlite_cache_get(db_path: str, cache_key: str) -> Optional[str]:
    if not db_path:
        return None
    try:
        path = pathlib.Path(db_path)
        if not path.is_file():
            return None
        with _sqlite_lock:
            with contextlib.closing(sqlite3.connect(str(path), timeout=2.0)) as conn:
                row = conn.execute(
                    "SELECT translated_text FROM translation_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
                return row[0] if row else None
    except Exception as exc:
        logger.debug("SQLite translation cache read skipped: %s", exc)
        return None


def _sqlite_cache_set(
    db_path: str, cache_key: str, target_lang: str, source_text: str, translated_text: str
) -> None:
    if not db_path:
        return
    try:
        path = pathlib.Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with _sqlite_lock:
            with contextlib.closing(sqlite3.connect(str(path), timeout=2.0)) as conn:
                with conn:
                    _ensure_sqlite_table(conn, str(path))
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO translation_cache
                        (cache_key, target_lang, source_hash, translated_text, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            cache_key,
                            target_lang,
                            _text_hash(source_text),
                            translated_text,
                            int(time.time()),
                        ),
                    )
    except Exception as exc:
        logger.warning("SQLite translation cache write skipped: %s", exc)


def _sqlite_cache_get_many(db_path: str, cache_keys: Sequence[str]) -> Dict[str, str]:
    """Fetch multiple cached translations from SQLite in chunked IN(...) queries."""
    if not db_path or not cache_keys:
        return {}
    unique_keys = list(dict.fromkeys(cache_keys))
    try:
        path = pathlib.Path(db_path)
        if not path.is_file():
            return {}
        results: Dict[str, str] = {}
        with _sqlite_lock:
            with contextlib.closing(sqlite3.connect(str(path), timeout=2.0)) as conn:
                for start in range(0, len(unique_keys), _SQLITE_IN_CHUNK_SIZE):
                    chunk = unique_keys[start : start + _SQLITE_IN_CHUNK_SIZE]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT cache_key, translated_text FROM translation_cache WHERE cache_key IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for k, v in rows:
                        results[k] = v
        return results
    except Exception as exc:
        logger.debug("SQLite batched translation cache read skipped: %s", exc)
        return {}


def _sqlite_cache_set_many(
    db_path: str,
    target_lang: str,
    entries: Sequence[Tuple[str, str, str]],
) -> None:
    """Persist multiple `(cache_key, source_text, translated_text)` rows in one transaction."""
    if not db_path or not entries:
        return
    try:
        path = pathlib.Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        now_ts = int(time.time())
        rows = [
            (cache_key, target_lang, _text_hash(source_text), translated_text, now_ts)
            for cache_key, source_text, translated_text in entries
        ]
        with _sqlite_lock:
            with contextlib.closing(sqlite3.connect(str(path), timeout=2.0)) as conn:
                with conn:
                    _ensure_sqlite_table(conn, str(path))
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO translation_cache
                        (cache_key, target_lang, source_hash, translated_text, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
    except Exception as exc:
        logger.warning("SQLite batched translation cache write skipped: %s", exc)


class TranslationService:
    """
    Coordinates allowlisted content extraction, caching, batching, rate limits,
    hard character quotas, and safe English fallback.
    """

    def __init__(
        self,
        db: Optional[AsyncSession] = None,
        settings: Optional[Settings] = None,
        provider: Optional[TranslationProvider] = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.provider = provider or build_translation_provider(self.settings)

    async def _get_redis_client(self):
        global _redis_backoff_until
        now = time.monotonic()
        if now < _redis_backoff_until:
            return None
        try:
            client = await asyncio.wait_for(cache_service.get_client(), timeout=0.6)
            if client is None:
                _redis_backoff_until = now + _REDIS_BACKOFF_SECONDS
            return client
        except Exception:
            _redis_backoff_until = now + _REDIS_BACKOFF_SECONDS
            return None

    async def enforce_rate_limit(self, client_key: str) -> None:
        """Sliding/fixed window per-client rate limiter (Redis with memory fallback)."""
        limit = max(1, int(self.settings.TRANSLATION_RATE_LIMIT_REQUESTS))
        window = max(1, int(self.settings.TRANSLATION_RATE_LIMIT_WINDOW_SECONDS))
        safe_key = hashlib.sha256((client_key or "anonymous").encode("utf-8")).hexdigest()[:16]

        client = await self._get_redis_client()
        if client is not None:
            try:
                redis_key = f"vidyasetu:i18n:ratelimit:{safe_key}"
                count = await asyncio.wait_for(client.incr(redis_key), timeout=0.6)
                if count == 1:
                    await asyncio.wait_for(client.expire(redis_key, window), timeout=0.6)
                if count > limit:
                    raise TranslationRateLimitError(retry_after_seconds=window)
                return
            except TranslationRateLimitError:
                raise
            except Exception as exc:
                global _redis_backoff_until
                _redis_backoff_until = time.monotonic() + _REDIS_BACKOFF_SECONDS
                logger.warning("Redis rate limit failed, using memory fallback: %s", exc)

        now = time.monotonic()
        bucket = _memory_rate_buckets.setdefault(safe_key, deque())
        while bucket and now - bucket[0] >= window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise TranslationRateLimitError(retry_after_seconds=window)
        bucket.append(now)

    async def _get_usage_counts(self) -> Tuple[int, int]:
        now = datetime.now(timezone.utc)
        day_key = f"vidyasetu:i18n:usage:day:{now.strftime('%Y-%m-%d')}"
        month_key = f"vidyasetu:i18n:usage:month:{now.strftime('%Y-%m')}"

        client = await self._get_redis_client()
        if client is not None:
            try:
                day_raw, month_raw = await client.mget(day_key, month_key)
                return int(day_raw or 0), int(month_raw or 0)
            except Exception as exc:
                global _redis_backoff_until
                _redis_backoff_until = time.monotonic() + _REDIS_BACKOFF_SECONDS
                logger.warning("Redis usage read failed, using memory fallback: %s", exc)

        return (
            _memory_usage_counters.get(day_key, 0),
            _memory_usage_counters.get(month_key, 0),
        )

    async def _increment_usage(self, char_count: int) -> None:
        if char_count <= 0:
            return
        now = datetime.now(timezone.utc)
        day_key = f"vidyasetu:i18n:usage:day:{now.strftime('%Y-%m-%d')}"
        month_key = f"vidyasetu:i18n:usage:month:{now.strftime('%Y-%m')}"

        _memory_usage_counters[day_key] = _memory_usage_counters.get(day_key, 0) + char_count
        _memory_usage_counters[month_key] = _memory_usage_counters.get(month_key, 0) + char_count

        client = await self._get_redis_client()
        if client is not None:
            try:
                d_val = await client.incrby(day_key, char_count)
                if d_val == char_count:
                    await client.expire(day_key, 60 * 60 * 48)
                m_val = await client.incrby(month_key, char_count)
                if m_val == char_count:
                    await client.expire(month_key, 60 * 60 * 24 * 35)
            except Exception as exc:
                global _redis_backoff_until
                _redis_backoff_until = time.monotonic() + _REDIS_BACKOFF_SECONDS
                logger.warning("Redis usage increment failed: %s", exc)

    async def _get_cached_translation(self, target_lang: str, text: str) -> Optional[str]:
        key = _cache_key(self.provider.name, target_lang, text)
        mem = _memory_cache_get(key)
        if mem is not None:
            return mem
        redis_val = await cache_service.get(key)
        if isinstance(redis_val, str):
            _memory_cache_set(key, redis_val)
            return redis_val
        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        if sqlite_path:
            disk_val = await asyncio.to_thread(_sqlite_cache_get, sqlite_path, key)
            if isinstance(disk_val, str):
                _memory_cache_set(key, disk_val)
                return disk_val
        return None

    async def _set_cached_translation(
        self, target_lang: str, source_text: str, translated_text: str
    ) -> None:
        key = _cache_key(self.provider.name, target_lang, source_text)
        _memory_cache_set(key, translated_text)
        await cache_service.set(
            key,
            translated_text,
            ttl=max(60, int(self.settings.TRANSLATION_CACHE_TTL_SECONDS)),
        )
        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        if sqlite_path:
            await asyncio.to_thread(
                _sqlite_cache_set,
                sqlite_path,
                key,
                target_lang,
                source_text,
                translated_text,
            )

    async def _get_cached_translations_batch(
        self, target_lang: str, unique_texts: Sequence[str]
    ) -> Dict[str, str]:
        """Resolve cached translations across Memory LRU -> Redis MGET -> SQLite IN(...)."""
        if not unique_texts:
            return {}
        key_for_text = {
            text: _cache_key(self.provider.name, target_lang, text)
            for text in unique_texts
        }
        all_keys = list(key_for_text.values())
        resolved_by_key = _memory_cache_get_many(all_keys)

        redis_client = await self._get_redis_client()
        redis_miss_keys = [k for k in all_keys if k not in resolved_by_key]
        if redis_client is not None and redis_miss_keys:
            redis_vals = await cache_service.mget(redis_miss_keys, count_stats=True)
            mem_backfill: List[Tuple[str, str]] = []
            for key, val in zip(redis_miss_keys, redis_vals):
                if isinstance(val, str):
                    resolved_by_key[key] = val
                    mem_backfill.append((key, val))
            if mem_backfill:
                _memory_cache_set_many(mem_backfill)

        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        sqlite_miss_keys = [k for k in all_keys if k not in resolved_by_key]
        if sqlite_path and sqlite_miss_keys:
            disk_hits = await asyncio.to_thread(
                _sqlite_cache_get_many, sqlite_path, sqlite_miss_keys
            )
            if disk_hits:
                resolved_by_key.update(disk_hits)
                _memory_cache_set_many(list(disk_hits.items()))
                if redis_client is not None:
                    ttl = max(60, int(self.settings.TRANSLATION_CACHE_TTL_SECONDS))
                    await cache_service.set_many(disk_hits, ttl=ttl)

        return {
            text: resolved_by_key[key]
            for text, key in key_for_text.items()
            if key in resolved_by_key
        }

    async def _set_cached_translations_batch(
        self, target_lang: str, pairs: Sequence[Tuple[str, str]]
    ) -> None:
        if not pairs:
            return
        mem_entries: List[Tuple[str, str]] = []
        sqlite_entries: List[Tuple[str, str, str]] = []
        for source_text, translated_text in pairs:
            key = _cache_key(self.provider.name, target_lang, source_text)
            mem_entries.append((key, translated_text))
            sqlite_entries.append((key, source_text, translated_text))

        _memory_cache_set_many(mem_entries)
        ttl = max(60, int(self.settings.TRANSLATION_CACHE_TTL_SECONDS))
        if await self._get_redis_client() is not None:
            await cache_service.set_many(mem_entries, ttl=ttl)
        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        if sqlite_path:
            await asyncio.to_thread(
                _sqlite_cache_set_many,
                sqlite_path,
                target_lang,
                sqlite_entries,
            )

    async def _translate_unique_strings(
        self, unique_texts: List[str], target_lang: str
    ) -> Tuple[Dict[str, str], bool, Optional[str], int, int]:
        """
        Resolve translations for `unique_texts` with batched caching, batching,
        quotas, and safe English fallback.
        """
        if target_lang == "en" or not unique_texts:
            return ({t: t for t in unique_texts}, False, None, 0, 0)

        resolved = await self._get_cached_translations_batch(target_lang, unique_texts)
        missing = [t for t in unique_texts if t not in resolved]
        cache_hits = len(resolved)

        if not missing:
            return resolved, False, None, cache_hits, 0

        if not self.settings.TRANSLATION_ENABLED:
            for text in missing:
                resolved[text] = text
            return resolved, True, "disabled", cache_hits, len(missing)

        if not self.provider.is_configured:
            for text in missing:
                resolved[text] = text
            return resolved, True, "provider_unconfigured", cache_hits, len(missing)

        missing_chars = sum(len(t) for t in missing)
        if missing_chars > int(self.settings.TRANSLATION_MAX_CHARS_PER_REQUEST):
            for text in missing:
                resolved[text] = text
            return resolved, True, "request_char_limit_exceeded", cache_hits, len(missing)

        daily_used, monthly_used = await self._get_usage_counts()
        if (
            daily_used + missing_chars > int(self.settings.TRANSLATION_DAILY_CHAR_LIMIT)
            or monthly_used + missing_chars > int(self.settings.TRANSLATION_MONTHLY_CHAR_LIMIT)
        ):
            for text in missing:
                resolved[text] = text
            return resolved, True, "usage_limit_exceeded", cache_hits, len(missing)

        batch_size = max(1, int(self.settings.TRANSLATION_MAX_BATCH_SIZE))
        fallback_used = False
        fallback_reason: Optional[str] = None
        translated_chars = 0
        translated_pairs: List[Tuple[str, str]] = []

        for start in range(0, len(missing), batch_size):
            batch = missing[start : start + batch_size]
            try:
                translated_batch = await self.provider.translate_batch(
                    batch, target_lang=target_lang, source_lang="en"
                )
                translated_chars += sum(len(t) for t in batch)
                for src, dst in zip(batch, translated_batch):
                    resolved[src] = dst
                    translated_pairs.append((src, dst))
            except Exception as exc:
                logger.warning("Translation provider error for %s: %s", target_lang, exc)
                fallback_used = True
                fallback_reason = "provider_error"
                for src in batch:
                    resolved[src] = src

        if translated_pairs:
            await self._set_cached_translations_batch(target_lang, translated_pairs)

        if translated_chars > 0:
            await self._increment_usage(translated_chars)

        return resolved, fallback_used, fallback_reason, cache_hits, len(missing)

    async def resolve_translations(
        self,
        *,
        target_lang: str,
        keys: Sequence[str],
        scheme_ids: Sequence[uuid.UUID],
        include_all_active_schemes: bool,
        form_code: Optional[str],
        client_key: str,
    ) -> Dict[str, Any]:
        """Validate controlled inputs and resolve translated UI + allowlisted public data."""
        await self.enforce_rate_limit(client_key)

        if target_lang not in SUPPORTED_LANGUAGE_CODES:
            raise TranslationServiceError(f"Unsupported language code: {target_lang}", 422)

        if len(keys) > int(self.settings.TRANSLATION_MAX_KEYS_PER_REQUEST):
            raise TranslationServiceError("Too many translation keys requested.", 400)

        unknown_keys = [k for k in keys if k not in SERVER_UI_CATALOG]
        if unknown_keys:
            raise TranslationServiceError(
                f"Unknown translation key(s): {', '.join(unknown_keys[:5])}",
                status_code=400,
            )

        if form_code is not None and form_code not in ALLOWED_PUBLIC_FORM_CODES:
            raise TranslationServiceError(
                f"Form code '{form_code}' is not allowlisted for public translation.",
                status_code=400,
            )

        # 1. Server-controlled UI strings
        ui_sources: Dict[str, str] = {key: SERVER_UI_CATALOG[key] for key in keys}

        # 2. Allowlisted ACTIVE public schemes fetched directly from DB
        scheme_extracts: Dict[str, Dict[str, Any]] = {}
        if self.db is not None and (include_all_active_schemes or scheme_ids):
            scheme_repo = SchemeRepository(self.db)
            if include_all_active_schemes:
                active_schemes = await scheme_repo.get_all_active()
            else:
                active_schemes = await scheme_repo.get_active_by_ids(scheme_ids)
            for scheme in active_schemes:
                serialized = SchemeDetailResponse.model_validate(scheme).model_dump(mode="json")
                scheme_extracts[str(scheme.scheme_id)] = extract_scheme_translatable_fields(
                    serialized
                )

        # 3. Allowlisted ACTIVE public form fetched directly from DB
        form_extract: Optional[Dict[str, Any]] = None
        if self.db is not None and form_code is not None:
            form_repo = FormRepository(self.db)
            form_obj = await form_repo.get_active_by_code(form_code)
            if form_obj is not None:
                if isinstance(form_obj, dict):
                    serialized_form = form_obj
                elif isinstance(form_obj, FormDetail):
                    serialized_form = form_obj.model_dump(mode="json")
                else:
                    serialized_form = FormService._form_detail(form_obj).model_dump(mode="json")
                form_extract = extract_form_translatable_fields(serialized_form)

        # 4. Collect and deduplicate strings before batch translation
        ordered_unique: List[str] = []
        seen: set[str] = set()

        def _add_str(text: str) -> None:
            if text and text not in seen:
                seen.add(text)
                ordered_unique.append(text)

        for val in ui_sources.values():
            _add_str(val)

        scheme_strings: List[str] = []
        for s_ext in scheme_extracts.values():
            collect_strings_from_scheme_extract(s_ext, scheme_strings)
        for text in scheme_strings:
            _add_str(text)

        if form_extract is not None:
            form_strings: List[str] = []
            collect_strings_from_form_extract(form_extract, form_strings)
            for text in form_strings:
                _add_str(text)

        # All DB-backed schemes and form definitions have been serialized into plain dicts;
        # release the get_db()-managed session before Redis/SQLite/IndicTrans2/Google calls.
        if self.db is not None:
            await release_managed_session(self.db)

        lookup, fallback_used, fallback_reason, hits, misses = (
            await self._translate_unique_strings(ordered_unique, target_lang)
        )

        # If provider is noop, mark fallback_used=False only when target_lang == "en"
        if self.provider.name == "noop" and target_lang != "en" and misses > 0:
            fallback_used = True
            fallback_reason = fallback_reason or "noop_provider"

        translations_out = {
            key: (
                _UI_TRANSLATION_OVERRIDES[(target_lang, key)]
                if not fallback_used and (target_lang, key) in _UI_TRANSLATION_OVERRIDES
                else lookup.get(src, src)
            )
            for key, src in ui_sources.items()
        }
        schemes_out = {
            sid: apply_translations_to_scheme_extract(s_ext, lookup)
            for sid, s_ext in scheme_extracts.items()
        }
        form_out = (
            apply_translations_to_form_extract(form_extract, lookup)
            if form_extract is not None
            else None
        )

        lang_meta = LANGUAGE_METADATA_BY_CODE[target_lang]
        return {
            "target_lang": target_lang,
            "direction": lang_meta["dir"],
            "provider": self.provider.name,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "cache_hits": hits,
            "cache_misses": misses,
            "translations": translations_out,
            "schemes": schemes_out,
            "form": form_out,
        }
