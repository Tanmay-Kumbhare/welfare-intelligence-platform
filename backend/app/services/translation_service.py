"""
Translation provider abstraction, caching, batching, rate-limiting, and
hard-quota enforcement for VidyaSetu's controlled multilingual foundation.
"""

from __future__ import annotations

import asyncio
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
from app.repositories.form_repository import FormRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.form import FormDetail
from app.schemas.scheme import SchemeDetailResponse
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

        client_kwargs: Dict[str, Any] = {"timeout": self._timeout_seconds}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.post(self._endpoint, json=payload, headers=headers)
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


_indictrans2_provider_lock = threading.Lock()
_indictrans2_provider_registry: Dict[Tuple[Any, ...], IndicTrans2TranslationProvider] = {}


def build_translation_provider(settings: Settings) -> TranslationProvider:
    """Factory creating (or reusing singleton for) the configured translation provider."""
    provider_name = (settings.TRANSLATION_PROVIDER or "indictrans2").strip().lower()
    if provider_name == "noop":
        return NoOpFallbackProvider()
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


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cache_key(provider_name: str, target_lang: str, text: str) -> str:
    return f"vidyasetu:i18n:v1:{provider_name}:{target_lang}:{_text_hash(text)}"


def _memory_cache_get(key: str) -> Optional[str]:
    val = _memory_translation_cache.get(key)
    if val is not None:
        _memory_translation_cache.move_to_end(key)
    return val


def _memory_cache_set(key: str, value: str) -> None:
    _memory_translation_cache[key] = value
    _memory_translation_cache.move_to_end(key)
    while len(_memory_translation_cache) > _MEMORY_CACHE_MAX_ENTRIES:
        _memory_translation_cache.popitem(last=False)


_sqlite_lock = threading.Lock()
_sqlite_initialized_paths: set[str] = set()
_redis_backoff_until: float = 0.0
_REDIS_BACKOFF_SECONDS = 30.0


def _sqlite_ensure_table(conn: sqlite3.Connection, db_path: str) -> None:
    if db_path not in _sqlite_initialized_paths:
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
        _sqlite_initialized_paths.add(db_path)


def _sqlite_cache_get(db_path: str, cache_key: str) -> Optional[str]:
    if not db_path:
        return None
    return _sqlite_cache_get_many(db_path, [cache_key]).get(cache_key)


def _sqlite_cache_get_many(db_path: str, cache_keys: Sequence[str]) -> Dict[str, str]:
    if not db_path or not cache_keys:
        return {}
    try:
        path = pathlib.Path(db_path)
        if not path.is_file():
            return {}
        found: Dict[str, str] = {}
        key_list = list(cache_keys)
        with _sqlite_lock:
            with sqlite3.connect(str(path), timeout=2.0) as conn:
                for start in range(0, len(key_list), 500):
                    chunk = key_list[start : start + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT cache_key, translated_text FROM translation_cache WHERE cache_key IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for k, val in rows:
                        if isinstance(val, str):
                            found[k] = val
        return found
    except Exception as exc:
        logger.debug("SQLite batch translation cache read skipped: %s", exc)
        return {}


def _sqlite_cache_set(
    db_path: str, cache_key: str, target_lang: str, source_text: str, translated_text: str
) -> None:
    _sqlite_cache_set_many(db_path, [(cache_key, target_lang, source_text, translated_text)])


def _sqlite_cache_set_many(
    db_path: str, entries: Sequence[Tuple[str, str, str, str]]
) -> None:
    if not db_path or not entries:
        return
    try:
        path = pathlib.Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        now_ts = int(time.time())
        rows = [
            (cache_key, target_lang, _text_hash(source_text), translated_text, now_ts)
            for cache_key, target_lang, source_text, translated_text in entries
        ]
        with _sqlite_lock:
            with sqlite3.connect(str(path), timeout=2.0) as conn:
                _sqlite_ensure_table(conn, str(path))
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO translation_cache
                    (cache_key, target_lang, source_hash, translated_text, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.commit()
    except Exception as exc:
        logger.warning("SQLite translation cache write skipped: %s", exc)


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

        client = await cache_service.get_client()
        if client is not None:
            try:
                day_raw, month_raw = await client.mget(day_key, month_key)
                return int(day_raw or 0), int(month_raw or 0)
            except Exception as exc:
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

        client = await cache_service.get_client()
        if client is not None:
            try:
                d_val = await client.incrby(day_key, char_count)
                if d_val == char_count:
                    await client.expire(day_key, 60 * 60 * 48)
                m_val = await client.incrby(month_key, char_count)
                if m_val == char_count:
                    await client.expire(month_key, 60 * 60 * 24 * 35)
            except Exception as exc:
                logger.warning("Redis usage increment failed: %s", exc)

    async def _get_cached_translations_batch(
        self, target_lang: str, unique_texts: Sequence[str]
    ) -> Dict[str, str]:
        """Resolve cached translations across Memory -> Redis MGET -> SQLite batch."""
        if not unique_texts:
            return {}
        key_by_text = {
            text: _cache_key(self.provider.name, target_lang, text)
            for text in unique_texts
        }
        hits: Dict[str, str] = {}
        remaining: List[str] = []

        for text in unique_texts:
            mem = _memory_cache_get(key_by_text[text])
            if mem is not None:
                hits[text] = mem
            else:
                remaining.append(text)

        if not remaining:
            return hits

        client = await self._get_redis_client()
        if client is not None:
            try:
                rem_keys = [key_by_text[t] for t in remaining]
                redis_vals = await asyncio.wait_for(client.mget(rem_keys), timeout=1.0)
                still_missing: List[str] = []
                for text, raw_val in zip(remaining, redis_vals):
                    if isinstance(raw_val, bytes):
                        raw_val = raw_val.decode("utf-8", errors="ignore")
                    if isinstance(raw_val, str) and raw_val:
                        try:
                            parsed = json.loads(raw_val)
                            val = parsed if isinstance(parsed, str) else raw_val
                        except Exception:
                            val = raw_val
                        _memory_cache_set(key_by_text[text], val)
                        hits[text] = val
                    else:
                        still_missing.append(text)
                remaining = still_missing
            except Exception as exc:
                global _redis_backoff_until
                _redis_backoff_until = time.monotonic() + _REDIS_BACKOFF_SECONDS
                logger.warning("Redis batch translation read failed: %s", exc)

        if not remaining:
            return hits

        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        if sqlite_path:
            rem_keys = [key_by_text[t] for t in remaining]
            disk_map = await asyncio.to_thread(_sqlite_cache_get_many, sqlite_path, rem_keys)
            for text in remaining:
                val = disk_map.get(key_by_text[text])
                if isinstance(val, str):
                    _memory_cache_set(key_by_text[text], val)
                    hits[text] = val

        return hits

    async def _set_cached_translations_batch(
        self, target_lang: str, pairs: Sequence[Tuple[str, str]]
    ) -> None:
        if not pairs:
            return
        ttl = max(60, int(self.settings.TRANSLATION_CACHE_TTL_SECONDS))
        sqlite_rows: List[Tuple[str, str, str, str]] = []
        redis_items: List[Tuple[str, str]] = []

        for source_text, translated_text in pairs:
            key = _cache_key(self.provider.name, target_lang, source_text)
            _memory_cache_set(key, translated_text)
            sqlite_rows.append((key, target_lang, source_text, translated_text))
            redis_items.append((key, translated_text))

        client = await self._get_redis_client()
        if client is not None and redis_items:
            try:
                pipe = client.pipeline()
                for key, val in redis_items:
                    pipe.set(key, json.dumps(val), ex=ttl)
                await asyncio.wait_for(pipe.execute(), timeout=1.5)
            except Exception as exc:
                logger.warning("Redis batch translation write failed: %s", exc)

        sqlite_path = getattr(self.settings, "TRANSLATION_SQLITE_CACHE_PATH", "")
        if sqlite_path and sqlite_rows:
            await asyncio.to_thread(_sqlite_cache_set_many, sqlite_path, sqlite_rows)

    async def _translate_unique_strings(
        self, unique_texts: List[str], target_lang: str
    ) -> Tuple[Dict[str, str], bool, Optional[str], int, int]:
        """
        Resolve translations for `unique_texts` with caching, batching, quotas,
        and safe English fallback.
        """
        if target_lang == "en" or not unique_texts:
            return ({t: t for t in unique_texts}, False, None, 0, 0)

        resolved = await self._get_cached_translations_batch(target_lang, unique_texts)
        cache_hits = len(resolved)
        missing = [text for text in unique_texts if text not in resolved]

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

        for start in range(0, len(missing), batch_size):
            batch = missing[start : start + batch_size]
            try:
                translated_batch = await self.provider.translate_batch(
                    batch, target_lang=target_lang, source_lang="en"
                )
                translated_chars += sum(len(t) for t in batch)
                pairs = list(zip(batch, translated_batch))
                for src, dst in pairs:
                    resolved[src] = dst
                await self._set_cached_translations_batch(target_lang, pairs)
            except Exception as exc:
                logger.warning("Translation provider error for %s: %s", target_lang, exc)
                fallback_used = True
                fallback_reason = "provider_error"
                for src in batch:
                    resolved[src] = src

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
                requested_ids = set(scheme_ids)
                active_schemes = [
                    s
                    for s in await scheme_repo.get_all_active()
                    if s.scheme_id in requested_ids
                ]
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
