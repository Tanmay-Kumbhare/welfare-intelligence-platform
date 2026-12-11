"""
Batch 1B Tests: raw_resource_url Preservation, Persistent PDF Storage,
URL-Fetched PDF Persistence, Manual PDF Upload, and Manual Official Text.
"""

from __future__ import annotations

import asyncio
import hashlib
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
    SchemeSourceResource,
)
from app.repositories.auth_repository import AuthRepository
from app.services import ingestion_service
from app.services.document_service import delete_physical_file, resolve_safe_storage_path
from app.services.rule_provenance_service import sentences_for_document

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _make_pdf_bytes(text: str) -> bytes:
    """Build a valid in-memory PDF with selectable text via PyMuPDF."""
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_text((72, 72), text)
        return doc.tobytes()
    finally:
        doc.close()


def _make_admin(role: str | None = "ADMIN") -> dict:
    email = f"batch1b.test.{uuid.uuid4().hex[:8]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="x")
            s.add(user)
            await s.flush()
            if role:
                s.add(UserRole(user_id=user.user_id, role=role))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=1)
            await s.commit()
            state["user_id"] = user.user_id
            state["token"] = token

    _run(make())
    return state


@pytest.fixture(scope="module")
def viewer_state():
    state = _make_admin(role=None)
    yield state
    _cleanup_admin(state)


def _cleanup_admin(state: dict) -> None:
    async def cleanup():
        async with _TestSession() as s:
            uid = state["user_id"]
            await s.execute(delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == uid))
            await s.execute(delete(UserSession).where(UserSession.user_id == uid))
            await s.execute(delete(UserRole).where(UserRole.user_id == uid))
            await s.execute(delete(UserAccount).where(UserAccount.user_id == uid))
            await s.commit()

    _run(cleanup())


def _drop_sources(
    source_ids: list[uuid.UUID],
    entity_ids: list[uuid.UUID] | None = None,
    storage_base: Path | None = None,
) -> None:
    async def cleanup():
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
            all_ids = list(source_ids) + list(entity_ids or []) + doc_ids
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
            for rel_path in storage_paths:
                delete_physical_file(base, rel_path)

    _run(cleanup())


@pytest.fixture(scope="module")
def admin_state():
    state = _make_admin()
    yield state
    _cleanup_admin(state)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


def _headers(state: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {state['token']}"}


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch) -> Path:
    storage_dir = tmp_path / "doc_storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()
    try:
        yield storage_dir
    finally:
        get_settings.cache_clear()


# ----------------------------------------------------------------------
# 1. raw_resource_url Preservation, Dedup, Update & Pre-0019 Fallback
# ----------------------------------------------------------------------


def test_raw_resource_url_dedup_update_and_legacy_fallback(
    client, admin_state, monkeypatch
):
    marker = uuid.uuid4().hex[:8]
    raw_url_v1 = (
        f"https://rawurl-{marker}.maharashtra.gov.in/Farmer/SchemeData"
        "?str=TOKEN_ONE&schemeId=12"
    )
    raw_url_dup_diff_token = (
        f"https://rawurl-{marker}.maharashtra.gov.in/Farmer/SchemeData"
        "?str=TOKEN_TWO&schemeId=12"
    )
    raw_url_updated = (
        f"https://rawurl-{marker}.maharashtra.gov.in/Farmer/SchemeData"
        "?str=TOKEN_THREE&schemeId=99"
    )
    legacy_url = f"https://rawurl-{marker}.maharashtra.gov.in/legacy-page"

    fetched_urls: list[str] = []

    async def fake_fetch(url: str, **_kwargs):
        fetched_urls.append(url)
        return ingestion_service.FetchResult(
            content=f"<html>body for {url}</html>",
            http_status=200,
            final_url=url,
            content_type="text/html; charset=utf-8",
            content_length=30,
            submitted_url=url,
        )

    monkeypatch.setattr(ingestion_service, "fetch_url", fake_fetch)

    created_sources: list[uuid.UUID] = []
    created_entities: list[uuid.UUID] = []

    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"RawUrl Source {marker}",
                "source_type": "GOVERNMENT_PORTAL",
                "base_url": f"https://rawurl-{marker}.maharashtra.gov.in/",
            },
        )
        assert src_resp.status_code == 200, src_resp.text
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        # Register resource with str= token: normalized resource_url drops str=, raw_resource_url preserves it.
        r1 = client.post(
            f"/api/v1/admin/sources/{source_id}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": f"With str {marker}",
                "resource_url": raw_url_v1,
                "resource_type": "SCHEME_PAGE",
            },
        )
        assert r1.status_code == 201, r1.text
        r1_data = r1.json()
        res_id = uuid.UUID(r1_data["resource_id"])
        created_entities.append(res_id)
        assert r1_data["resource_url"] == (
            f"https://rawurl-{marker}.maharashtra.gov.in/Farmer/SchemeData?schemeId=12"
        )
        assert r1_data["raw_resource_url"] == raw_url_v1

        # Same logical resource with a rotated str= token is still deduplicated (409).
        dup = client.post(
            f"/api/v1/admin/sources/{source_id}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": f"Duplicate token {marker}",
                "resource_url": raw_url_dup_diff_token,
                "resource_type": "SCHEME_PAGE",
            },
        )
        assert dup.status_code == 409

        # Fetch uses raw_resource_url verbatim (with str=).
        f1 = client.post(
            f"/api/v1/admin/resources/{res_id}/fetch",
            headers=_headers(admin_state),
        )
        assert f1.status_code == 200, f1.text
        assert fetched_urls[-1] == raw_url_v1

        # PATCH resource_url updates both normalized resource_url and raw_resource_url.
        upd = client.patch(
            f"/api/v1/admin/resources/{res_id}",
            headers=_headers(admin_state),
            json={"resource_url": raw_url_updated},
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["raw_resource_url"] == raw_url_updated

        f2 = client.post(
            f"/api/v1/admin/resources/{res_id}/fetch?force=true",
            headers=_headers(admin_state),
        )
        assert f2.status_code == 200, f2.text
        assert fetched_urls[-1] == raw_url_updated

        # Legacy row with raw_resource_url=NULL falls back seamlessly to resource_url.
        legacy_id_holder: list[uuid.UUID] = []

        async def insert_legacy():
            async with _TestSession() as s:
                legacy = SchemeSourceResource(
                    source_id=source_id,
                    resource_name=f"Legacy NULL raw {marker}",
                    resource_url=legacy_url,
                    raw_resource_url=None,
                    resource_type="SCHEME_PAGE",
                    status="ACTIVE",
                )
                s.add(legacy)
                await s.commit()
                legacy_id_holder.append(legacy.resource_id)

        _run(insert_legacy())
        legacy_id = legacy_id_holder[0]
        created_entities.append(legacy_id)

        f3 = client.post(
            f"/api/v1/admin/resources/{legacy_id}/fetch",
            headers=_headers(admin_state),
        )
        assert f3.status_code == 200, f3.text
        assert fetched_urls[-1] == legacy_url
    finally:
        _drop_sources(created_sources, entity_ids=created_entities)


# ----------------------------------------------------------------------
# 2. URL-Fetched PDF Persistence & Text Extraction via Shared Helper
# ----------------------------------------------------------------------


def test_url_fetched_pdf_persists_file_checksum_and_extracted_text(
    client, admin_state, isolated_storage, monkeypatch
):
    marker = uuid.uuid4().hex[:8]
    pdf_text = f"Official GR {marker}. Annual family income must not exceed 250000 INR."
    real_pdf = _make_pdf_bytes(pdf_text)
    expected_sha = hashlib.sha256(real_pdf).hexdigest()
    scanned_stub_pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nscanned-no-text-layer-" + marker.encode()

    url_digital = f"https://pdf-{marker}.maharashtra.gov.in/docs/GR-Digital.pdf"
    url_scanned = f"https://pdf-{marker}.maharashtra.gov.in/docs/GR-Scanned.pdf"

    async def fake_fetch(url: str, **_kwargs):
        payload = real_pdf if url == url_digital else scanned_stub_pdf
        return ingestion_service.FetchResult(
            content="",
            http_status=200,
            final_url=url,
            content_type="application/pdf",
            content_length=len(payload),
            raw_bytes=payload,
            content_hash=hashlib.sha256(payload).hexdigest(),
            is_binary_pdf=True,
            submitted_url=url,
        )

    monkeypatch.setattr(ingestion_service, "fetch_url", fake_fetch)

    created_sources: list[uuid.UUID] = []
    created_entities: list[uuid.UUID] = []

    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"PDF Fetch Source {marker}",
                "source_type": "GOVERNMENT_PDF",
                "base_url": f"https://pdf-{marker}.maharashtra.gov.in/",
            },
        )
        assert src_resp.status_code == 200, src_resp.text
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        r_dig = client.post(
            f"/api/v1/admin/sources/{source_id}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": "Digital GR PDF",
                "resource_url": url_digital,
                "resource_type": "PDF",
            },
        ).json()
        r_scan = client.post(
            f"/api/v1/admin/sources/{source_id}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": "Scanned GR PDF",
                "resource_url": url_scanned,
                "resource_type": "PDF",
            },
        ).json()
        created_entities.extend(
            [uuid.UUID(r_dig["resource_id"]), uuid.UUID(r_scan["resource_id"])]
        )

        fetch_resp = client.post(
            f"/api/v1/admin/sources/{source_id}/fetch",
            headers=_headers(admin_state),
        )
        assert fetch_resp.status_code == 200, fetch_resp.text
        run_data = fetch_resp.json()
        assert run_data["records_created"] == 2
        assert run_data["status"] == "COMPLETED"

        snaps = client.get(
            f"/api/v1/admin/sources/{source_id}/snapshots",
            headers=_headers(admin_state),
        ).json()["items"]
        assert len(snaps) == 2
        by_res = {s["resource_id"]: s for s in snaps}

        dig_snap = by_res[r_dig["resource_id"]]
        scan_snap = by_res[r_scan["resource_id"]]

        # Digital PDF: persisted on disk, PROCESSED with EXTRACTED_TEXT content.
        assert dig_snap["processing_status"] == "PROCESSED"
        assert dig_snap["ingestion_mode"] == "URL_FETCH"
        assert dig_snap["has_file"] is True
        assert dig_snap["content_hash"] == expected_sha
        stored_path = resolve_safe_storage_path(
            isolated_storage, dig_snap["storage_path"]
        )
        assert stored_path.is_file()
        assert stored_path.read_bytes() == real_pdf

        detail = client.get(
            f"/api/v1/admin/snapshots/{dig_snap['source_document_id']}",
            headers=_headers(admin_state),
        ).json()
        assert detail["has_file"] is True
        assert detail["ingestion_mode"] == "URL_FETCH"
        assert any(c["content_type"] == "EXTRACTED_TEXT" for c in detail["contents"])

        content_resp = client.get(
            f"/api/v1/admin/snapshots/{dig_snap['source_document_id']}/content",
            headers=_headers(admin_state),
        ).json()
        assert any(marker in c["raw_content"] for c in content_resp["contents"])

        dl = client.get(
            f"/api/v1/admin/snapshots/{dig_snap['source_document_id']}/file",
            headers=_headers(admin_state),
        )
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith("application/pdf")
        assert dl.content == real_pdf

        # Scanned/unextractable PDF: persisted safely as PENDING without garbled text.
        assert scan_snap["processing_status"] == "PENDING"
        assert scan_snap["has_file"] is True
        assert scan_snap["content_hash"] == hashlib.sha256(scanned_stub_pdf).hexdigest()
        scan_path = resolve_safe_storage_path(
            isolated_storage, scan_snap["storage_path"]
        )
        assert scan_path.read_bytes() == scanned_stub_pdf
    finally:
        _drop_sources(
            created_sources,
            entity_ids=created_entities,
            storage_base=isolated_storage,
        )


# ----------------------------------------------------------------------
# 3. Manual PDF Upload & Atomic Orphan-File Cleanup
# ----------------------------------------------------------------------


def test_manual_pdf_upload_validation_persistence_versioning_and_download(
    client, admin_state, isolated_storage
):
    marker = uuid.uuid4().hex[:8]
    pdf_v1 = _make_pdf_bytes(f"GR v1 {marker}. Minimum age 18 years for scholarship.")
    pdf_v2 = _make_pdf_bytes(f"GR v2 {marker}. Maximum income 300000 INR per year.")

    created_sources: list[uuid.UUID] = []
    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Manual Upload Source {marker}",
                "source_type": "GOVERNMENT_PDF",
                "base_url": f"https://upload-{marker}.maharashtra.gov.in/",
            },
        )
        assert src_resp.status_code == 200, src_resp.text
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        # Unauthenticated rejected with 401.
        unauth = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            files={"file": ("gr.pdf", pdf_v1, "application/pdf")},
        )
        assert unauth.status_code == 401

        # Spoofed .pdf header rejected with 400.
        bad_sig = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            files={"file": ("fake.pdf", b"not-a-pdf-payload", "application/pdf")},
        )
        assert bad_sig.status_code == 400

        # Non-.pdf extension rejected with 400.
        bad_ext = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            files={"file": ("script.exe", pdf_v1, "application/pdf")},
        )
        assert bad_ext.status_code == 400

        # Valid upload #1.
        up1 = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            data={
                "document_name": f"Scholarship GR {marker}",
                "document_type": "RESOLUTION",
                "language": "en",
            },
            files={"file": (f"gr_{marker}.pdf", pdf_v1, "application/pdf")},
        )
        assert up1.status_code == 201, up1.text
        d1 = up1.json()
        assert d1["version"] == 1
        assert d1["ingestion_mode"] == "MANUAL_PDF_UPLOAD"
        assert d1["processing_status"] == "PROCESSED"
        assert d1["content_hash"] == hashlib.sha256(pdf_v1).hexdigest()
        assert d1["has_extracted_text"] is True
        assert d1["source_filename"] == f"gr_{marker}.pdf"
        assert resolve_safe_storage_path(isolated_storage, d1["storage_path"]).read_bytes() == pdf_v1

        # Re-upload under same document_name increments to v2 cleanly.
        up2 = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            data={
                "document_name": f"Scholarship GR {marker}",
                "document_type": "RESOLUTION",
                "language": "en",
            },
            files={"file": (f"gr_{marker}.pdf", pdf_v2, "application/pdf")},
        )
        assert up2.status_code == 201, up2.text
        d2 = up2.json()
        assert d2["version"] == 2
        assert d2["content_hash"] == hashlib.sha256(pdf_v2).hexdigest()

        # File download returns exact uploaded binary PDF.
        dl = client.get(
            f"/api/v1/admin/snapshots/{d1['source_document_id']}/file",
            headers=_headers(admin_state),
        )
        assert dl.status_code == 200
        assert dl.content == pdf_v1

        # Audit record exists for SOURCE_PDF_UPLOADED.
        async def check_audit():
            async with _TestSession() as s:
                rows = (
                    await s.execute(
                        select(AdminAuditLog.action, AdminAuditLog.entity_type).where(
                            AdminAuditLog.entity_id == uuid.UUID(d1["source_document_id"])
                        )
                    )
                ).all()
                assert ("SOURCE_PDF_UPLOADED", "SCHEME_SOURCE_DOCUMENT") in rows

        _run(check_audit())
    finally:
        _drop_sources(created_sources, storage_base=isolated_storage)


@pytest.mark.asyncio
async def test_failed_db_flush_removes_stored_pdf_file(isolated_storage, monkeypatch):
    """Ensure no orphaned PDF remains on disk if DB persistence fails."""
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = _make_pdf_bytes(f"Orphan cleanup check {marker}")

    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"Orphan Source {marker}",
            source_type="GOVERNMENT_PDF",
            base_url=f"https://orphan-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.commit()
        src_id = src.source_id

    try:
        async with _TestSession() as s:
            src_obj = await s.get(SchemeSource, src_id)
            orig_flush = s.flush

            async def failing_flush(*args, **kwargs):
                raise RuntimeError("Simulated DB flush failure")

            monkeypatch.setattr(s, "flush", failing_flush)
            with pytest.raises(RuntimeError, match="Simulated DB flush failure"):
                await ingestion_service.ingest_manual_pdf_upload(
                    s,
                    source=src_obj,
                    raw_bytes=pdf_bytes,
                    filename="fail.pdf",
                )
            monkeypatch.setattr(s, "flush", orig_flush)
            await s.rollback()

        scheme_dir = isolated_storage / "scheme_sources" / str(src_id)
        assert not scheme_dir.exists() or list(scheme_dir.iterdir()) == []
    finally:
        async with _TestSession() as s:
            await s.execute(delete(SchemeSource).where(SchemeSource.source_id == src_id))
            await s.commit()


# ----------------------------------------------------------------------
# 4. Manual Official Text Submission & Extraction Provenance Integration
# ----------------------------------------------------------------------


def test_manual_official_text_submission_versioning_and_provenance(
    client, admin_state
):
    marker = uuid.uuid4().hex[:8]
    policy_text = (
        f"Government Resolution {marker}.\n"
        "The applicant must be a permanent resident of Maharashtra.\n"
        "Annual family income shall not exceed 150000 INR."
    )

    created_sources: list[uuid.UUID] = []
    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Manual Text Source {marker}",
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": f"https://text-{marker}.maharashtra.gov.in/",
            },
        )
        assert src_resp.status_code == 200, src_resp.text
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        unauth = client.post(
            f"/api/v1/admin/sources/{source_id}/manual-text",
            json={"document_name": "GR Text", "raw_text": policy_text},
        )
        assert unauth.status_code == 401

        empty = client.post(
            f"/api/v1/admin/sources/{source_id}/manual-text",
            headers=_headers(admin_state),
            json={"document_name": "Empty", "raw_text": "   "},
        )
        assert empty.status_code == 400

        sub1 = client.post(
            f"/api/v1/admin/sources/{source_id}/manual-text",
            headers=_headers(admin_state),
            json={
                "document_name": f"GR Eligibility {marker}",
                "raw_text": policy_text,
                "language": "en",
                "document_type": "RESOLUTION",
            },
        )
        assert sub1.status_code == 201, sub1.text
        d1 = sub1.json()
        doc_id = uuid.UUID(d1["source_document_id"])
        assert d1["version"] == 1
        assert d1["ingestion_mode"] == "MANUAL_TEXT_SUBMISSION"
        assert d1["processing_status"] == "PROCESSED"
        assert d1["content_hash"] == hashlib.sha256(policy_text.encode("utf-8")).hexdigest()

        # Re-submitting revised official text creates v2.
        sub2 = client.post(
            f"/api/v1/admin/sources/{source_id}/manual-text",
            headers=_headers(admin_state),
            json={
                "document_name": f"GR Eligibility {marker}",
                "raw_text": policy_text + "\nUpdated clause.",
                "language": "en",
            },
        )
        assert sub2.status_code == 201, sub2.text
        assert sub2.json()["version"] == 2

        # Snapshot detail has no binary file (404 on /file) and exposes RAW content.
        no_file = client.get(
            f"/api/v1/admin/snapshots/{doc_id}/file",
            headers=_headers(admin_state),
        )
        assert no_file.status_code == 404

        content = client.get(
            f"/api/v1/admin/snapshots/{doc_id}/content",
            headers=_headers(admin_state),
        ).json()
        assert len(content["contents"]) == 1
        assert content["contents"][0]["content_type"] == "RAW"
        assert "150000 INR" in content["contents"][0]["raw_content"]

        # Provenance sentence segmentation works out of the box on manual-text snapshots.
        async def check_sentences_and_audit():
            async with _TestSession() as s:
                sentences = await sentences_for_document(s, doc_id)
                assert any("150000 INR" in line for line in sentences)
                await s.commit()

                audits = (
                    await s.execute(
                        select(AdminAuditLog.action, AdminAuditLog.entity_type).where(
                            AdminAuditLog.entity_id == doc_id
                        )
                    )
                ).all()
                assert ("SOURCE_MANUAL_TEXT_SUBMITTED", "SCHEME_SOURCE_DOCUMENT") in audits

        _run(check_sentences_and_audit())
    finally:
        _drop_sources(created_sources)


# ----------------------------------------------------------------------
# 5. Closeout Verification: Streaming Size, Path Traversal, Shared File
# ----------------------------------------------------------------------


def test_upload_pdf_rejects_empty_and_oversized_during_stream(
    client, admin_state, isolated_storage, monkeypatch
):
    """Enforce empty=400 and MAX_CONTENT_BYTES=413 while chunk-reading before buffering."""
    marker = uuid.uuid4().hex[:8]
    created_sources: list[uuid.UUID] = []

    ingest_called = False
    orig_ingest = ingestion_service.ingest_manual_pdf_upload

    async def spy_ingest(*args, **kwargs):
        nonlocal ingest_called
        ingest_called = True
        return await orig_ingest(*args, **kwargs)

    monkeypatch.setattr("app.api.v1.admin.ingest_manual_pdf_upload", spy_ingest)

    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Limit Source {marker}",
                "source_type": "GOVERNMENT_PDF",
                "base_url": f"https://limit-{marker}.maharashtra.gov.in/",
            },
        )
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        empty_resp = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            files={"file": ("empty.pdf", b"", "application/pdf")},
        )
        assert empty_resp.status_code == 400
        assert "empty" in empty_resp.json()["detail"].lower()

        # Reset spy before testing oversized stream > 5 MB.
        ingest_called = False
        oversized_payload = b"%PDF-1.4\n" + (b"A" * (ingestion_service.MAX_CONTENT_BYTES + 1024))
        over_resp = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            files={"file": ("oversized.pdf", oversized_payload, "application/pdf")},
        )
        assert over_resp.status_code == 413
        assert ingest_called is False
        assert not (isolated_storage / "scheme_sources" / str(source_id)).exists()
    finally:
        _drop_sources(created_sources, storage_base=isolated_storage)


def test_snapshot_file_access_auth_traversal_and_missing_file(
    client, admin_state, viewer_state, isolated_storage
):
    """Snapshot file download requires ADMIN, blocks traversal, and 404s when missing."""
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = _make_pdf_bytes(f"Access Check {marker}")
    created_sources: list[uuid.UUID] = []

    try:
        src_resp = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Access Source {marker}",
                "source_type": "GOVERNMENT_PDF",
                "base_url": f"https://access-{marker}.maharashtra.gov.in/",
            },
        )
        source_id = uuid.UUID(src_resp.json()["source_id"])
        created_sources.append(source_id)

        up = client.post(
            f"/api/v1/admin/sources/{source_id}/upload-pdf",
            headers=_headers(admin_state),
            files={"file": ("access.pdf", pdf_bytes, "application/pdf")},
        )
        assert up.status_code == 201, up.text
        doc_id = uuid.UUID(up.json()["source_document_id"])
        rel_path = up.json()["storage_path"]

        # Auth checks on download endpoint.
        assert client.get(f"/api/v1/admin/snapshots/{doc_id}/file").status_code == 401
        assert (
            client.get(
                f"/api/v1/admin/snapshots/{doc_id}/file",
                headers=_headers(viewer_state),
            ).status_code
            == 403
        )

        # Direct resolve_safe_storage_path checks for traversal & absolute paths.
        for bad_path in ("../secret.pdf", r"..\..\Windows\win.ini", "/etc/passwd"):
            with pytest.raises(ValueError):
                resolve_safe_storage_path(isolated_storage, bad_path)

        # Missing file on disk returns controlled 404.
        target_on_disk = resolve_safe_storage_path(isolated_storage, rel_path)
        target_on_disk.unlink()
        missing = client.get(
            f"/api/v1/admin/snapshots/{doc_id}/file",
            headers=_headers(admin_state),
        )
        assert missing.status_code == 404

        # Tampered storage_path escaping DOCUMENT_STORAGE_DIR returns controlled 400.
        async def tamper_path():
            async with _TestSession() as s:
                doc = await s.get(SchemeSourceDocument, doc_id)
                doc.storage_path = "../../outside.pdf"
                await s.commit()

        _run(tamper_path())
        escaped = client.get(
            f"/api/v1/admin/snapshots/{doc_id}/file",
            headers=_headers(admin_state),
        )
        assert escaped.status_code == 400
    finally:
        _drop_sources(created_sources, storage_base=isolated_storage)


@pytest.mark.asyncio
async def test_rollback_cleanup_preserves_preexisting_shared_file(
    isolated_storage, monkeypatch
):
    """Rollback cleanup after DB failure must never delete a pre-existing shared file."""
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = _make_pdf_bytes(f"Shared Preexisting {marker}")
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    fixed_doc_id = uuid.uuid4()

    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"Shared File Source {marker}",
            source_type="GOVERNMENT_PDF",
            base_url=f"https://shared-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.commit()
        src_id = src.source_id

    shared_rel = f"scheme_sources/{src_id}/{fixed_doc_id}_{sha[:12]}.pdf"
    shared_path = resolve_safe_storage_path(isolated_storage, shared_rel)
    shared_path.parent.mkdir(parents=True, exist_ok=True)
    shared_path.write_bytes(pdf_bytes)

    try:
        monkeypatch.setattr(uuid, "uuid4", lambda: fixed_doc_id)
        async with _TestSession() as s:
            src_obj = await s.get(SchemeSource, src_id)

            async def failing_flush(*args, **kwargs):
                raise RuntimeError("Simulated DB flush error with pre-existing file")

            monkeypatch.setattr(s, "flush", failing_flush)
            with pytest.raises(RuntimeError, match="Simulated DB flush error"):
                await ingestion_service.ingest_manual_pdf_upload(
                    s,
                    source=src_obj,
                    raw_bytes=pdf_bytes,
                    filename="shared.pdf",
                )
            await s.rollback()

        assert shared_path.is_file()
        assert shared_path.read_bytes() == pdf_bytes
    finally:
        shared_path.unlink(missing_ok=True)
        async with _TestSession() as s:
            await s.execute(delete(SchemeSource).where(SchemeSource.source_id == src_id))
            await s.commit()
