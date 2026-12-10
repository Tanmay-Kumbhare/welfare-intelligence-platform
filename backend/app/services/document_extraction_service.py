"""
Document Extraction Engine (Batch 2A).

Converts raw fetched/uploaded/submitted government scheme artifacts into
structured, traceable original-language text stored in ``EXTRACTED_TEXT``
without ever mutating the original ``RAW`` snapshot or binary PDF file.

Capabilities:
  - Stage A: Deterministic structural HTML extraction (headings, paragraphs,
    nested ordered/unordered lists, header-paired tables, meaningful links,
    noise removal, malformed-HTML tolerance).
  - Stage B: Page-by-page digital PDF extraction via PyMuPDF with reading-order
    block sorting, empty-page awareness, and malformed/encrypted handling.
  - Stage C: Scanned/mixed PDF OCR via bounded ``ocr_workload_gate`` +
    ``run_cpu_bound`` + RapidOCR (with optional Vision fallback only when keys
    are configured), preserving real OCR confidence (or NULL) and per-page
    character-span evidence in ``page_map_json``.
  - Stage D: Idempotent ``PENDING -> PROCESSING -> PROCESSED | FAILED``
    lifecycle with atomic lock claim, checksum/version reuse, failed-retry
    preservation of prior extracted content, and cancellation recovery.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import html as html_module
import logging
import re
import uuid
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.scheme_source import SchemeSourceContent, SchemeSourceDocument
from app.services.document_service import resolve_safe_storage_path
from app.services.multilingual_nlp_service import sanitize_extracted_text
from app.services.rag_service import (
    _extract_image_with_gemini_vision,
    _extract_image_with_groq_vision,
    _extract_with_rapidocr,
)
from app.utils.async_offload import (
    ConcurrencyLimitExceededError,
    ocr_workload_gate,
    run_cpu_bound,
    run_io_bound,
)

logger = logging.getLogger(__name__)

CURRENT_EXTRACTION_VERSION = "extract-v2"
MAX_HTML_INPUT_CHARS = 5_000_000
PDF_DIGITAL_MAX_PAGES = 100
OCR_RENDER_DPI = 150
OCR_MAX_RENDER_DIM_PX = 2400

_VOID_HTML_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_NOISE_HTML_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "nav",
        "header",
        "footer",
        "aside",
        "form",
        "iframe",
        "button",
        "select",
        "option",
        "textarea",
    }
)

_BLOCK_HTML_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "blockquote",
        "pre",
        "dd",
        "figcaption",
        "address",
    }
)

_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}

_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


class DocumentExtractionError(Exception):
    """Controlled failure during document content extraction."""

    def __init__(self, detail: str, *, status_code: int = 422) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


class ExtractionOverloadError(DocumentExtractionError):
    """Raised when bounded OCR/CPU execution capacity is exhausted."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail, status_code=503)


@dataclass
class _TableContext:
    rows: list[list[tuple[bool, str]]] = field(default_factory=list)
    current_row: list[tuple[bool, str]] | None = None
    in_cell: bool = False
    cell_is_header: bool = False
    cell_parts: list[str] = field(default_factory=list)


class _StructuredHTMLParser(HTMLParser):
    """Stateful tolerant HTML->structured text parser."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._tag_stack: list[tuple[str, bool]] = []
        self._blocks: list[str] = []
        self._inline: list[str] = []
        self._heading_level: int | None = None
        self._list_stack: list[list[Any]] = []  # [tag_name, item_counter]
        self._active_li_prefix: str | None = None
        self._link_href: str | None = None
        self._link_parts: list[str] = []
        self._table_stack: list[_TableContext] = []

    def _is_skipped(self) -> bool:
        return any(skipped for _, skipped in self._tag_stack)

    @staticmethod
    def _clean_inline(text: str) -> str:
        collapsed = _WS_RE.sub(" ", text.replace("\xa0", " "))
        return collapsed.strip()

    def _flush_inline(self, *, prefix: str = "") -> None:
        raw = "".join(self._inline)
        self._inline.clear()
        lines = [self._clean_inline(part) for part in raw.splitlines()]
        cleaned = "\n".join(line for line in lines if line)
        if not cleaned:
            self._active_li_prefix = None
            return
        if self._heading_level is not None:
            hashes = "#" * self._heading_level
            self._blocks.append(f"{hashes} {cleaned}")
            self._heading_level = None
            return
        effective_prefix = prefix or self._active_li_prefix or ""
        self._active_li_prefix = None
        if effective_prefix:
            self._blocks.append(f"{effective_prefix}{cleaned}")
        else:
            self._blocks.append(cleaned)

    @staticmethod
    def _meaningful_href(href: str | None) -> str | None:
        if not href:
            return None
        val = href.strip()
        if not val or val.startswith(("#", "javascript:", "mailto:", "tel:")):
            return None
        lower = val.lower()
        if lower.startswith(("http://", "https://", "/")):
            return val
        if any(ext in lower for ext in (".pdf", ".doc", ".docx", ".xls", ".xlsx")):
            return val
        return None

    def _flush_table(self, tbl: _TableContext) -> None:
        rows = [r for r in tbl.rows if any(cell.strip() for _, cell in r)]
        if not rows:
            return
        headers: list[str] | None = None
        data_rows = rows
        if rows and any(is_hdr for is_hdr, _ in rows[0]):
            headers = [cell.strip() for _, cell in rows[0]]
            data_rows = rows[1:]

        table_lines: list[str] = []
        if headers and not data_rows:
            non_empty = [h for h in headers if h]
            if non_empty:
                table_lines.append("[Table Headers] " + " | ".join(non_empty))
        for row in data_rows:
            if headers and len(headers) == len(row):
                pairs = [
                    f"{hdr}: {val}" if hdr else val
                    for hdr, (_, val) in zip(headers, row)
                    if val.strip()
                ]
                if pairs:
                    table_lines.append("[Table Row] " + " | ".join(pairs))
            else:
                vals = [val.strip() for _, val in row if val.strip()]
                if vals:
                    table_lines.append("[Table Row] " + " | ".join(vals))

        if table_lines:
            self._blocks.append("\n".join(table_lines))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag in _VOID_HTML_TAGS:
            if not self._is_skipped() and tag == "br":
                if self._table_stack and self._table_stack[-1].in_cell:
                    self._table_stack[-1].cell_parts.append(" ")
                else:
                    self._inline.append("\n")
            elif not self._is_skipped() and tag == "hr":
                self._flush_inline()
            return

        is_noise = (
            tag in _NOISE_HTML_TAGS
            or "hidden" in attr_map
            or attr_map.get("aria-hidden", "").strip().lower() == "true"
        )
        self._tag_stack.append((tag, is_noise))
        if self._is_skipped():
            return

        if self._table_stack:
            tbl = self._table_stack[-1]
            if tag == "tr":
                tbl.current_row = []
                return
            if tag in ("th", "td"):
                if tbl.current_row is None:
                    tbl.current_row = []
                tbl.in_cell = True
                tbl.cell_is_header = tag == "th"
                tbl.cell_parts.clear()
                return
            if tag == "table":
                # Nested table: push fresh table context cleanly.
                self._table_stack.append(_TableContext())
                return

        if tag in _HEADING_TAGS:
            self._flush_inline()
            self._heading_level = _HEADING_TAGS[tag]
        elif tag in ("ul", "ol"):
            self._flush_inline()
            self._list_stack.append([tag, 0])
        elif tag == "li":
            self._flush_inline()
            if self._list_stack:
                top = self._list_stack[-1]
                top[1] += 1
                indent = "  " * (len(self._list_stack) - 1)
                marker = f"{top[1]}. " if top[0] == "ol" else "- "
                self._active_li_prefix = f"{indent}{marker}"
            else:
                self._active_li_prefix = "- "
        elif tag == "table":
            self._flush_inline()
            self._table_stack.append(_TableContext())
        elif tag in _BLOCK_HTML_TAGS:
            self._flush_inline()
        elif tag == "a":
            self._link_href = self._meaningful_href(attr_map.get("href"))
            self._link_parts.clear()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_HTML_TAGS:
            return

        was_skipped = self._is_skipped()
        # Pop back to matching tag if present on stack; ignore stray end tags.
        match_idx = None
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx][0] == tag:
                match_idx = idx
                break
        if match_idx is None:
            return
        del self._tag_stack[match_idx:]
        if was_skipped and self._is_skipped():
            return
        if was_skipped:
            return

        if self._table_stack:
            tbl = self._table_stack[-1]
            if tag in ("th", "td") and tbl.in_cell:
                cell_text = self._clean_inline("".join(tbl.cell_parts))
                tbl.cell_parts.clear()
                if tbl.current_row is None:
                    tbl.current_row = []
                tbl.current_row.append((tbl.cell_is_header, cell_text))
                tbl.in_cell = False
                return
            if tag == "tr":
                if tbl.in_cell:
                    cell_text = self._clean_inline("".join(tbl.cell_parts))
                    tbl.cell_parts.clear()
                    if tbl.current_row is None:
                        tbl.current_row = []
                    tbl.current_row.append((tbl.cell_is_header, cell_text))
                    tbl.in_cell = False
                if tbl.current_row is not None:
                    tbl.rows.append(tbl.current_row)
                    tbl.current_row = None
                return
            if tag == "table":
                if tbl.current_row is not None:
                    tbl.rows.append(tbl.current_row)
                    tbl.current_row = None
                finished = self._table_stack.pop()
                self._flush_table(finished)
                return

        if tag == "a":
            link_text = self._clean_inline("".join(self._link_parts))
            href = self._link_href
            self._link_parts.clear()
            self._link_href = None
            if href and link_text and href not in link_text:
                self._inline.append(f" ({href}) ")
            elif href and not link_text:
                self._inline.append(f" {href} ")
            return

        if tag == "dt":
            self._inline.append(": ")
            return
        if tag in _HEADING_TAGS or tag in _BLOCK_HTML_TAGS or tag == "li":
            self._flush_inline()
        elif tag in ("ul", "ol"):
            self._flush_inline()
            if self._list_stack and self._list_stack[-1][0] == tag:
                self._list_stack.pop()

    def _push_text(self, text: str) -> None:
        if not text or self._is_skipped():
            return
        if self._table_stack and self._table_stack[-1].in_cell:
            self._table_stack[-1].cell_parts.append(text)
            return
        if self._link_href is not None:
            self._link_parts.append(text)
        self._inline.append(text)

    def handle_data(self, data: str) -> None:
        self._push_text(html_module.unescape(data))

    def handle_entityref(self, name: str) -> None:
        self._push_text(html_module.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self._push_text(html_module.unescape(f"&#{name};"))

    def finish(self) -> str:
        while self._table_stack:
            tbl = self._table_stack.pop()
            if tbl.in_cell:
                cell_text = self._clean_inline("".join(tbl.cell_parts))
                tbl.cell_parts.clear()
                if tbl.current_row is None:
                    tbl.current_row = []
                tbl.current_row.append((tbl.cell_is_header, cell_text))
                tbl.in_cell = False
            if tbl.current_row is not None:
                tbl.rows.append(tbl.current_row)
            self._flush_table(tbl)
        self._flush_inline()
        joined = "\n\n".join(b for b in self._blocks if b.strip())
        return _MULTI_NL_RE.sub("\n\n", joined).strip()


def extract_structured_html(raw_html: str) -> str:
    """Deterministically extract structured readable text from HTML.

    Preserves headings, paragraphs, nested ordered/unordered lists, header-cell
    table relationships, and meaningful resource URLs while stripping scripts,
    styles, navigation/header/footer noise, and tolerating malformed markup.
    """
    if not raw_html or not raw_html.strip():
        raise DocumentExtractionError("HTML content is empty")
    if len(raw_html) > MAX_HTML_INPUT_CHARS:
        raise DocumentExtractionError(
            f"HTML content too large ({len(raw_html)} chars > {MAX_HTML_INPUT_CHARS})"
        )

    parser = _StructuredHTMLParser()
    parser.feed(raw_html)
    parser.close()
    extracted = parser.finish()
    if not extracted:
        raise DocumentExtractionError(
            "No readable text remained after stripping HTML markup and boilerplate"
        )
    return extracted


async def extract_structured_html_async(raw_html: str) -> str:
    """Bounded offload wrapper so large HTML parses never block the event loop."""
    if not raw_html or not raw_html.strip():
        raise DocumentExtractionError("HTML content is empty")
    if len(raw_html) > MAX_HTML_INPUT_CHARS:
        raise DocumentExtractionError(
            f"HTML content too large ({len(raw_html)} chars > {MAX_HTML_INPUT_CHARS})"
        )
    if len(raw_html) > 50_000:
        return await run_cpu_bound(extract_structured_html, raw_html)
    return extract_structured_html(raw_html)


# ----------------------------------------------------------------------
# Stage B & C: Digital PDF Page Extraction + Bounded Scanned PDF OCR
# ----------------------------------------------------------------------


@dataclass
class PDFExtractionResult:
    """Structured extraction output + page-level evidence for PDFs."""

    text: str
    ocr_engine: str | None
    confidence: float | None
    page_map: list[dict[str, Any]]


def _open_pymupdf_doc(
    *, raw_bytes: bytes | None = None, file_path: Path | None = None
):
    import pymupdf

    try:
        if file_path is not None:
            doc = pymupdf.open(filename=str(file_path))
        elif raw_bytes is not None:
            if not raw_bytes:
                raise DocumentExtractionError("PDF payload is empty")
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        else:
            raise DocumentExtractionError("Either raw_bytes or file_path must be supplied")
    except DocumentExtractionError:
        raise
    except Exception as exc:
        raise DocumentExtractionError(
            f"Malformed or unreadable PDF document: {exc}"
        ) from exc

    if doc.is_encrypted:
        try:
            auth_ok = bool(doc.authenticate(""))
        except Exception:
            auth_ok = False
        if not auth_ok or doc.needs_pass:
            doc.close()
            raise DocumentExtractionError(
                "Encrypted PDF requires a password and cannot be extracted"
            )
    return doc


def _extract_page_digital_blocks(page: Any) -> str:
    """Extract sorted reading-order paragraph blocks from one PDF page."""
    try:
        blocks = page.get_text("blocks") or []
    except Exception as exc:
        raise DocumentExtractionError(
            f"Malformed PDF page stream: {exc}"
        ) from exc
    text_blocks = [
        b
        for b in blocks
        if len(b) >= 7 and b[6] == 0 and isinstance(b[4], str) and b[4].strip()
    ]
    text_blocks.sort(key=lambda b: (round(float(b[1]), 1), round(float(b[0]), 1)))
    paragraphs: list[str] = []
    for block in text_blocks:
        lines = [_WS_RE.sub(" ", line).strip() for line in block[4].splitlines()]
        cleaned = "\n".join(line for line in lines if line)
        if cleaned:
            paragraphs.append(sanitize_extracted_text(cleaned))
    return "\n\n".join(paragraphs).strip()


def _inspect_pdf_pages_sync(
    *,
    raw_bytes: bytes | None = None,
    file_path: Path | None = None,
    digital_max_pages: int = PDF_DIGITAL_MAX_PAGES,
    min_digital_chars: int = 50,
) -> list[dict[str, Any]]:
    """Inspect pages synchronously in worker pool without holding open handles."""
    doc = _open_pymupdf_doc(raw_bytes=raw_bytes, file_path=file_path)
    try:
        total_pages = len(doc)
        if total_pages == 0:
            raise DocumentExtractionError("PDF contains zero pages")

        pages: list[dict[str, Any]] = []
        limit = min(total_pages, max(1, digital_max_pages))
        for idx in range(limit):
            page = doc[idx]
            page_num = idx + 1
            digital_text = _extract_page_digital_blocks(page)
            image_count = len(page.get_images(full=False))
            drawing_count = len(page.get_drawings())
            text_len = len(digital_text.strip())

            needs_ocr = text_len < min_digital_chars and (
                image_count > 0 or drawing_count > 0
            )
            pages.append(
                {
                    "page_number": page_num,
                    "digital_text": digital_text,
                    "text_len": text_len,
                    "image_count": image_count,
                    "drawing_count": drawing_count,
                    "needs_ocr": needs_ocr,
                }
            )
        for idx in range(limit, total_pages):
            pages.append(
                {
                    "page_number": idx + 1,
                    "digital_text": "",
                    "text_len": 0,
                    "image_count": 0,
                    "drawing_count": 0,
                    "needs_ocr": False,
                    "skipped_limit": True,
                }
            )
        return pages
    finally:
        doc.close()


def _render_selected_pdf_pages_sync(
    *,
    raw_bytes: bytes | None = None,
    file_path: Path | None = None,
    page_numbers: list[int],
    dpi: int = OCR_RENDER_DPI,
    max_dim_px: int = OCR_MAX_RENDER_DIM_PX,
) -> list[tuple[int, bytes]]:
    """Render ONLY scanned pages at bounded resolution into PNG bytes."""
    import pymupdf

    if not page_numbers:
        return []
    doc = _open_pymupdf_doc(raw_bytes=raw_bytes, file_path=file_path)
    rendered: list[tuple[int, bytes]] = []
    try:
        base_scale = max(72, min(int(dpi), 300)) / 72.0
        for page_num in page_numbers:
            page = doc[page_num - 1]
            rect = page.rect
            max_side = max(float(rect.width), float(rect.height), 1.0)
            scale = min(base_scale, max_dim_px / max_side)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            rendered.append((page_num, pix.tobytes("png")))
        return rendered
    finally:
        doc.close()


def _assemble_pdf_extraction(page_records: list[dict[str, Any]]) -> PDFExtractionResult:
    """Build single canonical text + exact span evidence for every page."""
    chunks: list[str] = []
    cursor = 0
    page_map: list[dict[str, Any]] = []
    engines_used: set[str] = set()
    confidences: list[float] = []

    for rec in page_records:
        page_num = int(rec["page_number"])
        text = (rec.get("final_text") or "").strip()
        method = str(rec["method"])
        engine = rec.get("ocr_engine")
        conf = rec.get("confidence")

        if engine:
            engines_used.add(str(engine))
        if isinstance(conf, (int, float)):
            confidences.append(float(conf))

        if text:
            block = f"=== Page {page_num} ===\n{text}"
            if chunks:
                cursor += 2  # "\n\n" separator
            span_start = cursor
            span_end = cursor + len(block)
            chunks.append(block)
            cursor = span_end
        else:
            span_start = None
            span_end = None

        page_map.append(
            {
                "page_number": page_num,
                "method": method,
                "char_count": len(text),
                "image_count": int(rec.get("image_count", 0)),
                "ocr_engine": engine,
                "confidence": conf,
                "span_start": span_start,
                "span_end": span_end,
            }
        )

    full_text = "\n\n".join(chunks).strip()
    if not full_text:
        raise DocumentExtractionError(
            "PDF contains no extractable digital or OCR text"
        )

    doc_engine = ",".join(sorted(engines_used)) if engines_used else None
    doc_conf = (
        round(sum(confidences) / len(confidences), 3) if confidences else None
    )
    return PDFExtractionResult(
        text=full_text,
        ocr_engine=doc_engine,
        confidence=doc_conf,
        page_map=page_map,
    )


async def extract_pdf_document_async(
    *,
    raw_bytes: bytes | None = None,
    file_path: Path | None = None,
) -> PDFExtractionResult:
    """Extract digital & scanned PDF pages cleanly without blocking the event loop."""
    settings = get_settings()
    min_digital_chars = int(getattr(settings, "OCR_MIN_DIGITAL_TEXT_CHARS", 50))
    max_ocr_pages = max(1, int(getattr(settings, "OCR_MAX_PAGES", 10)))

    inspected = await run_cpu_bound(
        _inspect_pdf_pages_sync,
        raw_bytes=raw_bytes,
        file_path=file_path,
        digital_max_pages=PDF_DIGITAL_MAX_PAGES,
        min_digital_chars=min_digital_chars,
    )

    ocr_candidates = [p["page_number"] for p in inspected if p.get("needs_ocr")][:max_ocr_pages]
    ocr_results: dict[int, tuple[str, str | None, float | None, str]] = {}

    if ocr_candidates:
        try:
            async with ocr_workload_gate.acquire(
                limit=settings.OCR_MAX_CONCURRENCY,
                max_waiters=settings.OCR_MAX_QUEUE_WAITERS,
                timeout_seconds=settings.OCR_QUEUE_WAIT_TIMEOUT_SECONDS,
            ):
                rendered_pages = await run_cpu_bound(
                    _render_selected_pdf_pages_sync,
                    raw_bytes=raw_bytes,
                    file_path=file_path,
                    page_numbers=ocr_candidates,
                    dpi=OCR_RENDER_DPI,
                    max_dim_px=OCR_MAX_RENDER_DIM_PX,
                )
                for page_num, png_bytes in rendered_pages:
                    ocr_text = ""
                    ocr_conf: float | None = None
                    engine_used: str | None = None
                    try:
                        rapid_res = await run_cpu_bound(_extract_with_rapidocr, png_bytes)
                        if isinstance(rapid_res, tuple):
                            ocr_text, raw_conf = rapid_res[0], rapid_res[1]
                        else:
                            ocr_text, raw_conf = str(rapid_res or ""), None
                        ocr_text = (ocr_text or "").strip()
                        if ocr_text:
                            engine_used = "RAPIDOCR"
                            if isinstance(raw_conf, (int, float)) and float(raw_conf) > 0:
                                ocr_conf = round(float(raw_conf), 3)
                            else:
                                ocr_conf = None
                    except Exception as exc:
                        logger.warning(
                            "RapidOCR raised on page %s: %s", page_num, exc
                        )
                        ocr_text = ""

                    # Optional Vision fallback ONLY when keys are configured.
                    if not ocr_text and getattr(settings, "GROQ_API_KEY", ""):
                        vis_txt = (
                            await _extract_image_with_groq_vision(
                                png_bytes, "image/png"
                            )
                        ).strip()
                        if vis_txt:
                            ocr_text = vis_txt
                            engine_used = "GROQ_VISION"
                            ocr_conf = None
                    if not ocr_text and getattr(settings, "GOOGLE_API_KEY", ""):
                        vis_txt = (
                            await _extract_image_with_gemini_vision(
                                png_bytes, "image/png"
                            )
                        ).strip()
                        if vis_txt:
                            ocr_text = vis_txt
                            engine_used = "GEMINI_VISION"
                            ocr_conf = None

                    if ocr_text:
                        ocr_results[page_num] = (
                            ocr_text,
                            engine_used,
                            ocr_conf,
                            "OCR",
                        )
                    else:
                        ocr_results[page_num] = ("", None, None, "OCR_FAILED")
        except ConcurrencyLimitExceededError as exc:
            raise ExtractionOverloadError(str(exc)) from exc

    records: list[dict[str, Any]] = []
    for p in inspected:
        page_num = p["page_number"]
        if p.get("skipped_limit"):
            records.append(
                {
                    "page_number": page_num,
                    "method": "SKIPPED_LIMIT",
                    "image_count": 0,
                    "ocr_engine": None,
                    "confidence": None,
                    "final_text": "",
                }
            )
            continue

        if page_num in ocr_results:
            ocr_text, engine_used, ocr_conf, method = ocr_results[page_num]
            fallback_digital = (p.get("digital_text") or "").strip()
            if method == "OCR_FAILED" and fallback_digital:
                records.append(
                    {
                        "page_number": page_num,
                        "method": "PYMUPDF_DIGITAL",
                        "image_count": p["image_count"],
                        "ocr_engine": None,
                        "confidence": None,
                        "final_text": fallback_digital,
                    }
                )
            else:
                records.append(
                    {
                        "page_number": page_num,
                        "method": method,
                        "image_count": p["image_count"],
                        "ocr_engine": engine_used,
                        "confidence": ocr_conf,
                        "final_text": ocr_text,
                    }
                )
        elif (p.get("digital_text") or "").strip():
            records.append(
                {
                    "page_number": page_num,
                    "method": "PYMUPDF_DIGITAL",
                    "image_count": p["image_count"],
                    "ocr_engine": None,
                    "confidence": None,
                    "final_text": p["digital_text"],
                }
            )
        else:
            records.append(
                {
                    "page_number": page_num,
                    "method": "EMPTY",
                    "image_count": p["image_count"],
                    "ocr_engine": None,
                    "confidence": None,
                    "final_text": "",
                }
            )

    return _assemble_pdf_extraction(records)


# ----------------------------------------------------------------------
# Stage D: Lifecycle, Idempotency, Lock Guard & Cancellation Recovery
# ----------------------------------------------------------------------


_STALE_PROCESSING_SECONDS = 900  # 15 minutes
_HTML_SNIPPET_RE = re.compile(
    r"<\s*(?:!doctype|html|head|body|main|section|article|div|p|h[1-6]|table|ul|ol|li)\b",
    re.IGNORECASE,
)


@dataclass
class ExtractionRunResult:
    document: SchemeSourceDocument
    content: SchemeSourceContent
    reused: bool = False


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_naive() -> datetime:
    """Return naive UTC datetime for TIMESTAMP WITHOUT TIME ZONE columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _looks_like_html(content_type: str | None, raw_text: str) -> bool:
    if content_type and "html" in content_type.lower():
        return True
    snippet = (raw_text or "")[:2048]
    return bool(_HTML_SNIPPET_RE.search(snippet))


def _extract_plain_text_preserving_paragraphs(raw_text: str) -> str:
    if not raw_text or not raw_text.strip():
        raise DocumentExtractionError("Snapshot RAW text is empty")
    paragraphs: list[str] = []
    for block in re.split(r"\r?\n\s*\r?\n", raw_text.strip()):
        lines = [_WS_RE.sub(" ", line).strip() for line in block.splitlines()]
        cleaned = "\n".join(line for line in lines if line)
        if cleaned:
            paragraphs.append(cleaned)
    result = "\n\n".join(paragraphs).strip()
    if not result:
        raise DocumentExtractionError("Snapshot RAW text is empty")
    return result


async def upsert_extracted_content(
    db: AsyncSession,
    document: SchemeSourceDocument,
    *,
    extracted_text: str,
    extraction_version: str = CURRENT_EXTRACTION_VERSION,
    ocr_engine: str | None = None,
    confidence: float | None = None,
    page_map_json: list[dict[str, Any]] | None = None,
) -> SchemeSourceContent:
    """Create or update the single EXTRACTED_TEXT variant without duplicating rows."""
    lang = document.language or "en"
    existing = (
        await db.execute(
            select(SchemeSourceContent)
            .where(
                SchemeSourceContent.source_document_id == document.source_document_id,
                SchemeSourceContent.content_type == "EXTRACTED_TEXT",
                SchemeSourceContent.language == lang,
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    now = _utcnow()
    if existing is None:
        existing = SchemeSourceContent(
            source_document_id=document.source_document_id,
            content_type="EXTRACTED_TEXT",
            raw_content=extracted_text,
            language=lang,
            processing_status="PROCESSED",
            extraction_version=extraction_version,
            ocr_engine=ocr_engine,
            confidence=confidence,
            page_map_json=page_map_json,
            retrieved_at=document.retrieved_at or now,
        )
        db.add(existing)
    else:
        existing.raw_content = extracted_text
        existing.processing_status = "PROCESSED"
        existing.extraction_version = extraction_version
        existing.ocr_engine = ocr_engine
        existing.confidence = confidence
        existing.page_map_json = page_map_json
        existing.retrieved_at = document.retrieved_at or now
    await db.flush()
    return existing


async def _mark_extraction_failed_isolated(
    source_document_id: uuid.UUID, detail: str
) -> None:
    """Safely transition stuck PROCESSING rows to FAILED on task cancellation."""
    async with AsyncSessionLocal() as recovery_db:
        await recovery_db.execute(
            update(SchemeSourceDocument)
            .where(
                SchemeSourceDocument.source_document_id == source_document_id,
                SchemeSourceDocument.processing_status == "PROCESSING",
            )
            .values(
                processing_status="FAILED",
                error_detail=detail[:2000],
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
        )
        await recovery_db.commit()


async def extract_snapshot_document(
    db: AsyncSession,
    source_document_id: uuid.UUID,
    *,
    force: bool = False,
    commit_state_transitions: bool = False,
) -> ExtractionRunResult:
    """Run or reuse structured extraction for one SchemeSourceDocument.

    Lifecycle:
      - Reuse check: if already PROCESSED with CURRENT_EXTRACTION_VERSION and
        non-empty EXTRACTED_TEXT (and not force), returns existing variant.
      - Atomic claim: transitions non-PROCESSING (or stale PROCESSING) ->
        PROCESSING cleanly; concurrent callers get 409 Conflict.
      - Executes extraction off the event loop (PDF/OCR or structured HTML).
      - On success: upserts EXTRACTED_TEXT (preserving RAW and original PDF)
        and sets document processing_status='PROCESSED'.
      - On failure/cancellation: transitions PROCESSING -> FAILED with error
        detail while leaving any previous EXTRACTED_TEXT untouched so retries
        remain safe and non-destructive.
    """
    doc = await db.get(SchemeSourceDocument, source_document_id)
    if doc is None:
        raise DocumentExtractionError("Snapshot not found", status_code=404)

    lang = doc.language or "en"
    existing_extracted = (
        await db.execute(
            select(SchemeSourceContent)
            .where(
                SchemeSourceContent.source_document_id == source_document_id,
                SchemeSourceContent.content_type == "EXTRACTED_TEXT",
                SchemeSourceContent.language == lang,
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    if (
        not force
        and doc.processing_status == "PROCESSED"
        and existing_extracted is not None
        and existing_extracted.raw_content
        and existing_extracted.processing_status == "PROCESSED"
        and existing_extracted.extraction_version == CURRENT_EXTRACTION_VERSION
    ):
        return ExtractionRunResult(
            document=doc, content=existing_extracted, reused=True
        )

    stale_interval = timedelta(seconds=_STALE_PROCESSING_SECONDS)
    claimed = (
        await db.execute(
            update(SchemeSourceDocument)
            .where(
                SchemeSourceDocument.source_document_id == source_document_id,
                or_(
                    SchemeSourceDocument.processing_status != "PROCESSING",
                    SchemeSourceDocument.updated_at < (func.now() - stale_interval),
                ),
            )
            .values(
                processing_status="PROCESSING",
                error_detail=None,
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
            .returning(SchemeSourceDocument.source_document_id)
        )
    ).scalar_one_or_none()

    if claimed is None:
        raise DocumentExtractionError(
            "Document extraction is already in progress", status_code=409
        )

    if commit_state_transitions:
        await db.commit()
    else:
        await db.flush()
    await db.refresh(doc)

    try:
        ocr_engine: str | None = None
        confidence: float | None = None
        page_map_json: list[dict[str, Any]] | None = None

        if doc.storage_path:
            try:
                file_path = resolve_safe_storage_path(
                    get_settings().document_storage_path, doc.storage_path
                )
            except ValueError as exc:
                raise DocumentExtractionError(str(exc), status_code=400) from exc
            if not await run_io_bound(file_path.is_file):
                raise DocumentExtractionError(
                    "Stored PDF file not found on disk", status_code=404
                )
            pdf_res = await extract_pdf_document_async(file_path=file_path)
            extracted_text = pdf_res.text
            ocr_engine = pdf_res.ocr_engine
            confidence = pdf_res.confidence
            page_map_json = pdf_res.page_map
        else:
            raw_row = (
                await db.execute(
                    select(SchemeSourceContent)
                    .where(
                        SchemeSourceContent.source_document_id == source_document_id,
                        SchemeSourceContent.content_type == "RAW",
                    )
                    .order_by(SchemeSourceContent.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if raw_row is None or not (raw_row.raw_content or "").strip():
                raise DocumentExtractionError(
                    "Snapshot has no stored PDF file or RAW content to extract"
                )
            if _looks_like_html(doc.content_type, raw_row.raw_content):
                extracted_text = await extract_structured_html_async(
                    raw_row.raw_content
                )
            else:
                extracted_text = _extract_plain_text_preserving_paragraphs(
                    raw_row.raw_content
                )

        content_row = await upsert_extracted_content(
            db,
            doc,
            extracted_text=extracted_text,
            extraction_version=CURRENT_EXTRACTION_VERSION,
            ocr_engine=ocr_engine,
            confidence=confidence,
            page_map_json=page_map_json,
        )
        doc.processing_status = "PROCESSED"
        doc.error_detail = None
        if commit_state_transitions:
            await db.commit()
            await db.refresh(doc)
            await db.refresh(content_row)
        else:
            await db.flush()
        return ExtractionRunResult(document=doc, content=content_row, reused=False)
    except asyncio.CancelledError:
        recovery_msg = "Extraction cancelled or interrupted; safe to retry"
        if commit_state_transitions:
            await asyncio.shield(
                _mark_extraction_failed_isolated(source_document_id, recovery_msg)
            )
        else:
            doc.processing_status = "FAILED"
            doc.error_detail = recovery_msg
            await db.flush()
        raise
    except Exception as exc:
        err_msg = (
            exc.detail if isinstance(exc, DocumentExtractionError) else str(exc)
        )[:2000]
        if commit_state_transitions:
            await db.rollback()
            doc_reload = await db.get(SchemeSourceDocument, source_document_id)
            if doc_reload is not None:
                doc_reload.processing_status = "FAILED"
                doc_reload.error_detail = err_msg
                await db.commit()
        else:
            doc.processing_status = "FAILED"
            doc.error_detail = err_msg
            await db.flush()
        if isinstance(exc, DocumentExtractionError):
            raise
        raise DocumentExtractionError(f"Extraction failed: {exc}") from exc
