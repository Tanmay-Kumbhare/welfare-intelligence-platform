"""
OCR Service for Citizen Documents (Phase 2: Person 2).

Extracts text from uploaded citizen documents using local processing:
- Native text extraction via PyMuPDF (fitz) for digitally generated PDFs.
- Scanned PDF fallback via page rendering (PyMuPDF) and Tesseract OCR.
- Image OCR via Pillow preprocessing and Tesseract OCR for PNG, JPG, and JPEG files.

Invariants:
- Local processing only: Citizen documents are NEVER uploaded to external/cloud OCR services.
- Sensitive document text is NEVER written to application logs.
- Extracted text is stored privately and is never returned in public or scheme requirement APIs.
- OCR completion does NOT alter verification status (OCR is not proof of authenticity).
"""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PIL import Image, UnidentifiedImageError
import pymupdf
import pytesseract

from app.auth.crypto import (
    decrypt_file_bytes,
    is_encrypted_blob,
    mask_aadhaar_in_text,
)
from app.config import get_settings

logger = logging.getLogger(__name__)

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SUPPORTED_DOC_EXTS = {".pdf"}.union(SUPPORTED_IMAGE_EXTS)


def _extract_with_local_rapidocr(image_bytes: bytes) -> tuple[str, float]:
    """Reuse the app's local RapidOCR implementation when Tesseract is unavailable."""
    from app.services.rag_service import _extract_with_rapidocr

    return _extract_with_rapidocr(image_bytes)


@dataclass
class OCRResult:
    """Standardized result of an OCR extraction job."""

    status: str  # "COMPLETED" | "FAILED"
    extracted_text: Optional[str] = None
    error_message: Optional[str] = None
    engine_used: Optional[str] = None  # "pymupdf_native" | "tesseract_ocr" | None
    page_count: int = 1
    char_count: int = 0
    processing_time_ms: float = 0.0

    @property
    def is_success(self) -> bool:
        return self.status == "COMPLETED"


class OCRService:
    """Service handling text extraction for citizen documents."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._configure_tesseract()

    def _configure_tesseract(self) -> None:
        """Find and configure the local Tesseract binary path if available."""
        cmd = self.get_tesseract_command()
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

    @classmethod
    def get_tesseract_command(cls) -> Optional[str]:
        """
        Locates the Tesseract executable path from environment settings,
        system PATH, or common platform default directories.
        """
        settings = get_settings()
        if settings.TESSERACT_CMD:
            custom_path = Path(settings.TESSERACT_CMD).resolve()
            if custom_path.is_file():
                return str(custom_path)

        # Look in system PATH
        found_path = shutil.which("tesseract")
        if found_path:
            return found_path

        # Look in common Windows install locations
        win_candidates = [
            Path(os.environ.get("PROGRAMFILES", "C:\\Program Files"))
            / "Tesseract-OCR"
            / "tesseract.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)"))
            / "Tesseract-OCR"
            / "tesseract.exe",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs"
            / "Tesseract-OCR"
            / "tesseract.exe",
        ]
        for candidate in win_candidates:
            if candidate.is_file():
                return str(candidate)

        return None

    def get_ocr_languages(self) -> str:
        """
        Return best available Tesseract language pack combination (eng + mar + hin if installed).
        Falls back safely to 'eng' when regional tessdata packs are absent.
        """
        try:
            available = set(pytesseract.get_languages(config=""))
            preferred = [lang for lang in ("eng", "mar", "hin") if lang in available]
            if preferred:
                return "+".join(preferred)
        except Exception:
            pass
        return "eng"

    def is_tesseract_installed(self) -> bool:
        """Verify whether Tesseract OCR engine is installed and callable."""
        cmd = self.get_tesseract_command()
        if not cmd:
            return False
        try:
            pytesseract.pytesseract.tesseract_cmd = cmd
            pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False

    def detect_digital_pdf_text(
        self,
        doc: pymupdf.Document,
        max_pages: int,
        min_chars: int = 50,
    ) -> tuple[bool, str, int]:
        """
        Inspects PDF pages to check if the document contains selectable digital text.

        Returns:
            tuple of (has_digital_text, accumulated_text, total_scanned_pages)
        """
        pages_to_check = min(doc.page_count, max_pages)
        accumulated_text: list[str] = []
        total_chars = 0

        for page_idx in range(pages_to_check):
            page = doc[page_idx]
            page_text = page.get_text() or ""
            accumulated_text.append(page_text.strip())
            total_chars += len("".join(page_text.split()))

        combined_text = "\n\n".join(filter(None, accumulated_text)).strip()
        has_sufficient_text = total_chars >= min_chars
        return has_sufficient_text, combined_text, pages_to_check

    def _read_decrypted_file(self, file_path: Path, citizen_id: uuid.UUID | None = None) -> bytes:
        """Read document bytes from disk, transparently decrypting AES-256-GCM envelopes."""
        raw_bytes = file_path.read_bytes()
        if not is_encrypted_blob(raw_bytes):
            return raw_bytes

        aad: bytes | None = None
        if citizen_id is not None:
            aad = f"citizen:{citizen_id}".encode("utf-8")
        else:
            try:
                parent_uuid = uuid.UUID(file_path.parent.name)
                aad = f"citizen:{parent_uuid}".encode("utf-8")
            except ValueError:
                aad = None
        return decrypt_file_bytes(raw_bytes, aad=aad)

    def extract_text_from_pdf(
        self,
        file_path: Path,
        max_pages: Optional[int] = None,
        timeout: Optional[int] = None,
        *,
        file_bytes: Optional[bytes] = None,
        citizen_id: Optional[uuid.UUID] = None,
    ) -> OCRResult:
        """
        Extract text from a PDF file (or pre-decrypted bytes).
        Attempts native PyMuPDF extraction first. Falls back to page rendering + Tesseract OCR
        if the document appears scanned or lacks sufficient digital text.
        """
        start_time = time.perf_counter()
        pages_limit = max_pages or self.settings.OCR_MAX_PAGES
        ocr_timeout = timeout or self.settings.OCR_TIMEOUT_SECONDS
        min_chars = self.settings.OCR_MIN_DIGITAL_TEXT_CHARS

        if file_bytes is None:
            if not file_path.is_file():
                return OCRResult(
                    status="FAILED",
                    error_message="Document file not found on disk.",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            if file_path.stat().st_size == 0:
                return OCRResult(
                    status="FAILED",
                    error_message="Document file is empty (0 bytes).",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            try:
                pdf_bytes = self._read_decrypted_file(file_path, citizen_id=citizen_id)
            except Exception as e:
                return OCRResult(
                    status="FAILED",
                    error_message=f"Failed to decrypt PDF document. ({e.__class__.__name__})",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
        else:
            if not file_bytes:
                return OCRResult(
                    status="FAILED",
                    error_message="Document file is empty (0 bytes).",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
            pdf_bytes = file_bytes

        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except Exception as e:
            return OCRResult(
                status="FAILED",
                error_message=f"Failed to open PDF document: malformed or corrupted file. ({e.__class__.__name__})",
                processing_time_ms=(time.perf_counter() - start_time) * 1000,
            )

        try:
            if doc.is_encrypted:
                return OCRResult(
                    status="FAILED",
                    error_message="PDF document is password protected or encrypted.",
                    page_count=doc.page_count,
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            total_pages = doc.page_count
            if total_pages == 0:
                return OCRResult(
                    status="FAILED",
                    error_message="PDF document contains 0 pages.",
                    page_count=0,
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            # Strategy 1: Attempt native text extraction
            has_digital, digital_text, processed_pages = self.detect_digital_pdf_text(
                doc, max_pages=pages_limit, min_chars=min_chars
            )

            if has_digital:
                masked_digital = mask_aadhaar_in_text(digital_text) or digital_text
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                logger.info(
                    "Digital PDF text extracted: pages=%d/%d, chars=%d, duration=%.2fms",
                    processed_pages,
                    total_pages,
                    len(masked_digital),
                    elapsed_ms,
                )
                return OCRResult(
                    status="COMPLETED",
                    extracted_text=masked_digital,
                    engine_used="pymupdf_native",
                    page_count=processed_pages,
                    char_count=len(masked_digital),
                    processing_time_ms=elapsed_ms,
                )

            # Strategy 2: Scanned PDF fallback via Tesseract OCR
            if not self.is_tesseract_installed():
                rapid_texts: list[str] = []
                for page_idx in range(min(total_pages, pages_limit)):
                    pix = doc[page_idx].get_pixmap(dpi=220)
                    try:
                        page_text, _confidence = _extract_with_local_rapidocr(pix.tobytes("png"))
                    except Exception:
                        page_text = ""
                    if page_text.strip():
                        rapid_texts.append(page_text.strip())
                rapid_text = mask_aadhaar_in_text("\n\n".join(rapid_texts)) or ""
                if rapid_text:
                    return OCRResult(
                        status="COMPLETED",
                        extracted_text=rapid_text,
                        engine_used="rapidocr_onnxruntime",
                        page_count=min(total_pages, pages_limit),
                        char_count=len(rapid_text),
                        processing_time_ms=(time.perf_counter() - start_time) * 1000,
                    )
                return OCRResult(
                    status="FAILED",
                    error_message=(
                        "Scanned PDF text could not be read: neither the local RapidOCR fallback nor "
                        "Tesseract OCR is available. Configure TESSERACT_CMD in backend/.env."
                    ),
                    page_count=processed_pages,
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            pages_to_ocr = min(total_pages, pages_limit)
            rendered_texts: list[str] = []

            ocr_lang = self.get_ocr_languages()

            for page_idx in range(pages_to_ocr):
                page = doc[page_idx]
                # Render page at 150 DPI first (best on standard dense marksheets/certificates)
                pix = page.get_pixmap(dpi=150)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                gray_img = img.convert("L")

                try:
                    page_ocr = pytesseract.image_to_string(
                        gray_img, lang=ocr_lang, timeout=ocr_timeout
                    )
                    # Sparse/tiny-print scans (e.g. bank passbooks/cards) benefit from a 240 DPI pass
                    non_ws_len = len("".join((page_ocr or "").split()))
                    if non_ws_len < 500:
                        pix_hi = page.get_pixmap(dpi=240)
                        img_hi = Image.open(io.BytesIO(pix_hi.tobytes("png"))).convert("L")
                        max_dimension = 4000
                        if img_hi.width > max_dimension or img_hi.height > max_dimension:
                            img_hi.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
                        page_ocr_hi = pytesseract.image_to_string(
                            img_hi, lang=ocr_lang, timeout=ocr_timeout
                        )
                        if len("".join((page_ocr_hi or "").split())) >= non_ws_len:
                            page_ocr = page_ocr_hi
                    if page_ocr and page_ocr.strip():
                        rendered_texts.append(page_ocr.strip())
                except (RuntimeError, subprocess.TimeoutExpired) as ex:
                    if "timeout" in str(ex).lower() or isinstance(ex, subprocess.TimeoutExpired):
                        return OCRResult(
                            status="FAILED",
                            error_message=f"OCR processing timed out after {ocr_timeout}s on page {page_idx + 1}.",
                            page_count=pages_to_ocr,
                            processing_time_ms=(time.perf_counter() - start_time) * 1000,
                        )
                    return OCRResult(
                        status="FAILED",
                        error_message=f"Tesseract OCR failed on page {page_idx + 1}: {str(ex)}",
                        page_count=pages_to_ocr,
                        processing_time_ms=(time.perf_counter() - start_time) * 1000,
                    )
                except Exception as ex:
                    return OCRResult(
                        status="FAILED",
                        error_message=f"Tesseract OCR failed on page {page_idx + 1}: {str(ex)}",
                        page_count=pages_to_ocr,
                        processing_time_ms=(time.perf_counter() - start_time) * 1000,
                    )

            combined_ocr = mask_aadhaar_in_text("\n\n".join(rendered_texts).strip()) or ""
            elapsed_ms = (time.perf_counter() - start_time) * 1000

            if not combined_ocr:
                return OCRResult(
                    status="FAILED",
                    error_message="No readable text could be recognized in the scanned PDF document.",
                    page_count=pages_to_ocr,
                    char_count=0,
                    processing_time_ms=elapsed_ms,
                )

            logger.info(
                "Scanned PDF OCR completed: pages=%d/%d, chars=%d, duration=%.2fms",
                pages_to_ocr,
                total_pages,
                len(combined_ocr),
                elapsed_ms,
            )
            return OCRResult(
                status="COMPLETED",
                extracted_text=combined_ocr,
                engine_used="tesseract_ocr",
                page_count=pages_to_ocr,
                char_count=len(combined_ocr),
                processing_time_ms=elapsed_ms,
            )
        finally:
            doc.close()

    def extract_text_from_image(
        self,
        file_path: Path,
        timeout: Optional[int] = None,
        *,
        file_bytes: Optional[bytes] = None,
        citizen_id: Optional[uuid.UUID] = None,
    ) -> OCRResult:
        """
        Extract text from an image file (PNG, JPG, JPEG) using Pillow preprocessing
        and Tesseract OCR. Supports encrypted-at-rest files and in-memory bytes.
        """
        start_time = time.perf_counter()
        ocr_timeout = timeout or self.settings.OCR_TIMEOUT_SECONDS

        if file_bytes is None:
            if not file_path.is_file():
                return OCRResult(
                    status="FAILED",
                    error_message="Document file not found on disk.",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            if file_path.stat().st_size == 0:
                return OCRResult(
                    status="FAILED",
                    error_message="Document file is empty (0 bytes).",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )

            try:
                img_bytes = self._read_decrypted_file(file_path, citizen_id=citizen_id)
            except Exception as e:
                return OCRResult(
                    status="FAILED",
                    error_message=f"Failed to decrypt image document. ({e.__class__.__name__})",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
        else:
            if not file_bytes:
                return OCRResult(
                    status="FAILED",
                    error_message="Document file is empty (0 bytes).",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
            img_bytes = file_bytes

        # Validate and open image from decrypted memory buffer
        try:
            with Image.open(io.BytesIO(img_bytes)) as test_img:
                test_img.verify()
            img = Image.open(io.BytesIO(img_bytes))
        except (UnidentifiedImageError, OSError, ValueError) as e:
            return OCRResult(
                status="FAILED",
                error_message=f"Invalid or corrupted image file. ({e.__class__.__name__})",
                processing_time_ms=(time.perf_counter() - start_time) * 1000,
            )

        if not self.is_tesseract_installed():
            try:
                rapid_text, _confidence = _extract_with_local_rapidocr(img_bytes)
            except Exception:
                rapid_text = ""
            rapid_text = mask_aadhaar_in_text(rapid_text.strip()) or ""
            if rapid_text:
                return OCRResult(
                    status="COMPLETED",
                    extracted_text=rapid_text,
                    engine_used="rapidocr_onnxruntime",
                    page_count=1,
                    char_count=len(rapid_text),
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
            return OCRResult(
                status="FAILED",
                error_message=(
                    "Image text extraction failed with local RapidOCR, and Tesseract OCR is not "
                    "installed or configured. Please configure TESSERACT_CMD in backend/.env."
                ),
                processing_time_ms=(time.perf_counter() - start_time) * 1000,
            )

        try:
            # Preprocess: convert to grayscale
            gray_img = img.convert("L")

            # Memory protection: prevent processing absurdly oversized dimensions (> 4000x4000)
            max_dimension = 4000
            if gray_img.width > max_dimension or gray_img.height > max_dimension:
                gray_img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

            extracted = pytesseract.image_to_string(
                gray_img, lang=self.get_ocr_languages(), timeout=ocr_timeout
            )
            clean_text = mask_aadhaar_in_text((extracted or "").strip()) or ""
            elapsed_ms = (time.perf_counter() - start_time) * 1000

            if not clean_text:
                return OCRResult(
                    status="FAILED",
                    error_message="No readable text could be recognized in the image.",
                    page_count=1,
                    char_count=0,
                    processing_time_ms=elapsed_ms,
                )

            logger.info(
                "Image OCR completed: dims=%dx%d, chars=%d, duration=%.2fms",
                img.width,
                img.height,
                len(clean_text),
                elapsed_ms,
            )
            return OCRResult(
                status="COMPLETED",
                extracted_text=clean_text,
                engine_used="tesseract_ocr",
                page_count=1,
                char_count=len(clean_text),
                processing_time_ms=elapsed_ms,
            )
        except (RuntimeError, subprocess.TimeoutExpired) as ex:
            if "timeout" in str(ex).lower() or isinstance(ex, subprocess.TimeoutExpired):
                return OCRResult(
                    status="FAILED",
                    error_message=f"OCR processing timed out after {ocr_timeout}s.",
                    processing_time_ms=(time.perf_counter() - start_time) * 1000,
                )
            return OCRResult(
                status="FAILED",
                error_message=f"Tesseract OCR failed: {str(ex)}",
                processing_time_ms=(time.perf_counter() - start_time) * 1000,
            )
        except Exception as ex:
            return OCRResult(
                status="FAILED",
                error_message=f"Tesseract OCR failed: {str(ex)}",
                processing_time_ms=(time.perf_counter() - start_time) * 1000,
            )
        finally:
            img.close()

    def process_document_file(
        self,
        file_path: Path,
        content_type: Optional[str] = None,
        max_pages: Optional[int] = None,
        timeout: Optional[int] = None,
        *,
        file_bytes: Optional[bytes] = None,
        citizen_id: Optional[uuid.UUID] = None,
    ) -> OCRResult:
        """
        Dispatches text extraction according to the file extension or MIME content-type.
        Supports both encrypted file paths and pre-decrypted byte streams.
        """
        if file_bytes is None and not file_path.is_file():
            return OCRResult(
                status="FAILED",
                error_message="Physical document file does not exist on disk.",
            )

        ext = file_path.suffix.lower()

        if ext == ".pdf" or content_type == "application/pdf":
            return self.extract_text_from_pdf(
                file_path,
                max_pages=max_pages,
                timeout=timeout,
                file_bytes=file_bytes,
                citizen_id=citizen_id,
            )
        elif ext in SUPPORTED_IMAGE_EXTS or (content_type and content_type.startswith("image/")):
            return self.extract_text_from_image(
                file_path,
                timeout=timeout,
                file_bytes=file_bytes,
                citizen_id=citizen_id,
            )
        else:
            return OCRResult(
                status="FAILED",
                error_message=f"Unsupported file format '{ext}' for OCR text extraction.",
            )
