"""
Batch 2A Tests: Structured Document Extraction Engine (HTML, Digital PDF,
Scanned PDF OCR, Bounded Async Offload, Lifecycle & Evidence Integrity).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.services import document_extraction_service as des
from app.services.document_extraction_service import (
    CURRENT_EXTRACTION_VERSION,
    MAX_HTML_INPUT_CHARS,
    DocumentExtractionError,
    ExtractionOverloadError,
    extract_pdf_document_async,
    extract_snapshot_document,
    extract_structured_html,
    extract_structured_html_async,
)
from app.services.document_service import delete_physical_file, resolve_safe_storage_path
from app.services.ingestion_service import store_source_pdf_file
from app.utils.async_offload import ocr_workload_gate

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


# ----------------------------------------------------------------------
# Stage A: Structured HTML Extraction
# ----------------------------------------------------------------------


def test_html_extracts_headings_paragraphs_and_removes_noise():
    raw_html = """
    <html>
      <head>
        <title>Scheme Portal</title>
        <style>.banner { color: red; }</style>
        <script>console.log('tracking_secret_payload');</script>
      </head>
      <body>
        <nav><a href="/home">Home</a> | <a href="/login">Login</a></nav>
        <header>Navigation Banner Noise</header>
        <main>
          <h1>Post Matric Scholarship</h1>
          <h2>Eligibility Criteria</h2>
          <p>Applicant must be a permanent resident of Maharashtra.</p>
          <p>Read the <a href="https://mahadbt.maharashtra.gov.in/docs/GR2025.pdf">Official GR</a> carefully.</p>
          <div aria-hidden="true">Hidden screen reader decoy</div>
          <div hidden>Hidden attribute decoy</div>
        </main>
        <footer>Copyright 2026 Portal Footer</footer>
      </body>
    </html>
    """
    text = extract_structured_html(raw_html)
    assert "# Post Matric Scholarship" in text
    assert "## Eligibility Criteria" in text
    assert "Applicant must be a permanent resident of Maharashtra." in text
    assert "https://mahadbt.maharashtra.gov.in/docs/GR2025.pdf" in text
    # Noise subtrees must be stripped cleanly.
    for noise in (
        "tracking_secret_payload",
        "color: red",
        "Navigation Banner Noise",
        "Portal Footer",
        "Hidden screen reader decoy",
        "Hidden attribute decoy",
        "/login",
    ):
        assert noise not in text


def test_html_preserves_nested_lists():
    raw_html = """
    <section>
      <h2>Required Documents</h2>
      <ol>
        <li>Identity Proof
          <ul>
            <li>Aadhaar Card</li>
            <li>Voter ID</li>
          </ul>
        </li>
        <li>Income Certificate</li>
      </ol>
    </section>
    """
    text = extract_structured_html(raw_html)
    assert "1. Identity Proof" in text
    assert "  - Aadhaar Card" in text
    assert "  - Voter ID" in text
    assert "2. Income Certificate" in text


def test_html_preserves_table_headers_and_cells():
    raw_html = """
    <table>
      <thead>
        <tr><th>Category</th><th>Annual Income Limit</th><th>Benefit</th></tr>
      </thead>
      <tbody>
        <tr><td>SC</td><td>Rs. 2,50,000</td><td>100% Tuition Fee</td></tr>
        <tr><td>OBC</td><td>Rs. 1,50,000</td><td>50% Maintenance</td></tr>
      </tbody>
    </table>
    """
    text = extract_structured_html(raw_html)
    assert "[Table Row] Category: SC | Annual Income Limit: Rs. 2,50,000 | Benefit: 100% Tuition Fee" in text
    assert "[Table Row] Category: OBC | Annual Income Limit: Rs. 1,50,000 | Benefit: 50% Maintenance" in text


def test_html_handles_malformed_markup_and_limits():
    malformed = "<div><h1>Unclosed Heading<p>First para<p>Second para<ul><li>Item 1<li>Item 2<script>bad()</script></div>"
    text = extract_structured_html(malformed)
    assert "# Unclosed Heading" in text
    assert "First para" in text
    assert "Second para" in text
    assert "- Item 1" in text
    assert "- Item 2" in text
    assert "bad()" not in text

    with pytest.raises(DocumentExtractionError, match="empty"):
        extract_structured_html("   ")

    with pytest.raises(DocumentExtractionError, match="too large"):
        extract_structured_html("<p>" + ("a" * MAX_HTML_INPUT_CHARS))


@pytest.mark.asyncio
async def test_large_html_offloads_cleanly():
    large_html = "<main><h1>Big Portal</h1>" + ("<p>Income limit Rs 100000.</p>" * 3000) + "</main>"
    assert len(large_html) > 50_000
    text = await extract_structured_html_async(large_html)
    assert text.startswith("# Big Portal")
    assert "Income limit Rs 100000." in text


# ----------------------------------------------------------------------
# PDF Builders
# ----------------------------------------------------------------------


def _build_pdf(pages: list[dict]) -> bytes:
    """Create deterministic multi-page digital/empty/image PDFs via PyMuPDF."""
    doc = pymupdf.open()
    try:
        for spec in pages:
            page = doc.new_page()
            kind = spec["kind"]
            if kind == "text":
                page.insert_text((72, 72), spec["text"])
            elif kind == "empty":
                pass
            elif kind == "scanned":
                tmp_doc = pymupdf.open()
                try:
                    tp = tmp_doc.new_page(width=240, height=100)
                    tp.insert_text((20, 50), spec.get("rendered_text", "Scanned GR Clause"))
                    pix = tp.get_pixmap(dpi=72)
                    img_bytes = pix.tobytes("png")
                finally:
                    tmp_doc.close()
                page.insert_image(pymupdf.Rect(50, 50, 290, 150), stream=img_bytes)
        return doc.tobytes()
    finally:
        doc.close()


def _build_encrypted_pdf(password: str = "secret123") -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_text((72, 72), "Confidential government resolution text.")
        return doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw="owner_" + password,
        )
    finally:
        doc.close()


# ----------------------------------------------------------------------
# Stage B: Digital PDF Page Extraction
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_digital_pdf_multipage_preserves_pages_paragraphs_and_empty_pages():
    pdf_bytes = _build_pdf(
        [
            {
                "kind": "text",
                "text": "Page One Heading\n\nApplicant must reside in Maharashtra for domicile benefits.",
            },
            {"kind": "empty"},
            {
                "kind": "text",
                "text": "Page Three Heading\n\nAnnual family income must be at most 250000 INR.",
            },
        ]
    )
    res = await extract_pdf_document_async(raw_bytes=pdf_bytes)
    assert res.ocr_engine is None
    assert res.confidence is None
    assert len(res.page_map) == 3

    p1, p2, p3 = res.page_map
    assert p1["page_number"] == 1 and p1["method"] == "PYMUPDF_DIGITAL"
    assert p2["page_number"] == 2 and p2["method"] == "EMPTY" and p2["char_count"] == 0
    assert p2["span_start"] is None and p2["span_end"] is None
    assert p3["page_number"] == 3 and p3["method"] == "PYMUPDF_DIGITAL"

    assert "Applicant must reside in Maharashtra" in res.text[p1["span_start"] : p1["span_end"]]
    assert "250000 INR" in res.text[p3["span_start"] : p3["span_end"]]
    assert "=== Page 1 ===" in res.text
    assert "=== Page 3 ===" in res.text


@pytest.mark.asyncio
async def test_malformed_and_encrypted_pdfs_raise_controlled_errors():
    with pytest.raises(DocumentExtractionError, match="Malformed or unreadable"):
        await extract_pdf_document_async(raw_bytes=b"%PDF-1.4\ncorrupted-binary-stream")

    encrypted = _build_encrypted_pdf("pass123")
    with pytest.raises(DocumentExtractionError, match="Encrypted PDF"):
        await extract_pdf_document_async(raw_bytes=encrypted)


# ----------------------------------------------------------------------
# Stage C: Scanned PDF OCR & Mixed Pages
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mixed_pdf_runs_ocr_only_on_scanned_pages(monkeypatch):
    pdf_bytes = _build_pdf(
        [
            {
                "kind": "text",
                "text": "Digital policy text exceeding fifty characters so OCR is skipped automatically on page one.",
            },
            {"kind": "scanned"},
        ]
    )
    ocr_calls: list[int] = []
    orig_render = des._render_selected_pdf_pages_sync

    def spy_render(**kwargs):
        ocr_calls.extend(kwargs["page_numbers"])
        return orig_render(**kwargs)

    monkeypatch.setattr(des, "_render_selected_pdf_pages_sync", spy_render)
    monkeypatch.setattr(
        des,
        "_extract_with_rapidocr",
        lambda png: ("Scanned Page Two: Age must be >= 18 years.", 0.912),
    )

    res = await extract_pdf_document_async(raw_bytes=pdf_bytes)
    assert ocr_calls == [2]  # Digital page 1 was NOT OCR'd.
    assert res.ocr_engine == "RAPIDOCR"
    assert res.confidence == 0.912
    assert res.page_map[0]["method"] == "PYMUPDF_DIGITAL"
    assert res.page_map[1]["method"] == "OCR"
    assert res.page_map[1]["ocr_engine"] == "RAPIDOCR"
    assert res.page_map[1]["confidence"] == 0.912
    assert "Age must be >= 18 years." in res.text


@pytest.mark.asyncio
async def test_scanned_pdf_missing_confidence_never_fabricated(monkeypatch):
    pdf_bytes = _build_pdf([{"kind": "scanned"}])

    # Provider returns text without confidence score -> confidence must remain None.
    monkeypatch.setattr(
        des,
        "_extract_with_rapidocr",
        lambda png: ("Official Resolution Text without confidence", None),
    )

    res = await extract_pdf_document_async(raw_bytes=pdf_bytes)
    assert res.ocr_engine == "RAPIDOCR"
    assert res.confidence is None
    assert res.page_map[0]["confidence"] is None


@pytest.mark.asyncio
async def test_scanned_pdf_ocr_failure_does_not_mark_success(monkeypatch):
    pdf_bytes = _build_pdf([{"kind": "scanned"}])
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    get_settings.cache_clear()

    def broken_ocr(png):
        raise RuntimeError("ONNX runtime failure")

    monkeypatch.setattr(des, "_extract_with_rapidocr", broken_ocr)

    with pytest.raises(DocumentExtractionError, match="no extractable"):
        await extract_pdf_document_async(raw_bytes=pdf_bytes)


@pytest.mark.asyncio
async def test_ocr_executor_overload_returns_503_overload_error(monkeypatch):
    pdf_bytes = _build_pdf([{"kind": "scanned"}])
    ocr_workload_gate.reset_current_loop()
    monkeypatch.setenv("OCR_MAX_CONCURRENCY", "1")
    monkeypatch.setenv("OCR_MAX_QUEUE_WAITERS", "0")
    get_settings.cache_clear()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold_slot():
        async with ocr_workload_gate.acquire(limit=1, max_waiters=0, timeout_seconds=1.0):
            entered.set()
            await release.wait()

    holder = asyncio.create_task(hold_slot())
    await entered.wait()
    try:
        with pytest.raises(ExtractionOverloadError) as exc_info:
            await extract_pdf_document_async(raw_bytes=pdf_bytes)
        assert exc_info.value.status_code == 503
    finally:
        release.set()
        await holder
        ocr_workload_gate.reset_current_loop()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ocr_offload_keeps_event_loop_responsive(monkeypatch):
    pdf_bytes = _build_pdf([{"kind": "scanned"}])

    def slow_ocr(png):
        time.sleep(0.25)
        return "Slow OCR result completed cleanly", 0.88

    monkeypatch.setattr(des, "_extract_with_rapidocr", slow_ocr)

    ticks = 0

    async def ticker():
        nonlocal ticks
        for _ in range(10):
            await asyncio.sleep(0.02)
            ticks += 1

    tick_task = asyncio.create_task(ticker())
    res = await extract_pdf_document_async(raw_bytes=pdf_bytes)
    await tick_task
    assert "Slow OCR result" in res.text
    assert ticks >= 5  # Event loop stayed responsive while OCR ran in worker thread.


# ----------------------------------------------------------------------
# Stage D: Lifecycle, Concurrency, Cancellation & Integrity (DB + HTTP)
# ----------------------------------------------------------------------


def _run_sync(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _make_admin() -> dict:
    email = f"batch2a.test.{uuid.uuid4().hex[:8]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="x")
            s.add(user)
            await s.flush()
            s.add(UserRole(user_id=user.user_id, role="ADMIN"))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=1)
            await s.commit()
            state["user_id"] = user.user_id
            state["token"] = token

    _run_sync(make())
    return state


def _cleanup_admin(state: dict) -> None:
    async def cleanup():
        async with _TestSession() as s:
            uid = state["user_id"]
            await s.execute(delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == uid))
            await s.execute(delete(UserSession).where(UserSession.user_id == uid))
            await s.execute(delete(UserRole).where(UserRole.user_id == uid))
            await s.execute(delete(UserAccount).where(UserAccount.user_id == uid))
            await s.commit()

    _run_sync(cleanup())


async def _drop_source_async(
    source_ids: list[uuid.UUID], storage_base: Path | None = None
) -> None:
    async with _TestSession() as s:
        doc_ids: list[uuid.UUID] = []
        storage_paths: list[str] = []
        if source_ids:
            rows = (
                await s.execute(
                    select(
                        SchemeSourceDocument.source_document_id,
                        SchemeSourceDocument.storage_path,
                    ).where(SchemeSourceDocument.source_id.in_(source_ids))
                )
            ).all()
            doc_ids = [r[0] for r in rows]
            storage_paths = [r[1] for r in rows if r[1]]
        all_ids = list(source_ids) + doc_ids
        if all_ids:
            await s.execute(
                delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(all_ids))
            )
        if source_ids:
            await s.execute(
                delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
            )
        await s.commit()
        base = storage_base or get_settings().document_storage_path
        for rel in storage_paths:
            delete_physical_file(base, rel)


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch) -> Path:
    storage_dir = tmp_path / "batch2a_storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()
    try:
        yield storage_dir
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_lifecycle_pending_processing_failed_retry_and_reuse(
    isolated_storage, monkeypatch
):
    """Test PENDING->PROCESSING->FAILED->retry->PROCESSED, concurrency lock,
    non-destructive failed retry, and idempotent reuse."""
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = _build_pdf([{"kind": "scanned"}])
    observed_states: list[str] = []

    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"Batch2A Lifecycle {marker}",
            source_type="GOVERNMENT_PDF",
            base_url=f"https://b2a-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.flush()
        doc_id = uuid.uuid4()
        rel_path, sha, length = await store_source_pdf_file(
            src.source_id, doc_id, pdf_bytes, filename="lifecycle.pdf"
        )
        doc = SchemeSourceDocument(
            source_document_id=doc_id,
            source_id=src.source_id,
            document_name=f"lifecycle-{marker}",
            document_url=f"https://b2a-{marker}.maharashtra.gov.in/lifecycle.pdf",
            language="en",
            version=1,
            content_hash=sha,
            content_length=length,
            content_type="application/pdf",
            storage_path=rel_path,
            processing_status="PENDING",
            ingestion_mode="URL_FETCH",
        )
        s.add(doc)
        await s.commit()
        source_id = src.source_id

    try:
        # 1. Fail on first extraction -> PENDING -> PROCESSING -> FAILED.
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        get_settings.cache_clear()
        monkeypatch.setattr(des, "_extract_with_rapidocr", lambda png: ("", 0.0))

        async with _TestSession() as s1:
            with pytest.raises(DocumentExtractionError):
                await extract_snapshot_document(
                    s1, doc_id, commit_state_transitions=True
                )

        async with _TestSession() as check_s:
            after_fail = await check_s.get(SchemeSourceDocument, doc_id)
            assert after_fail.processing_status == "FAILED"
            assert after_fail.error_detail

        # 2. Retry succeeds and exposes intermediate PROCESSING + concurrent 409 lock!
        started = asyncio.Event()
        release = asyncio.Event()
        orig_extract_pdf = des.extract_pdf_document_async

        async def paused_extract_pdf(**kwargs):
            started.set()
            await release.wait()
            return des.PDFExtractionResult(
                text="=== Page 1 ===\nEligibility: Permanent domicile in Maharashtra required.",
                ocr_engine="RAPIDOCR",
                confidence=0.94,
                page_map=[
                    {
                        "page_number": 1,
                        "method": "OCR",
                        "char_count": 57,
                        "image_count": 1,
                        "ocr_engine": "RAPIDOCR",
                        "confidence": 0.94,
                        "span_start": 0,
                        "span_end": 72,
                    }
                ],
            )

        monkeypatch.setattr(des, "extract_pdf_document_async", paused_extract_pdf)

        async def worker_retry():
            async with _TestSession() as s_w:
                return await extract_snapshot_document(
                    s_w, doc_id, commit_state_transitions=True
                )

        task_a = asyncio.create_task(worker_retry())
        try:
            await asyncio.wait_for(started.wait(), timeout=5.0)

            # Verify DB visibly holds PROCESSING and concurrent caller gets 409!
            async with _TestSession() as s_obs:
                mid_doc = await s_obs.get(SchemeSourceDocument, doc_id)
                observed_states.append(mid_doc.processing_status)
                with pytest.raises(DocumentExtractionError) as lock_exc:
                    await extract_snapshot_document(
                        s_obs, doc_id, commit_state_transitions=True
                    )
                assert lock_exc.value.status_code == 409
        finally:
            release.set()

        run_res = await task_a
        assert observed_states == ["PROCESSING"]
        assert run_res.document.processing_status == "PROCESSED"
        assert run_res.reused is False

        # 3. Repeated extraction without force reuses existing content without duplicating rows.
        async with _TestSession() as s_reuse:
            reused_res = await extract_snapshot_document(
                s_reuse, doc_id, force=False, commit_state_transitions=True
            )
            assert reused_res.reused is True
            rows = (
                await s_reuse.execute(
                    select(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id == doc_id,
                        SchemeSourceContent.content_type == "EXTRACTED_TEXT",
                    )
                )
            ).scalars().all()
            assert len(rows) == 1
            prior_text = rows[0].raw_content

        # 4. Failed forced retry does NOT destroy previous successful EXTRACTED_TEXT!
        async def failing_retry_pdf(**kwargs):
            raise DocumentExtractionError("Simulated transient OCR crash on retry")

        monkeypatch.setattr(des, "extract_pdf_document_async", failing_retry_pdf)
        async with _TestSession() as s_fail_retry:
            with pytest.raises(DocumentExtractionError, match="Simulated transient"):
                await extract_snapshot_document(
                    s_fail_retry, doc_id, force=True, commit_state_transitions=True
                )

        async with _TestSession() as s_verify:
            rows_after = (
                await s_verify.execute(
                    select(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id == doc_id,
                        SchemeSourceContent.content_type == "EXTRACTED_TEXT",
                    )
                )
            ).scalars().all()
            assert len(rows_after) == 1
            assert rows_after[0].raw_content == prior_text

            # Original PDF file remained byte-for-byte unchanged on disk.
            stored = resolve_safe_storage_path(isolated_storage, rel_path)
            assert hashlib.sha256(stored.read_bytes()).hexdigest() == sha

        monkeypatch.setattr(des, "extract_pdf_document_async", orig_extract_pdf)
    finally:
        await _drop_source_async([source_id], storage_base=isolated_storage)


@pytest.mark.asyncio
async def test_cancellation_recovers_processing_state_for_safe_retry(
    isolated_storage, monkeypatch
):
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = _build_pdf([{"kind": "text", "text": "Cancellation recovery test " * 4}])

    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"Batch2A Cancel {marker}",
            source_type="GOVERNMENT_PDF",
            base_url=f"https://cancel-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.flush()
        doc_id = uuid.uuid4()
        rel_path, sha, length = await store_source_pdf_file(
            src.source_id, doc_id, pdf_bytes, filename="cancel.pdf"
        )
        s.add(
            SchemeSourceDocument(
                source_document_id=doc_id,
                source_id=src.source_id,
                document_name=f"cancel-{marker}",
                document_url=f"https://cancel-{marker}.maharashtra.gov.in/cancel.pdf",
                language="en",
                version=1,
                content_hash=sha,
                content_length=length,
                content_type="application/pdf",
                storage_path=rel_path,
                processing_status="PENDING",
                ingestion_mode="URL_FETCH",
            )
        )
        await s.commit()
        source_id = src.source_id

    try:
        entered = asyncio.Event()
        orig_extract_pdf = des.extract_pdf_document_async

        async def blocking_extract(**kwargs):
            entered.set()
            await asyncio.sleep(30)

        monkeypatch.setattr(des, "extract_pdf_document_async", blocking_extract)

        async def run_and_cancel():
            async with _TestSession() as s1:
                await extract_snapshot_document(
                    s1, doc_id, commit_state_transitions=True
                )

        task = asyncio.create_task(run_and_cancel())
        await asyncio.wait_for(entered.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Must NOT remain stuck at PROCESSING after cancellation.
        async with _TestSession() as s_chk:
            after_cancel = await s_chk.get(SchemeSourceDocument, doc_id)
            assert after_cancel.processing_status == "FAILED"
            assert "cancelled" in (after_cancel.error_detail or "").lower()

        # Subsequent retry succeeds cleanly.
        monkeypatch.setattr(des, "extract_pdf_document_async", orig_extract_pdf)
        async with _TestSession() as s_retry:
            recovered = await extract_snapshot_document(
                s_retry, doc_id, commit_state_transitions=True
            )
            assert recovered.document.processing_status == "PROCESSED"
            assert "Cancellation recovery test" in recovered.content.raw_content
    finally:
        await _drop_source_async([source_id], storage_base=isolated_storage)


def test_http_extract_endpoint_preserves_original_raw_language_and_evidence(
    monkeypatch,
):
    """Verify POST /snapshots/{id}/extract for non-English HTML preserving RAW untouched."""
    from fastapi.testclient import TestClient

    admin = _make_admin()
    marker = uuid.uuid4().hex[:8]
    marathi_html = (
        f"<html><body><h1>योजना {marker}</h1>"
        "<p>अर्जदार महाराष्ट्राचा कायमचा रहिवासी असावा.</p>"
        "<script>ignore_me()</script></body></html>"
    )
    created_sources: list[uuid.UUID] = []

    async def seed():
        async with _TestSession() as s:
            src = SchemeSource(
                source_name=f"Batch2A Marathi HTML {marker}",
                source_type="GOVERNMENT_WEBSITE",
                base_url=f"https://mr-{marker}.maharashtra.gov.in/",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            doc = SchemeSourceDocument(
                source_id=src.source_id,
                document_name=f"marathi-{marker}",
                document_url=f"https://mr-{marker}.maharashtra.gov.in/scheme.html",
                language="mr",
                version=1,
                content_hash=hashlib.sha256(marathi_html.encode("utf-8")).hexdigest(),
                content_type="text/html; charset=utf-8",
                processing_status="PENDING",
                ingestion_mode="URL_FETCH",
            )
            s.add(doc)
            await s.flush()
            s.add(
                SchemeSourceContent(
                    source_document_id=doc.source_document_id,
                    content_type="RAW",
                    raw_content=marathi_html,
                    language="mr",
                    processing_status="PENDING",
                    extraction_version="raw-v1",
                )
            )
            await s.commit()
            return src.source_id, doc.source_document_id

    src_id, doc_id = _run_sync(seed())
    created_sources.append(src_id)

    try:
        with TestClient(app) as client:
            assert client.post(f"/api/v1/admin/snapshots/{doc_id}/extract").status_code == 401

            resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert resp.status_code == 200, resp.text
            payload = resp.json()
            assert payload["processing_status"] == "PROCESSED"
            assert payload["extraction_version"] == CURRENT_EXTRACTION_VERSION
            assert payload["reused"] is False

            content_resp = client.get(
                f"/api/v1/admin/snapshots/{doc_id}/content",
                headers={"Authorization": f"Bearer {admin['token']}"},
            ).json()
            by_type = {c["content_type"]: c for c in content_resp["contents"]}
            assert by_type["RAW"]["raw_content"] == marathi_html
            assert "अर्जदार महाराष्ट्राचा कायमचा रहिवासी असावा." in by_type["EXTRACTED_TEXT"]["raw_content"]
            assert "ignore_me()" not in by_type["EXTRACTED_TEXT"]["raw_content"]
    finally:
        _run_sync(_drop_source_async(created_sources))
        _cleanup_admin(admin)
