"""Focused regression tests for P2-C4A Async Workload Isolation.

Covers:
  - Event-loop responsiveness during offloaded CPU/OCR execution
  - Bounded concurrency limits, queue rejection (503), and queue timeouts
  - Task cancellation and exception cleanup (zero leaked permits/waiters)
  - Thread-safe cold-start and warm-start model singleton initialization
  - Preserved PDF/image extraction fallback order & confidence formatting
  - Upload validation (400/413/415), persistence, rollback cleanup & cache invalidation
  - Lifespan CPU executor shutdown & clean re-initialization
"""

from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException, UploadFile
from PIL import Image
import pymupdf
import pytest

from app.api.v1.chat import chat_with_document
from app.api.v1.documents import ocr_preview_for_profile, trigger_document_ocr
from app.config import get_settings
from app.models.auth import UserAccount
from app.models.document import CitizenDocument
from app.services import rag_service
from app.services.document_service import DocumentService
from app.services.ocr_service import OCRResult
from app.utils.async_offload import (
    BoundedAsyncGate,
    ConcurrencyLimitExceededError,
    ocr_workload_gate,
    run_cpu_bound,
    shutdown_cpu_executor,
)


def _make_pdf_bytes(text_body: str | None = None) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text_body:
        page.insert_text((50, 72), text_body, fontsize=11)
    else:
        img = Image.new("RGB", (200, 120), color=(250, 250, 250))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        page.insert_image(pymupdf.Rect(10, 10, 190, 110), stream=buf.getvalue())
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (200, 120), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_event_loop_stays_responsive_during_slow_ocr(tmp_path):
    """Event loop ticks continue smoothly while synchronous OCR runs in the worker pool."""
    ocr_workload_gate.reset_current_loop()
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    pdf_path = tmp_path / f"{doc_id}.pdf"
    pdf_path.write_bytes(_make_pdf_bytes("Digital income certificate text for citizen verification."))

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="INCOME_CERTIFICATE",
        original_filename="income.pdf",
        content_type="application/pdf",
        file_size=pdf_path.stat().st_size,
        storage_path=pdf_path.name,
        ocr_status="NOT_PROCESSED",
    )
    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="loop_test@example.com")

    def _slow_sync_ocr(*args, **kwargs):
        time.sleep(0.25)  # Simulates 250ms blocking Tesseract/PyMuPDF call
        return OCRResult(
            status="COMPLETED",
            extracted_text="Digital income certificate",
            engine_used="tesseract_ocr",
            page_count=1,
            char_count=26,
            processing_time_ms=250.0,
        )

    loop_lags_ms: list[float] = []
    stop_tick = asyncio.Event()

    async def _ticker():
        loop = asyncio.get_running_loop()
        while not stop_tick.is_set():
            t0 = loop.time()
            await asyncio.sleep(0.01)
            loop_lags_ms.append(max(0.0, (loop.time() - t0 - 0.01) * 1000.0))

    with (
        patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()),
        patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls,
        patch("app.api.v1.documents.OCRService") as mock_ocr_cls,
    ):
        mock_doc_svc = MagicMock()
        mock_doc_svc.get_document = AsyncMock(return_value=doc)
        mock_doc_svc.resolve_document_file = MagicMock(
            return_value=(pdf_path, "application/pdf", "income.pdf")
        )
        mock_doc_svc_cls.return_value = mock_doc_svc
        mock_ocr_cls.return_value.process_document_file = _slow_sync_ocr

        tick_task = asyncio.create_task(_ticker())
        try:
            res = await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)
        finally:
            stop_tick.set()
            await tick_task

    assert res["ocr_status"] == "COMPLETED"
    assert len(loop_lags_ms) >= 10
    assert max(loop_lags_ms) < 80.0, f"Event loop froze during OCR: max_lag={max(loop_lags_ms):.1f}ms"


@pytest.mark.asyncio
async def test_bounded_gate_enforces_concurrency_queue_rejection_and_timeout():
    """BoundedAsyncGate caps active slots, rejects overflow above max_waiters, and times out stalled queues."""
    gate = BoundedAsyncGate("test_ocr")
    in_flight = 0
    peak_in_flight = 0
    entered = asyncio.Event()
    release_first = asyncio.Event()

    async def _hold_slot():
        nonlocal in_flight, peak_in_flight
        async with gate.acquire(limit=1, max_waiters=1, timeout_seconds=0.5):
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            entered.set()
            await release_first.wait()
            in_flight -= 1

    t1 = asyncio.create_task(_hold_slot())
    await entered.wait()

    # Waiter #1 fills max_waiters=1
    t2 = asyncio.create_task(_hold_slot())
    await asyncio.sleep(0.02)

    # Waiter #2 exceeds max_waiters=1 -> immediate rejection
    with pytest.raises(ConcurrencyLimitExceededError, match="capacity reached"):
        async with gate.acquire(limit=1, max_waiters=1, timeout_seconds=0.5):
            pass

    release_first.set()
    await asyncio.gather(t1, t2)
    assert peak_in_flight == 1
    stats = gate.stats()
    assert stats["active"] == 0
    assert stats["waiting"] == 0
    assert stats["rejected_count"] == 1
    assert stats["completed_count"] == 2

    # Verify queue timeout raises cleanly without leaking permits
    gate.reset_current_loop()
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def _stall():
        async with gate.acquire(limit=1, max_waiters=2, timeout_seconds=0.5):
            started.set()
            await blocker.wait()

    s_task = asyncio.create_task(_stall())
    await started.wait()
    with pytest.raises(ConcurrencyLimitExceededError, match="timed out"):
        async with gate.acquire(limit=1, max_waiters=2, timeout_seconds=0.05):
            pass
    blocker.set()
    await s_task
    assert gate.stats()["timed_out_count"] == 1
    assert gate.stats()["active"] == 0


@pytest.mark.asyncio
async def test_gate_cancellation_and_exception_release_permits_and_map_503(tmp_path):
    """Cancelled waiters and exceptions never leak permits; overloaded /documents/{id}/ocr returns 503 cleanly."""
    gate = BoundedAsyncGate("cancel_gate")
    started = asyncio.Event()
    release = asyncio.Event()

    async def _holder():
        async with gate.acquire(limit=1, max_waiters=3, timeout_seconds=2.0):
            started.set()
            await release.wait()

    async def _queued_waiter():
        async with gate.acquire(limit=1, max_waiters=3, timeout_seconds=2.0):
            pass

    h = asyncio.create_task(_holder())
    await started.wait()
    w = asyncio.create_task(_queued_waiter())
    await asyncio.sleep(0.02)
    assert gate.stats()["waiting"] == 1
    w.cancel()
    with pytest.raises(asyncio.CancelledError):
        await w
    assert gate.stats()["waiting"] == 0
    release.set()
    await h
    assert gate.stats()["active"] == 0

    # Exception inside critical section still releases semaphore cleanly
    with pytest.raises(RuntimeError, match="boom"):
        async with gate.acquire(limit=1, max_waiters=1, timeout_seconds=1.0):
            raise RuntimeError("boom")
    assert gate.stats()["active"] == 0

    # ConcurrencyLimitExceededError maps to HTTP 503 + Retry-After before mutating ocr_status
    doc_id = uuid.uuid4()
    pdf_path = tmp_path / f"{doc_id}.pdf"
    pdf_path.write_bytes(_make_pdf_bytes("Valid text"))
    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=uuid.uuid4(),
        requirement_type="INCOME_CERTIFICATE",
        original_filename="inc.pdf",
        content_type="application/pdf",
        file_size=100,
        storage_path=pdf_path.name,
        ocr_status="NOT_PROCESSED",
    )
    db_mock = AsyncMock()
    user = UserAccount(user_id=uuid.uuid4(), email="busy@example.com")

    with (
        patch("app.api.v1.documents.require_same_citizen", new=AsyncMock()),
        patch("app.api.v1.documents.DocumentService") as mock_doc_svc_cls,
        patch.object(
            ocr_workload_gate,
            "acquire",
            side_effect=ConcurrencyLimitExceededError("busy"),
        ),
    ):
        mock_doc_svc = MagicMock()
        mock_doc_svc.get_document = AsyncMock(return_value=doc)
        mock_doc_svc.resolve_document_file = MagicMock(
            return_value=(pdf_path, "application/pdf", "inc.pdf")
        )
        mock_doc_svc_cls.return_value = mock_doc_svc

        with pytest.raises(HTTPException) as exc_info:
            await trigger_document_ocr(document_id=doc_id, db=db_mock, user=user)
        assert exc_info.value.status_code == 503
        assert exc_info.value.headers.get("Retry-After") == "2"
        assert doc.ocr_status == "NOT_PROCESSED"
        assert not db_mock.commit.called


def test_thread_safe_cold_and_warm_model_init_and_inference(monkeypatch):
    """Concurrent threads initialize FastEmbed and RapidOCR only once and serialize inference safely."""
    embed_init_calls = 0
    embed_concurrent_now = 0
    embed_peak_concurrent = 0
    rapid_init_calls = 0
    rapid_concurrent_now = 0
    rapid_peak_concurrent = 0

    class _FakeTextEmbedding:
        def __init__(self, model_name: str):
            nonlocal embed_init_calls
            time.sleep(0.05)  # Force concurrent race window on cold start
            embed_init_calls += 1

        def embed(self, texts):
            nonlocal embed_concurrent_now, embed_peak_concurrent
            embed_concurrent_now += 1
            embed_peak_concurrent = max(embed_peak_concurrent, embed_concurrent_now)
            time.sleep(0.02)
            embed_concurrent_now -= 1
            return [SimpleNamespace(tolist=lambda: [0.1] * 384) for _ in texts]

    class _FakeRapidOCR:
        def __init__(self):
            nonlocal rapid_init_calls
            time.sleep(0.05)
            rapid_init_calls += 1

        def __call__(self, image_bytes):
            nonlocal rapid_concurrent_now, rapid_peak_concurrent
            rapid_concurrent_now += 1
            rapid_peak_concurrent = max(rapid_peak_concurrent, rapid_concurrent_now)
            time.sleep(0.02)
            rapid_concurrent_now -= 1
            return [([[0, 0], [50, 0], [50, 20], [0, 20]], "INCOME 180000", 0.92)], 0.02

    monkeypatch.setattr(rag_service, "_embedder_instance", None)
    monkeypatch.setattr(rag_service, "_embedder_model_name", None)
    monkeypatch.setattr(rag_service, "_rapidocr_instance", None)

    fake_fastembed_mod = SimpleNamespace(TextEmbedding=_FakeTextEmbedding)
    fake_rapid_mod = SimpleNamespace(RapidOCR=_FakeRapidOCR)

    with patch.dict("sys.modules", {"fastembed": fake_fastembed_mod, "rapidocr_onnxruntime": fake_rapid_mod}):
        with ThreadPoolExecutor(max_workers=6) as pool:
            vecs_list = list(pool.map(lambda i: rag_service.embed_texts([f"query {i}"]), range(6)))
            ocr_list = list(pool.map(lambda _: rag_service._extract_with_rapidocr(b"fake"), range(6)))

        # Warm subsequent call reuses existing singletons
        warm_vecs = rag_service.embed_texts(["warm query"])
        warm_ocr = rag_service._extract_with_rapidocr(b"fake")

    assert embed_init_calls == 1
    assert rapid_init_calls == 1
    assert embed_peak_concurrent == 1
    assert rapid_peak_concurrent == 1
    assert all(len(v[0]) == 384 for v in vecs_list)
    assert len(warm_vecs[0]) == 384
    assert all("INCOME 180000" in txt and conf == 0.92 for txt, conf in ocr_list)
    assert warm_ocr[0] == "INCOME 180000"


@pytest.mark.asyncio
async def test_rag_retrieve_chunks_and_upload_fallback_order(tmp_path, monkeypatch):
    """RAG retrieval offloads embeddings cleanly; extract_text_from_upload runs in-memory & preserves privacy-first OCR/Vision fallback order."""
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        # 1. Digital PDF bypasses Vision/RapidOCR and never writes unencrypted bytes to disk
        digital_pdf = _make_pdf_bytes(
            "Government scholarship digital guidelines.\n"
            + ("Verified applicant eligibility criteria.\n" * 3)
        )
        with (
            patch.object(rag_service, "_extract_image_with_groq_vision", new=AsyncMock()) as m_groq,
            patch.object(rag_service, "_extract_image_with_gemini_vision", new=AsyncMock()) as m_gem,
            patch.object(rag_service, "_extract_with_rapidocr") as m_rapid,
        ):
            txt, saved = await rag_service.extract_text_from_upload(
                digital_pdf, "digital.pdf", "application/pdf"
            )
            assert "Government scholarship" in txt
            assert saved == ""
            m_groq.assert_not_called()
            m_gem.assert_not_called()
            m_rapid.assert_not_called()

        # 2a. Scanned PDF tries local RapidOCR first; high-confidence clear scan skips cloud Vision
        scanned_pdf = _make_pdf_bytes(None)
        clear_ocr = "Verified income certificate annual family income Rs 120000"
        with (
            patch.object(rag_service, "_extract_image_with_groq_vision", new=AsyncMock()) as m_groq,
            patch.object(rag_service, "_extract_image_with_gemini_vision", new=AsyncMock()) as m_gem,
            patch.object(rag_service, "_extract_with_rapidocr", return_value=(clear_ocr, 0.91)) as m_rapid,
        ):
            txt, saved = await rag_service.extract_text_from_upload(
                scanned_pdf, "clear_scan.pdf", "application/pdf"
            )
            assert txt == clear_ocr
            assert saved == ""
            assert m_rapid.call_count == 1
            m_groq.assert_not_called()
            m_gem.assert_not_called()

        # 2b. Scanned PDF with sparse local RapidOCR falls back Groq Vision -> Gemini Vision
        with (
            patch.object(rag_service, "_extract_image_with_groq_vision", new=AsyncMock(return_value="")) as m_groq,
            patch.object(rag_service, "_extract_image_with_gemini_vision", new=AsyncMock(return_value="")) as m_gem,
            patch.object(rag_service, "_extract_with_rapidocr", return_value=("SCANNED OCR TEXT", 0.88)) as m_rapid,
        ):
            txt, saved = await rag_service.extract_text_from_upload(
                scanned_pdf, "scan.pdf", "application/pdf"
            )
            assert txt == "SCANNED OCR TEXT"
            assert saved == ""
            assert m_rapid.call_count == 1
            assert m_groq.call_count == 1
            assert m_gem.call_count == 1

        # 3. Image pairs Vision + RapidOCR and formats Low OCR Confidence when Vision empty & conf < 0.70
        png = _make_png_bytes()
        with (
            patch.object(rag_service, "_extract_image_with_groq_vision", new=AsyncMock(return_value="Vision Marks 92%")),
            patch.object(rag_service, "_extract_with_rapidocr", return_value=("Marks | 92%", 0.85)),
        ):
            combined, _ = await rag_service.extract_text_from_upload(png, "img.png", "image/png")
            assert "[Vision Transcription]\nVision Marks 92%" in combined
            assert "[OCR Row Check (avg confidence: 0.85)]\nMarks | 92%" in combined

        with (
            patch.object(rag_service, "_extract_image_with_groq_vision", new=AsyncMock(return_value="")),
            patch.object(rag_service, "_extract_image_with_gemini_vision", new=AsyncMock(return_value="")),
            patch.object(rag_service, "_extract_with_rapidocr", return_value=("Blurry text", 0.55)),
        ):
            low_conf, _ = await rag_service.extract_text_from_upload(png, "blur.png", "image/png")
            assert low_conf.startswith("[Low OCR Confidence: 0.55")

        # 4. RAG retrieve_chunks calls offloaded embedding and returns RRF ranked chunks
        fake_row = {
            "chunk_id": uuid.uuid4(),
            "scheme_id": uuid.uuid4(),
            "chunk_type": "overview",
            "parent_text": "NSP Post-Matric SC Scheme details",
            "chunk_metadata": {"scheme_name": "NSP SC", "official_url": "https://scholarships.gov.in"},
        }
        mock_res_vec = MagicMock()
        mock_res_vec.mappings.return_value.all.return_value = [fake_row]
        mock_res_kw = MagicMock()
        mock_res_kw.mappings.return_value.all.return_value = []
        db_mock = MagicMock()
        db_mock.execute = AsyncMock(side_effect=[mock_res_vec, mock_res_kw])

        with patch.object(rag_service, "embed_texts", return_value=[[0.05] * 384]) as m_emb:
            chunks = await rag_service.retrieve_chunks(db_mock, "SC scholarship", top_k=5)
            m_emb.assert_called_once_with(["SC scholarship"])
            assert len(chunks) == 1
            assert chunks[0]["scheme_name"] == "NSP SC"
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_upload_validation_and_document_service_persistence(tmp_path, monkeypatch):
    """Upload size/type guards return 400/413/415 cleanly and DocumentService persists/cleans files & invalidates cache."""
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        # Bad extension -> 415 on /ocr-preview and /chat/upload
        bad_file = UploadFile(filename="malware.exe", file=io.BytesIO(b"MZ123"))
        with pytest.raises(HTTPException) as exc_415:
            await ocr_preview_for_profile(file=bad_file, doc_type="auto")
        assert exc_415.value.status_code == 415

        empty_file = UploadFile(filename="empty.png", file=io.BytesIO(b""))
        with pytest.raises(HTTPException) as exc_400:
            await chat_with_document(
                file=empty_file, message="hi", history="[]", citizen_id=None, db=AsyncMock(), current_user=None
            )
        assert exc_400.value.status_code == 400

        oversize_bytes = b"x" * (get_settings().MAX_DOCUMENT_FILE_SIZE_BYTES + 10)
        big_file = UploadFile(filename="huge.png", file=io.BytesIO(oversize_bytes))
        with pytest.raises(HTTPException) as exc_413:
            await ocr_preview_for_profile(file=big_file, doc_type="auto")
        assert exc_413.value.status_code == 413

        # DocumentService upload + rollback physical cleanup + delete invalidation
        citizen_id = uuid.uuid4()
        png_b64 = base64.b64encode(_make_png_bytes()).decode("ascii")

        # DB failure cleans up physically written file
        db_fail = MagicMock()
        db_fail.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: [])))
        db_fail.add = MagicMock()
        db_fail.commit = AsyncMock(side_effect=RuntimeError("db write error"))
        db_fail.rollback = AsyncMock()
        svc_fail = DocumentService(db_fail)
        with pytest.raises(RuntimeError, match="db write error"):
            await svc_fail.upload_document(citizen_id, "INCOME_CERTIFICATE", "income.png", "image/png", png_b64)
        leftover_files = list((tmp_path / str(citizen_id)).glob("*")) if (tmp_path / str(citizen_id)).exists() else []
        assert leftover_files == []

        # Happy upload + delete invalidates recommendations cache & deletes physical file
        db_ok = MagicMock()
        db_ok.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: [])))
        db_ok.add = MagicMock()
        db_ok.commit = AsyncMock()
        db_ok.refresh = AsyncMock()
        db_ok.delete = AsyncMock()
        svc_ok = DocumentService(db_ok)
        with patch("app.services.document_service.invalidate_recommendations_for_citizen", new=AsyncMock()) as m_inv:
            created = await svc_ok.upload_document(
                citizen_id, "INCOME_CERTIFICATE", "income.png", "image/png", png_b64
            )
            disk_file = tmp_path / created.storage_path
            assert disk_file.is_file()
            assert m_inv.await_count == 1

            db_del = MagicMock()
            db_del.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(first=lambda: created)))
            db_del.delete = AsyncMock()
            db_del.commit = AsyncMock()
            svc_del = DocumentService(db_del)
            deleted = await svc_del.delete_document(citizen_id, uuid.uuid4())
            assert deleted is True
            assert not disk_file.exists()
            assert m_inv.await_count == 2
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_cpu_executor_shutdown_and_recreation():
    """shutdown_cpu_executor shuts down pool cleanly and subsequent calls recreate a working executor."""
    res1 = await run_cpu_bound(lambda x: x + 1, 41)
    assert res1 == 42
    shutdown_cpu_executor(wait=True)
    res2 = await run_cpu_bound(lambda x: x * 2, 21)
    assert res2 == 42
