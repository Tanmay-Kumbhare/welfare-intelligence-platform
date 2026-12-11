import base64
import hashlib
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.crypto import (
    decrypt_file_bytes,
    encrypt_file_bytes,
    is_encrypted_blob,
    mask_aadhaar_in_text,
)
from app.cache import invalidate_recommendations_for_citizen
from app.config import get_settings
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.utils.async_offload import run_io_bound

SUPPORTED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}

_COMMON_OPTIONAL_DOCS = [
    {"type": "PAN_CARD", "name": "PAN Card", "required": False},
    {"type": "VOTER_ID", "name": "Voter ID (EPIC Card)", "required": False},
    {"type": "DOMICILE_CERTIFICATE", "name": "Domicile Certificate", "required": False},
    {"type": "INCOME_CERTIFICATE", "name": "Income Certificate", "required": False},
    {"type": "BPL_CARD", "name": "BPL Card", "required": False},
    {"type": "RATION_CARD", "name": "Ration Card", "required": False},
    {"type": "CASTE_CERTIFICATE", "name": "Caste Certificate", "required": False},
    {"type": "CASTE_VALIDITY", "name": "Caste Validity Certificate", "required": False},
    {"type": "DISABILITY_CERTIFICATE", "name": "Disability / UDID Certificate", "required": False},
    {"type": "AGE_PROOF", "name": "Age / Birth Proof", "required": False},
    {"type": "BANK_PROOF", "name": "Bank Passbook / Account Proof", "required": False},
    {"type": "LAND_RECORD", "name": "Land Ownership / 7-12 Record", "required": False},
    {"type": "UDYAM_REGISTRATION", "name": "Business / Udyam Registration", "required": False},
    {"type": "PHOTOGRAPH", "name": "Passport-Size Photograph", "required": False},
]


def _with_common_docs(primary: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Append any missing supporting/scheme documents once without duplicating types."""
    seen = {item["type"] for item in primary}
    combined = [dict(item) for item in primary]
    for extra in _COMMON_OPTIONAL_DOCS:
        if extra["type"] not in seen:
            combined.append(dict(extra))
            seen.add(extra["type"])
    return combined


DOMAIN_DOCUMENTS = {
    "STUDENT": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address/Domicile Proof", "required": True},
        {"type": "10TH_MARKSHEET", "name": "10th Marksheet", "required": True},
        {"type": "12TH_MARKSHEET", "name": "12th Marksheet", "required": True},
        {"type": "COLLEGE_BONAFIDE", "name": "College Bonafide", "required": True},
        {"type": "PREVIOUS_MARKSHEET", "name": "Previous Semester/Year Marksheet", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income Certificate", "required": False},
        {"type": "CASTE_CERTIFICATE", "name": "Caste Certificate", "required": False},
        {"type": "CASTE_VALIDITY", "name": "Caste Validity", "required": False},
        {"type": "BANK_PROOF", "name": "Bank/Account Proof", "required": False},
    ]),
    "FARMER": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address/Domicile Proof", "required": False},
        {"type": "LAND_RECORD", "name": "Land Ownership/Land Record", "required": True},
        {"type": "FARMER_DOCUMENT", "name": "Relevant Farmer/Land Documents", "required": True},
        {"type": "BANK_PROOF", "name": "Bank/Account Proof", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income Document", "required": False},
    ]),
    "PWD": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address/Domicile Proof", "required": True},
        {"type": "DISABILITY_CERTIFICATE", "name": "Disability Certificate", "required": True},
        {"type": "BANK_PROOF", "name": "Bank/Account Proof", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income/Category Document", "required": False},
    ]),
    "SENIOR_CITIZEN": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "AGE_PROOF", "name": "Age/Date-of-Birth Proof", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address/Domicile Proof", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income/BPL Document", "required": False},
        {"type": "BANK_PROOF", "name": "Bank/Account Proof", "required": False},
    ]),
    "BUSINESS": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address Proof", "required": True},
        {"type": "UDYAM_REGISTRATION", "name": "Business Registration/Udyam", "required": False},
        {"type": "BANK_PROOF", "name": "Bank/Account Proof", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income/Business-related Documents", "required": False},
    ]),
    "DEFAULT": _with_common_docs([
        {"type": "IDENTITY_PROOF", "name": "Identity Proof (Aadhaar / ID)", "required": True},
        {"type": "ADDRESS_PROOF", "name": "Address Proof", "required": True},
        {"type": "INCOME_CERTIFICATE", "name": "Income Certificate", "required": False},
        {"type": "CASTE_CERTIFICATE", "name": "Category Document", "required": False},
    ]),
}


def decode_and_validate_file(
    filename: str,
    content_base64: str,
    max_size_bytes: int,
) -> tuple[bytes, str, str]:
    """
    Safely decode Base64 content and validate file extension, size, and magic bytes.

    Returns:
        tuple of (file_bytes, normalized_extension, sha256_hash)
    Raises:
        ValueError: if input is malformed, unsupported, mismatched, or oversized.
    """
    if not filename or not isinstance(filename, str):
        raise ValueError("Filename is required.")

    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file extension '{ext}'. Only PDF, JPEG, JPG, and PNG files are allowed."
        )

    if content_base64 is None or not isinstance(content_base64, str):
        raise ValueError("File content is required.")

    cleaned_base64 = content_base64.strip()
    if not cleaned_base64:
        raise ValueError("File is empty.")
    if "," in cleaned_base64:
        cleaned_base64 = cleaned_base64.split(",", 1)[1].strip()

    try:
        file_bytes = base64.b64decode(cleaned_base64, validate=True)
    except Exception as exc:
        raise ValueError("Malformed or invalid Base64 file content.") from exc

    actual_size = len(file_bytes)
    if actual_size == 0:
        raise ValueError("File is empty.")

    if actual_size > max_size_bytes:
        raise ValueError(
            f"File size ({actual_size} bytes) exceeds the maximum allowed limit of {max_size_bytes} bytes."
        )

    # Magic bytes check
    if file_bytes.startswith(b"%PDF-"):
        detected_ext = ".pdf"
    elif file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_ext = ".png"
    elif file_bytes.startswith(b"\xff\xd8\xff"):
        detected_ext = ".jpg"  # Covers .jpg and .jpeg
    else:
        raise ValueError(
            "Unsupported or malformed file signature. Uploaded file does not match a valid PDF, JPEG, or PNG signature."
        )

    ext_norm = ".jpg" if ext == ".jpeg" else ext
    if detected_ext != ext_norm:
        raise ValueError(
            f"File signature ({detected_ext.lstrip('.')}) does not match file extension '{ext}'."
        )

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    return file_bytes, ext, file_hash


def sanitize_filename(filename: str | None) -> str:
    """Sanitize original filename for Content-Disposition header."""
    if not filename:
        return "document"
    base = os.path.basename(filename).strip()
    cleaned = re.sub(r'[\r\n\t"\'\\/]+', "_", base)
    return cleaned or "document"


def resolve_safe_storage_path(base_dir: Path, relative_path: str) -> Path:
    """Ensure relative path is a safe relative path and stays inside base_dir."""
    if not relative_path or not isinstance(relative_path, str):
        raise ValueError("Invalid storage path: empty path.")
    if "\x00" in relative_path or "\\" in relative_path or relative_path.startswith("/"):
        raise ValueError("Invalid storage path: path traversal detected.")
    if ".." in relative_path.split("/"):
        raise ValueError("Invalid storage path: path traversal detected.")
    resolved_base = base_dir.resolve()
    resolved_target = (resolved_base / relative_path).resolve()
    try:
        if not resolved_target.is_relative_to(resolved_base):
            raise ValueError("Invalid storage path: path traversal detected.")
    except AttributeError:
        if not str(resolved_target).startswith(str(resolved_base)):
            raise ValueError("Invalid storage path: path traversal detected.")
    return resolved_target


def write_physical_file(
    base_dir: Path,
    relative_path: str,
    data: bytes,
    *,
    aad: bytes | None = None,
    encrypt: bool = True,
) -> Path:
    """Safely encrypt (AES-256-GCM) and write bytes to disk under the base storage directory."""
    target_path = resolve_safe_storage_path(base_dir, relative_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    payload = encrypt_file_bytes(data, aad=aad) if encrypt else data
    target_path.write_bytes(payload)
    return target_path


def delete_physical_file(base_dir: Path, relative_path: str | None) -> bool:
    """Safely delete file from disk. Ignores missing files gracefully."""
    if not relative_path:
        return False
    try:
        target_path = resolve_safe_storage_path(base_dir, relative_path)
        if target_path.is_file():
            target_path.unlink(missing_ok=True)
            parent = target_path.parent
            if parent != base_dir and parent.is_dir() and not any(parent.iterdir()):
                try:
                    parent.rmdir()
                except OSError:
                    pass
            return True
    except Exception:
        pass
    return False


class DocumentClassifier:
    @staticmethod
    def classify_document(filename: str, content_base64: str) -> str:
        snippet = ""
        try:
            cleaned = content_base64.strip()
            if "," in cleaned:
                cleaned = cleaned.split(",", 1)[1].strip()
            decoded = base64.b64decode(cleaned)
            snippet = decoded[:1000].decode("utf-8", errors="ignore").lower()
        except Exception:
            pass

        text_to_search = (filename + " " + snippet).lower()

        import re
        if "10th" in text_to_search or "secondary" in text_to_search or "ssc" in text_to_search:
            return "10TH_MARKSHEET"
        if "12th" in text_to_search or "hsc" in text_to_search or "higher secondary" in text_to_search:
            return "12TH_MARKSHEET"
        if "bonafide" in text_to_search or "college" in text_to_search:
            return "COLLEGE_BONAFIDE"
        if "income" in text_to_search:
            return "INCOME_CERTIFICATE"
        if "caste" in text_to_search:
            if "validity" in text_to_search:
                return "CASTE_VALIDITY"
            return "CASTE_CERTIFICATE"
        if "domicile" in text_to_search:
            return "DOMICILE_CERTIFICATE"
        if "address" in text_to_search:
            return "ADDRESS_PROOF"
        if "aadhaar" in text_to_search or "aadhar" in text_to_search or "adhar" in text_to_search:
            return "AADHAAR"
        if "voter" in text_to_search or "epic" in text_to_search:
            return "VOTER_ID"
        if re.search(r'\bpan\b', text_to_search):
            return "PAN_CARD"
        if "identity" in text_to_search:
            return "IDENTITY_PROOF"
        if "disability" in text_to_search or "handicap" in text_to_search or "udid" in text_to_search or re.search(r'\bpwd\b', text_to_search):
            return "DISABILITY_CERTIFICATE"
        if "land" in text_to_search or "7/12" in text_to_search or "satbara" in text_to_search or "khatauni" in text_to_search:
            return "LAND_RECORD"
        if "passbook" in text_to_search:
            return "BANK_PASSBOOK"
        if "bank" in text_to_search or "cheque" in text_to_search or "ifsc" in text_to_search:
            return "BANK_PROOF"
        if "bpl" in text_to_search:
            return "BPL_CARD"
        if "ration" in text_to_search:
            return "RATION_CARD"
        if "udyam" in text_to_search or "msme" in text_to_search or "business" in text_to_search:
            return "UDYAM_REGISTRATION"
        if "photo" in text_to_search:
            return "PHOTOGRAPH"
        if re.search(r'\bage\b', text_to_search) or "birth" in text_to_search or re.search(r'\bdob\b', text_to_search):
            return "AGE_PROOF"
        if "farmer" in text_to_search:
            return "FARMER_DOCUMENT"
        if "previous" in text_to_search or "semester" in text_to_search:
            return "PREVIOUS_MARKSHEET"
        if "marksheet" in text_to_search:
            return "MARKSHEET"

        return "UNKNOWN"

    @staticmethod
    def validate_type(detected_type: str, requirement_type: str) -> tuple[str, str | None]:
        domain_satisfaction = {
            "IDENTITY_PROOF": {"IDENTITY_PROOF", "AADHAAR", "PAN_CARD", "VOTER_ID"},
            "BANK_PROOF": {"BANK_PROOF", "BANK_PASSBOOK"},
            "ADDRESS_PROOF": {"ADDRESS_PROOF", "DOMICILE_CERTIFICATE", "AADHAAR", "RATION_CARD"},
            "LAND_RECORD": {"LAND_RECORD", "FARMER_DOCUMENT"},
            "CASTE_CERTIFICATE": {"CASTE_CERTIFICATE", "CASTE_VALIDITY"},
            "AGE_PROOF": {"AGE_PROOF", "10TH_MARKSHEET", "AADHAAR", "PAN_CARD"},
            "BPL_CARD": {"BPL_CARD", "RATION_CARD"},
            "10TH_MARKSHEET": {"10TH_MARKSHEET", "MARKSHEET"},
            "12TH_MARKSHEET": {"12TH_MARKSHEET", "MARKSHEET"},
            "PREVIOUS_MARKSHEET": {"PREVIOUS_MARKSHEET", "MARKSHEET"},
        }

        if detected_type == requirement_type or detected_type in domain_satisfaction.get(requirement_type, set()):
            return "VALID", f"Document verified as the required {requirement_type.replace('_', ' ').title()}."

        if detected_type == "UNKNOWN":
            return "REVIEW_REQUIRED", "Document type could not be determined. Please upload a clearer or supported document."

        return "INVALID", f"Incorrect document. Required: {requirement_type.replace('_', ' ').title()}. Detected: {detected_type.replace('_', ' ').title()}. Please upload the correct document."

    @staticmethod
    def check_profile_consistency(citizen: CitizenMaster, document: CitizenDocument) -> str:
        return "NOT_AVAILABLE"


def is_document_compatible(doc: CitizenDocument, scheme_doc_type: str) -> bool:
    """
    Determines whether a CitizenDocument genuinely satisfies a scheme's required document type.
    """
    if not doc or not scheme_doc_type:
        return False

    req_target = scheme_doc_type.strip().upper()
    doc_req = (getattr(doc, "requirement_type", "") or "").strip().upper()
    doc_det = (getattr(doc, "detected_type", "") or "").strip().upper()
    filename = (getattr(doc, "original_filename", "") or "").strip().lower()

    if req_target in (doc_req, doc_det):
        return True

    if req_target == "AADHAAR":
        if doc_det == "AADHAAR":
            return True
        if doc_req in ("IDENTITY_PROOF", "AADHAAR") and "aadhaar" in filename:
            return True
        return False

    if req_target == "VOTER_ID":
        if doc_det == "VOTER_ID":
            return True
        if doc_req in ("IDENTITY_PROOF", "VOTER_ID") and "voter" in filename:
            return True
        return False

    if req_target == "PHOTOGRAPH":
        if doc_det == "PHOTOGRAPH":
            return True
        if doc_req == "PHOTOGRAPH" or "photo" in filename:
            return True
        return False

    if req_target == "BANK_PASSBOOK":
        if doc_det in ("BANK_PASSBOOK", "BANK_PROOF") or doc_req in ("BANK_PASSBOOK", "BANK_PROOF"):
            return True
        if "passbook" in filename or "bank" in filename:
            return True
        return False

    if req_target == "MARKSHEET":
        marksheet_types = {"MARKSHEET", "10TH_MARKSHEET", "12TH_MARKSHEET", "PREVIOUS_MARKSHEET"}
        if doc_req in marksheet_types or doc_det in marksheet_types:
            return True
        if "marksheet" in filename:
            return True
        return False

    if req_target == "DOMICILE_CERTIFICATE":
        if doc_det in ("DOMICILE_CERTIFICATE", "ADDRESS_PROOF") or doc_req in ("DOMICILE_CERTIFICATE", "ADDRESS_PROOF"):
            return True
        if "domicile" in filename or "address" in filename:
            return True
        return False

    if req_target == "CASTE_CERTIFICATE":
        if doc_req in ("CASTE_CERTIFICATE", "CASTE_VALIDITY") or doc_det in ("CASTE_CERTIFICATE", "CASTE_VALIDITY"):
            return True
        if "caste" in filename:
            return True
        return False

    if req_target == "LAND_RECORD":
        if doc_req in ("LAND_RECORD", "FARMER_DOCUMENT") or doc_det in ("LAND_RECORD", "FARMER_DOCUMENT"):
            return True
        if "land" in filename or "7/12" in filename:
            return True
        return False

    if req_target == "BPL_CARD":
        if doc_req == "BPL_CARD" or doc_det == "BPL_CARD" or "bpl" in filename:
            return True
        return False

    if req_target == "RATION_CARD":
        if doc_req == "RATION_CARD" or doc_det == "RATION_CARD" or "ration" in filename:
            return True
        return False

    if req_target == "INCOME_CERTIFICATE":
        if doc_req == "INCOME_CERTIFICATE" or doc_det == "INCOME_CERTIFICATE" or "income" in filename:
            return True
        return False

    if req_target == "DISABILITY_CERTIFICATE":
        if doc_req == "DISABILITY_CERTIFICATE" or doc_det == "DISABILITY_CERTIFICATE" or "disability" in filename or "handicap" in filename:
            return True
        return False

    return False


def find_matching_citizen_document(
    scheme_doc_type: str,
    citizen_docs: Sequence[CitizenDocument],
) -> CitizenDocument | None:
    if not citizen_docs or not scheme_doc_type:
        return None

    compatible_docs = [
        doc for doc in citizen_docs
        if is_document_compatible(doc, scheme_doc_type)
    ]
    if not compatible_docs:
        return None

    for doc in compatible_docs:
        if getattr(doc, "validation_status", None) == "VALID":
            return doc

    return compatible_docs[0]


def _prepare_upload_artifact(
    filename: str,
    content_base64: str,
    max_size_bytes: int,
    requirement_type: str,
) -> tuple[bytes, str, str, str, str, str]:
    """Decode base64, validate magic bytes/size, classify, and validate type off-loop."""
    file_bytes, ext, file_hash = decode_and_validate_file(
        filename=filename,
        content_base64=content_base64,
        max_size_bytes=max_size_bytes,
    )
    detected = DocumentClassifier.classify_document(filename, content_base64)
    status, message = DocumentClassifier.validate_type(detected, requirement_type)
    return file_bytes, ext, file_hash, detected, status, message


class DocumentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_requirements_for_citizen(self, citizen: CitizenMaster) -> Dict[str, List[Dict[str, Any]]]:
        profile_types = citizen.profile_types or []
        groups: Dict[str, List[Dict[str, Any]]] = {}

        if not profile_types:
            c_type = (getattr(citizen, "citizen_type", None) or "").upper()
            if c_type == "FARMER":
                groups["FARMER"] = DOMAIN_DOCUMENTS["FARMER"]
            elif c_type == "STUDENT":
                groups["STUDENT"] = DOMAIN_DOCUMENTS["STUDENT"]
            elif c_type in ("SENIOR", "SENIOR_CITIZEN"):
                groups["SENIOR_CITIZEN"] = DOMAIN_DOCUMENTS["SENIOR_CITIZEN"]
            elif c_type == "PWD":
                groups["PWD"] = DOMAIN_DOCUMENTS["PWD"]
            elif c_type == "BUSINESS":
                groups["BUSINESS"] = DOMAIN_DOCUMENTS["BUSINESS"]
            else:
                groups["GENERAL"] = DOMAIN_DOCUMENTS["DEFAULT"]
        else:
            for pt in profile_types:
                pt_upper = pt.upper()
                if pt_upper in DOMAIN_DOCUMENTS:
                    groups[pt_upper] = DOMAIN_DOCUMENTS[pt_upper]
                elif pt_upper == "SENIOR":
                    groups["SENIOR_CITIZEN"] = DOMAIN_DOCUMENTS["SENIOR_CITIZEN"]
                elif "EMPLOYEE" in pt_upper or "HOMEMAKER" in pt_upper or "OTHER" in pt_upper:
                    if "GENERAL" not in groups:
                        groups["GENERAL"] = DOMAIN_DOCUMENTS["DEFAULT"]

            if not groups:
                c_type = (getattr(citizen, "citizen_type", None) or "").upper()
                if c_type == "FARMER":
                    groups["FARMER"] = DOMAIN_DOCUMENTS["FARMER"]
                elif c_type == "STUDENT":
                    groups["STUDENT"] = DOMAIN_DOCUMENTS["STUDENT"]
                elif c_type in ("SENIOR", "SENIOR_CITIZEN"):
                    groups["SENIOR_CITIZEN"] = DOMAIN_DOCUMENTS["SENIOR_CITIZEN"]
                elif c_type == "PWD":
                    groups["PWD"] = DOMAIN_DOCUMENTS["PWD"]
                elif c_type == "BUSINESS":
                    groups["BUSINESS"] = DOMAIN_DOCUMENTS["BUSINESS"]
                else:
                    groups["GENERAL"] = DOMAIN_DOCUMENTS["DEFAULT"]

        existing_docs = await self.get_citizen_documents(citizen.citizen_id)
        docs_by_req = {doc.requirement_type: doc for doc in existing_docs}

        decorated_groups = {}
        for group_name, reqs in groups.items():
            decorated_reqs = []
            for req in reqs:
                doc = docs_by_req.get(req["type"])
                req_copy = req.copy()
                req_copy["document"] = None
                if doc:
                    req_copy["document"] = {
                        "document_id": str(doc.document_id),
                        "original_filename": doc.original_filename,
                        "validation_status": doc.validation_status,
                        "validation_message": doc.validation_message,
                        "detected_type": doc.detected_type,
                        "storage_path": doc.storage_path,
                        "file_hash": doc.file_hash,
                        "ocr_status": getattr(doc, "ocr_status", "NOT_PROCESSED"),
                        "ocr_error": getattr(doc, "ocr_error", None),
                        "ocr_processed_at": (
                            doc.ocr_processed_at.isoformat()
                            if getattr(doc, "ocr_processed_at", None)
                            else None
                        ),
                        "extraction_status": getattr(doc, "extraction_status", "NOT_PROCESSED"),
                        "extracted_at": (
                            doc.extracted_at.isoformat()
                            if getattr(doc, "extracted_at", None)
                            else None
                        ),
                        "comparison_status": getattr(doc, "comparison_status", "NOT_PROCESSED"),
                        "compared_at": (
                            doc.compared_at.isoformat()
                            if getattr(doc, "compared_at", None)
                            else None
                        ),
                        "profile_consistency": DocumentClassifier.check_profile_consistency(citizen, doc),
                    }
                decorated_reqs.append(req_copy)
            decorated_groups[group_name] = decorated_reqs

        return decorated_groups

    async def get_citizen_documents(self, citizen_id: uuid.UUID) -> List[CitizenDocument]:
        result = await self.db.execute(
            select(CitizenDocument).where(CitizenDocument.citizen_id == citizen_id)
        )
        return list(result.scalars().all())

    async def upload_document(
        self,
        citizen_id: uuid.UUID,
        requirement_type: str,
        filename: str,
        content_type: str,
        content_base64: str,
    ) -> CitizenDocument:
        """
        Securely upload and store a citizen document.

        1. Safely decodes Base64.
        2. Validates actual file size against MAX_DOCUMENT_FILE_SIZE_BYTES.
        3. Validates file extension and magic byte signatures (PDF, JPG, JPEG, PNG).
        4. Calculates SHA-256 hash.
        5. Generates UUID-based filename and saves original bytes to private storage.
        6. Persists storage_path and file_hash in tbl_citizen_document.
        7. Safely replaces any old physical files only after database commit succeeds.
        """
        settings = get_settings()
        file_bytes, ext, file_hash, detected, status, message = await run_io_bound(
            _prepare_upload_artifact,
            filename,
            content_base64,
            settings.MAX_DOCUMENT_FILE_SIZE_BYTES,
            requirement_type,
        )

        base_dir = Path(settings.DOCUMENT_STORAGE_DIR).resolve()
        storage_filename = f"{uuid.uuid4()}{ext.lower()}"
        relative_storage_path = f"{citizen_id}/{storage_filename}"

        # 1. Encrypt with AES-256-GCM bound to citizen AAD and write to disk (off event loop)
        aad = f"citizen:{citizen_id}".encode("utf-8")
        await run_io_bound(
            write_physical_file,
            base_dir,
            relative_storage_path,
            file_bytes,
            aad=aad,
            encrypt=True,
        )

        # 2. Query existing document(s) for replacement
        existing = await self.db.execute(
            select(CitizenDocument).where(
                CitizenDocument.citizen_id == citizen_id,
                CitizenDocument.requirement_type == requirement_type,
            )
        )
        existing_docs = list(existing.scalars().all())
        old_storage_paths = [doc.storage_path for doc in existing_docs if doc.storage_path]

        for existing_doc in existing_docs:
            await self.db.delete(existing_doc)

        new_doc = CitizenDocument(
            citizen_id=citizen_id,
            requirement_type=requirement_type,
            original_filename=filename,
            content_type=content_type,
            file_size=len(file_bytes),
            detected_type=detected,
            validation_status=status,
            validation_message=message,
            storage_path=relative_storage_path,
            file_hash=file_hash,
        )
        self.db.add(new_doc)

        try:
            await self.db.commit()
            await self.db.refresh(new_doc)
        except Exception:
            await self.db.rollback()
            # Clean up the newly written file if database commit fails
            await run_io_bound(delete_physical_file, base_dir, relative_storage_path)
            raise

        # 3. Clean up old physical file(s) and invalidate recommendations cache only after successful DB commit
        for old_path in old_storage_paths:
            await run_io_bound(delete_physical_file, base_dir, old_path)
        await invalidate_recommendations_for_citizen(citizen_id)

        return new_doc

    async def delete_document(self, citizen_id: uuid.UUID, document_id: uuid.UUID) -> bool:
        """
        Safely delete a citizen document and its physical storage file.
        """
        result = await self.db.execute(
            select(CitizenDocument).where(
                CitizenDocument.citizen_id == citizen_id,
                CitizenDocument.document_id == document_id,
            )
        )
        doc = result.scalars().first()
        if not doc:
            return False

        old_storage_path = doc.storage_path
        await self.db.delete(doc)
        await self.db.commit()

        # Remove physical file and invalidate recommendations cache only after database commit succeeds
        if old_storage_path:
            settings = get_settings()
            base_dir = Path(settings.DOCUMENT_STORAGE_DIR).resolve()
            await run_io_bound(delete_physical_file, base_dir, old_storage_path)
        await invalidate_recommendations_for_citizen(citizen_id)

        return True

    async def get_document(
        self,
        document_id: uuid.UUID,
        citizen_id: uuid.UUID | None = None,
    ) -> CitizenDocument | None:
        """Fetch a citizen document by its document_id, optionally filtered by citizen_id."""
        stmt = select(CitizenDocument).where(CitizenDocument.document_id == document_id)
        if citizen_id is not None:
            stmt = stmt.where(CitizenDocument.citizen_id == citizen_id)
        result = await self.db.execute(stmt)
        return result.scalars().first()

    def resolve_document_file(
        self,
        document: CitizenDocument,
    ) -> tuple[Path, str, str]:
        """
        Resolves the physical file for a document.

        Returns:
            tuple of (absolute_file_path, content_type, safe_original_filename)
        Raises:
            ValueError: if storage path is missing or invalid / traversal detected.
            FileNotFoundError: if the physical file does not exist on disk.
        """
        if not document.storage_path:
            raise ValueError("Document has no physical storage path recorded.")

        settings = get_settings()
        base_dir = Path(settings.DOCUMENT_STORAGE_DIR).resolve()
        file_path = resolve_safe_storage_path(base_dir, document.storage_path)

        if not file_path.is_file():
            raise FileNotFoundError("Physical document file does not exist on disk.")

        # Determine safe MIME type
        content_type = document.content_type
        ext = file_path.suffix.lower()
        mime_map = {
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }
        if not content_type or content_type == "application/octet-stream":
            content_type = mime_map.get(ext, "application/octet-stream")

        safe_filename = sanitize_filename(document.original_filename)

        return file_path, content_type, safe_filename

    def read_document_bytes(
        self,
        document: CitizenDocument,
    ) -> tuple[bytes, str, str]:
        """
        Resolve and decrypt a citizen document's physical file in memory.
        Verifies AES-256-GCM integrity (with citizen AAD) and stored SHA-256 hash.
        """
        file_path, content_type, safe_filename = self.resolve_document_file(document)
        raw_bytes = file_path.read_bytes()

        if is_encrypted_blob(raw_bytes):
            aad = f"citizen:{document.citizen_id}".encode("utf-8")
            plain_bytes = decrypt_file_bytes(raw_bytes, aad=aad)
        else:
            plain_bytes = raw_bytes

        expected_hash = getattr(document, "file_hash", None)
        if expected_hash and isinstance(expected_hash, str) and len(expected_hash) == 64:
            actual_hash = hashlib.sha256(plain_bytes).hexdigest()
            if actual_hash != expected_hash:
                raise ValueError("Document integrity check failed: file hash mismatch.")

        return plain_bytes, content_type, safe_filename
