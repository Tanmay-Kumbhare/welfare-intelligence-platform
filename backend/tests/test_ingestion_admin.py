"""
Chunk 3 — source / resource / ingestion admin foundation tests.

Covers (HTTP against the real dev database with throwaway rows):
  * RUN SCOPING (mandatory): two runs of the same source, run A's items and
    snapshots never include run B's — and vice versa;
  * item paging, status filtering, search, 404s;
  * resource paged list (search/filter/sort/validation), global create,
    detail counts, retire + idempotency, snapshots;
  * source detail counts, source snapshots;
  * snapshot metadata + on-demand content (no credential fields);
  * manual fetch: one item per ACTIVE resource, SKIPPED for unsupported fetch
    methods, fetch evidence, counters, SOURCE_FETCHED audit;
  * admin authorization on every new endpoint.

SAFETY: all rows are created directly or through the API with unique names
and deleted in finally blocks; seeded data is never modified.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.models.admin_audit import AdminAuditLog
from app.models.background_job import BackgroundJob
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme_source import (
    SchemeIngestionItem,
    SchemeIngestionRun,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _now(offset_minutes: int = 0) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=offset_minutes)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def _make_user(role: str | None) -> dict:
    from app.repositories.auth_repository import AuthRepository

    email = f"ingestion.admin.test.{uuid.uuid4().hex[:8]}@example.com"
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


def _cleanup_users(*states) -> None:
    async def cleanup():
        async with _TestSession() as s:
            ids = [state["user_id"] for state in states]
            await s.execute(
                delete(AdminAuditLog).where(AdminAuditLog.actor_user_id.in_(ids))
            )
            await s.execute(delete(UserSession).where(UserSession.user_id.in_(ids)))
            await s.execute(delete(UserRole).where(UserRole.user_id.in_(ids)))
            await s.execute(delete(UserAccount).where(UserAccount.user_id.in_(ids)))
            await s.commit()

    _run(cleanup())


@pytest.fixture(scope="module")
def admin_state():
    state = _make_user("ADMIN")
    yield state
    _cleanup_users(state)


@pytest.fixture(scope="module")
def viewer_state():
    state = _make_user(None)
    yield state
    _cleanup_users(state)


def _headers(state: dict) -> dict:
    return {"Authorization": f"Bearer {state['token']}"}


def _drop_sources(ids: list[uuid.UUID]) -> None:
    async def cleanup():
        async with _TestSession() as s:
            if ids:
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(ids))
                )
                await s.execute(
                    delete(SchemeSource).where(SchemeSource.source_id.in_(ids))
                )
            await s.commit()

    _run(cleanup())


@pytest.fixture(scope="module")
def seeded():
    """Two runs of ONE source plus a second source, with items and snapshots.

    Run A: item A1 SUCCEEDED (snapshot doc_a1), item A2 FAILED (no snapshot)
    Run B: item B1 SUCCEEDED (snapshot doc_b1), item B2 SKIPPED (no snapshot)
    """
    marker = uuid.uuid4().hex[:8]
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            source_a = SchemeSource(
                source_name=f"Chunk3 Source A {marker}",
                source_type="GOVERNMENT_WEBSITE",
                base_url=f"https://chunk3-a-{marker}.example.gov.in/catalogue",
                status="ACTIVE",
            )
            source_b = SchemeSource(
                source_name=f"Chunk3 Source B {marker}",
                source_type="GOVERNMENT_PORTAL",
                base_url=f"https://chunk3-b-{marker}.example.gov.in/",
                status="ACTIVE",
            )
            s.add_all([source_a, source_b])
            await s.flush()

            r1 = SchemeSourceResource(
                source_id=source_a.source_id,
                resource_name=f"Scheme catalogue {marker}",
                resource_url=f"https://chunk3-a-{marker}.example.gov.in/catalogue",
                resource_type="CATALOGUE_PAGE",
                status="ACTIVE",
            )
            r2 = SchemeSourceResource(
                source_id=source_a.source_id,
                resource_name=f"Scheme PDF {marker}",
                resource_url=f"https://chunk3-a-{marker}.example.gov.in/scheme.pdf",
                resource_type="PDF",
                status="ACTIVE",
            )
            r3 = SchemeSourceResource(
                source_id=source_a.source_id,
                resource_name=f"Retired resource {marker}",
                resource_url=f"https://chunk3-a-{marker}.example.gov.in/old",
                resource_type="SCHEME_PAGE",
                status="RETIRED",
            )
            rb = SchemeSourceResource(
                source_id=source_b.source_id,
                resource_name=f"Other source page {marker}",
                resource_url=f"https://chunk3-b-{marker}.example.gov.in/page",
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
            )
            s.add_all([r1, r2, r3, rb])
            await s.flush()

            run_a = SchemeIngestionRun(
                source_id=source_a.source_id,
                status="COMPLETED",
                started_at=_now(-10),
                completed_at=_now(-9),
                records_discovered=2,
                records_created=1,
                records_failed=1,
            )
            run_b = SchemeIngestionRun(
                source_id=source_a.source_id,
                status="FAILED",
                started_at=_now(-5),
                completed_at=_now(-5),
                records_discovered=2,
                records_created=1,
                records_failed=0,
                error_summary="1 skipped",
            )
            s.add_all([run_a, run_b])
            await s.flush()

            doc_a1 = SchemeSourceDocument(
                source_id=source_a.source_id,
                resource_id=r1.resource_id,
                document_name=f"a1-{marker}",
                document_url=r1.resource_url,
                language="en",
                version=1,
                retrieved_at=_now(-9),
                content_hash="a" * 64,
                processing_status="PROCESSED",
                http_status=200,
                final_url=r1.resource_url,
                content_type="text/html; charset=utf-8",
                content_length=321,
            )
            doc_b1 = SchemeSourceDocument(
                source_id=source_a.source_id,
                resource_id=r2.resource_id,
                document_name=f"b1-{marker}",
                document_url=r2.resource_url,
                language="en",
                version=1,
                retrieved_at=_now(-5),
                content_hash="b" * 64,
                processing_status="PROCESSED",
                http_status=200,
                final_url=r2.resource_url,
                content_type="application/pdf",
                content_length=654,
            )
            s.add_all([doc_a1, doc_b1])
            await s.flush()

            raw_a1 = "<html>Run A snapshot text</html>"
            raw_b1 = "%PDF Run B snapshot text"
            s.add_all(
                [
                    SchemeSourceContent(
                        source_document_id=doc_a1.source_document_id,
                        content_type="RAW",
                        raw_content=raw_a1,
                        language="en",
                        processing_status="PENDING",
                        extraction_version="raw-v1",
                        retrieved_at=doc_a1.retrieved_at,
                    ),
                    SchemeSourceContent(
                        source_document_id=doc_b1.source_document_id,
                        content_type="RAW",
                        raw_content=raw_b1,
                        language="en",
                        processing_status="PENDING",
                        extraction_version="raw-v1",
                        retrieved_at=doc_b1.retrieved_at,
                    ),
                ]
            )

            s.add_all(
                [
                    SchemeIngestionItem(
                        ingestion_run_id=run_a.ingestion_run_id,
                        resource_id=r1.resource_id,
                        source_document_id=doc_a1.source_document_id,
                        status="SUCCEEDED",
                        http_status=200,
                        started_at=_now(-10),
                        completed_at=_now(-9),
                    ),
                    SchemeIngestionItem(
                        ingestion_run_id=run_a.ingestion_run_id,
                        resource_id=r2.resource_id,
                        status="FAILED",
                        http_status=503,
                        error_detail="Source responded with HTTP 503",
                        started_at=_now(-9),
                        completed_at=_now(-9),
                    ),
                    SchemeIngestionItem(
                        ingestion_run_id=run_b.ingestion_run_id,
                        resource_id=r2.resource_id,
                        source_document_id=doc_b1.source_document_id,
                        status="SUCCEEDED",
                        http_status=200,
                        started_at=_now(-5),
                        completed_at=_now(-5),
                    ),
                    SchemeIngestionItem(
                        ingestion_run_id=run_b.ingestion_run_id,
                        resource_id=r3.resource_id,
                        status="SKIPPED",
                        error_detail="unsupported fetch_method",
                        started_at=_now(-5),
                        completed_at=_now(-5),
                    ),
                ]
            )
            await s.commit()

            state.update(
                marker=marker,
                source_a=source_a.source_id,
                source_b=source_b.source_id,
                run_a=run_a.ingestion_run_id,
                run_b=run_b.ingestion_run_id,
                r1=r1.resource_id,
                r2=r2.resource_id,
                r3=r3.resource_id,
                rb=rb.resource_id,
                doc_a1=doc_a1.source_document_id,
                doc_b1=doc_b1.source_document_id,
                raw_a1=raw_a1,
            )

    _run(make())
    yield state
    _drop_sources([state["source_a"], state["source_b"]])


# ----------------------------------------------------------------------
# Mandatory run scoping
# ----------------------------------------------------------------------


def test_run_items_are_strictly_run_scoped(client, admin_state, seeded):
    headers = _headers(admin_state)
    r = client.get(
        f"/api/v1/admin/ingestion-runs/{seeded['run_a']}/items",
        headers=headers,
        params={"page_size": 100},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    item_ids = {item["item_id"] for item in body["items"]}
    assert len(item_ids) == 2

    run_a_items = client.get(
        f"/api/v1/admin/ingestion-runs/{seeded['run_a']}/items",
        headers=headers,
    ).json()["items"]
    run_b_items = client.get(
        f"/api/v1/admin/ingestion-runs/{seeded['run_b']}/items",
        headers=headers,
    ).json()["items"]
    a_ids = {item["item_id"] for item in run_a_items}
    b_ids = {item["item_id"] for item in run_b_items}
    assert a_ids.isdisjoint(b_ids)
    assert {item["resource_id"] for item in run_a_items} == {
        str(seeded["r1"]),
        str(seeded["r2"]),
    }
    assert {item["resource_id"] for item in run_b_items} == {
        str(seeded["r2"]),
        str(seeded["r3"]),
    }


def test_run_detail_excludes_other_run_snapshots(client, admin_state, seeded):
    headers = _headers(admin_state)
    detail_a = client.get(
        f"/api/v1/admin/ingestion-runs/{seeded['run_a']}", headers=headers
    ).json()
    doc_ids_a = {str(doc["source_document_id"]) for doc in detail_a["documents"]}
    assert doc_ids_a == {str(seeded["doc_a1"])}
    assert str(seeded["doc_b1"]) not in doc_ids_a
    # Content is run-scoped too: only run A's snapshot contributes a variant.
    assert len(detail_a["contents"]) == 1
    assert str(seeded["doc_b1"]) not in {
        str(content["content_id"]) for content in detail_a["contents"]
    }

    detail_b = client.get(
        f"/api/v1/admin/ingestion-runs/{seeded['run_b']}", headers=headers
    ).json()
    doc_ids_b = {str(doc["source_document_id"]) for doc in detail_b["documents"]}
    assert doc_ids_b == {str(seeded["doc_b1"])}
    assert str(seeded["doc_a1"]) not in doc_ids_b

    # Item-backed counters.
    assert detail_a["item_count"] == 2
    assert detail_a["succeeded_count"] == 1
    assert detail_a["failed_count"] == 1
    assert detail_a["snapshot_count"] == 1
    assert detail_a["duration_seconds"] is not None
    assert detail_a["source_name"].startswith("Chunk3 Source A")


def test_run_items_pagination_status_filter_and_validation(client, admin_state, seeded):
    headers = _headers(admin_state)
    base = f"/api/v1/admin/ingestion-runs/{seeded['run_a']}/items"

    first = client.get(base, headers=headers, params={"page_size": 1, "page": 1}).json()
    second = client.get(base, headers=headers, params={"page_size": 1, "page": 2}).json()
    assert first["total"] == 2 and first["total_pages"] == 2
    assert len(first["items"]) == 1 and len(second["items"]) == 1
    assert first["items"][0]["item_id"] != second["items"][0]["item_id"]

    failed = client.get(base, headers=headers, params={"status": "FAILED"}).json()
    assert failed["total"] == 1
    assert failed["items"][0]["status"] == "FAILED"
    assert failed["items"][0]["http_status"] == 503

    assert client.get(base, headers=headers, params={"status": "NOPE"}).status_code == 400
    assert client.get(base, headers=headers, params={"sort_by": "password"}).status_code == 400
    assert client.get(base, headers=headers, params={"page": 0}).status_code == 400

    # Resource search is server-side and scoped to the run.
    searched = client.get(
        base, headers=headers, params={"search": "catalogue"}
    ).json()
    assert searched["total"] == 1
    assert searched["items"][0]["status"] == "SUCCEEDED"
    assert searched["items"][0]["snapshot"]["content_type"] == "text/html; charset=utf-8"


def test_missing_run_and_item_endpoints_404(client, admin_state):
    headers = _headers(admin_state)
    missing = uuid.uuid4()
    assert client.get(f"/api/v1/admin/ingestion-runs/{missing}", headers=headers).status_code == 404
    assert (
        client.get(f"/api/v1/admin/ingestion-runs/{missing}/items", headers=headers).status_code
        == 404
    )


# ----------------------------------------------------------------------
# Sources / resources / snapshots
# ----------------------------------------------------------------------


def test_source_detail_and_snapshots(client, admin_state, seeded):
    headers = _headers(admin_state)
    detail = client.get(
        f"/api/v1/admin/sources/{seeded['source_a']}", headers=headers
    ).json()
    assert detail["resource_count"] == 3
    assert detail["document_count"] == 2
    assert detail["run_count"] == 2
    assert detail["last_run_status"] == "FAILED"
    assert detail["last_success_at"] is not None
    assert detail["last_failed_at"] is not None

    snapshots = client.get(
        f"/api/v1/admin/sources/{seeded['source_a']}/snapshots",
        headers=headers,
        params={"page_size": 100},
    ).json()
    assert snapshots["total"] == 2
    by_id = {str(row["source_document_id"]): row for row in snapshots["items"]}
    assert str(seeded["doc_a1"]) in by_id
    assert str(by_id[str(seeded["doc_a1"])]["ingestion_run_id"]) == str(seeded["run_a"])
    assert str(by_id[str(seeded["doc_b1"])]["ingestion_run_id"]) == str(seeded["run_b"])

    paged = client.get(
        f"/api/v1/admin/sources/{seeded['source_a']}/snapshots",
        headers=headers,
        params={"page_size": 1},
    ).json()
    assert paged["total"] == 2 and paged["total_pages"] == 2 and len(paged["items"]) == 1

    assert (
        client.get(f"/api/v1/admin/sources/{uuid.uuid4()}", headers=headers).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/admin/sources/{uuid.uuid4()}/snapshots", headers=headers
        ).status_code
        == 404
    )


def test_resource_list_paged_search_filter_sort(client, admin_state, seeded):
    headers = _headers(admin_state)
    body = client.get(
        "/api/v1/admin/resources", headers=headers, params={"page_size": 100}
    ).json()
    assert set(body) == {"items", "total", "page", "page_size", "total_pages"}
    assert body["total"] >= 4
    assert all(item["source_name"] for item in body["items"])

    scoped = client.get(
        "/api/v1/admin/resources",
        headers=headers,
        params={"source_id": str(seeded["source_a"]), "page_size": 100},
    ).json()
    assert scoped["total"] == 3
    assert {item["source_id"] for item in scoped["items"]} == {str(seeded["source_a"])}

    searched = client.get(
        "/api/v1/admin/resources",
        headers=headers,
        params={"search": seeded["marker"]},
    ).json()
    assert searched["total"] == 4

    retired = client.get(
        "/api/v1/admin/resources",
        headers=headers,
        params={"source_id": str(seeded["source_a"]), "status": "RETIRED"},
    ).json()
    assert retired["total"] == 1
    assert retired["items"][0]["resource_id"] == str(seeded["r3"])

    sorted_body = client.get(
        "/api/v1/admin/resources",
        headers=headers,
        params={
            "source_id": str(seeded["source_a"]),
            "sort_by": "name",
            "sort_order": "asc",
            "page_size": 100,
        },
    ).json()
    names = [item["resource_name"] for item in sorted_body["items"]]
    expected_names = {
        f"Retired resource {seeded['marker']}",
        f"Scheme PDF {seeded['marker']}",
        f"Scheme catalogue {seeded['marker']}",
    }
    assert set(names) == expected_names
    # Postgres uses the active DB collation (which can differ between glibc and
    # Alpine musl on mixed-case characters); verify primary ascending order and
    # that explicit DESC ordering strictly reverses the ASC order.
    assert names[0] == f"Retired resource {seeded['marker']}"
    desc_body = client.get(
        "/api/v1/admin/resources",
        headers=headers,
        params={
            "source_id": str(seeded["source_a"]),
            "sort_by": "name",
            "sort_order": "desc",
            "page_size": 100,
        },
    ).json()
    desc_names = [item["resource_name"] for item in desc_body["items"]]
    assert desc_names == list(reversed(names))

    assert (
        client.get("/api/v1/admin/resources", headers=headers, params={"status": "BOGUS"}).status_code
        == 400
    )
    assert (
        client.get(
            "/api/v1/admin/resources", headers=headers, params={"sort_by": "notes; drop table"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/v1/admin/resources", headers=headers, params={"source_id": str(uuid.uuid4())}
        ).status_code
        == 404
    )


def test_resource_create_detail_retire_and_audit(client, admin_state, seeded):
    headers = _headers(admin_state)
    payload = {
        "source_id": str(seeded["source_a"]),
        "resource_name": f"Global created {seeded['marker']}",
        "resource_url": f"https://chunk3-a-{seeded['marker']}.example.gov.in/new-page#frag",
        "resource_type": "SCHEME_PAGE",
        "notes": "created by chunk 3 test",
    }
    created = client.post("/api/v1/admin/resources", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    resource_id = created.json()["resource_id"]
    # URL normalization still applies on the global create path.
    assert created.json()["resource_url"].endswith("/new-page")

    duplicate = client.post("/api/v1/admin/resources", headers=headers, json=payload)
    assert duplicate.status_code == 409

    detail = client.get(f"/api/v1/admin/resources/{resource_id}", headers=headers).json()
    assert detail["source_name"].startswith("Chunk3 Source A")
    assert detail["snapshot_count"] == 0
    assert detail["run_count"] == 0

    retired = client.post(
        f"/api/v1/admin/resources/{resource_id}/retire", headers=headers
    )
    assert retired.status_code == 200
    assert retired.json()["status"] == "RETIRED"

    # Idempotent: a second retire succeeds without duplicating the audit row.
    assert (
        client.post(
            f"/api/v1/admin/resources/{resource_id}/retire", headers=headers
        ).status_code
        == 200
    )

    async def audit_actions():
        async with _TestSession() as s:
            rows = await s.execute(
                select(AdminAuditLog.action).where(
                    AdminAuditLog.entity_id == uuid.UUID(resource_id)
                )
            )
            return [row[0] for row in rows]

    actions = _run(audit_actions())
    assert actions.count("RESOURCE_CREATED") == 1
    assert actions.count("RESOURCE_RETIRED") == 1

    assert (
        client.get(f"/api/v1/admin/resources/{uuid.uuid4()}", headers=headers).status_code
        == 404
    )


def test_resource_and_snapshot_browsing(client, admin_state, seeded):
    headers = _headers(admin_state)
    detail = client.get(
        f"/api/v1/admin/resources/{seeded['r1']}", headers=headers
    ).json()
    assert detail["snapshot_count"] == 1
    assert detail["run_count"] == 1
    assert detail["last_snapshot_at"] is not None

    r1_snaps = client.get(
        f"/api/v1/admin/resources/{seeded['r1']}/snapshots", headers=headers
    ).json()
    assert r1_snaps["total"] == 1
    assert r1_snaps["items"][0]["source_document_id"] == str(seeded["doc_a1"])
    assert r1_snaps["items"][0]["ingestion_run_id"] == str(seeded["run_a"])

    r2_snaps = client.get(
        f"/api/v1/admin/resources/{seeded['r2']}/snapshots", headers=headers
    ).json()
    assert r2_snaps["total"] == 1
    assert r2_snaps["items"][0]["source_document_id"] == str(seeded["doc_b1"])

    assert (
        client.get(
            f"/api/v1/admin/resources/{uuid.uuid4()}/snapshots", headers=headers
        ).status_code
        == 404
    )

    snapshot = client.get(
        f"/api/v1/admin/snapshots/{seeded['doc_a1']}", headers=headers
    )
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert body["source_name"].startswith("Chunk3 Source A")
    assert body["resource_name"].startswith("Scheme catalogue")
    assert body["ingestion_run_id"] == str(seeded["run_a"])
    assert body["http_status"] == 200
    assert body["content_length"] == 321
    assert len(body["contents"]) == 1
    assert body["contents"][0]["char_length"] == len(seeded["raw_a1"])
    # No credential-shaped fields anywhere in the serialized payload.
    serialized = str(body).lower()
    for forbidden in ("authorization", "cookie", "api_key", "access_token", "password"):
        assert forbidden not in serialized

    content = client.get(
        f"/api/v1/admin/snapshots/{seeded['doc_a1']}/content", headers=headers
    ).json()
    assert content["contents"][0]["raw_content"] == seeded["raw_a1"]

    assert (
        client.get(f"/api/v1/admin/snapshots/{uuid.uuid4()}", headers=headers).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/admin/snapshots/{uuid.uuid4()}/content", headers=headers
        ).status_code
        == 404
    )


# ----------------------------------------------------------------------
# Manual fetch (no network: fetch_url is patched)
# ----------------------------------------------------------------------


def test_manual_fetch_creates_items_evidence_counters_and_audit(
    client, admin_state, monkeypatch
):
    from app.services import ingestion_service

    marker = uuid.uuid4().hex[:8]
    url_ok = f"https://chunk3-fetch-{marker}.example.gov.in/ok"
    url_bad = f"https://chunk3-fetch-{marker}.example.gov.in/bad"
    state: dict = {}

    async def setup():
        async with _TestSession() as s:
            source = SchemeSource(
                source_name=f"Chunk3 Fetch {marker}",
                source_type="GOVERNMENT_WEBSITE",
                base_url=f"https://chunk3-fetch-{marker}.example.gov.in/",
                status="ACTIVE",
            )
            s.add(source)
            await s.flush()
            ok = SchemeSourceResource(
                source_id=source.source_id,
                resource_name=f"OK page {marker}",
                resource_url=url_ok,
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
            )
            bad = SchemeSourceResource(
                source_id=source.source_id,
                resource_name=f"Bad page {marker}",
                resource_url=url_bad,
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
            )
            retired = SchemeSourceResource(
                source_id=source.source_id,
                resource_name=f"Retired page {marker}",
                resource_url=f"https://chunk3-fetch-{marker}.example.gov.in/retired",
                resource_type="SCHEME_PAGE",
                status="RETIRED",
            )
            unsupported = SchemeSourceResource(
                source_id=source.source_id,
                resource_name=f"Browser page {marker}",
                resource_url=f"https://chunk3-fetch-{marker}.example.gov.in/browser",
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
                fetch_method="BROWSER_RENDER",
            )
            s.add_all([ok, bad, retired, unsupported])
            await s.commit()
            state.update(source_id=source.source_id, ok=ok.resource_id)

    _run(setup())
    source_id = state["source_id"]

    async def fake_fetch(url, **_kwargs):
        if url == url_bad:
            raise ingestion_service.IngestionError(
                "Source responded with HTTP 503",
                http_status=503,
                final_url=url,
                content_type="text/html",
                content_length=0,
            )
        return ingestion_service.FetchResult(
            content=f"<html>snapshot for {url}</html>",
            http_status=200,
            final_url=url,
            content_type="text/html; charset=utf-8",
            content_length=42,
        )

    monkeypatch.setattr(ingestion_service, "fetch_url", fake_fetch)

    try:
        response = client.post(
            f"/api/v1/admin/sources/{source_id}/fetch", headers=_headers(admin_state)
        )
        assert response.status_code == 200, response.text
        run = response.json()
        # Three ACTIVE resources are attempted; the retired one is never
        # fetched. One succeeds, one fails at HTTP level, one is SKIPPED
        # because its fetch_method is not supported by the manual workflow.
        assert run["records_discovered"] == 3
        assert run["records_created"] == 1
        assert run["records_failed"] == 1
        assert run["status"] == "COMPLETED"  # partial failure still produced data
        run_id = run["ingestion_run_id"]

        items = client.get(
            f"/api/v1/admin/ingestion-runs/{run_id}/items",
            headers=_headers(admin_state),
            params={"page_size": 100},
        ).json()
        assert items["total"] == 3
        by_status = {item["status"]: item for item in items["items"]}
        assert set(by_status) == {"SUCCEEDED", "FAILED", "SKIPPED"}
        assert by_status["SUCCEEDED"]["source_document_id"]
        assert by_status["SUCCEEDED"]["http_status"] == 200
        assert by_status["SUCCEEDED"]["snapshot"]["content_type"].startswith("text/html")
        assert by_status["FAILED"]["http_status"] == 503
        assert "503" in by_status["FAILED"]["error_detail"]
        assert "BROWSER_RENDER" in by_status["SKIPPED"]["error_detail"]

        detail = client.get(
            f"/api/v1/admin/ingestion-runs/{run_id}", headers=_headers(admin_state)
        ).json()
        assert detail["snapshot_count"] == 1
        assert len(detail["documents"]) == 1
        doc = detail["documents"][0]
        assert doc["resource_id"] == str(state["ok"])
        assert doc["http_status"] == 200
        assert doc["content_length"] == 42

        async def audit_rows():
            async with _TestSession() as s:
                rows = await s.execute(
                    select(AdminAuditLog.action, AdminAuditLog.after_state).where(
                        AdminAuditLog.entity_id == source_id
                    )
                )
                return rows.all()

        actions = _run(audit_rows())
        assert any(action == "SOURCE_FETCHED" for action, _ in actions)
        fetched = [after for action, after in actions if action == "SOURCE_FETCHED"][0]
        assert fetched["ingestion_run_id"] == run_id
        assert fetched["records_created"] == 1
    finally:
        _drop_sources([source_id])


def test_source_status_transitions_are_audited_distinctly(client, admin_state):
    """Lifecycle changes get their own audit actions, but never two rows for
    one edit: a status change is ACTIVATED/DEACTIVATED, anything else is
    SOURCE_UPDATED."""
    headers = _headers(admin_state)
    name = f"Chunk3 Audit Source {uuid.uuid4().hex[:8]}"
    created = client.post(
        "/api/v1/admin/sources",
        headers=headers,
        json={
            "source_name": name,
            "source_type": "GOVERNMENT_WEBSITE",
            "base_url": "https://example.gov.in/audit-transition",
            "status": "ACTIVE",
        },
    )
    assert created.status_code == 200, created.text
    source_id = created.json()["source_id"]
    try:
        assert (
            client.patch(
                f"/api/v1/admin/sources/{source_id}",
                headers=headers,
                json={"status": "INACTIVE"},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/admin/sources/{source_id}",
                headers=headers,
                json={"status": "ACTIVE"},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/admin/sources/{source_id}",
                headers=headers,
                json={"authority_name": "Updated Authority"},
            ).status_code
            == 200
        )

        async def actions():
            async with _TestSession() as s:
                rows = await s.execute(
                    select(AdminAuditLog.action).where(
                        AdminAuditLog.entity_id == uuid.UUID(source_id)
                    )
                )
                return [row[0] for row in rows]

        recorded = _run(actions())
        assert recorded.count("SOURCE_CREATED") == 1
        assert recorded.count("SOURCE_DEACTIVATED") == 1
        assert recorded.count("SOURCE_ACTIVATED") == 1
        assert recorded.count("SOURCE_UPDATED") == 1
    finally:
        _drop_sources([uuid.UUID(source_id)])


def test_manual_fetch_requires_active_source(client, admin_state):
    headers = _headers(admin_state)
    marker = uuid.uuid4().hex[:8]
    state: dict = {}

    async def setup():
        async with _TestSession() as s:
            source = SchemeSource(
                source_name=f"Chunk3 Inactive {marker}",
                source_type="GOVERNMENT_WEBSITE",
                base_url=f"https://chunk3-inactive-{marker}.example.gov.in/",
                status="INACTIVE",
            )
            s.add(source)
            await s.commit()
            state["source_id"] = source.source_id

    _run(setup())
    try:
        r = client.post(
            f"/api/v1/admin/sources/{state['source_id']}/fetch", headers=headers
        )
        assert r.status_code == 400
        assert "not ACTIVE" in r.json()["detail"]
        assert (
            client.post(f"/api/v1/admin/sources/{uuid.uuid4()}/fetch", headers=headers).status_code
            == 404
        )
    finally:
        _drop_sources([state["source_id"]])


# ----------------------------------------------------------------------
# Authorization
# ----------------------------------------------------------------------


def test_new_endpoints_require_admin(client, admin_state, viewer_state, seeded):
    anon = client.get("/api/v1/admin/ingestion-runs")
    assert anon.status_code == 401
    viewer_headers = _headers(viewer_state)
    admin_headers = _headers(admin_state)

    paths = [
        "/api/v1/admin/ingestion-runs",
        "/api/v1/admin/jobs",
        f"/api/v1/admin/ingestion-runs/{seeded['run_a']}",
        f"/api/v1/admin/ingestion-runs/{seeded['run_a']}/items",
        "/api/v1/admin/resources",
        f"/api/v1/admin/resources/{seeded['r1']}",
        f"/api/v1/admin/resources/{seeded['r1']}/snapshots",
        f"/api/v1/admin/sources/{seeded['source_a']}",
        f"/api/v1/admin/sources/{seeded['source_a']}/snapshots",
        f"/api/v1/admin/snapshots/{seeded['doc_a1']}",
        f"/api/v1/admin/snapshots/{seeded['doc_a1']}/content",
    ]
    for path in paths:
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers=viewer_headers).status_code == 403, path

    assert (
        client.post(
            "/api/v1/admin/resources",
            headers=viewer_headers,
            json={
                "source_id": str(seeded["source_a"]),
                "resource_name": "Nope",
                "resource_url": "https://example.gov.in/nope",
                "resource_type": "OTHER",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/admin/resources/{seeded['r1']}/retire", headers=viewer_headers
        ).status_code
        == 403
    )
    assert client.post(
        f"/api/v1/admin/sources/{seeded['source_a']}/fetch-jobs", headers=viewer_headers
    ).status_code == 403
    # Admin can read the same endpoints.
    for path in paths:
        assert client.get(path, headers=admin_headers).status_code == 200, path


def test_source_fetch_job_is_durable_idempotent_and_inspectable(client, admin_state):
    """The async admin path queues work without changing legacy synchronous fetch."""
    headers = _headers(admin_state)
    name = f"Background Job Source {uuid.uuid4().hex[:8]}"
    created = client.post(
        "/api/v1/admin/sources",
        headers=headers,
        json={
            "source_name": name,
            "source_type": "GOVERNMENT_WEBSITE",
            "base_url": "https://example.gov.in/job-test",
            "status": "ACTIVE",
        },
    )
    assert created.status_code == 200, created.text
    source_id = created.json()["source_id"]
    key = str(uuid.uuid4())
    queued = None
    try:
        response = client.post(
            f"/api/v1/admin/sources/{source_id}/fetch-jobs",
            headers={**headers, "Idempotency-Key": key},
        )
        assert response.status_code == 202, response.text
        queued = response.json()
        assert queued["status"] == "QUEUED"
        assert queued["payload"]["source_id"] == source_id
        assert queued["attempt_count"] == 0

        repeated = client.post(
            f"/api/v1/admin/sources/{source_id}/fetch-jobs",
            headers={**headers, "Idempotency-Key": key},
        )
        assert repeated.status_code == 202, repeated.text
        assert repeated.json()["job_id"] == queued["job_id"]

        detail = client.get(f"/api/v1/admin/jobs/{queued['job_id']}", headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["attempts"] == []
        listed = client.get("/api/v1/admin/jobs?status=QUEUED", headers=headers)
        assert listed.status_code == 200, listed.text
        assert any(item["job_id"] == queued["job_id"] for item in listed.json()["items"])
    finally:
        async def cleanup_job():
            async with _TestSession() as session:
                if queued:
                    await session.execute(delete(BackgroundJob).where(BackgroundJob.job_id == uuid.UUID(queued["job_id"])))
                    await session.commit()

        _run(cleanup_job())
        _drop_sources([uuid.UUID(source_id)])


def test_background_job_retry_classification_and_error_redaction():
    from app.services.background_job_service import _retryable_ingestion_failure, _sanitize_error

    assert _retryable_ingestion_failure("Source returned HTTP 503")
    assert not _retryable_ingestion_failure("Source returned HTTP 404")
    assert "token=private" not in _sanitize_error("Could not fetch https://example.gov.in/file?token=private")
    assert "[REDACTED]" in _sanitize_error("Could not fetch https://example.gov.in/file?token=private")
