"""
Backend Tests for Phase 2: OCR Engine & Document Text Extraction.

Covers all 16 required test scenarios:
1. Digital PDF text extraction.
2. Scanned PDF OCR.
3. PNG OCR.
4. JPEG OCR.
5. Empty PDF.
6. Corrupted PDF.
7. Invalid image.
8. Missing Tesseract.
9. OCR timeout.
10. OCR processing status updates.
11. OCR result persistence.
12. Reprocessing a document.
13. Unauthorized OCR processing.
14. Cross-citizen OCR result access denial.
15. Missing physical document.
16. Existing document upload and retrieval regression.
"""

from __future__ import annotations

import base64
import io
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image
import pymupdf
import pytesseract
from fastapi import HTTPException

from app.api.v1.documents import get_document_ocr, trigger_document_ocr
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.services.document_service import DocumentService
from app.services.ocr_service import OCRResult, OCRService


@pytest.fixture
def temp_ocr_dir(tmp_path):
    """Temporary storage directory for OCR tests."""
    return tmp_path


def create_synthetic_digital_pdf(text: str, path: Path) -> Path:
    """Helper creating a real digital PDF with selectable text."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text)
    doc.save(str(path))
    doc.close()
    return path


def create_synthetic_scanned_pdf(path: Path) -> Path:
    """Helper creating a PDF that contains only an image (no digital text)."""
    img = Image.new("RGB", (300, 200), color=(255, 255, 255))
    img_byte_arr = io.BytesIO()
    img.save(img_byte_arr, format="PNG")
    img_bytes = img_byte_arr.getvalue()

    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    rect = pymupdf.Rect(0, 0, 300, 200)
    page.insert_image(rect, stream=img_bytes)
    doc.save(str(path))
    doc.close()
    return path


def create_synthetic_image(format: str, path: Path) -> Path:
    """Helper creating a valid test image."""
    img = Image.new("RGB", (200, 100), color=(240, 240, 240))
    img.save(str(path), format=format)
    return path


# ---------------------------------------------------------------------------
# 1. Digital PDF Text Extraction
# ---------------------------------------------------------------------------
def test_1_digital_pdf_text_extraction(tmp_path):
    """1. PyMuPDF natively extracts text from a digital PDF without needing Tesseract."""
    sample_text = (
        "GOVERNMENT OF MAHARASHTRA\n"
        "DOMICILE AND NATIONALITY CERTIFICATE\n"
        "This is to certify that Rahul Sharma is a resident of Pune, Maharashtra.\n"
        "Issued under Competent Authority."
    )
    pdf_path = create_synthetic_digital_pdf(sample_text, tmp_path / "domicile.pdf")

    ocr_service = OCRService()
    result = ocr_service.process_document_file(pdf_path, content_type="application/pdf")

    assert result.status == "COMPLETED"
    assert result.engine_used == "pymupdf_native"
    assert result.extracted_text is not None
    assert "DOMICILE AND NATIONALITY CERTIFICATE" in result.extracted_text
    assert "Rahul Sharma" in result.extracted_text
    assert result.char_count > 50


# ---------------------------------------------------------------------------
# 2. Scanned PDF OCR
# ---------------------------------------------------------------------------
def test_2_scanned_pdf_ocr(tmp_path):
    """2. Scanned PDF with no digital text falls back to page rendering and Tesseract."""
    pdf_path = create_synthetic_scanned_pdf(tmp_path / "scanned_income.pdf")

    ocr_service = OCRService()
    mock_extracted = "GOVERNMENT OF INDIA INCOME CERTIFICATE\nANNUAL INCOME RS 150000"

    with patch.object(ocr_service, "is_tesseract_installed", return_value=True):
        with patch("pytesseract.image_to_string", return_value=mock_extracted):
            result = ocr_service.process_document_file(pdf_path, content_type="application/pdf")

            assert result.status == "COMPLETED"
            assert result.engine_used == "tesseract_ocr"
            assert result.extracted_text == mock_extracted
            assert result.page_count >= 1


# ---------------------------------------------------------------------------
# 3. PNG OCR
# ---------------------------------------------------------------------------
def test_3_png_ocr(tmp_path):
    """3. PNG image text extraction via Pillow and Tesseract."""
    png_path = create_synthetic_image("PNG", tmp_path / "marksheet.png")

    ocr_service = OCRService()
    mock_text = "MAHARASHTRA STATE BOARD OF SECONDARY EDUCATION\nNAME: AARAV SHARMA\nMARKS: 85%"

    with patch.object(ocr_service, "is_tesseract_installed", return_value=True):
        with patch("pytesseract.image_to_string", return_value=mock_text):
            result = ocr_service.process_document_file(png_path, content_type="image/png")

            assert result.status == "COMPLETED"
            assert result.engine_used == "tesseract_ocr"
            assert "MAHARASHTRA STATE BOARD" in result.extracted_text
            assert result.page_count == 1


# ---------------------------------------------------------------------------
# 4. JPEG OCR
# ---------------------------------------------------------------------------
def test_4_jpeg_ocr(tmp_path):
    """4. JPEG image text extraction via Pillow and Tesseract."""
    jpeg_path = create_synthetic_image("JPEG", tmp_path / "aadhaar.jpg")

    ocr_service = OCRService()
    mock_text = "UNIQUE IDENTIFICATION AUTHORITY OF INDIA\nAADHAAR NO: 1234 5678 9012"

    with patch.object(ocr_service, "is_tesseract_installed", return_value=True):
        with patch("pytesseract.image_to_string", return_value=mock_text):
            result = ocr_service.process_document_file(jpeg_path, content_type="image/jpeg")

            assert result.status == "COMPLETED"
            assert result.engine_used == "tesseract_ocr"
            assert "UNIQUE IDENTIFICATION AUTHORITY" in result.extracted_text


# ---------------------------------------------------------------------------
# 5. Empty PDF
# ---------------------------------------------------------------------------
def test_5_empty_pdf(tmp_path):
    """5. Zero-byte PDF fails gracefully with descriptive error."""
    empty_file = tmp_path / "empty.pdf"
    empty_file.write_bytes(b"")

    ocr_service = OCRService()
    result = ocr_service.process_document_file(empty_file, content_type="application/pdf")

    assert result.status == "FAILED"
    assert "empty" in result.error_message.lower()
    assert result.extracted_text is None


# ---------------------------------------------------------------------------
# 6. Corrupted PDF
# ---------------------------------------------------------------------------
def test_6_corrupted_pdf(tmp_path):
    """6. Malformed or corrupted PDF fails gracefully without crashing."""
    corrupted_file = tmp_path / "corrupted.pdf"
    corrupted_file.write_bytes(b"%PDF-INVALID-DATA-CORRUPTED_BYTES_HERE_123456789")

    ocr_service = OCRService()
    result = ocr_service.process_document_file(corrupted_file, content_type="application/pdf")

    assert result.status == "FAILED"
    assert "malformed" in result.error_message.lower() or "failed" in result.error_message.lower()
    assert result.extracted_text is None


# ---------------------------------------------------------------------------
# 7. Invalid Image
# ---------------------------------------------------------------------------
def test_7_invalid_image(tmp_path):
    """7. Corrupted image file fails gracefully without crashing."""
    corrupted_img = tmp_path / "corrupted.png"
    corrupted_img.write_bytes(b"\x89PNG\r\n\x1a\nGARBAGE_HEADER_CORRUPTED_STREAM")

    ocr_service = OCRService()
    result = ocr_service.process_document_file(corrupted_img, content_type="image/png")

    assert result.status == "FAILED"
    assert "invalid" in result.error_message.lower() or "corrupted" in result.error_message.lower()


# ---------------------------------------------------------------------------
# 8. Missing Tesseract
# ---------------------------------------------------------------------------
def test_8_missing_tesseract(tmp_path):
    """8. When Tesseract is missing, image and scanned PDF OCR fail with setup guidance."""
    png_path = create_synthetic_image("PNG", tmp_path / "test.png")

    ocr_service = OCRService()
    with patch.object(ocr_service, "is_tesseract_installed", return_value=False):
        result = ocr_service.process_document_file(png_path, content_type="image/png")

        assert result.status == "FAILED"
        assert "not installed" in result.error_message.lower()
        assert "TESSERACT_CMD" in result.error_message


# ---------------------------------------------------------------------------
# 9. OCR Timeout
# ---------------------------------------------------------------------------
def test_9_ocr_timeout(tmp_path):
    """9. Tesseract timeout returns FAILED status with timeout message."""
    png_path = create_synthetic_image("PNG", tmp_path / "timeout.png")

    ocr_service = OCRService()
    with patch.object(ocr_service, "is_tesseract_installed", return_value=True):
        with patch(
            "pytesseract.image_to_string",
            side_effect=RuntimeError("Tesseract process timeout"),
        ):
            result = ocr_service.process_document_file(png_path, content_type="image/png")

            assert result.status == "FAILED"
            assert "timed out" in result.error_message.lower()


# ---------------------------------------------------------------------------
# 10. OCR Processing Status Updates
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_10_ocr_processing_status_updates(tmp_path):
    """10. Endpoint updates status to PROCESSING then to COMPLETED with timestamp."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    pdf_path = create_synthetic_digital_pdf(
        "GOVERNMENT OF MAHARASHTRA INCOME CERTIFICATE\nANNUAL FAMILY INCOME RS 180000",
        tmp_path / f"{doc_id}.pdf",
    )

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="INCOME_CERTIFICATE",
        original_filename="income.pdf",
        content_type="application/pdf",
        file_size=pdf_path.stat().st_size,
        storage_path=str(pdf_path.name),
        ocr_status="NOT_PROCESSED",
    )

    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc.resolve_document_file = MagicMock(
                return_value=(pdf_path, "application/pdf", "income.pdf")
            )
            mock_doc_svc_cls.return_value = mock_doc_svc

            response = await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)

            assert response["document_id"] == str(doc_id)
            assert response["ocr_status"] == "COMPLETED"
            assert response["ocr_error"] is None
            assert response["ocr_processed_at"] is not None
            assert doc.ocr_status == "COMPLETED"
            assert doc.ocr_processed_at is not None


# ---------------------------------------------------------------------------
# 11. OCR Result Persistence
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_11_ocr_result_persistence(tmp_path):
    """11. Extracted text and OCR metadata are persisted on the CitizenDocument model."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    sample_text = (
        "COLLEGE BONAFIDE CERTIFICATE\n"
        "Student: Rahul Sharma, Roll: 101\n"
        "Department of Computer Science and Engineering"
    )
    pdf_path = create_synthetic_digital_pdf(sample_text, tmp_path / f"{doc_id}.pdf")

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="COLLEGE_BONAFIDE",
        original_filename="bonafide.pdf",
        content_type="application/pdf",
        file_size=pdf_path.stat().st_size,
        storage_path=str(pdf_path.name),
        ocr_status="NOT_PROCESSED",
    )

    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc.resolve_document_file = MagicMock(
                return_value=(pdf_path, "application/pdf", "bonafide.pdf")
            )
            mock_doc_svc_cls.return_value = mock_doc_svc

            await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)

            assert doc.extracted_text is not None
            assert "COLLEGE BONAFIDE CERTIFICATE" in doc.extracted_text
            assert doc.ocr_status == "COMPLETED"
            assert db_mock.commit.called


# ---------------------------------------------------------------------------
# 12. Reprocessing a Document
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_12_reprocess_document(tmp_path):
    """12. Reprocessing a document updates its extracted text and timestamp."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    updated_text = (
        "UPDATED BONAFIDE CERTIFICATE 2026\n"
        "Student: Rahul Sharma, Year: Third Year\n"
        "College: Pune Institute of Engineering"
    )
    pdf_path = create_synthetic_digital_pdf(updated_text, tmp_path / f"{doc_id}.pdf")

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="COLLEGE_BONAFIDE",
        original_filename="bonafide.pdf",
        content_type="application/pdf",
        file_size=pdf_path.stat().st_size,
        storage_path=str(pdf_path.name),
        ocr_status="FAILED",  # Previously failed
        ocr_error="Initial OCR timeout",
    )

    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc.resolve_document_file = MagicMock(
                return_value=(pdf_path, "application/pdf", "bonafide.pdf")
            )
            mock_doc_svc_cls.return_value = mock_doc_svc

            response = await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)

            assert response["ocr_status"] == "COMPLETED"
            assert response["ocr_error"] is None
            assert doc.ocr_status == "COMPLETED"
            assert "UPDATED BONAFIDE CERTIFICATE 2026" in doc.extracted_text


# ---------------------------------------------------------------------------
# 13. Unauthorized OCR Processing
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_13_unauthorized_ocr_processing():
    """13. Unauthenticated requests to trigger OCR raise 401."""
    from app.api.v1.deps import get_authenticated_user

    db_mock = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await get_authenticated_user(authorization=None, db=db_mock)
    assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# 14. Cross-Citizen OCR Result Access Denial
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_14_cross_citizen_ocr_result_access_denial():
    """14. Citizen A cannot access OCR extraction results of Citizen B (raises 403)."""
    from app.api.v1.deps import require_same_citizen

    user_a = UserAccount(user_id=uuid.uuid4(), email="citizen_a@test.org")
    citizen_b_id = uuid.uuid4()
    db_mock = AsyncMock()

    with patch("app.api.v1.deps.AuthService") as mock_auth_cls:
        mock_auth = MagicMock()
        mock_auth.get_roles_for_user = AsyncMock(return_value=["CITIZEN"])
        citizen_a = MagicMock()
        citizen_a.citizen_id = uuid.uuid4()  # Not Citizen B
        mock_auth.get_citizen_for_user = AsyncMock(return_value=citizen_a)
        mock_auth_cls.return_value = mock_auth

        with pytest.raises(HTTPException) as exc:
            await require_same_citizen(user_a, citizen_b_id, db_mock)

        assert exc.value.status_code == 403
        assert "only access your own citizen profile" in exc.value.detail


# ---------------------------------------------------------------------------
# 15. Missing Physical Document
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_15_missing_physical_document():
    """15. When DB record exists but physical file is missing from disk, raises 404."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar.pdf",
        content_type="application/pdf",
        file_size=100,
        storage_path="non_existent_folder/missing.pdf",
    )

    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="citizen@test.org")

    with patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()):
        with patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls:
            mock_doc_svc = MagicMock()
            mock_doc_svc.get_document = AsyncMock(return_value=doc)
            mock_doc_svc.resolve_document_file = MagicMock(
                side_effect=FileNotFoundError("File not found on disk")
            )
            mock_doc_svc_cls.return_value = mock_doc_svc

            with pytest.raises(HTTPException) as exc:
                await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)

            assert exc.value.status_code == 404
            assert "Physical document file not found" in exc.value.detail


# ---------------------------------------------------------------------------
# 16. Existing Document Upload & Retrieval Regression
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_16_upload_and_retrieval_regression(tmp_path):
    """
    16. Verifies regression safety:
    - Newly uploaded documents default to ocr_status='NOT_PROCESSED' and extracted_text=None.
    - get_requirements_for_citizen includes ocr_status but NEVER leaks extracted_text.
    """
    citizen_id = uuid.uuid4()
    doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=citizen_id,
        requirement_type="IDENTITY_PROOF",
        original_filename="aadhaar.pdf",
        detected_type="AADHAAR",
        validation_status="VALID",
        validation_message="Verified",
        storage_path=f"{citizen_id}/sample.pdf",
        file_hash="hash123",
        extracted_text="SUPER_SENSITIVE_GOVERNMENT_OCR_TEXT",
        ocr_status="COMPLETED",
        ocr_processed_at=datetime.now(timezone.utc),
    )

    db_mock = AsyncMock()
    service = DocumentService(db_mock)
    service.get_citizen_documents = AsyncMock(return_value=[doc])

    citizen = CitizenMaster(
        citizen_id=citizen_id,
        full_name="Ananya Desai",
        citizen_type="GENERAL",
        profile_types=[],
    )

    groups = await service.get_requirements_for_citizen(citizen)
    assert "GENERAL" in groups
    id_req = next((r for r in groups["GENERAL"] if r["type"] == "IDENTITY_PROOF"), None)
    assert id_req is not None
    doc_payload = id_req["document"]
    assert doc_payload is not None

    # Verify ocr_status is included
    assert doc_payload["ocr_status"] == "COMPLETED"
    assert doc_payload["ocr_processed_at"] is not None

    # CRITICAL PRIVACY INVARIANT: extracted_text MUST NOT be in ordinary requirement response
    assert "extracted_text" not in doc_payload


def test_webp_image_supported_via_rapidocr_and_masks_aadhaar(tmp_path):
    """Verify .webp images work via RapidOCR fallback and mask Aadhaar numbers."""
    webp_path = tmp_path / "card.webp"
    img = Image.new("RGB", (200, 80), color=(255, 255, 255))
    img.save(webp_path, format="WEBP")

    ocr_service = OCRService()
    with patch.object(ocr_service, "is_tesseract_installed", return_value=False):
        with patch(
            "app.services.ocr_service._extract_with_local_rapidocr",
            return_value=("Name: Meera\n1234 5678 9012", 0.91),
        ):
            result = ocr_service.process_document_file(webp_path, content_type="image/webp")

    assert result.status == "COMPLETED"
    assert result.engine_used == "rapidocr_onnxruntime"
    assert "1234 5678 9012" not in result.extracted_text
    assert "XXXX XXXX 9012" in result.extracted_text


def test_empty_pdf_bytes_returns_failed(tmp_path):
    ocr_service = OCRService()
    result = ocr_service.process_document_file(
        tmp_path / "empty.pdf",
        content_type="application/pdf",
        file_bytes=b"",
    )
    assert result.status == "FAILED"
    assert "empty" in result.error_message.lower()
