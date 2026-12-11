"""
Chunk 2 — admin list UX tests: server-side pagination, search, filters,
sorting, and the corrected dashboard breakdown.

Covers (HTTP-level against the real dev database, real throwaway rows):
  - paging envelope {items,total,page,page_size,total_pages} for users /
    schemes / submissions / sources / ingestion-runs;
  - invalid page/page_size/sort params -> clean 400 (arbitrary sort columns
    never reach the query);
  - trimmed, escaped search; validated status/role/category filters;
  - verified/unverified scheme filter driven by last_verified_at only;
  - dashboard stats expose a scheme status/verification breakdown computed
    server-side (no client-side re-derivation), plus an audit-fed
    recent-activity feed;
  - Chunk 1 securities stay intact through the refactors (role guards are
    regression-covered in test_admin_audit).

SAFETY: HTTP tests create throwaway users/schemes/sources and delete them
(and their audit rows) in finally blocks. Seeded data is never modified.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserSession, UserRole
from app.models.scheme import SchemeMaster
from app.models.scheme_source import SchemeSource

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def _make_user_with_role(role: str | None) -> dict:
    from app.repositories.auth_repository import AuthRepository

    email = f"lists.paged.test.{uuid.uuid4().hex[:8]}@example.com"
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


def _cleanup_states(*states) -> None:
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


def _headers(state: dict) -> dict:
    return {"Authorization": f"Bearer {state['token']}"}


def _make_schemes(client, headers: dict, specs: list[dict]) -> list[str]:
    """Create throwaway schemes; return their ids for cleanup."""
    ids: list[str] = []
    for spec in specs:
        body = {"scheme_name": spec.pop("scheme_name"), "status": "ACTIVE", **spec}
        r = client.post("/api/v1/admin/schemes", headers=headers, json=body)
        assert r.status_code == 201, r.text
        ids.append(r.json()["scheme_id"])
    return ids


def _drop_schemes(ids: list[str]) -> None:
    from app.cache import invalidate_admin_stats

    async def cleanup():
        async with _TestSession() as s:
            if ids:
                await s.execute(
                    delete(SchemeMaster).where(
                        SchemeMaster.scheme_id.in_([uuid.UUID(i) for i in ids])
                    )
                )
            await s.commit()
        await invalidate_admin_stats()

    _run(cleanup())


PAGED_KEYS = {"items", "total", "page", "page_size", "total_pages"}


# ----------------------------------------------------------------------
# Users: pagination / search / role filter / sorting
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def admin_state():
    state = _make_user_with_role("ADMIN")
    yield state
    _cleanup_states(state)


def test_users_list_defaults_to_paged_envelope(client, admin_state):
    body = client.get("/api/v1/admin/users", headers=_headers(admin_state)).json()
    assert PAGED_KEYS <= set(body)
    assert body["page"] == 1
    assert body["page_size"] == 25
    assert body["total"] >= 1
    # The freshly created throwaway admin is on (or near) the first page.
    emails = [u["email"] for u in body["items"]]
    assert len(emails) == len(set(emails))
    assert body["total_pages"] == -(-body["total"] // body["page_size"])


def test_users_email_search_is_trimmed_and_case_insensitive(client, admin_state):
    marker = uuid.uuid4().hex[:8]
    probe = _make_user_with_role(None)
    try:
        # Give the probe an obviously unique email fragment.
        async def rename():
            async with _TestSession() as s:
                row = await s.get(UserAccount, probe["user_id"])
                row.email = f"paged.search.{marker}@example.com"
                await s.commit()

        _run(rename())

        r = client.get(
            "/api/v1/admin/users",
            headers=_headers(admin_state),
            params={"search": f"  PAGED.SEARCH.{marker}  "},
        )
        body = r.json()
        assert body["total"] == 1, body
        assert body["items"][0]["email"] == f"paged.search.{marker}@example.com"
    finally:
        _cleanup_states(probe)


def test_users_role_filter_and_sort(client, admin_state):
    # role filter returns only admins — including our fresh throwaway admin.
    body = client.get(
        "/api/v1/admin/users", headers=_headers(admin_state), params={"role": "ADMIN"}
    ).json()
    assert all("ADMIN" in u["roles"] for u in body["items"])
    assert any(u["user_id"] == str(admin_state["user_id"]) for u in body["items"])

    bad = client.get(
        "/api/v1/admin/users", headers=_headers(admin_state), params={"role": "SUPERUSER"}
    )
    assert bad.status_code == 400

    body = client.get(
        "/api/v1/admin/users",
        headers=_headers(admin_state),
        params={"sort_by": "email", "sort_order": "asc", "page_size": 100},
    ).json()
    emails = [u["email"] for u in body["items"]]
    assert emails == sorted(emails)


def test_users_rejects_invalid_paging_and_sort(client, admin_state):
    for expected_status, params, detail in [
        (400, {"page": 0}, "page must be >= 1"),
        (400, {"page_size": 0}, "page_size must be"),
        (400, {"page_size": 101}, "page_size must be"),
        # Non-integer page_size fails FastAPI's native int parsing (422);
        # integers outside the range get our clean 400.
        (422, {"page_size": "big"}, None),
        (400, {"sort_by": "password_hash"}, "sort_by must be"),
        (400, {"sort_order": "sideways"}, "sort_order"),
    ]:
        r = client.get("/api/v1/admin/users", headers=_headers(admin_state), params=params)
        assert r.status_code == expected_status, (params, r.status_code)
        if detail:
            assert detail.split()[0] in r.json()["detail"]


# ----------------------------------------------------------------------
# Schemes: pagination / search / filters / sorting / verification filter
# ----------------------------------------------------------------------


def test_schemes_pagination_search_and_filters(client, admin_state):
    headers = _headers(admin_state)
    marker = uuid.uuid4().hex[:8]
    ids = _make_schemes(
        client,
        headers,
        [
            {"scheme_name": f"Paged Probe Alpha {marker}", "status": "ACTIVE"},
            {"scheme_name": f"Paged Probe Beta {marker}", "status": "INACTIVE"},
            {
                "scheme_name": f"Paged Probe Gamma {marker}",
                "scheme_category": "HEALTHCARE",
            },
        ],
    )
    try:
        # Search is trimmed and matches name case-insensitively.
        body = client.get(
            "/api/v1/admin/schemes", headers=headers, params={"search": "  paged probe "}
        ).json()
        assert body["total"] == 3
        names = {item["scheme_name"] for item in body["items"]}
        assert names == {
            f"Paged Probe Alpha {marker}",
            f"Paged Probe Beta {marker}",
            f"Paged Probe Gamma {marker}",
        }

        body = client.get(
            "/api/v1/admin/schemes",
            headers=headers,
            params={"search": marker, "status": "INACTIVE"},
        ).json()
        assert body["total"] == 1
        assert body["items"][0]["scheme_name"] == f"Paged Probe Beta {marker}"

        body = client.get(
            "/api/v1/admin/schemes",
            headers=headers,
            params={"search": marker, "category": "HEALTHCARE"},
        ).json()
        assert body["total"] == 1
        assert body["items"][0]["scheme_category"] == "HEALTHCARE"

        # Newly created schemes are unverified byChunk-1 design.
        body = client.get(
            "/api/v1/admin/schemes",
            headers=headers,
            params={"search": marker, "verified": "false"},
        ).json()
        assert body["total"] == 3
        assert all(item["last_verified_at"] is None for item in body["items"])

        # Wildcards in the search term match literally, never as patterns.
        body = client.get(
            "/api/v1/admin/schemes", headers=headers, params={"search": f"paged probe {marker[0]}%"}
        ).json()
        assert body["total"] == 0

        # Whitelisted sort desc puts the newest name last alphabetically.
        body = client.get(
            "/api/v1/admin/schemes",
            headers=headers,
            params={"search": marker, "sort_by": "name", "sort_order": "desc"},
        ).json()
        names = [item["scheme_name"] for item in body["items"]]
        assert names[0] == f"Paged Probe Gamma {marker}"

        # Page slicing is real.
        body = client.get(
            "/api/v1/admin/schemes",
            headers=headers,
            params={"search": marker, "page": 2, "page_size": 2},
        ).json()
        assert body["page"] == 2 and len(body["items"]) == 1

        for params in (
            {"status": "GARBAGE"},
            {"category": "GARBAGE"},
            {"verified": "maybe"},
            {"sort_by": "scheme_id; drop table"},
        ):
            r = client.get("/api/v1/admin/schemes", headers=headers, params=params)
            assert r.status_code == 400, (params, r.status_code)
    finally:
        _drop_schemes(ids)


# ----------------------------------------------------------------------
# Submissions: pagination / status filter / sorting
# ----------------------------------------------------------------------


def test_submissions_paged_with_status_filter(client, admin_state):
    body = client.get("/api/v1/admin/submissions", headers=_headers(admin_state)).json()
    assert PAGED_KEYS <= set(body)
    assert body["page"] == 1

    r = client.get(
        "/api/v1/admin/submissions", headers=_headers(admin_state), params={"status": "NOPE"}
    )
    assert r.status_code == 400

    r = client.get(
        "/api/v1/admin/submissions",
        headers=_headers(admin_state),
        params={"sort_by": "started_at", "sort_order": "desc"},
    )
    assert r.status_code == 200
    r2 = client.get(
        "/api/v1/admin/submissions",
        headers=_headers(admin_state),
        params={"sort_by": "citizen_password"},
    )
    assert r2.status_code == 400


# ----------------------------------------------------------------------
# Sources: pagination / search / filter / sort
# ----------------------------------------------------------------------


def test_sources_pagination_search_filter_sort(client, admin_state):
    headers = _headers(admin_state)
    marker = uuid.uuid4().hex[:8]
    source_ids: list[str] = []

    def create(name: str, status: str = "ACTIVE") -> str:
        r = client.post(
            "/api/v1/admin/sources",
            headers=headers,
            json={
                "source_name": name,
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": f"https://paged-probe-{marker}.example.gov.in/{name}",
                "status": status,
            },
        )
        assert r.status_code == 200, r.text
        return r.json()["source_id"]

    async def drop(ids):
        async with _TestSession() as s:
            await s.execute(
                delete(SchemeSource).where(
                    SchemeSource.source_id.in_([uuid.UUID(i) for i in ids])
                )
            )
            await s.execute(
                delete(AdminAuditLog).where(
                    AdminAuditLog.entity_id.in_([uuid.UUID(i) for i in ids])
                )
            )
            await s.commit()

    try:
        source_ids = [
            create(f"Paged Src A {marker}"),
            create(f"Paged Src B {marker}", status="RETIRED"),
        ]

        body = client.get(
            "/api/v1/admin/sources", headers=headers, params={"search": marker}
        ).json()
        # Chunk 1 duplicate-name protection guarantees exactly these two.
        assert body["total"] == 2
        assert PAGED_KEYS <= set(body)

        body = client.get(
            "/api/v1/admin/sources",
            headers=headers,
            params={"search": marker, "status": "RETIRED"},
        ).json()
        assert body["total"] == 1
        assert body["items"][0]["status"] == "RETIRED"

        body = client.get(
            "/api/v1/admin/sources",
            headers=headers,
            params={"search": marker, "sort_by": "name", "sort_order": "asc"},
        ).json()
        names = [item["source_name"] for item in body["items"]]
        assert names == sorted(names)

        r = client.get(
            "/api/v1/admin/sources", headers=headers, params={"status": "GARBAGE"}
        )
        assert r.status_code == 400
    finally:
        if source_ids:
            _run(drop(source_ids))


# ----------------------------------------------------------------------
# Ingestion runs: paged envelope + validated status filter
# ----------------------------------------------------------------------


def test_ingestion_runs_paged(client, admin_state):
    body = client.get("/api/v1/admin/ingestion-runs", headers=_headers(admin_state)).json()
    assert PAGED_KEYS <= set(body)

    r = client.get(
        "/api/v1/admin/ingestion-runs", headers=_headers(admin_state), params={"status": "WEIRD"}
    )
    assert r.status_code == 400


# ----------------------------------------------------------------------
# Dashboard: corrected, server-side scheme breakdown + audit feed
# ----------------------------------------------------------------------


def test_stats_expose_server_side_scheme_breakdown(client, admin_state):
    headers = _headers(admin_state)
    marker = uuid.uuid4().hex[:8]
    ids = _make_schemes(
        client,
        headers,
        [
            {"scheme_name": f"Stats Probe Active {marker}", "status": "ACTIVE"},
            {"scheme_name": f"Stats Probe Archived {marker}", "status": "INACTIVE"},
        ],
    )
    try:
        body = client.get("/api/v1/admin/stats", headers=headers).json()
        assert set(body["schemes"]) == {
            "total",
            "active",
            "inactive",
            "verified",
            "unverified",
            "active_without_rules",
        }
        assert body["schemes"]["total"] == body["counts"]["schemes"]
        # With no rules, every throwaway scheme counts as without-rules and
        # unverified (Chunk 1: creation never fabricates a verification).
        assert body["schemes"]["unverified"] >= 2
        assert body["schemes"]["active_without_rules"] >= 1

        # The audit foundation feeds a recent-activity list (no PII beyond
        # actor emails that are already admin-visible).
        assert isinstance(body["recent_activity"], list)
        for entry in body["recent_activity"]:
            assert {"action", "entity_type", "outcome", "created_at"} <= set(entry)

        # The old bare counts + registrations contract is preserved.
        assert set(body["counts"]) == {
            "users",
            "citizens",
            "schemes",
            "submissions",
            "assessments",
        }
        assert isinstance(body["recent_registrations"], list)
    finally:
        _drop_schemes(ids)


def test_stats_breakdown_matches_database_reality(client, admin_state):
    """The breakdown numbers are consistent with a direct count query."""
    from sqlalchemy import func, select

    headers = _headers(admin_state)

    async def counts():
        async with _TestSession() as s:
            total = (
                await s.execute(select(func.count()).select_from(SchemeMaster))
            ).scalar_one()
            active = (
                await s.execute(
                    select(func.count())
                    .select_from(SchemeMaster)
                    .where(SchemeMaster.status == "ACTIVE")
                )
            ).scalar_one()
            inactive = (
                await s.execute(
                    select(func.count())
                    .select_from(SchemeMaster)
                    .where(SchemeMaster.status == "INACTIVE")
                )
            ).scalar_one()
            expired = (
                await s.execute(
                    select(func.count())
                    .select_from(SchemeMaster)
                    .where(SchemeMaster.status == "EXPIRED")
                )
            ).scalar_one()
            return total, active, inactive + expired

    total, active, inactive = _run(counts())
    body = client.get("/api/v1/admin/stats", headers=headers).json()
    assert body["schemes"]["total"] == total
    assert body["schemes"]["active"] == active
    assert body["schemes"]["inactive"] == inactive
    assert body["schemes"]["active"] + body["schemes"]["inactive"] == total


@pytest.mark.asyncio
async def test_stats_still_hides_internal_errors():
    from fastapi import HTTPException

    from app.api.v1.admin import admin_stats

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("password=hunter2 host=internal-db-01 refused")

    with pytest.raises(HTTPException) as excinfo:
        await admin_stats(db=BrokenSession())

    assert excinfo.value.status_code == 500
    assert "hunter2" not in str(excinfo.value.detail)
