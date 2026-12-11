import base64
import hashlib
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.services.document_service import (
    DocumentClassifier,
    DocumentService,
    decode_and_validate_file,
    delete_physical_file,
    resolve_safe_storage_path,
    write_physical_file,
)

# Sample valid binary headers for testing
SAMPLE_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
SAMPLE_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
SAMPLE_JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xdb"


# ---------------------------------------------------------------------------
# 1. Existing DocumentClassifier Tests (Preserved)
# ---------------------------------------------------------------------------

def test_document_classification_10th():
    content = base64.b64encode(b"This is my 10th marksheet.").decode("utf-8")
    assert DocumentClassifier.classify_document("doc.pdf", content) == "10TH_MARKSHEET"


def test_document_classification_12th():
    content = base64.b64encode(b"Here is the 12th marksheet from the board.").decode("utf-8")
    assert DocumentClassifier.classify_document("doc.pdf", content) == "12TH_MARKSHEET"


def test_document_classification_filename_12th():
    assert DocumentClassifier.classify_document("12th_marksheet.pdf", "") == "12TH_MARKSHEET"


def test_document_classification_invalid_10th_for_12th():
    content = base64.b64encode(b"Secondary 10th score").decode("utf-8")
    detected = DocumentClassifier.classify_document("doc.pdf", content)
    status, msg = DocumentClassifier.validate_type(detected, "12TH_MARKSHEET")
    assert status == "INVALID"
    assert "Expected" not in msg
    assert "Incorrect document. Required: 12Th Marksheet. Detected: 10Th Marksheet." in msg


def test_document_classification_invalid_12th_for_10th():
    detected = DocumentClassifier.classify_document("12th_marksheet.pdf", "")
    status, msg = DocumentClassifier.validate_type(detected, "10TH_MARKSHEET")
    assert status == "INVALID"
    assert "Incorrect document. Required: 10Th Marksheet. Detected: 12Th Marksheet." in msg


def test_document_classification_unknown():
    detected = DocumentClassifier.classify_document("unknown.pdf", "")
    status, msg = DocumentClassifier.validate_type(detected, "10TH_MARKSHEET")
    assert status == "REVIEW_REQUIRED"
    assert "Document type could not be determined" in msg


def test_document_classification_valid():
    detected = DocumentClassifier.classify_document("10th_marksheet.pdf", "")
    status, msg = DocumentClassifier.validate_type(detected, "10TH_MARKSHEET")
    assert status == "VALID"
    assert "Document verified as the required 10Th Marksheet." in msg


# ---------------------------------------------------------------------------
# 2. File Validation Unit Tests (Requirements 1-8)
# ---------------------------------------------------------------------------

def test_decode_and_validate_valid_pdf():
    """1. Valid PDF upload passes validation and returns correct sha256."""
    b64 = base64.b64encode(SAMPLE_PDF_BYTES).decode("utf-8")
    data, ext, digest = decode_and_validate_file("aadhaar_card.pdf", b64, 10_000_000)
    assert data == SAMPLE_PDF_BYTES
    assert ext == ".pdf"
    assert digest == hashlib.sha256(SAMPLE_PDF_BYTES).hexdigest()


def test_decode_and_validate_valid_png():
    """2. Valid PNG upload passes validation and returns correct sha256."""
    b64 = base64.b64encode(SAMPLE_PNG_BYTES).decode("utf-8")
    data, ext, digest = decode_and_validate_file("scan.png", b64, 10_000_000)
    assert data == SAMPLE_PNG_BYTES
    assert ext == ".png"
    assert digest == hashlib.sha256(SAMPLE_PNG_BYTES).hexdigest()


def test_decode_and_validate_valid_jpeg():
    """3. Valid JPEG/JPG upload passes validation."""
    b64 = base64.b64encode(SAMPLE_JPG_BYTES).decode("utf-8")
    data, ext, digest = decode_and_validate_file("photo.jpeg", b64, 10_000_000)
    assert data == SAMPLE_JPG_BYTES
    assert ext == ".jpeg"
    assert digest == hashlib.sha256(SAMPLE_JPG_BYTES).hexdigest()

    # Also test .jpg extension
    data2, ext2, digest2 = decode_and_validate_file("photo.jpg", b64, 10_000_000)
    assert ext2 == ".jpg"
    assert digest2 == digest


def test_decode_and_validate_invalid_extension():
    """4. Unsupported file extension is rejected."""
    b64 = base64.b64encode(SAMPLE_PDF_BYTES).decode("utf-8")
    with pytest.raises(ValueError, match="Unsupported file extension"):
        decode_and_validate_file("script.sh", b64, 10_000_000)

    with pytest.raises(ValueError, match="Unsupported file extension"):
        decode_and_validate_file("archive.zip", b64, 10_000_000)


def test_decode_and_validate_incorrect_file_signature():
    """5. Incorrect file signature (e.g. text/png renamed to pdf) is rejected."""
    # Plain text disguised as PDF
    fake_pdf = base64.b64encode(b"This is just plain text, not a PDF").decode("utf-8")
    with pytest.raises(ValueError, match="Unsupported or malformed file signature"):
        decode_and_validate_file("fake.pdf", fake_pdf, 10_000_000)

    # PNG file disguised with .pdf extension
    disguised_png = base64.b64encode(SAMPLE_PNG_BYTES).decode("utf-8")
    with pytest.raises(ValueError, match="File signature .* does not match"):
        decode_and_validate_file("disguised.pdf", disguised_png, 10_000_000)


def test_decode_and_validate_oversized_file():
    """6. Oversized file exceeding max limit is rejected."""
    big_content = SAMPLE_PDF_BYTES + (b"0" * 1000)
    b64 = base64.b64encode(big_content).decode("utf-8")
    # Set limit below file size
    with pytest.raises(ValueError, match="exceeds the maximum allowed limit"):
        decode_and_validate_file("test.pdf", b64, len(SAMPLE_PDF_BYTES))


def test_decode_and_validate_empty_file():
    """Empty file is rejected."""
    with pytest.raises(ValueError, match="File is empty"):
        decode_and_validate_file("test.pdf", "", 10_000_000)

    with pytest.raises(ValueError, match="File is empty"):
        decode_and_validate_file("test.pdf", base64.b64encode(b"").decode("utf-8"), 10_000_000)


def test_decode_and_validate_malformed_base64():
    """7. Malformed Base64 input is rejected."""
    with pytest.raises(ValueError, match="Malformed or invalid Base64"):
        decode_and_validate_file("test.pdf", "!!!not-valid-base64@@@", 10_000_000)


def test_decode_and_validate_data_url_prefix():
    """Base64 with data URL scheme prefix is cleaned and decoded properly."""
    b64 = "data:application/pdf;base64," + base64.b64encode(SAMPLE_PDF_BYTES).decode("utf-8")
    data, ext, digest = decode_and_validate_file("test.pdf", b64, 10_000_000)
    assert data == SAMPLE_PDF_BYTES
    assert ext == ".pdf"


def test_sha256_hash_correctness():
    """8. SHA-256 hash strictly matches hashlib computation."""
    content = SAMPLE_PDF_BYTES + b"\nExtra content"
    b64 = base64.b64encode(content).decode("utf-8")
    _, _, digest = decode_and_validate_file("doc.pdf", b64, 10_000_000)
    expected = hashlib.sha256(content).hexdigest()
    assert digest == expected


def test_path_traversal_prevention():
    """Path traversal attempts are detected and rejected."""
    base_dir = Path("/tmp/storage").resolve()
    with pytest.raises(ValueError, match="path traversal detected"):
        resolve_safe_storage_path(base_dir, "../../etc/passwd")

    with pytest.raises(ValueError, match="path traversal detected"):
        resolve_safe_storage_path(base_dir, "citizen_1/../../../windows/system32")


# ---------------------------------------------------------------------------
# 3. DocumentService Storage and Lifecycle Tests (Requirements 9-15)
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_storage():
    """Provide an isolated temporary storage directory."""
    temp_dir = tempfile.mkdtemp(prefix="vidyasetu_doc_test_")
    with patch.object(get_settings(), "DOCUMENT_STORAGE_DIR", temp_dir):
        yield Path(temp_dir)
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_document_creates_uuid_storage_and_physical_file(temp_storage):
    """9 & 10. Upload generates a UUID filename and writes physical bytes to disk."""
    citizen_id = uuid.uuid4()
    req_type = "IDENTITY_PROOF"

    db_mock = AsyncMock()
    db_mock.add = MagicMock()
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_scalars.all.return_value = []
    mock_result.scalars.return_value = mock_scalars
    db_mock.execute.return_value = mock_result

    service = DocumentService(db_mock)
    content_bytes = SAMPLE_PDF_BYTES + b" aadhaar test"
    b64 = base64.b64encode(content_bytes).decode("utf-8")

    doc = await service.upload_document(
        citizen_id=citizen_id,
        requirement_type=req_type,
        filename="my_aadhaar.pdf",
        content_type="application/pdf",
        content_base64=b64,
    )

    # 9. Verify UUID-based storage path
    assert doc.storage_path is not None
    assert doc.storage_path.startswith(f"{citizen_id}/")
    stored_filename = Path(doc.storage_path).name
    file_stem = Path(stored_filename).stem
    # Verify file stem is valid UUID
    parsed_uuid = uuid.UUID(file_stem)
    assert str(parsed_uuid) == file_stem
    assert stored_filename.endswith(".pdf")

    # 10. Verify physical file exists on disk in encrypted AES-256-GCM envelope (never plaintext)
    from app.auth.crypto import decrypt_file_bytes, is_encrypted_blob
    physical_path = temp_storage / doc.storage_path
    assert physical_path.is_file()
    raw_disk = physical_path.read_bytes()
    assert raw_disk != content_bytes
    assert is_encrypted_blob(raw_disk)
    assert decrypt_file_bytes(raw_disk, aad=f"citizen:{citizen_id}".encode("utf-8")) == content_bytes
    plain_bytes, media_type, fname = service.read_document_bytes(doc)
    assert plain_bytes == content_bytes
    assert media_type == "application/pdf"
    assert fname == "my_aadhaar.pdf"
    assert doc.file_hash == hashlib.sha256(content_bytes).hexdigest()
    assert doc.file_size == len(content_bytes)


@pytest.mark.asyncio
async def test_upload_document_replacement_and_old_file_cleanup(temp_storage):
    """11 & 12. Replacing a document removes old DB records and old physical files."""
    citizen_id = uuid.uuid4()
    req_type = "10TH_MARKSHEET"

    # Pre-create old file on disk
    old_rel_path = f"{citizen_id}/{uuid.uuid4()}.pdf"
    old_file_path = temp_storage / old_rel_path
    old_file_path.parent.mkdir(parents=True, exist_ok=True)
    old_file_path.write_bytes(SAMPLE_PDF_BYTES + b" old version")
    assert old_file_path.is_file()

    old_doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen_id,
        requirement_type=req_type,
        original_filename="old_marksheet.pdf",
        storage_path=old_rel_path,
        file_hash=hashlib.sha256(b"old").hexdigest(),
    )

    db_mock = AsyncMock()
    db_mock.add = MagicMock()
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_scalars.all.return_value = [old_doc]
    mock_result.scalars.return_value = mock_scalars
    db_mock.execute.return_value = mock_result

    service = DocumentService(db_mock)
    new_bytes = SAMPLE_PDF_BYTES + b" 10th new version"
    b64 = base64.b64encode(new_bytes).decode("utf-8")

    new_doc = await service.upload_document(
        citizen_id=citizen_id,
        requirement_type=req_type,
        filename="new_marksheet.pdf",
        content_type="application/pdf",
        content_base64=b64,
    )

    # Old record was deleted in DB
    db_mock.delete.assert_called_once_with(old_doc)
    assert db_mock.commit.call_count == 1

    # 11 & 12. Old physical file was removed from disk
    assert not old_file_path.exists()

    # New physical file exists and is encrypted on disk
    from app.auth.crypto import decrypt_file_bytes, is_encrypted_blob
    new_physical_path = temp_storage / new_doc.storage_path
    assert new_physical_path.is_file()
    raw_new = new_physical_path.read_bytes()
    assert raw_new != new_bytes
    assert is_encrypted_blob(raw_new)
    assert decrypt_file_bytes(raw_new, aad=f"citizen:{citizen_id}".encode("utf-8")) == new_bytes


@pytest.mark.asyncio
async def test_delete_document_removes_physical_file(temp_storage):
    """13. delete_document removes the database record and the file from disk."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    rel_path = f"{citizen_id}/{uuid.uuid4()}.pdf"

    file_path = temp_storage / rel_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(SAMPLE_PDF_BYTES)
    assert file_path.is_file()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="BANK_PROOF",
        storage_path=rel_path,
    )

    db_mock = AsyncMock()
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_scalars.first.return_value = doc
    mock_result.scalars.return_value = mock_scalars
    db_mock.execute.return_value = mock_result

    service = DocumentService(db_mock)
    success = await service.delete_document(citizen_id, doc_id)

    assert success is True
    db_mock.delete.assert_called_once_with(doc)
    assert db_mock.commit.call_count == 1
    # Physical file was removed
    assert not file_path.exists()


@pytest.mark.asyncio
async def test_delete_document_handles_missing_physical_file_gracefully(temp_storage):
    """Gracefully handles document deletion when physical file is missing."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="BANK_PROOF",
        storage_path=f"{citizen_id}/non_existent.pdf",
    )

    db_mock = AsyncMock()
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_scalars.first.return_value = doc
    mock_result.scalars.return_value = mock_scalars
    db_mock.execute.return_value = mock_result

    service = DocumentService(db_mock)
    success = await service.delete_document(citizen_id, doc_id)

    assert success is True
    db_mock.delete.assert_called_once_with(doc)
    assert db_mock.commit.call_count == 1


@pytest.mark.asyncio
async def test_upload_failure_cleans_up_new_file(temp_storage):
    """15. Database commit failure cleans up the newly written file and rolls back."""
    citizen_id = uuid.uuid4()
    req_type = "IDENTITY_PROOF"

    db_mock = AsyncMock()
    db_mock.add = MagicMock()
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_scalars.all.return_value = []
    mock_result.scalars.return_value = mock_scalars
    db_mock.execute.return_value = mock_result
    # Simulate DB error during commit
    db_mock.commit.side_effect = RuntimeError("Database connection lost during commit")

    service = DocumentService(db_mock)
    b64 = base64.b64encode(SAMPLE_PDF_BYTES).decode("utf-8")

    with pytest.raises(RuntimeError, match="Database connection lost"):
        await service.upload_document(
            citizen_id=citizen_id,
            requirement_type=req_type,
            filename="aadhaar.pdf",
            content_type="application/pdf",
            content_base64=b64,
        )

    db_mock.rollback.assert_called_once()
    # Check that no orphan files remain in temp_storage
    citizen_dir = temp_storage / str(citizen_id)
    if citizen_dir.exists():
        assert len(list(citizen_dir.iterdir())) == 0


@pytest.mark.asyncio
async def test_citizen_ownership_enforcement():
    """14. Endpoint require_same_citizen guard prevents uploading or deleting another citizen's file."""
    from fastapi import HTTPException
    from app.api.v1.deps import require_same_citizen
    from app.models.auth import UserAccount

    user = UserAccount(user_id=uuid.uuid4(), email="user@test.org")
    different_citizen_id = uuid.uuid4()

    db_mock = AsyncMock()
    # Mock AuthService so user is not admin and has no matching citizen
    with patch("app.api.v1.deps.AuthService") as mock_auth_cls:
        mock_auth_svc = MagicMock()
        mock_auth_svc.get_roles_for_user = AsyncMock(return_value=["CITIZEN"])
        mock_auth_svc.get_citizen_for_user = AsyncMock(return_value=None)
        mock_auth_cls.return_value = mock_auth_svc

        with pytest.raises(HTTPException) as exc_info:
            await require_same_citizen(user, different_citizen_id, db_mock)

        assert exc_info.value.status_code == 403
        assert "only access your own citizen profile" in exc_info.value.detail


@pytest.mark.asyncio
async def test_get_requirements_decorates_existing_documents():
    """Existing get_requirements_for_citizen test preserved."""
    db_mock = AsyncMock()
    citizen_id = uuid.uuid4()

    uploaded_doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="my_aadhaar.pdf",
        detected_type="AADHAAR",
        validation_status="VALID",
        validation_message="Document verified as the required Identity Proof.",
        storage_path=f"{citizen_id}/sample.pdf",
        file_hash="fakehash123",
    )

    service = DocumentService(db_mock)
    service.get_citizen_documents = AsyncMock(return_value=[uploaded_doc])

    citizen = CitizenMaster(
        citizen_id=citizen_id,
        full_name="Pooja Sharma",
        citizen_type="GENERAL",
        profile_types=[],
    )

    groups = await service.get_requirements_for_citizen(citizen)
    assert "GENERAL" in groups
    id_req = next((r for r in groups["GENERAL"] if r["type"] == "IDENTITY_PROOF"), None)
    assert id_req is not None
    assert id_req["document"] is not None
    assert id_req["document"]["document_id"] == str(uploaded_doc.document_id)
    assert id_req["document"]["original_filename"] == "my_aadhaar.pdf"
    assert id_req["document"]["validation_status"] == "VALID"
    assert id_req["document"]["storage_path"] == f"{citizen_id}/sample.pdf"
    assert id_req["document"]["file_hash"] == "fakehash123"


# ---------------------------------------------------------------------------
# Phase 1B: Secure Document Retrieval & Viewing Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_retrieve_document_owner_success(tmp_path):
    """Phase 1B: Document owner successfully retrieves file with correct MIME type & filename."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    file_content = SAMPLE_PDF_BYTES

    rel_path = f"{citizen_id.hex}/{doc_id}.pdf"
    abs_file = tmp_path / citizen_id.hex / f"{doc_id}.pdf"
    abs_file.parent.mkdir(parents=True, exist_ok=True)
    abs_file.write_bytes(file_content)

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar_proof.pdf",
        content_type="application/pdf",
        file_size=len(file_content),
        storage_path=rel_path,
    )

    db_mock = AsyncMock()
    service = DocumentService(db_mock)
    service.get_document = AsyncMock(return_value=doc)

    with patch("app.services.document_service.get_settings") as mock_settings:
        mock_settings.return_value.DOCUMENT_STORAGE_DIR = str(tmp_path)
        path, media_type, filename = service.resolve_document_file(doc)
        assert path == abs_file
        assert media_type == "application/pdf"
        assert filename == "aadhaar_proof.pdf"


@pytest.mark.asyncio
async def test_retrieve_document_unauthenticated_rejection():
    """Phase 1B: Unauthenticated request raises 401."""
    from fastapi import HTTPException
    from app.api.v1.deps import get_authenticated_user

    db_mock = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await get_authenticated_user(authorization=None, db=db_mock)
    assert exc.value.status_code == 401
    assert "Not authenticated" in exc.value.detail


@pytest.mark.asyncio
async def test_retrieve_document_different_citizen_forbidden():
    """Phase 1B: Different citizen requesting another citizen's document gets 403."""
    from fastapi import HTTPException
    from app.api.v1.deps import require_same_citizen
    from app.models.auth import UserAccount

    user = UserAccount(user_id=uuid.uuid4(), email="attacker@test.org")
    target_citizen_id = uuid.uuid4()
    db_mock = AsyncMock()

    with patch("app.api.v1.deps.AuthService") as mock_auth_cls:
        mock_auth = MagicMock()
        mock_auth.get_roles_for_user = AsyncMock(return_value=["CITIZEN"])
        other_citizen = MagicMock()
        other_citizen.citizen_id = uuid.uuid4()
        mock_auth.get_citizen_for_user = AsyncMock(return_value=other_citizen)
        mock_auth_cls.return_value = mock_auth

        with pytest.raises(HTTPException) as exc:
            await require_same_citizen(user, target_citizen_id, db_mock)
        assert exc.value.status_code == 403
        assert "only access your own citizen profile" in exc.value.detail


@pytest.mark.asyncio
async def test_retrieve_document_admin_allowed():
    """Phase 1B / 0029: Admin accounts cannot access citizen profile resources."""
    from fastapi import HTTPException

    from app.api.v1.deps import require_same_citizen
    from app.models.auth import UserAccount

    admin_user = UserAccount(user_id=uuid.uuid4(), email="admin@gov.in")
    target_citizen_id = uuid.uuid4()
    db_mock = AsyncMock()

    with patch("app.api.v1.deps.AuthService") as mock_auth_cls:
        mock_auth = MagicMock()
        mock_auth.get_roles_for_user = AsyncMock(return_value=["ADMIN"])
        mock_auth_cls.return_value = mock_auth

        with pytest.raises(HTTPException) as exc:
            await require_same_citizen(admin_user, target_citizen_id, db_mock)
        assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_retrieve_document_record_not_found():
    """Phase 1B: Non-existent document record raises 404 in endpoint."""
    from fastapi import HTTPException
    from app.api.v1.documents import get_document_file
    from app.models.auth import UserAccount

    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")
    db_mock = AsyncMock()

    with patch("app.api.v1.documents.DocumentService") as mock_svc_cls:
        mock_svc = MagicMock()
        mock_svc.get_document = AsyncMock(return_value=None)
        mock_svc_cls.return_value = mock_svc

        with pytest.raises(HTTPException) as exc:
            await get_document_file(document_id=uuid.uuid4(), disposition="inline", db=db_mock, user=user)
        assert exc.value.status_code == 404
        assert "Document not found" in exc.value.detail


@pytest.mark.asyncio
async def test_retrieve_document_physical_file_missing(tmp_path):
    """Phase 1B: DB record exists but physical file missing returns 404."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=100,
        storage_path=f"{citizen_id.hex}/missing_file.pdf",
    )

    service = DocumentService(AsyncMock())
    with patch("app.services.document_service.get_settings") as mock_settings:
        mock_settings.return_value.DOCUMENT_STORAGE_DIR = str(tmp_path)
        with pytest.raises(FileNotFoundError):
            service.resolve_document_file(doc)


@pytest.mark.asyncio
async def test_retrieve_document_unsafe_storage_path(tmp_path):
    """Phase 1B: Path traversal attempt raises ValueError (400 in API)."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=100,
        storage_path="../../etc/passwd",
    )

    service = DocumentService(AsyncMock())
    with patch("app.services.document_service.get_settings") as mock_settings:
        mock_settings.return_value.DOCUMENT_STORAGE_DIR = str(tmp_path)
        with pytest.raises(ValueError) as exc:
            service.resolve_document_file(doc)
        assert "path traversal" in str(exc.value)


@pytest.mark.asyncio
async def test_retrieve_document_correct_mime_and_filename_sanitization(tmp_path):
    """Phase 1B: Fallback MIME resolution for PNG and JPEG + filename sanitization."""
    from app.services.document_service import sanitize_filename

    assert sanitize_filename('../../../unsafe"name\r\n.pdf') == "unsafe_name_.pdf"
    assert sanitize_filename(None) == "document"
    assert sanitize_filename("   ") == "document"

    png_file = tmp_path / "img.png"
    png_file.write_bytes(SAMPLE_PNG_BYTES)

    doc_png = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=uuid.uuid4(),
        requirement_type="IDENTITY_PROOF",
        original_filename='my"photo.png',
        content_type="application/octet-stream",
        file_size=len(SAMPLE_PNG_BYTES),
        storage_path="img.png",
    )

    service = DocumentService(AsyncMock())
    with patch("app.services.document_service.get_settings") as mock_settings:
        mock_settings.return_value.DOCUMENT_STORAGE_DIR = str(tmp_path)
        path, media_type, filename = service.resolve_document_file(doc_png)
        assert media_type == "image/png"
        assert filename == "my_photo.png"


@pytest.mark.asyncio
async def test_api_endpoint_file_response_and_no_path_leak(tmp_path):
    """Phase 1B: Endpoint returns FileResponse with correct headers and never exposes storage path."""
    from app.api.v1.documents import get_document_file, get_citizen_document_file
    from app.models.auth import UserAccount

    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    pdf_file = tmp_path / f"{doc_id}.pdf"
    pdf_file.write_bytes(SAMPLE_PDF_BYTES)

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=len(SAMPLE_PDF_BYTES),
        storage_path=f"{doc_id}.pdf",
    )

    user = UserAccount(user_id=uuid.uuid4(), email="owner@test.org")
    db_mock = AsyncMock()

    with patch("app.api.v1.documents.DocumentService") as mock_svc_cls, \
         patch("app.api.v1.documents.require_same_citizen", new_callable=AsyncMock) as mock_auth, \
         patch("app.services.document_service.get_settings") as mock_settings:

        mock_settings.return_value.DOCUMENT_STORAGE_DIR = str(tmp_path)
        mock_svc = DocumentService(db_mock)
        mock_svc.get_document = AsyncMock(return_value=doc)
        mock_svc_cls.return_value = mock_svc

        # 1. Test get_document_file (by document_id alone)
        response = await get_document_file(document_id=doc_id, disposition="inline", db=db_mock, user=user)
        assert response.media_type == "application/pdf"
        assert 'filename="aadhaar.pdf"' in response.headers["content-disposition"]
        assert 'inline;' in response.headers["content-disposition"]
        # Verify no physical storage path leaked in headers
        for h_name, h_val in response.headers.items():
            assert str(tmp_path) not in h_val

        # 2. Test get_citizen_document_file (scoped to citizen_id)
        response_scoped = await get_citizen_document_file(citizen_id=citizen_id, document_id=doc_id, disposition="attachment", db=db_mock, user=user)
        assert response_scoped.media_type == "application/pdf"
        assert 'filename="aadhaar.pdf"' in response_scoped.headers["content-disposition"]
        assert 'attachment;' in response_scoped.headers["content-disposition"]
