"""
Application cryptography, authenticated encryption (AES-256-GCM),
UIDAI-compliant Aadhaar masking, and LLM PII redaction utilities.

Key material:
  - DOCUMENT_ENCRYPTION_KEY: 256-bit key for uploaded citizen document files
  - DATA_ENCRYPTION_KEY:     256-bit key for sensitive DB fields & Redis cache

In APP_ENV=production, missing encryption/auth secrets fail fast instead of
using weak defaults. In development/test, ephemeral/deterministic non-production
HKDF derivations allow local runs and isolated unit tests to operate safely.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeDecorator

from app.config import get_settings

logger = logging.getLogger(__name__)

# Binary file envelope header: 6-byte magic + 1-byte version (0x01) + 12-byte nonce
FILE_MAGIC = b"VSETU1"
FILE_VERSION = 1
_NONCE_LEN = 12
_DEFAULT_FILE_AAD = b"vidyasetu:doc:v1"

# Text field ciphertext prefix
FIELD_PREFIX = "enc:v1:"

# Sensitive keys inside CitizenDocument.extracted_data protected at rest
SENSITIVE_EXTRACTED_KEYS: tuple[str, ...] = (
    "document_number",
    "account_number",
    "ifsc_code",
    "micr_code",
    "cif_number",
    "validity_number",
    "udid_number",
    "ration_card_number",
    "certificate_number",
    "roll_number",
)

# Conservative development/test seed only used when APP_ENV != production and no env key is set
_DEV_FALLBACK_SEED = "vidyasetu-nonprod-local-dev-key-material-do-not-use-in-prod"
_RUNTIME_PROD_WARNING_EMITTED = False


def _clean_str_setting(settings: Any, attr: str) -> str:
    val = getattr(settings, attr, None)
    if isinstance(val, str):
        return val.strip()
    return ""


def _is_production(settings: Any) -> bool:
    env_val = _clean_str_setting(settings, "APP_ENV").lower()
    testing_val = getattr(settings, "TESTING", False)
    if testing_val is True or env_val == "test":
        return False
    return env_val in ("production", "prod")


def _derive_256bit_key(raw_secret: str, info: bytes) -> bytes:
    """Normalize a raw base64/hex/passphrase key into a 32-byte AES-256 key."""
    # 1. Exact 64-char hex string -> 32 raw bytes
    if re.fullmatch(r"[0-9a-fA-F]{64}", raw_secret):
        return bytes.fromhex(raw_secret)

    # 2. Exact base64/urlsafe-base64 encoding of 32 bytes
    padded = raw_secret + "=" * ((4 - len(raw_secret) % 4) % 4)
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            raw_bytes = decoder(padded.encode("ascii"))
            if len(raw_bytes) == 32:
                return raw_bytes
        except Exception:
            pass

    # 3. Arbitrary passphrase -> HKDF-SHA256 32-byte key
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"vidyasetu-hkdf-salt-v1",
        info=info,
    )
    return hkdf.derive(raw_secret.encode("utf-8"))


def _resolve_key(purpose: str) -> bytes:
    """Resolve 256-bit key for 'document', 'data', or 'auth'."""
    settings = get_settings()
    if purpose == "document":
        raw = (
            _clean_str_setting(settings, "DOCUMENT_ENCRYPTION_KEY")
            or _clean_str_setting(settings, "DATA_ENCRYPTION_KEY")
            or _clean_str_setting(settings, "AUTH_SECRET_KEY")
        )
        info = b"vidyasetu:aes256gcm:document"
    elif purpose == "data":
        raw = (
            _clean_str_setting(settings, "DATA_ENCRYPTION_KEY")
            or _clean_str_setting(settings, "DOCUMENT_ENCRYPTION_KEY")
            or _clean_str_setting(settings, "AUTH_SECRET_KEY")
        )
        info = b"vidyasetu:aes256gcm:data"
    else:
        raw = (
            _clean_str_setting(settings, "AUTH_SECRET_KEY")
            or _clean_str_setting(settings, "GOOGLE_CLIENT_SECRET")
            or _clean_str_setting(settings, "DIGILOCKER_CLIENT_SECRET")
        )
        info = b"vidyasetu:hmac:auth"

    if not raw:
        if _is_production(settings):
            raise RuntimeError(
                f"Security configuration error: encryption/auth secret for '{purpose}' "
                "must be set in APP_ENV=production."
            )
        global _RUNTIME_PROD_WARNING_EMITTED
        if not _RUNTIME_PROD_WARNING_EMITTED:
            logger.debug(
                "Using non-production derived fallback encryption key. "
                "Set DOCUMENT_ENCRYPTION_KEY, DATA_ENCRYPTION_KEY, and AUTH_SECRET_KEY in backend/.env."
            )
            _RUNTIME_PROD_WARNING_EMITTED = True
        raw = _DEV_FALLBACK_SEED

    return _derive_256bit_key(raw, info)


def get_auth_signing_key() -> bytes:
    """Return 32-byte dedicated signing key for OAuth state HMAC."""
    return _resolve_key("auth")


# ---------------------------------------------------------------------------
# Binary Document Encryption at Rest (AES-256-GCM)
# ---------------------------------------------------------------------------

def is_encrypted_blob(data: bytes | None) -> bool:
    """Return True if data begins with the VidyaSetu encrypted file envelope header."""
    return bool(
        data
        and len(data) > len(FILE_MAGIC) + 1 + _NONCE_LEN + 16
        and data.startswith(FILE_MAGIC)
    )


def encrypt_file_bytes(plaintext: bytes, *, aad: bytes | None = None) -> bytes:
    """
    Encrypt document bytes with AES-256-GCM.
    Format: b'VSETU1' (6B) || version=1 (1B) || nonce (12B) || ciphertext_with_tag
    """
    if plaintext is None:
        raise ValueError("Cannot encrypt None plaintext")
    key = _resolve_key("document")
    nonce = os.urandom(_NONCE_LEN)
    eff_aad = aad if aad is not None else _DEFAULT_FILE_AAD
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, eff_aad)
    return FILE_MAGIC + bytes([FILE_VERSION]) + nonce + ciphertext


def decrypt_file_bytes(blob: bytes, *, aad: bytes | None = None) -> bytes:
    """
    Decrypt a VSETU1 AES-256-GCM encrypted file blob.
    If the blob does not carry the VSETU1 envelope header, it is treated as
    a legacy unencrypted file and returned unchanged for backwards compatibility.
    """
    if not blob.startswith(FILE_MAGIC):
        return blob

    min_len = len(FILE_MAGIC) + 1 + _NONCE_LEN + 16
    if len(blob) < min_len:
        raise ValueError("Corrupted encrypted document envelope")

    version = blob[len(FILE_MAGIC)]
    if version != FILE_VERSION:
        raise ValueError(f"Unsupported encrypted document version: {version}")

    nonce_start = len(FILE_MAGIC) + 1
    nonce_end = nonce_start + _NONCE_LEN
    nonce = blob[nonce_start:nonce_end]
    ciphertext = blob[nonce_end:]
    key = _resolve_key("document")
    eff_aad = aad if aad is not None else _DEFAULT_FILE_AAD
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, eff_aad)
    except InvalidTag as exc:
        raise ValueError("Encrypted document authentication failed (tampered file or wrong key/context)") from exc


# ---------------------------------------------------------------------------
# Field-Level Encryption (AES-256-GCM) & Blind Index (HMAC-SHA256)
# ---------------------------------------------------------------------------

def encrypt_field(value: str | None, *, context: str = "field") -> str | None:
    """Encrypt a string field using AES-256-GCM, prefixed with 'enc:v1:'."""
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    if value.startswith(FIELD_PREFIX):
        return value
    key = _resolve_key("data")
    nonce = os.urandom(_NONCE_LEN)
    aad = f"vidyasetu:field:{context}".encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, value.encode("utf-8"), aad)
    token = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
    return f"{FIELD_PREFIX}{token}"


def decrypt_field(value: str | None, *, context: str = "field") -> str | None:
    """
    Decrypt an 'enc:v1:' encrypted string field.
    Legacy plaintext values without the prefix are returned as-is.
    """
    if value is None or not isinstance(value, str):
        return value
    if not value.startswith(FIELD_PREFIX):
        return value
    b64_part = value[len(FIELD_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(b64_part.encode("ascii"))
    except Exception as exc:
        raise ValueError("Malformed encrypted field payload") from exc
    if len(raw) < _NONCE_LEN + 16:
        raise ValueError("Corrupted encrypted field payload")
    nonce, ct = raw[:_NONCE_LEN], raw[_NONCE_LEN:]
    key = _resolve_key("data")
    aad = f"vidyasetu:field:{context}".encode("utf-8")
    try:
        return AESGCM(key).decrypt(nonce, ct, aad).decode("utf-8")
    except InvalidTag as exc:
        raise ValueError("Field decryption authentication failed") from exc


def compute_blind_index(value: str, *, context: str = "lookup") -> str:
    """Compute a deterministic keyed HMAC-SHA256 digest for encrypted exact-match lookups."""
    normalized = re.sub(r"\s+", "", value.strip()).upper()
    key = _resolve_key("data")
    return hmac.new(key, f"{context}:{normalized}".encode("utf-8"), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# UIDAI Aadhaar Masking & External LLM PII Scrubbing
# ---------------------------------------------------------------------------

# 12-digit spaced/hyphenated Aadhaar (or contiguous 12 digits not part of 13+ digits or labeled VID/A/C/Cust)
_VID_PREFIX_RE = re.compile(r"\b(VID\s*[:\-–]?\s*)(\d[\d\s\-]{14,22})", re.IGNORECASE)
_SPACED_AADHAAR_RE = re.compile(r"(?<!\d)(\d{4})[ \t\-](\d{4})[ \t\-](\d{4})(?!\d)")
_LABELED_CONTIG_AADHAAR_RE = re.compile(
    r"(?i)((?:Aadhaar|Aadhar|UID)\s*(?:No\.?|Number)?\s*[:\-–]?\s*)(\d{8})(\d{4})\b"
)
_STANDALONE_12_DIGIT_RE = re.compile(
    r"(?<!\d)(?<!A/C\s)(?<!Account\s)(?<!Cust\sId\s[:\-])(\d{8})(\d{4})(?!\d)"
)

_PAN_RE = re.compile(r"\b([A-Z]{5}\d{4}[A-Z])\b")
_VOTER_RE = re.compile(r"\b([A-Z]{3}\d{7})\b")
_IFSC_RE = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_BANK_ACC_RE = re.compile(
    r"(?i)(\b(?:Bank\s*)?(?:A/C|Account|Acct)\s*(?:No\.?|Number)?\s*[:\-–]?\s*)(\d{9,18})\b"
)
_INLINE_BANK_ACC_RE = re.compile(r"(?i)\b(\d{9,18})(\s*\([^)]*(?:SAVING|CURRENT|A/C|ACCOUNT)[^)]*\))")


def mask_aadhaar_number(raw: str | None) -> str | None:
    """Format an Aadhaar string strictly in UIDAI masked form 'XXXX XXXX <last4>'."""
    if not raw or not isinstance(raw, str):
        return raw
    digits = re.sub(r"[^\d]", "", raw)
    if len(digits) >= 4:
        return f"XXXX XXXX {digits[-4:]}"
    return raw


def mask_aadhaar_in_text(text: str | None) -> str | None:
    """
    Mask 12-digit unmasked Aadhaar numbers inside OCR/extracted text while
    preserving 16-digit VIDs and bank account numbers.
    """
    if not text or not isinstance(text, str):
        return text

    # Preserve 16-digit VID strings temporarily via placeholders
    vid_tokens: list[str] = []

    def _hold_vid(m: re.Match) -> str:
        vid_tokens.append(m.group(0))
        return f"__VSETU_VID_{len(vid_tokens) - 1}__"

    working = _VID_PREFIX_RE.sub(_hold_vid, text)
    working = _SPACED_AADHAAR_RE.sub(lambda m: f"XXXX XXXX {m.group(3)}", working)
    working = _LABELED_CONTIG_AADHAAR_RE.sub(
        lambda m: f"{m.group(1)}XXXX XXXX {m.group(3)}", working
    )

    # For bare unlabeled 12-digit runs, avoid touching lines clearly showing bank A/C or Cust Id
    masked_lines: list[str] = []
    for line in working.splitlines():
        if re.search(r"(?:A/C|Account|Bank|Passbook|IFSC|MICR|Cust\s*Id|UDID)", line, re.IGNORECASE):
            masked_lines.append(line)
        else:
            masked_lines.append(
                _STANDALONE_12_DIGIT_RE.sub(lambda m: f"XXXX XXXX {m.group(2)}", line)
            )
    result = "\n".join(masked_lines)

    for idx, tok in enumerate(vid_tokens):
        result = result.replace(f"__VSETU_VID_{idx}__", tok)
    return result


def redact_pii_for_llm(text: str | None) -> str:
    """
    Scrub high-risk government IDs and banking credentials before sending any
    document or prompt snippet to third-party LLM APIs (Gemini / Groq).
    Preserves non-identifying eligibility attributes (marks, caste category,
    income amount, district, state, DOB).
    """
    if not text:
        return ""

    scrubbed = mask_aadhaar_in_text(text) or ""
    scrubbed = re.sub(r"\b[Xx*]{4}[\s\-]?[Xx*]{4}[\s\-]?\d{4}\b", "[REDACTED_AADHAAR]", scrubbed)
    scrubbed = _VID_PREFIX_RE.sub(r"\1[REDACTED_VID]", scrubbed)
    scrubbed = _PAN_RE.sub("[REDACTED_PAN]", scrubbed)
    scrubbed = _VOTER_RE.sub("[REDACTED_VOTER_ID]", scrubbed)
    scrubbed = _IFSC_RE.sub("[REDACTED_IFSC]", scrubbed)
    scrubbed = _BANK_ACC_RE.sub(r"\1[REDACTED_ACCOUNT]", scrubbed)
    scrubbed = _INLINE_BANK_ACC_RE.sub(r"[REDACTED_ACCOUNT]\2", scrubbed)
    return scrubbed


# ---------------------------------------------------------------------------
# SQLAlchemy Transparent Column Encryption TypeDecorators
# ---------------------------------------------------------------------------

class EncryptedText(TypeDecorator):
    """Stores UTF-8 text encrypted at rest with AES-256-GCM ('enc:v1:...')."""

    impl = Text
    cache_ok = True

    def __init__(self, context: str = "db_text", *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.context = context

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return encrypt_field(str(value), context=self.context)

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return decrypt_field(value, context=self.context)


def protect_extracted_data(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a copy of extracted_data with Aadhaar masked and sensitive IDs encrypted."""
    if data is None or not isinstance(data, dict):
        return data
    out = dict(data)
    doc_type = str(out.get("document_type") or "").upper()
    raw_doc_num = out.get("document_number")
    if isinstance(raw_doc_num, str) and raw_doc_num.strip():
        digits = re.sub(r"[^\d]", "", raw_doc_num)
        if "AADHAAR" in doc_type or (len(digits) == 12 and raw_doc_num.replace(" ", "").replace("-", "").isdigit()):
            out["document_number"] = mask_aadhaar_number(raw_doc_num)

    for key in SENSITIVE_EXTRACTED_KEYS:
        val = out.get(key)
        if isinstance(val, str) and val and not val.startswith(FIELD_PREFIX):
            out[key] = encrypt_field(val, context=f"extracted:{key}")
    return out


def unprotect_extracted_data(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """Decrypt sensitive identifiers inside CitizenDocument.extracted_data on read."""
    if data is None or not isinstance(data, dict):
        return data
    out = dict(data)
    for key in SENSITIVE_EXTRACTED_KEYS:
        val = out.get(key)
        if isinstance(val, str) and val.startswith(FIELD_PREFIX):
            out[key] = decrypt_field(val, context=f"extracted:{key}")
    return out


class EncryptedSensitiveJSONB(TypeDecorator):
    """JSONB column that masks Aadhaar and encrypts sensitive ID/financial keys at rest."""

    impl = JSONB
    cache_ok = True

    def process_bind_param(self, value: dict[str, Any] | None, dialect: Any) -> dict[str, Any] | None:
        return protect_extracted_data(value)

    def process_result_value(self, value: dict[str, Any] | None, dialect: Any) -> dict[str, Any] | None:
        return unprotect_extracted_data(value)
