"""
Document Language Detection, Translation & English Normalization Engine (Batch 2B).

Preserves verbatim ``RAW`` snapshots, binary PDFs, and original-language
``EXTRACTED_TEXT`` while producing a validated English ``NORMALIZED`` content row
linked back to its exact ``EXTRACTED_TEXT`` source and structured parity audit.

Stages:
  - Stage A: Deterministic Unicode script analysis, OCR-noise filtering, genuine
    Marathi (``mr``) vs Hindi (``hi``) disambiguation (with optional pluggable
    detector fallback), mixed-language detection, and honest confidence (or
    NULL — never fabricated).
  - Stage B: Chunked, page-aligned Indic -> English translation reusing the
    existing translation providers (local IndicTrans2 Indic-En model, Google
    Cloud Translation v2, pooled Gemini/Groq via ``get_shared_async_client()``,
    and deterministic offline fallback), English bypass, mixed-language
    preservation, timeout safety, and graceful partial-batch handling.
  - Stage C: Structured scheme token & numerical parity validation (currency
    amounts with Indian lakh/crore units, Indic/ASCII digits, percentages, ages,
    dates, social categories, qualifications, documents, scheme codes) setting
    ``REVIEW_REQUIRED`` with machine-readable warnings on mismatches.
  - Stage D: Atomic lock claim, idempotent reuse on unchanged checksum + config,
    ``force`` retranslation, cancellation recovery, non-destructive failed retry
    (preserving prior ``EXTRACTED_TEXT`` and ``NORMALIZED``), and admin language
    override.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re
import uuid
from typing import Any, Callable, Optional, Sequence

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import AsyncSessionLocal
from app.models.scheme_source import (
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.services.document_extraction_service import (
    DocumentExtractionError,
    extract_snapshot_document,
)
from app.services.translation_catalog import SUPPORTED_LANGUAGE_CODES
from app.services.translation_service import (
    GoogleCloudTranslationProvider,
    TranslationProvider,
    TranslationProviderError,
    build_indic_to_english_provider,
)
from app.utils.http_client import get_shared_async_client

logger = logging.getLogger(__name__)

TRANSLATION_PIPELINE_VERSION = "doc-trans-v1"
_STALE_TRANSLATION_SECONDS = 900  # 15 minutes
_MAX_CHUNK_CHARS = 1600
_MIN_CONFIDENCE_SAMPLE_CHARS = 20

# Digit normalization tables across Indian scripts -> ASCII 0-9
_INDIC_DIGIT_TRANS = str.maketrans(
    "०१२३४५६७८९"
    "০১২৩৪৫৬৭৮৯"
    "૦૧૨૩૪૫૬७८૯"
    "੦੧੨੩੪੫੬੭੮੯"
    "୦୧୨୩୪୫୬୭୮୯"
    "௦௧௨௩௪௫௬௭௮௯"
    "౦౧౨౩౪౫౬౭౮౯"
    "೦೧೨೩೪೫೬೭೮೯"
    "൦൧൨൩൪൫൬൭൮൯",
    "0123456789" * 9,
)

# Structural markers injected by Batch 2A or markdown formatting
_PAGE_MARKER_RE = re.compile(r"^===\s*Page\s+(\d+)\s*===$")
_HEADING_PREFIX_RE = re.compile(r"^(#{1,6}\s+)")
_LIST_PREFIX_RE = re.compile(r"^(\s*(?:\d+\.|-)\s+)")
_TABLE_PREFIX_RE = re.compile(r"^(\[Table (?:Row|Headers)\]\s*)")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_NOISE_SYMBOL_RUN_RE = re.compile(r"[^\w\s\u0900-\u0DFF\u0600-\u06FF.,:%₹/-]{2,}")
_ISOLATED_LATIN_GARBAGE_RE = re.compile(r"(?<=[\u0900-\u097F\s])[|_*~^`]+(?=[\u0900-\u097F\s])")

# Script codepoint classifiers -> canonical language code
_SCRIPT_RANGES: tuple[tuple[str, int, int], ...] = (
    ("deva", 0x0900, 0x097F),
    ("deva", 0xA8E0, 0xA8FF),
    ("bn", 0x0980, 0x09FF),
    ("pa", 0x0A00, 0x0A7F),
    ("gu", 0x0A80, 0x0AFF),
    ("or", 0x0B00, 0x0B7F),
    ("ta", 0x0B80, 0x0BFF),
    ("te", 0x0C00, 0x0C7F),
    ("kn", 0x0C80, 0x0CFF),
    ("ml", 0x0D00, 0x0D7F),
    ("ur", 0x0600, 0x06FF),
)

# Short uppercase Latin tokens frequently embedded inside Indic official docs
_EMBEDDED_CODE_TOKEN_RE = re.compile(
    r"\b(?:SC|ST|OBC|SEBC|VJNT|NT|SBC|EWS|BPL|APL|AAY|PWD|GR|PDF|URL|ID|INR|RS|DOB|DBT|KYC|PAN|Aadhaar)\b",
    re.IGNORECASE,
)

# Mutually distinguishing Marathi vs Hindi words (shared tatsama words are left neutral!)
_MARATHI_EXCLUSIVE_WORDS = frozenset(
    {
        "आहे",
        "आहेत",
        "नाहीत",
        "असावा",
        "असावी",
        "असावे",
        "असणे",
        "असलेले",
        "असलेल्या",
        "येईल",
        "येणार",
        "मिळेल",
        "राहील",
        "केले",
        "झाले",
        "करण्यात",
        "देण्यात",
        "रहिवासी",
        "अर्जदार",
        "शिष्यवृत्ती",
        "उत्पन्न",
        "उत्पन्नाचा",
        "उत्पन्नाची",
        "उत्पन्नाचे",
        "कुटुंब",
        "कुटुंबाचे",
        "कुटुंबाची",
        "पर्यंत",
        "साठी",
        "किंवा",
        "तसेच",
        "परंतु",
        "मर्यादा",
        "नोंदणी",
        "शासकीय",
        "निर्णय",
        "कागदपत्रे",
        "दस्तऐवज",
        "लाभार्थी",
        "शेतकरी",
        "वर्षे",
        "टक्के",
        "दाखला",
        "यांचा",
        "यांची",
        "यांचे",
        "त्यांचा",
        "त्यांची",
        "त्यांचे",
        "मध्ये",
        "पासून",
        "पेक्षा",
        "खालील",
        "वरील",
        "महाराष्ट्राचा",
        "महाराष्ट्राची",
        "महाराष्ट्राचे",
        "कायमचा",
        "कायमची",
        "मुलींसाठी",
        "विद्यार्थ्यांना",
        "विद्यार्थ्यांसाठी",
        "कुटुंबातील",
        "हजार",
        "कोटी",
    }
)

_HINDI_EXCLUSIVE_WORDS = frozenset(
    {
        "है",
        "हैं",
        "होंगे",
        "था",
        "थे",
        "थी",
        "होना",
        "चाहिए",
        "जाएगा",
        "जाएगी",
        "मिलेगा",
        "मिलेगी",
        "किया",
        "गया",
        "गयी",
        "गई",
        "करना",
        "सकता",
        "सकती",
        "आवेदक",
        "छात्रवृत्ति",
        "परिवार",
        "आय",
        "अधिकतम",
        "न्यूनतम",
        "द्वारा",
        "तथा",
        "और",
        "परन्तु",
        "अथवा",
        "यदि",
        "जबकि",
        "एवं",
        "लिए",
        "में",
        "से",
        "को",
        "का",
        "की",
        "के",
        "प्रतिशत",
        "किसान",
        "सरकारी",
        "भारत",
        "दस्तावेज़",
        "दस्तावेज",
        "वर्षों",
        "रुपए",
        "अनुसार",
        "स्थायी",
        "होनी",
        "अधिक",
        "नहीं",
        "करोड़",
    }
)

_MARATHI_SUFFIX_RE = re.compile(
    r"[\u0900-\u097F]{2,}(?:चा|ची|चे|च्या|ला|ना|तून|करिता|मधील|साठी|पर्यंत)$"
)
_DEVANAGARI_WORD_RE = re.compile(r"[\u0900-\u097F\u200D]+")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")

# Common English function/scheme words so OCR noise like "xqzw kplm" isn't confidently marked 'en'
_ENGLISH_ANCHOR_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "must",
        "should",
        "shall",
        "with",
        "from",
        "that",
        "this",
        "applicant",
        "scheme",
        "income",
        "annual",
        "family",
        "eligibility",
        "age",
        "years",
        "benefit",
        "document",
        "certificate",
        "category",
        "resident",
        "state",
        "government",
        "scholarship",
        "below",
        "above",
        "limit",
        "maximum",
        "minimum",
        "not",
        "are",
        "is",
        "be",
        "of",
        "to",
        "in",
        "or",
    }
)


class DocumentLanguageError(Exception):
    """Controlled failure during language detection or document translation."""

    def __init__(self, detail: str, *, status_code: int = 422) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


class DocumentTranslationError(DocumentLanguageError):
    """Raised when translation/normalization fails cleanly after lock claim."""


# ----------------------------------------------------------------------
# Stage A: Unicode Script, Marathi-vs-Hindi & Mixed Language Detection
# ----------------------------------------------------------------------


@dataclass
class LanguageDetectionResult:
    detected_language: str
    detection_method: str
    confidence: float | None
    is_mixed: bool = False
    primary_language: str = "en"
    secondary_languages: list[str] = field(default_factory=list)
    script_proportions: dict[str, float] = field(default_factory=dict)
    cleaned_char_count: int = 0
    ambiguous: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected_language": self.detected_language,
            "detection_method": self.detection_method,
            "confidence": self.confidence,
            "is_mixed": self.is_mixed,
            "primary_language": self.primary_language,
            "secondary_languages": list(self.secondary_languages),
            "script_proportions": dict(self.script_proportions),
            "cleaned_char_count": self.cleaned_char_count,
            "ambiguous": self.ambiguous,
            "notes": list(self.notes),
        }


def normalize_indic_digits(text: str) -> str:
    """Convert Indian script numerals (e.g. ०-९) to ASCII 0-9 cleanly."""
    return (text or "").translate(_INDIC_DIGIT_TRANS)


def _clean_text_for_language_detection(text: str) -> str:
    """Strip extraction boilerplate, URLs, numbers, and OCR symbol noise."""
    if not text:
        return ""
    kept_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _PAGE_MARKER_RE.match(line):
            continue
        line = _TABLE_PREFIX_RE.sub("", line)
        line = _HEADING_PREFIX_RE.sub("", line)
        line = _URL_RE.sub(" ", line)
        line = _ISOLATED_LATIN_GARBAGE_RE.sub(" ", line)
        line = _NOISE_SYMBOL_RUN_RE.sub(" ", line)
        # Drop isolated 1-character ASCII OCR junk tokens amidst non-ASCII runs
        tokens: list[str] = []
        for tok in line.split():
            if len(tok) == 1 and tok.isascii() and not tok.isalnum():
                continue
            if _EMBEDDED_CODE_TOKEN_RE.fullmatch(tok):
                continue
            tokens.append(tok)
        cleaned_line = " ".join(tokens).strip()
        if cleaned_line:
            kept_lines.append(cleaned_line)
    return "\n".join(kept_lines)


def _classify_char_script(ch: str) -> str | None:
    cp = ord(ch)
    if (0x0041 <= cp <= 0x005A) or (0x0061 <= cp <= 0x007A) or (0x00C0 <= cp <= 0x024F):
        return "en"
    # Skip Devanagari punctuation/danda/digits so only letters/matras count
    if cp in (0x0964, 0x0965) or (0x0966 <= cp <= 0x096F):
        return None
    for script_code, lo, hi in _SCRIPT_RANGES:
        if lo <= cp <= hi:
            return script_code
    return None


def _count_scripts(cleaned_text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ch in cleaned_text:
        code = _classify_char_script(ch)
        if code is not None:
            counts[code] = counts.get(code, 0) + 1
    return counts


def _score_devanagari_mr_vs_hi(
    cleaned_text: str,
) -> tuple[float, float, list[str]]:
    """Compute genuine orthographic and lexical evidence scores for Marathi vs Hindi."""
    mr_score = 0.0
    hi_score = 0.0
    notes: list[str] = []

    lla_count = cleaned_text.count("ळ")
    if lla_count:
        mr_score += lla_count * 3.0
        notes.append(f"marathi_orthographic_lla={lla_count}")

    candra_count = cleaned_text.count("ॲ") + cleaned_text.count("ऑ")
    if candra_count:
        mr_score += candra_count * 2.0
        notes.append(f"marathi_candra_vowels={candra_count}")

    eyelash_count = cleaned_text.count("र्‍")
    if eyelash_count:
        mr_score += eyelash_count * 2.0
        notes.append(f"marathi_eyelash_reph={eyelash_count}")

    words = _DEVANAGARI_WORD_RE.findall(cleaned_text)
    mr_word_hits = 0
    hi_word_hits = 0
    for word in words:
        w = word.strip("़्\u200d")
        if w in _MARATHI_EXCLUSIVE_WORDS:
            mr_score += 2.0
            mr_word_hits += 1
        elif _MARATHI_SUFFIX_RE.match(w):
            mr_score += 1.0
            mr_word_hits += 1
        if w in _HINDI_EXCLUSIVE_WORDS:
            hi_score += 2.0
            hi_word_hits += 1

    if mr_word_hits:
        notes.append(f"marathi_lexical_hits={mr_word_hits}")
    if hi_word_hits:
        notes.append(f"hindi_lexical_hits={hi_word_hits}")
    return mr_score, hi_score, notes


def _resolve_devanagari_language(
    cleaned_text: str,
    optional_detector: Optional[Callable[[str], tuple[str, float | None] | str]] = None,
) -> tuple[str, str, float | None, bool, list[str]]:
    """Disambiguate Devanagari Marathi (mr) vs Hindi (hi) honestly."""
    mr_score, hi_score, notes = _score_devanagari_mr_vs_hi(cleaned_text)
    total = mr_score + hi_score

    if total > 0:
        margin = abs(mr_score - hi_score)
        top_score = max(mr_score, hi_score)
        dominance = top_score / total
        if margin >= 2.0 and dominance >= 0.65:
            lang = "mr" if mr_score > hi_score else "hi"
            if len(cleaned_text) >= _MIN_CONFIDENCE_SAMPLE_CHARS:
                conf = round(min(0.98, dominance), 3)
            else:
                conf = None
                notes.append("short_sample_no_confidence")
            return lang, "DEVANAGARI_HEURISTIC", conf, False, notes

    # Heuristic was ambiguous/tied -> consult injected statistical/configured detector if provided
    if optional_detector is not None:
        try:
            det_res = optional_detector(cleaned_text)
            if isinstance(det_res, tuple):
                det_lang, det_conf = det_res
            else:
                det_lang, det_conf = str(det_res), None
            det_lang = (det_lang or "").strip().lower()
            if det_lang in ("hi", "mr"):
                clean_conf = (
                    round(max(0.0, min(1.0, float(det_conf))), 3)
                    if isinstance(det_conf, (int, float))
                    else None
                )
                notes.append("resolved_via_optional_detector")
                return det_lang, "CONFIGURED_DETECTOR", clean_conf, False, notes
        except Exception as exc:
            notes.append(f"optional_detector_failed:{exc}")

    # Ambiguous Devanagari without decisive signal -> NEVER fabricate confidence
    guess = "mr" if mr_score > hi_score else "hi"
    notes.append("devanagari_ambiguous_mr_hi")
    return guess, "DEVANAGARI_SCRIPT_AMBIGUOUS", None, True, notes


def _has_substantive_english_prose(text: str) -> bool:
    """Distinguish true English prose from isolated code/currency abbreviations."""
    latin_words = [
        w.lower()
        for w in _LATIN_WORD_RE.findall(text)
        if not _EMBEDDED_CODE_TOKEN_RE.fullmatch(w)
    ]
    if len(latin_words) < 3:
        return False
    anchor_hits = sum(1 for w in latin_words if w in _ENGLISH_ANCHOR_WORDS)
    return anchor_hits >= 1 or len(latin_words) >= 6


def detect_document_language(
    text: str,
    *,
    optional_detector: Optional[Callable[[str], tuple[str, float | None] | str]] = None,
) -> LanguageDetectionResult:
    """Detect language of an official document with OCR-noise tolerance and zero fabrication."""
    cleaned = _clean_text_for_language_detection(text or "")
    counts = _count_scripts(cleaned)
    total_chars = sum(counts.values())

    if total_chars == 0:
        return LanguageDetectionResult(
            detected_language="en",
            detection_method="UNICODE_SCRIPT",
            confidence=None,
            is_mixed=False,
            primary_language="en",
            secondary_languages=[],
            script_proportions={},
            cleaned_char_count=0,
            ambiguous=True,
            notes=["empty_or_non_alphabetic_input"],
        )

    proportions = {
        k: round(v / total_chars, 4)
        for k, v in sorted(counts.items(), key=lambda item: -item[1])
    }

    # Resolve language label for each script bucket present meaningfully
    resolved_langs: list[tuple[str, int, str, float | None, bool, list[str]]] = []
    for script_code, cnt in sorted(counts.items(), key=lambda item: -item[1]):
        if script_code == "deva":
            lang, method, conf, amb, dnotes = _resolve_devanagari_language(
                cleaned, optional_detector=optional_detector
            )
            resolved_langs.append((lang, cnt, method, conf, amb, dnotes))
        else:
            resolved_langs.append((script_code, cnt, "UNICODE_SCRIPT", None, False, []))

    # Determine if multiple substantive languages coexist (mixed document)
    meaningful: list[tuple[str, int, str, float | None, bool, list[str]]] = []
    for entry in resolved_langs:
        code, cnt, *_ = entry
        share = cnt / total_chars
        if share >= 0.15 and cnt >= 15:
            if code == "en" and not _has_substantive_english_prose(cleaned):
                continue
            meaningful.append(entry)

    if len(meaningful) >= 2:
        primary = meaningful[0][0]
        secondaries = [m[0] for m in meaningful[1:] if m[0] != primary]
        all_notes: list[str] = ["substantive_multilingual_content"]
        for m in meaningful:
            all_notes.extend(m[5])
        return LanguageDetectionResult(
            detected_language="mixed",
            detection_method="MIXED_SCRIPT_ANALYSIS",
            confidence=None,  # mixed script has no single-language confidence
            is_mixed=True,
            primary_language=primary,
            secondary_languages=secondaries,
            script_proportions={
                (meaningful[idx][0] if entry[0] == "deva" else entry[0]): round(entry[1] / total_chars, 4)
                for idx, entry in enumerate(meaningful)
            }
            if len(meaningful) == len(counts)
            else proportions,
            cleaned_char_count=total_chars,
            ambiguous=False,
            notes=all_notes,
        )

    # Single dominant language path
    dominant_lang, dominant_cnt, dom_method, dom_conf, dom_amb, dom_notes = resolved_langs[0]
    share = dominant_cnt / total_chars

    if dominant_lang == "en":
        latin_words = [w.lower() for w in _LATIN_WORD_RE.findall(cleaned)]
        anchor_hits = sum(1 for w in latin_words if w in _ENGLISH_ANCHOR_WORDS)
        if total_chars >= _MIN_CONFIDENCE_SAMPLE_CHARS and (anchor_hits >= 2 or len(latin_words) >= 6):
            conf = round(min(0.99, share), 3)
            amb = False
        else:
            conf = None
            amb = anchor_hits == 0 and total_chars < _MIN_CONFIDENCE_SAMPLE_CHARS
            if total_chars < _MIN_CONFIDENCE_SAMPLE_CHARS:
                dom_notes.append("short_sample_no_confidence")
        return LanguageDetectionResult(
            detected_language="en",
            detection_method="UNICODE_SCRIPT",
            confidence=conf,
            is_mixed=False,
            primary_language="en",
            script_proportions=proportions,
            cleaned_char_count=total_chars,
            ambiguous=amb,
            notes=dom_notes,
        )

    if dom_method == "UNICODE_SCRIPT":
        conf = (
            round(min(0.99, share), 3)
            if total_chars >= _MIN_CONFIDENCE_SAMPLE_CHARS
            else None
        )
        return LanguageDetectionResult(
            detected_language=dominant_lang,
            detection_method="UNICODE_SCRIPT",
            confidence=conf,
            is_mixed=False,
            primary_language=dominant_lang,
            script_proportions=proportions,
            cleaned_char_count=total_chars,
            ambiguous=False,
            notes=dom_notes,
        )

    # Devanagari ('mr' or 'hi')
    return LanguageDetectionResult(
        detected_language=dominant_lang,
        detection_method=dom_method,
        confidence=dom_conf,
        is_mixed=False,
        primary_language=dominant_lang,
        script_proportions=proportions,
        cleaned_char_count=total_chars,
        ambiguous=dom_amb,
        notes=dom_notes,
    )


def detect_segment_language(segment_text: str, *, fallback_lang: str = "hi") -> str:
    """Determine the dominant language of one paragraph/segment cleanly."""
    cleaned = _clean_text_for_language_detection(segment_text or "")
    counts = _count_scripts(cleaned)
    total = sum(counts.values())
    if total == 0:
        return fallback_lang if fallback_lang != "mixed" else "en"

    latin_cnt = counts.get("en", 0)
    indic_cnt = total - latin_cnt
    if indic_cnt == 0:
        return "en"
    if latin_cnt / total >= 0.85 and indic_cnt <= 3:
        return "en"

    res = detect_document_language(segment_text)
    if res.detected_language == "mixed":
        return res.primary_language or (fallback_lang if fallback_lang != "mixed" else "hi")
    return res.detected_language


# ----------------------------------------------------------------------
# Stage B: Document Translation Providers (Reusing Pooled Async HTTP & Local ML)
# ----------------------------------------------------------------------


class GeminiDocumentTranslator(TranslationProvider):
    """Gemini REST translator using ``get_shared_async_client()`` (no secrets persisted)."""

    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-flash-latest",
        timeout_seconds: float = 20.0,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._model = (model or "gemini-flash-latest").strip()
        self._timeout_seconds = max(1.0, float(timeout_seconds))

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    @property
    def model_name(self) -> str:
        return self._model

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "hi",
    ) -> List[str]:
        if not texts:
            return []
        if not self.is_configured:
            raise TranslationProviderError("GOOGLE_API_KEY is not configured for Gemini.")

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent"
        )
        numbered = [{"index": i, "text": t} for i, t in enumerate(texts)]
        prompt = (
            f"Translate every item in this JSON array from '{source_lang}' to accurate formal "
            f"English ('{target_lang}') for government welfare scheme analysis. Preserve all "
            "numbers, currency values (Rs/INR/lakh/crore), percentages, dates, ages, caste/social "
            "categories (SC/ST/OBC/SEBC/VJNT/EWS/BPL/PwD), scheme IDs, and URLs verbatim. "
            "Return ONLY a JSON array of translated strings in the exact same order and length.\n\n"
            + json.dumps(numbered, ensure_ascii=False)
        )
        payload = {
            "system_instruction": {
                "parts": [
                    {
                        "text": "You are a precise legal and government welfare document translator. Never omit or alter numbers, dates, categories, or conditions."
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.0},
        }
        try:
            client = get_shared_async_client()
            resp = await client.post(
                url,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "X-goog-api-key": self._api_key,
                },
                json=payload,
                timeout=self._timeout_seconds,
            )
        except Exception as exc:
            raise TranslationProviderError(f"Gemini translation request failed: {exc}") from exc

        if resp.status_code != 200:
            raise TranslationProviderError(f"Gemini HTTP {resp.status_code}")

        try:
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            raw_text = "".join(p.get("text", "") for p in parts).strip()
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
            parsed = json.loads(raw_text)
            if not isinstance(parsed, list) or len(parsed) != len(texts):
                raise ValueError("Mismatched Gemini JSON array length")
            return [str(item) for item in parsed]
        except Exception as exc:
            raise TranslationProviderError(f"Malformed Gemini translation output: {exc}") from exc


class GroqDocumentTranslator(TranslationProvider):
    """Groq OpenAI-compatible translator using ``get_shared_async_client()``."""

    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = "openai/gpt-oss-20b",
        timeout_seconds: float = 20.0,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._model = (model or "openai/gpt-oss-20b").strip()
        self._timeout_seconds = max(1.0, float(timeout_seconds))

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    @property
    def model_name(self) -> str:
        return self._model

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "hi",
    ) -> List[str]:
        if not texts:
            return []
        if not self.is_configured:
            raise TranslationProviderError("GROQ_API_KEY is not configured for Groq.")

        numbered = [{"index": i, "text": t} for i, t in enumerate(texts)]
        prompt = (
            f"Translate every item in this JSON array from '{source_lang}' to accurate formal "
            f"English ('{target_lang}'). Preserve all numbers, monetary amounts, percentages, dates, "
            "ages, caste/social categories (SC/ST/OBC/SEBC/VJNT/EWS/BPL/PwD), scheme IDs, and URLs verbatim. "
            "Return ONLY a JSON array of translated strings in exact order.\n\n"
            + json.dumps(numbered, ensure_ascii=False)
        )
        try:
            client = get_shared_async_client()
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                },
                json={
                    "model": self._model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are a precise legal and welfare document translator. Return only JSON array of translated strings.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                },
                timeout=self._timeout_seconds,
            )
        except Exception as exc:
            raise TranslationProviderError(f"Groq translation request failed: {exc}") from exc

        if resp.status_code != 200:
            raise TranslationProviderError(f"Groq HTTP {resp.status_code}")

        try:
            data = resp.json()
            raw_text = (data["choices"][0]["message"]["content"] or "").strip()
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
            parsed = json.loads(raw_text)
            if not isinstance(parsed, list) or len(parsed) != len(texts):
                raise ValueError("Mismatched Groq JSON array length")
            return [str(item) for item in parsed]
        except Exception as exc:
            raise TranslationProviderError(f"Malformed Groq translation output: {exc}") from exc


class DeterministicLocalTranslator(TranslationProvider):
    """
    Offline deterministic normalizer/glossary translator used ONLY when no paid
    external credentials or local IndicTrans2 weights are installed, so basic
    local normalization succeeds gracefully while marking ``REVIEW_REQUIRED``.
    """

    name = "deterministic_local"

    _GLOSSARY: tuple[tuple[str, str], ...] = (
        ("वार्षिक कौटुंबिक उत्पन्न", "annual family income"),
        ("वार्षिक उत्पन्न", "annual income"),
        ("वार्षिक पारिवारिक आय", "annual family income"),
        ("वार्षिक आय", "annual income"),
        ("कायमचा रहिवासी", "permanent resident"),
        ("स्थायी निवासी", "permanent resident"),
        ("दारिद्र्यरेषेखालील", "Below Poverty Line (BPL)"),
        ("गरीबी रेखा से नीचे", "Below Poverty Line (BPL)"),
        ("अनुसूचित जाती", "Scheduled Caste (SC)"),
        ("अनुसूचित जाति", "Scheduled Caste (SC)"),
        ("अनुसूचित जमाती", "Scheduled Tribe (ST)"),
        ("अनुसूचित जनजाति", "Scheduled Tribe (ST)"),
        ("इतर मागासवर्गीय", "Other Backward Class (OBC)"),
        ("अन्य पिछड़ा वर्ग", "Other Backward Class (OBC)"),
        ("उत्पन्नाचा दाखला", "Income Certificate"),
        ("आय प्रमाणपत्र", "Income Certificate"),
        ("आय प्रमाण पत्र", "Income Certificate"),
        ("जात प्रमाणपत्र", "Caste Certificate"),
        ("जाति प्रमाणपत्र", "Caste Certificate"),
        ("जाति प्रमाण पत्र", "Caste Certificate"),
        ("अधिवास प्रमाणपत्र", "Domicile Certificate"),
        ("निवास प्रमाण पत्र", "Domicile Certificate"),
        ("आधार कार्ड", "Aadhaar Card"),
        ("रेशन कार्ड", "Ration Card"),
        ("राशन कार्ड", "Ration Card"),
        ("पात्रता निकष", "Eligibility Criteria"),
        ("पात्रता मानदंड", "Eligibility Criteria"),
        ("अर्जदार", "Applicant"),
        ("आवेदक", "Applicant"),
        ("शिष्यवृत्ती", "Scholarship"),
        ("छात्रवृत्ति", "Scholarship"),
        ("शेतकरी", "Farmer"),
        ("किसान", "Farmer"),
        ("दिव्यांग", "Person with Disability (PwD)"),
        ("विद्यार्थी", "Student"),
        ("महाराष्ट्र", "Maharashtra"),
        ("भारत", "India"),
        ("रुपये", "Rs."),
        ("रु.", "Rs."),
        ("रुपए", "Rs."),
        ("लाख", "lakh"),
        ("लक्ष", "lakh"),
        ("कोटी", "crore"),
        ("करोड़", "crore"),
        ("हजार", "thousand"),
        ("टक्के", "%"),
        ("प्रतिशत", "%"),
        ("वर्षे", "years"),
        ("वर्ष", "years"),
        ("पर्यंत", "up to"),
        ("असावा", "must be"),
        ("असावी", "must be"),
        ("असावे", "must be"),
        ("आहे", "is"),
        ("पाहिजे", "should be"),
        ("चाहिए", "should be"),
        ("नहीं", "not"),
        ("नाही", "not"),
        ("अधिक", "more than"),
        ("कमी", "less than"),
        ("कम", "less than"),
    )

    @property
    def is_configured(self) -> bool:
        return True

    async def translate_batch(
        self,
        texts: Sequence[str],
        target_lang: str,
        source_lang: str = "hi",
    ) -> List[str]:
        out: list[str] = []
        for raw in texts:
            normalized = normalize_indic_digits(raw)
            for src_term, en_term in self._GLOSSARY:
                normalized = normalized.replace(src_term, f" {en_term} ")
            normalized = re.sub(r"[ \t]{2,}", " ", normalized).strip()
            out.append(normalized)
        return out


def _provider_model_id(provider: TranslationProvider, settings: Settings) -> str:
    if isinstance(provider, GoogleCloudTranslationProvider):
        return "google-translate-v2"
    if hasattr(provider, "_model_id"):
        return str(getattr(provider, "_model_id"))
    if hasattr(provider, "model_name"):
        return str(getattr(provider, "model_name"))
    return provider.name


def resolve_document_translation_provider(
    settings: Settings,
    *,
    preferred_provider: str | None = None,
    custom_provider: TranslationProvider | None = None,
) -> tuple[TranslationProvider, bool]:
    """
    Resolve Indic -> English provider plus ``strict_external`` flag.

    ``strict_external=True`` indicates a configured real translator (IndicTrans2,
    Google Cloud, Gemini, Groq, or explicit custom provider) whose complete
    outage should fail safely (transitioning ``FAILED`` rather than silently
    returning untranslated source text), whereas ``False`` represents explicit
    offline deterministic local normalization when no credentials/weights exist.
    """
    if custom_provider is not None:
        return custom_provider, True

    pref = (preferred_provider or "").strip().lower()
    if pref == "deterministic_local":
        return DeterministicLocalTranslator(), False

    if pref == "indictrans2":
        prov = build_indic_to_english_provider(settings)
        return prov, True
    if pref == "google_cloud":
        return (
            GoogleCloudTranslationProvider(
                api_key=settings.GOOGLE_TRANSLATE_API_KEY,
                endpoint=settings.GOOGLE_TRANSLATE_ENDPOINT,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )
    if pref == "gemini":
        return (
            GeminiDocumentTranslator(
                api_key=settings.GOOGLE_API_KEY,
                model=settings.GEMINI_MODEL,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )
    if pref == "groq":
        return (
            GroqDocumentTranslator(
                api_key=settings.GROQ_API_KEY,
                model=settings.GROQ_MODEL,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )
    if pref:
        raise DocumentTranslationError(
            f"Unsupported translation provider '{preferred_provider}'", status_code=400
        )

    # Automatic chain: IndicTrans2 local -> Google Cloud -> Gemini -> Groq -> deterministic offline
    indic = build_indic_to_english_provider(settings)
    if indic.is_configured:
        return indic, True

    if (settings.GOOGLE_TRANSLATE_API_KEY or "").strip():
        return (
            GoogleCloudTranslationProvider(
                api_key=settings.GOOGLE_TRANSLATE_API_KEY,
                endpoint=settings.GOOGLE_TRANSLATE_ENDPOINT,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )

    if (settings.GOOGLE_API_KEY or "").strip():
        return (
            GeminiDocumentTranslator(
                api_key=settings.GOOGLE_API_KEY,
                model=settings.GEMINI_MODEL,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )

    if (settings.GROQ_API_KEY or "").strip():
        return (
            GroqDocumentTranslator(
                api_key=settings.GROQ_API_KEY,
                model=settings.GROQ_MODEL,
                timeout_seconds=settings.TRANSLATION_TIMEOUT_SECONDS,
            ),
            True,
        )

    return DeterministicLocalTranslator(), False


# ----------------------------------------------------------------------
# Chunking & Page Preservation Helpers
# ----------------------------------------------------------------------


@dataclass
class _ParagraphUnit:
    index: int
    page_number: int | None
    text: str
    is_page_banner: bool = False
    prefix: str = ""
    body: str = ""


def _split_document_into_units(extracted_text: str) -> list[_ParagraphUnit]:
    """Split EXTRACTED_TEXT into ordered page-tagged paragraphs preserving structure."""
    units: list[_ParagraphUnit] = []
    current_page: int | None = None
    blocks = re.split(r"\r?\n\s*\r?\n", (extracted_text or "").strip())
    idx = 0
    for raw_block in blocks:
        block = raw_block.strip()
        if not block:
            continue
        lines = block.splitlines()
        first_line = lines[0].strip()
        m_page = _PAGE_MARKER_RE.match(first_line)
        if m_page:
            current_page = int(m_page.group(1))
            units.append(
                _ParagraphUnit(
                    index=idx,
                    page_number=current_page,
                    text=first_line,
                    is_page_banner=True,
                )
            )
            idx += 1
            remainder = "\n".join(lines[1:]).strip()
            if not remainder:
                continue
            block = remainder

        prefix = ""
        body = block
        for pat in (_HEADING_PREFIX_RE, _TABLE_PREFIX_RE, _LIST_PREFIX_RE):
            m = pat.match(body)
            if m and "\n" not in body:
                prefix = m.group(1)
                body = body[len(prefix) :].strip()
                break
        units.append(
            _ParagraphUnit(
                index=idx,
                page_number=current_page,
                text=block,
                is_page_banner=False,
                prefix=prefix,
                body=body or block,
            )
        )
        idx += 1
    return units


def _split_oversized_paragraph(text: str, max_chars: int = _MAX_CHUNK_CHARS) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[।.!?])\s+|\n+", text)
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for sent in sentences:
        s = sent.strip()
        if not s:
            continue
        if len(s) > max_chars:
            if buf:
                chunks.append(" ".join(buf))
                buf.clear()
                buf_len = 0
            for pos in range(0, len(s), max_chars):
                chunks.append(s[pos : pos + max_chars])
            continue
        added = len(s) + (1 if buf else 0)
        if buf_len + added > max_chars and buf:
            chunks.append(" ".join(buf))
            buf = [s]
            buf_len = len(s)
        else:
            buf.append(s)
            buf_len += added
    if buf:
        chunks.append(" ".join(buf))
    return chunks or [text]


# ----------------------------------------------------------------------
# Stage C: Structured Scheme Token & Numeric Parity Validator
# ----------------------------------------------------------------------


_SCALE_UNIT_FACTORS = {
    "thousand": 1_000.0,
    "हजार": 1_000.0,
    "lakh": 100_000.0,
    "lakhs": 100_000.0,
    "lac": 100_000.0,
    "lacs": 100_000.0,
    "लाख": 100_000.0,
    "लक्ष": 100_000.0,
    "crore": 10_000_000.0,
    "crores": 10_000_000.0,
    "कोटी": 10_000_000.0,
    "करोड़": 10_000_000.0,
}

_NUMBER_WITH_SCALE_RE = re.compile(
    r"(\d+(?:,\d+)*(?:\.\d+)?)\s*(thousand|lakh|lakhs|lac|lacs|crore|crores|हजार|लाख|लक्ष|कोटी|करोड़)?",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|टक्के|प्रतिशत)", re.IGNORECASE)
_DATE_TOKEN_RE = re.compile(
    r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})\b"
)
_SCHEME_CODE_RE = re.compile(r"\b[A-Z]{2,}(?:[-/][A-Z0-9]+)+\b")

_STATUTORY_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "SC",
        (r"\bsc\b", r"scheduled\s+caste", r"अनुसूचित\s+जाती", r"अनुसूचित\s+जाति"),
        (r"\bsc\b", r"scheduled\s+caste"),
    ),
    (
        "ST",
        (r"\bst\b", r"scheduled\s+tribe", r"अनुसूचित\s+जमाती", r"अनुसूचित\s+जनजाति"),
        (r"\bst\b", r"scheduled\s+tribe"),
    ),
    (
        "OBC",
        (r"\bobc\b", r"other\s+backward\s+class", r"इतर\s+मागासवर्गीय", r"अन्य\s+पिछड़ा\s+वर्ग"),
        (r"\bobc\b", r"other\s+backward\s+class"),
    ),
    ("SEBC", (r"\bsebc\b",), (r"\bsebc\b", r"socially\s+and\s+educationally\s+backward")),
    ("VJNT", (r"\bvjnt\b",), (r"\bvjnt\b", r"vimukta", r"nomadic\s+tribe")),
    ("EWS", (r"\bews\b", r"economically\s+weaker"), (r"\bews\b", r"economically\s+weaker")),
    (
        "BPL",
        (r"\bbpl\b", r"below\s+poverty\s+line", r"दारिद्र्यरेषेखालील", r"गरीबी\s+रेखा\s+से\s+नीचे"),
        (r"\bbpl\b", r"below\s+poverty\s+line"),
    ),
    (
        "PWD",
        (r"\bpwd\b", r"person[s]?\s+with\s+disabilit", r"दिव्यांग", r"अपंग"),
        (r"\bpwd\b", r"disabilit", r"disabled", r"divyang", r"handicap"),
    ),
)

_DOCUMENT_TERM_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("AADHAAR", (r"\baadhaar\b", r"आधार"), (r"\baadhaar\b",)),
    (
        "INCOME_CERTIFICATE",
        (r"income\s+certificate", r"उत्पन्नाचा\s+दाखला", r"आय\s+प्रमाण\s*पत्र"),
        (r"income\s+(?:certificate|proof)",),
    ),
    (
        "CASTE_CERTIFICATE",
        (r"caste\s+certificate", r"जात\s+प्रमाणपत्र", r"जाति\s+प्रमाण\s*पत्र"),
        (r"caste\s+certificate",),
    ),
    (
        "DOMICILE_CERTIFICATE",
        (r"domicile\s+certificate", r"अधिवास\s+प्रमाणपत्र", r"निवास\s+प्रमाण\s*पत्र"),
        (r"domicile|residence\s+certificate",),
    ),
    (
        "RATION_CARD",
        (r"ration\s+card", r"रेशन\s+कार्ड", r"राशन\s+कार्ड"),
        (r"ration\s+card",),
    ),
)


def _strip_page_banners_for_parity(text: str) -> str:
    lines = [
        ln
        for ln in normalize_indic_digits(text).splitlines()
        if not _PAGE_MARKER_RE.match(ln.strip())
    ]
    return "\n".join(lines)


def _extract_numeric_tokens(text: str) -> list[float]:
    cleaned = _strip_page_banners_for_parity(text)
    cleaned = _URL_RE.sub(" ", cleaned)
    values: list[float] = []
    for raw_num, unit in _NUMBER_WITH_SCALE_RE.findall(cleaned):
        num_str = raw_num.replace(",", "")
        try:
            val = float(num_str)
        except ValueError:
            continue
        if unit:
            factor = _SCALE_UNIT_FACTORS.get(unit.lower())
            if factor:
                val *= factor
        values.append(round(val, 4))
    return values


def _count_multiset_diff(src_vals: list[float], dst_vals: list[float]) -> tuple[list[float], list[float]]:
    src_counts: dict[float, int] = {}
    for v in src_vals:
        src_counts[v] = src_counts.get(v, 0) + 1
    dst_counts: dict[float, int] = {}
    for v in dst_vals:
        dst_counts[v] = dst_counts.get(v, 0) + 1

    missing: list[float] = []
    extra: list[float] = []
    for k, cnt in src_counts.items():
        diff = cnt - dst_counts.get(k, 0)
        if diff > 0:
            missing.extend([k] * diff)
    for k, cnt in dst_counts.items():
        diff = cnt - src_counts.get(k, 0)
        if diff > 0:
            extra.extend([k] * diff)
    return missing, extra


def validate_translation_parity(
    source_text: str,
    translated_text: str,
    *,
    bypass_used: bool = False,
) -> list[dict[str, Any]]:
    """
    Validate preservation of numbers, currency values, percentages, dates,
    social categories, statutory documents, and scheme IDs across translation.

    Returns a list of structured warning dictionaries; non-empty HIGH/MEDIUM
    warnings cause callers to flag ``REVIEW_REQUIRED``.
    """
    warnings: list[dict[str, Any]] = []
    src_norm = _strip_page_banners_for_parity(source_text)
    dst_norm = _strip_page_banners_for_parity(translated_text)

    if not dst_norm.strip():
        warnings.append(
            {
                "code": "EMPTY_TRANSLATION_OUTPUT",
                "severity": "HIGH",
                "token_type": "text",
                "source_tokens": [src_norm[:80]],
                "target_tokens": [],
                "detail": "Normalized English output is empty",
            }
        )
        return warnings

    # 1. Numeric / monetary values (supporting Indian lakh/crore + Devanagari digits)
    src_nums = _extract_numeric_tokens(src_norm)
    dst_nums = _extract_numeric_tokens(dst_norm)
    missing_nums, extra_nums = _count_multiset_diff(src_nums, dst_nums)
    if missing_nums or extra_nums:
        warnings.append(
            {
                "code": "NUMERIC_VALUE_MISMATCH",
                "severity": "HIGH",
                "token_type": "number_or_currency",
                "source_tokens": [str(x) for x in missing_nums],
                "target_tokens": [str(x) for x in extra_nums],
                "detail": (
                    f"Numeric/amount tokens differ between source and English output "
                    f"(missing={missing_nums}, altered_or_extra={extra_nums})"
                ),
            }
        )

    # 2. Percentage parity
    src_pcts = sorted(float(x) for x in _PERCENT_RE.findall(src_norm))
    dst_pcts = sorted(float(x) for x in _PERCENT_RE.findall(dst_norm))
    if src_pcts != dst_pcts:
        warnings.append(
            {
                "code": "PERCENTAGE_MISMATCH",
                "severity": "HIGH",
                "token_type": "percentage",
                "source_tokens": [f"{p}%" for p in src_pcts],
                "target_tokens": [f"{p}%" for p in dst_pcts],
                "detail": f"Percentage thresholds changed or dropped: {src_pcts} -> {dst_pcts}",
            }
        )

    # 3. Date token parity
    src_dates = sorted(_DATE_TOKEN_RE.findall(src_norm))
    dst_dates = sorted(_DATE_TOKEN_RE.findall(dst_norm))
    if src_dates != dst_dates:
        warnings.append(
            {
                "code": "DATE_TOKEN_MISMATCH",
                "severity": "HIGH",
                "token_type": "date",
                "source_tokens": src_dates,
                "target_tokens": dst_dates,
                "detail": f"Date tokens differ between source and English text: {src_dates} -> {dst_dates}",
            }
        )

    # 4. Social category & disability status preservation
    for cat_code, src_pats, dst_pats in _STATUTORY_CATEGORY_RULES:
        in_src = any(re.search(pat, src_norm, re.IGNORECASE) for pat in src_pats)
        if in_src:
            in_dst = any(re.search(pat, dst_norm, re.IGNORECASE) for pat in dst_pats)
            if not in_dst:
                warnings.append(
                    {
                        "code": "CATEGORY_TERM_MISMATCH",
                        "severity": "HIGH",
                        "token_type": "social_category",
                        "source_tokens": [cat_code],
                        "target_tokens": [],
                        "detail": f"Statutory category/status '{cat_code}' present in source is missing in English output",
                    }
                )

    # 5. Statutory required document terms preservation
    for doc_code, src_pats, dst_pats in _DOCUMENT_TERM_RULES:
        in_src = any(re.search(pat, src_norm, re.IGNORECASE) for pat in src_pats)
        if in_src:
            in_dst = any(re.search(pat, dst_norm, re.IGNORECASE) for pat in dst_pats)
            if not in_dst:
                warnings.append(
                    {
                        "code": "DOCUMENT_TERM_MISMATCH",
                        "severity": "MEDIUM",
                        "token_type": "document_name",
                        "source_tokens": [doc_code],
                        "target_tokens": [],
                        "detail": f"Required document reference '{doc_code}' from source not matched in English text",
                    }
                )

    # 6. Scheme IDs / GR codes preservation
    src_codes = set(_SCHEME_CODE_RE.findall(src_norm))
    for code in sorted(src_codes):
        if code not in dst_norm:
            warnings.append(
                {
                    "code": "SCHEME_CODE_MISSING",
                    "severity": "HIGH",
                    "token_type": "scheme_code",
                    "source_tokens": [code],
                    "target_tokens": [],
                    "detail": f"Identifier/code '{code}' missing after translation",
                }
            )

    # 7. Residual untranslated Indic/Arabic script detection (unless identity English bypass)
    if not bypass_used:
        indic_residual = sum(
            1
            for ch in dst_norm
            if (_classify_char_script(ch) not in (None, "en"))
        )
        if indic_residual >= 5:
            warnings.append(
                {
                    "code": "UNTRANSLATED_RESIDUAL_SCRIPT",
                    "severity": "HIGH",
                    "token_type": "script",
                    "source_tokens": [],
                    "target_tokens": [f"non_latin_chars={indic_residual}"],
                    "detail": f"Normalized English text still retains {indic_residual} non-Latin characters and requires review",
                }
            )

    return warnings


def warnings_require_review(warnings: Sequence[dict[str, Any]]) -> bool:
    return any(str(w.get("severity", "")).upper() in ("HIGH", "MEDIUM") for w in warnings)


# ----------------------------------------------------------------------
# Stage D: DB Persistence, Lifecycle, Idempotency & Cancellation Recovery
# ----------------------------------------------------------------------


@dataclass
class DetectionPersistenceResult:
    document: SchemeSourceDocument
    detection: LanguageDetectionResult
    updated_language: bool = False


@dataclass
class TranslationRunResult:
    document: SchemeSourceDocument
    content: SchemeSourceContent
    detection: LanguageDetectionResult | None = None
    reused: bool = False
    warnings: list[dict[str, Any]] = field(default_factory=list)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _validate_language_code(lang: str) -> str:
    cleaned = (lang or "").strip().lower()
    if cleaned not in SUPPORTED_LANGUAGE_CODES and cleaned != "mixed":
        allowed = ", ".join(sorted([*SUPPORTED_LANGUAGE_CODES, "mixed"]))
        raise DocumentLanguageError(
            f"Unsupported language '{lang}'. Allowed: {allowed}", status_code=400
        )
    return cleaned


async def _find_content_row(
    db: AsyncSession,
    source_document_id: uuid.UUID,
    content_type: str,
    *,
    language: str | None = None,
) -> SchemeSourceContent | None:
    stmt = select(SchemeSourceContent).where(
        SchemeSourceContent.source_document_id == source_document_id,
        SchemeSourceContent.content_type == content_type,
    )
    if language is not None:
        stmt = stmt.where(SchemeSourceContent.language == language)
    stmt = stmt.order_by(SchemeSourceContent.updated_at.desc()).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def _sync_source_text_language_if_safe(
    db: AsyncSession,
    document: SchemeSourceDocument,
    new_lang: str,
) -> None:
    """Align EXTRACTED_TEXT / RAW language when no conflicting variant exists."""
    for ctype in ("EXTRACTED_TEXT", "RAW"):
        existing_same_lang = await _find_content_row(
            db, document.source_document_id, ctype, language=new_lang
        )
        if existing_same_lang is not None:
            continue
        existing_any = await _find_content_row(db, document.source_document_id, ctype)
        if existing_any is not None and existing_any.language != new_lang:
            existing_any.language = new_lang


async def _ensure_extracted_text_for_document(
    db: AsyncSession,
    document: SchemeSourceDocument,
    *,
    commit_state_transitions: bool = False,
) -> SchemeSourceContent:
    """Fetch EXTRACTED_TEXT or run Batch 2A extraction when only RAW/PDF exists."""
    extracted = await _find_content_row(db, document.source_document_id, "EXTRACTED_TEXT")
    if extracted is not None and (extracted.raw_content or "").strip():
        return extracted

    try:
        res = await extract_snapshot_document(
            db,
            document.source_document_id,
            force=False,
            commit_state_transitions=commit_state_transitions,
        )
    except DocumentExtractionError as exc:
        raise DocumentLanguageError(exc.detail, status_code=exc.status_code) from exc
    return res.content


async def detect_snapshot_language(
    db: AsyncSession,
    source_document_id: uuid.UUID,
    *,
    force: bool = False,
    commit_state_transitions: bool = False,
    optional_detector: Optional[Callable[[str], tuple[str, float | None] | str]] = None,
) -> DetectionPersistenceResult:
    """Detect language from EXTRACTED_TEXT (extracting first if needed) without altering RAW."""
    doc = await db.get(SchemeSourceDocument, source_document_id)
    if doc is None:
        raise DocumentLanguageError("Snapshot not found", status_code=404)

    extracted = await _ensure_extracted_text_for_document(
        db, doc, commit_state_transitions=commit_state_transitions
    )
    detection = detect_document_language(
        extracted.raw_content or "",
        optional_detector=optional_detector,
    )

    doc.detected_language = detection.detected_language
    doc.language_confidence = detection.confidence

    updated_lang = False
    if not doc.language_overridden or force:
        doc.language_detection_method = detection.detection_method
        target_doc_lang = detection.detected_language
        if doc.language != target_doc_lang:
            doc.language = target_doc_lang
            await _sync_source_text_language_if_safe(db, doc, target_doc_lang)
            updated_lang = True
        if force and doc.language_overridden:
            doc.language_overridden = False
    # If language_overridden=True and not force, preserve admin's explicit doc.language & ADMIN_OVERRIDE method

    await db.flush()
    return DetectionPersistenceResult(
        document=doc,
        detection=detection,
        updated_language=updated_lang,
    )


async def override_snapshot_language(
    db: AsyncSession,
    source_document_id: uuid.UUID,
    *,
    language: str,
) -> SchemeSourceDocument:
    """Explicit admin override of a snapshot's working source language."""
    doc = await db.get(SchemeSourceDocument, source_document_id)
    if doc is None:
        raise DocumentLanguageError("Snapshot not found", status_code=404)
    normalized_lang = _validate_language_code(language)
    doc.language = normalized_lang
    doc.language_overridden = True
    doc.language_detection_method = "ADMIN_OVERRIDE"
    await _sync_source_text_language_if_safe(db, doc, normalized_lang)
    await db.flush()
    return doc


def _build_normalized_page_map(
    source_page_map: list[dict[str, Any]] | None,
    translated_units: list[tuple[_ParagraphUnit, str, str]],
    full_normalized_text: str,
) -> list[dict[str, Any]] | None:
    """Recompute accurate span offsets per page on the translated NORMALIZED text."""
    has_pages = bool(source_page_map) or any(u.page_number is not None for u, _, _ in translated_units)
    if not has_pages:
        return None

    by_page: dict[int, list[str]] = {}
    langs_by_page: dict[int, set[str]] = {}
    for unit, out_text, seg_lang in translated_units:
        if unit.page_number is None:
            continue
        pno = int(unit.page_number)
        if unit.is_page_banner:
            by_page.setdefault(pno, [])
        elif out_text.strip():
            by_page.setdefault(pno, []).append(out_text.strip())
            langs_by_page.setdefault(pno, set()).add(seg_lang)

    source_by_page = {
        int(item["page_number"]): item
        for item in (source_page_map or [])
        if "page_number" in item
    }
    page_numbers = sorted(set(source_by_page.keys()) | set(by_page.keys()))
    result: list[dict[str, Any]] = []
    search_cursor = 0
    for pno in page_numbers:
        src_entry = source_by_page.get(pno, {})
        paras = by_page.get(pno, [])
        joined_paras = "\n\n".join(paras)
        banner = f"=== Page {pno} ==="
        span_start = None
        span_end = None
        banner_pos = full_normalized_text.find(banner, search_cursor)
        if banner_pos != -1 and paras:
            span_start = banner_pos
            last_para = paras[-1]
            last_pos = full_normalized_text.find(last_para, banner_pos)
            if last_pos != -1:
                span_end = last_pos + len(last_para)
                search_cursor = span_end
        result.append(
            {
                "page_number": pno,
                "source_method": src_entry.get("method"),
                "paragraph_count": len(paras),
                "char_count": len(joined_paras),
                "languages_detected": sorted(langs_by_page.get(pno, set())),
                "span_start": span_start,
                "span_end": span_end,
            }
        )
    return result


async def _mark_translation_failed_isolated(
    source_document_id: uuid.UUID, detail: str
) -> None:
    """Recover stuck translation_status='PROCESSING' rows cleanly on task cancellation."""
    async with AsyncSessionLocal() as recovery_db:
        await recovery_db.execute(
            update(SchemeSourceDocument)
            .where(
                SchemeSourceDocument.source_document_id == source_document_id,
                SchemeSourceDocument.translation_status == "PROCESSING",
            )
            .values(
                translation_status="FAILED",
                translation_error=detail[:2000],
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
        )
        await recovery_db.commit()


def _compute_translation_signature(
    *,
    source_text: str,
    effective_lang: str,
    provider_label: str,
    model_label: str,
) -> str:
    payload = (
        f"{TRANSLATION_PIPELINE_VERSION}|{effective_lang}|{provider_label}|"
        f"{model_label}|{hashlib.sha256(source_text.encode('utf-8')).hexdigest()}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def translate_snapshot_document(
    db: AsyncSession,
    source_document_id: uuid.UUID,
    *,
    force: bool = False,
    target_language: str = "en",
    provider_name: str | None = None,
    custom_provider: TranslationProvider | None = None,
    commit_state_transitions: bool = False,
    optional_detector: Optional[Callable[[str], tuple[str, float | None] | str]] = None,
    fallback_on_provider_error: bool = False,
) -> TranslationRunResult:
    """
    Detect language (unless overridden) and produce a validated English
    ``NORMALIZED`` row linked to ``EXTRACTED_TEXT``.

    Lifecycle guarantees:
      - Never mutates ``RAW``, binary PDF storage, or ``EXTRACTED_TEXT``.
      - Atomic ``PROCESSING`` lock prevents concurrent translations (409 Conflict).
      - Reuses unchanged ``NORMALIZED`` when not ``force`` and hash/config match.
      - Failed or cancelled runs transition to ``FAILED`` without deleting prior
        ``EXTRACTED_TEXT`` or any pre-existing valid ``NORMALIZED`` row.
    """
    if (target_language or "en").strip().lower() != "en":
        raise DocumentLanguageError(
            "Document normalization supports English ('en') target only.", status_code=400
        )

    doc = await db.get(SchemeSourceDocument, source_document_id)
    if doc is None:
        raise DocumentLanguageError("Snapshot not found", status_code=404)

    # Materialize EXTRACTED_TEXT BEFORE claiming translation lock so extraction
    # status transitions do not interleave with translation locking.
    extracted = await _ensure_extracted_text_for_document(
        db, doc, commit_state_transitions=commit_state_transitions
    )
    source_text = extracted.raw_content or ""
    if not source_text.strip():
        raise DocumentLanguageError("Snapshot EXTRACTED_TEXT is empty", status_code=422)

    # Run language detection upfront (unless overridden by admin); if overridden, still analyze segments
    detection = detect_document_language(source_text, optional_detector=optional_detector)
    effective_lang = (
        (doc.language or detection.detected_language).strip().lower()
        if doc.language_overridden
        else detection.detected_language
    )

    settings = get_settings()
    if effective_lang == "en" and not detection.is_mixed:
        active_provider_label = "identity_en"
        active_model_label = "identity-en-bypass-v1"
        selected_provider: TranslationProvider | None = None
        strict_external = False
    else:
        selected_provider, strict_external = resolve_document_translation_provider(
            settings,
            preferred_provider=provider_name,
            custom_provider=custom_provider,
        )
        active_provider_label = selected_provider.name
        active_model_label = _provider_model_id(selected_provider, settings)

    expected_hash = _compute_translation_signature(
        source_text=source_text,
        effective_lang=effective_lang,
        provider_label=active_provider_label,
        model_label=active_model_label,
    )

    existing_normalized = await _find_content_row(
        db, source_document_id, "NORMALIZED", language="en"
    )
    if (
        not force
        and doc.translation_status in ("PROCESSED", "REVIEW_REQUIRED")
        and existing_normalized is not None
        and existing_normalized.raw_content
        and existing_normalized.source_text_hash == expected_hash
    ):
        return TranslationRunResult(
            document=doc,
            content=existing_normalized,
            detection=detection,
            reused=True,
            warnings=list(existing_normalized.translation_warnings or []),
        )

    stale_interval = timedelta(seconds=_STALE_TRANSLATION_SECONDS)
    claimed = (
        await db.execute(
            update(SchemeSourceDocument)
            .where(
                SchemeSourceDocument.source_document_id == source_document_id,
                or_(
                    SchemeSourceDocument.translation_status.is_(None),
                    SchemeSourceDocument.translation_status != "PROCESSING",
                    SchemeSourceDocument.updated_at < (func.now() - stale_interval),
                ),
            )
            .values(
                translation_status="PROCESSING",
                translation_error=None,
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
            .returning(SchemeSourceDocument.source_document_id)
        )
    ).scalar_one_or_none()

    if claimed is None:
        raise DocumentLanguageError(
            "Document translation is already in progress", status_code=409
        )

    if commit_state_transitions:
        await db.commit()
    else:
        await db.flush()
    await db.refresh(doc)

    try:
        # Hold ZERO uncommitted write locks while invoking external/CPU translators;
        # language metadata and NORMALIZED persistence happen cleanly after I/O completes.
        units = _split_document_into_units(source_text)
        extra_warnings: list[dict[str, Any]] = []
        bypass_used = active_provider_label == "identity_en"
        fallback_used = active_provider_label == "deterministic_local"

        if fallback_used:
            extra_warnings.append(
                {
                    "code": "LOCAL_FALLBACK_ONLY",
                    "severity": "MEDIUM",
                    "token_type": "provider",
                    "source_tokens": [effective_lang],
                    "target_tokens": ["deterministic_local"],
                    "detail": (
                        "No external or local IndicTrans2 neural translator configured; "
                        "applied deterministic offline digit/glossary normalization"
                    ),
                }
            )

        timeout_secs = max(1.0, float(getattr(settings, "TRANSLATION_TIMEOUT_SECONDS", 15.0)))
        translated_units: list[tuple[_ParagraphUnit, str, str]] = []

        if bypass_used:
            for unit in units:
                translated_units.append((unit, unit.text, "en"))
        else:
            assert selected_provider is not None
            # Group segments needing translation by source language while preserving order
            pending_jobs: list[tuple[int, str, list[str]]] = []
            unit_outputs: dict[int, str] = {}
            unit_langs: dict[int, str] = {}

            for pos, unit in enumerate(units):
                if unit.is_page_banner:
                    unit_outputs[pos] = unit.text
                    unit_langs[pos] = "banner"
                    continue
                seg_lang = (
                    detect_segment_language(unit.body, fallback_lang=detection.primary_language)
                    if effective_lang == "mixed"
                    else effective_lang
                )
                unit_langs[pos] = seg_lang
                if seg_lang == "en":
                    # Preserve English sections verbatim inside mixed documents
                    unit_outputs[pos] = unit.text
                else:
                    chunks = _split_oversized_paragraph(unit.body)
                    pending_jobs.append((pos, seg_lang, chunks))

            if pending_jobs:
                # Group consecutive or same-language chunks cleanly into bounded micro-batches
                batch_limit = max(1, int(getattr(settings, "TRANSLATION_MAX_BATCH_SIZE", 20)))
                any_batch_succeeded = False
                offline_fallback = DeterministicLocalTranslator()

                by_lang_items: list[tuple[int, int, str, str]] = []
                for pos, seg_lang, chunks in pending_jobs:
                    for c_idx, chunk in enumerate(chunks):
                        by_lang_items.append((pos, c_idx, seg_lang, chunk))

                # Preserve order per language group cleanly
                lang_buckets: dict[str, list[tuple[int, int, str]]] = {}
                for pos, c_idx, seg_lang, chunk in by_lang_items:
                    lang_buckets.setdefault(seg_lang, []).append((pos, c_idx, chunk))

                chunk_results: dict[tuple[int, int], str] = {}
                for seg_lang, items in lang_buckets.items():
                    for start in range(0, len(items), batch_limit):
                        slice_items = items[start : start + batch_limit]
                        batch_texts = [item[2] for item in slice_items]
                        try:
                            translated_batch = await asyncio.wait_for(
                                selected_provider.translate_batch(
                                    batch_texts, target_lang="en", source_lang=seg_lang
                                ),
                                timeout=timeout_secs,
                            )
                            if len(translated_batch) != len(batch_texts):
                                raise TranslationProviderError(
                                    "Translation provider returned mismatched item count"
                                )
                            for (p_idx, c_idx, _), out_txt in zip(slice_items, translated_batch):
                                chunk_results[(p_idx, c_idx)] = out_txt
                            any_batch_succeeded = True
                        except Exception as exc:
                            if strict_external and not any_batch_succeeded and not fallback_on_provider_error:
                                raise DocumentTranslationError(
                                    f"Translation provider '{selected_provider.name}' failed: {exc}",
                                    status_code=502,
                                ) from exc

                            # Graceful partial-batch or explicit fallback handling
                            fallback_used = True
                            fb_outputs = await offline_fallback.translate_batch(
                                batch_texts, target_lang="en", source_lang=seg_lang
                            )
                            for (p_idx, c_idx, _), fb_txt in zip(slice_items, fb_outputs):
                                chunk_results[(p_idx, c_idx)] = fb_txt
                            extra_warnings.append(
                                {
                                    "code": "PARTIAL_BATCH_FALLBACK" if any_batch_succeeded else "PROVIDER_ERROR_FALLBACK",
                                    "severity": "HIGH",
                                    "token_type": "provider",
                                    "source_tokens": [seg_lang],
                                    "target_tokens": [f"paragraphs={slice_items[0][0]}..{slice_items[-1][0]}"],
                                    "detail": f"Provider batch failed ({exc}); preserved deterministic fallback output for review",
                                }
                            )

                for pos, _, chunks in pending_jobs:
                    unit = units[pos]
                    rejoined = " ".join(
                        chunk_results[(pos, c_idx)].strip() for c_idx in range(len(chunks))
                    ).strip()
                    if unit.prefix and not rejoined.startswith(unit.prefix.strip()):
                        rejoined = f"{unit.prefix}{rejoined}"
                    unit_outputs[pos] = rejoined

            for pos, unit in enumerate(units):
                translated_units.append((unit, unit_outputs[pos], unit_langs.get(pos, effective_lang)))

        normalized_text = "\n\n".join(
            out.strip() for _, out, _ in translated_units if out.strip()
        ).strip()

        if not normalized_text:
            raise DocumentTranslationError("Translation produced empty output")

        parity_warnings = validate_translation_parity(
            source_text,
            normalized_text,
            bypass_used=bypass_used,
        )
        all_warnings = [*extra_warnings, *parity_warnings]

        final_provider_label = (
            f"{active_provider_label}+fallback"
            if (fallback_used and active_provider_label != "deterministic_local")
            else active_provider_label
        )
        final_status = (
            "REVIEW_REQUIRED" if warnings_require_review(all_warnings) else "PROCESSED"
        )
        norm_page_map = _build_normalized_page_map(
            extracted.page_map_json, translated_units, normalized_text
        )
        now = _utcnow()

        norm_row = await _find_content_row(
            db, source_document_id, "NORMALIZED", language="en"
        )
        if norm_row is None:
            norm_row = SchemeSourceContent(
                source_document_id=source_document_id,
                content_type="NORMALIZED",
                raw_content=normalized_text,
                language="en",
                processing_status=final_status,
                extraction_version=TRANSLATION_PIPELINE_VERSION,
                page_map_json=norm_page_map,
                source_content_id=extracted.content_id,
                source_text_hash=expected_hash,
                translation_provider=final_provider_label[:50],
                translation_model=active_model_label[:120],
                translation_warnings=all_warnings,
                normalized_at=now,
                retrieved_at=doc.retrieved_at or now,
            )
            db.add(norm_row)
        else:
            norm_row.raw_content = normalized_text
            norm_row.processing_status = final_status
            norm_row.extraction_version = TRANSLATION_PIPELINE_VERSION
            norm_row.page_map_json = norm_page_map
            norm_row.source_content_id = extracted.content_id
            norm_row.source_text_hash = expected_hash
            norm_row.translation_provider = final_provider_label[:50]
            norm_row.translation_model = active_model_label[:120]
            norm_row.translation_warnings = all_warnings
            norm_row.normalized_at = now
            norm_row.retrieved_at = doc.retrieved_at or now

        doc.detected_language = detection.detected_language
        doc.language_confidence = detection.confidence
        if not doc.language_overridden:
            doc.language_detection_method = detection.detection_method
            if doc.language != effective_lang:
                doc.language = effective_lang
                await _sync_source_text_language_if_safe(db, doc, effective_lang)

        doc.translation_status = final_status
        doc.translation_error = None

        if commit_state_transitions:
            await db.commit()
            await db.refresh(doc)
            await db.refresh(norm_row)
        else:
            await db.flush()

        return TranslationRunResult(
            document=doc,
            content=norm_row,
            detection=detection,
            reused=False,
            warnings=all_warnings,
        )
    except asyncio.CancelledError:
        recovery_msg = "Translation cancelled or interrupted; safe to retry"
        if commit_state_transitions:
            try:
                await asyncio.shield(db.rollback())
            except Exception:
                pass
            await asyncio.shield(
                _mark_translation_failed_isolated(source_document_id, recovery_msg)
            )
        else:
            doc.translation_status = "FAILED"
            doc.translation_error = recovery_msg
            await db.flush()
        raise
    except Exception as exc:
        err_msg = (
            exc.detail if isinstance(exc, DocumentLanguageError) else str(exc)
        )[:2000]
        if commit_state_transitions:
            await db.rollback()
            doc_reload = await db.get(SchemeSourceDocument, source_document_id)
            if doc_reload is not None:
                doc_reload.translation_status = "FAILED"
                doc_reload.translation_error = err_msg
                await db.commit()
        else:
            doc.translation_status = "FAILED"
            doc.translation_error = err_msg
            await db.flush()
        if isinstance(exc, DocumentLanguageError):
            raise
        raise DocumentTranslationError(f"Translation failed: {exc}") from exc


async def get_snapshot_translation_view(
    db: AsyncSession,
    source_document_id: uuid.UUID,
) -> dict[str, Any]:
    """Return original RAW/EXTRACTED_TEXT alongside English NORMALIZED & metadata."""
    doc = await db.get(SchemeSourceDocument, source_document_id)
    if doc is None:
        raise DocumentLanguageError("Snapshot not found", status_code=404)

    raw_row = await _find_content_row(db, source_document_id, "RAW")
    extracted_row = await _find_content_row(db, source_document_id, "EXTRACTED_TEXT")
    normalized_row = await _find_content_row(
        db, source_document_id, "NORMALIZED", language="en"
    )

    return {
        "source_document_id": doc.source_document_id,
        "document_name": doc.document_name,
        "language": doc.language,
        "detected_language": doc.detected_language,
        "language_detection_method": doc.language_detection_method,
        "language_confidence": doc.language_confidence,
        "language_overridden": bool(doc.language_overridden),
        "translation_status": doc.translation_status,
        "translation_error": doc.translation_error,
        "raw_text": raw_row.raw_content if raw_row else None,
        "extracted_text": extracted_row.raw_content if extracted_row else None,
        "extracted_content_id": extracted_row.content_id if extracted_row else None,
        "normalized_text": normalized_row.raw_content if normalized_row else None,
        "normalized_content_id": normalized_row.content_id if normalized_row else None,
        "source_content_id": normalized_row.source_content_id if normalized_row else None,
        "source_text_hash": normalized_row.source_text_hash if normalized_row else None,
        "translation_provider": normalized_row.translation_provider if normalized_row else None,
        "translation_model": normalized_row.translation_model if normalized_row else None,
        "translation_warnings": list(normalized_row.translation_warnings or [])
        if normalized_row
        else [],
        "normalized_at": normalized_row.normalized_at if normalized_row else None,
        "extraction_version": normalized_row.extraction_version if normalized_row else None,
        "page_map_json": normalized_row.page_map_json if normalized_row else None,
    }
