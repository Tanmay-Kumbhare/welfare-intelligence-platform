"""
Focused test suite for Admin Audit Log Explorer (Chunk 5).

Covers:
  1. Authentication & RBAC (anonymous -> 401, non-admin -> 403, admin -> 200)
  2. Pagination (page, page_size, total, total_pages, validation 400s)
  3. Search (by action, entity type, entity ID, actor email, context)
  4. Filters (by action, entity type, outcome, actor email, date range)
  5. Sorting (default newest-first, whitelisted fields, rejection of invalid sort columns)
  6. Detail endpoint (200 with before/after/context, 404 for missing, 401/403 guards)
  7. Data integrity & sanitization (passwords, tokens, secrets masked with [REDACTED])
  8. Append-only isolation (POST/PUT/PATCH/DELETE rejected on audit routes)
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as c:
        yield c


def _make_user(roles: tuple[str, ...] = ("ADMIN",)) -> dict:
    from app.repositories.auth_repository import AuthRepository

    email = f"audit.explorer.{uuid.uuid4().hex[:10]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="hashed_pw")
            s.add(user)
            await s.flush()
            for role in roles:
                s.add(UserRole(user_id=user.user_id, role=role))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=1)
            await s.commit()
            state["user_id"] = user.user_id
            state["email"] = email
            state["token"] = token

    _run(make())
    return state


def _cleanup(*states: dict) -> None:
    async def cleanup():
        async with _TestSession() as s:
            ids = [state["user_id"] for state in states if "user_id" in state]
            if ids:
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.actor_user_id.in_(ids))
                )
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(ids))
                )
                await s.execute(delete(UserSession).where(UserSession.user_id.in_(ids)))
                await s.execute(delete(UserRole).where(UserRole.user_id.in_(ids)))
                await s.execute(delete(UserAccount).where(UserAccount.user_id.in_(ids)))
                await s.commit()

    _run(cleanup())


def _headers(state: dict) -> dict:
    return {"Authorization": f"Bearer {state['token']}"}


@pytest.fixture(scope="module")
def admin_state():
    state = _make_user(("ADMIN",))
    yield state
    _cleanup(state)


@pytest.fixture(scope="module")
def non_admin_state():
    state = _make_user(("CITIZEN",))
    yield state
    _cleanup(state)


@pytest.fixture(scope="module")
def seeded_audit_entries(admin_state):
    """Seed distinct audit entries for explorer test queries and clean up after."""
    entries_data = []
    base_time = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    target_entity_id = uuid.uuid4()

    async def seed():
        async with _TestSession() as s:
            # 1. SCHEME_CREATED - success
            e1 = AdminAuditLog(
                actor_user_id=admin_state["user_id"],
                actor_email=admin_state["email"],
                action="SCHEME_CREATED",
                entity_type="SCHEME",
                entity_id=target_entity_id,
                before_state=None,
                after_state={"scheme_name": "Explorer Scholarship", "status": "ACTIVE"},
                context={"source": "manual_admin"},
                outcome="SUCCESS",
                created_at=base_time,
            )
            s.add(e1)

            # 2. SCHEME_UPDATED - success with sensitive fields to test sanitization
            e2 = AdminAuditLog(
                actor_user_id=admin_state["user_id"],
                actor_email=admin_state["email"],
                action="SCHEME_UPDATED",
                entity_type="SCHEME",
                entity_id=target_entity_id,
                before_state={"scheme_name": "Explorer Scholarship", "api_key": "raw_secret_key_123"},
                after_state={"scheme_name": "Explorer Scholarship Plus", "token_hash": "raw_token_xyz"},
                context={"reason": "annual update", "user_password": "supersecretpassword"},
                outcome="SUCCESS",
                created_at=base_time + timedelta(hours=1),
            )
            s.add(e2)

            # 3. SOURCE_CREATED - success
            source_entity_id = uuid.uuid4()
            e3 = AdminAuditLog(
                actor_user_id=admin_state["user_id"],
                actor_email=admin_state["email"],
                action="SOURCE_CREATED",
                entity_type="SOURCE",
                entity_id=source_entity_id,
                before_state=None,
                after_state={"source_name": "National Welfare Portal", "status": "ACTIVE"},
                context={"auto_verify": True},
                outcome="SUCCESS",
                created_at=base_time + timedelta(hours=2),
            )
            s.add(e3)

            # 4. ADMIN_ROLE_CHANGE_DENIED - denied outcome
            e4 = AdminAuditLog(
                actor_user_id=admin_state["user_id"],
                actor_email=admin_state["email"],
                action="ADMIN_ROLE_CHANGE_DENIED",
                entity_type="USER",
                entity_id=admin_state["user_id"],
                before_state=None,
                after_state=None,
                context={"denial_reason": "self_demotion_blocked"},
                outcome="DENIED",
                created_at=base_time + timedelta(hours=3),
            )
            s.add(e4)

            await s.commit()
            entries_data.extend([
                {"audit_id": e1.audit_id, "action": e1.action, "entity_type": e1.entity_type, "entity_id": target_entity_id},
                {"audit_id": e2.audit_id, "action": e2.action, "entity_type": e2.entity_type, "entity_id": target_entity_id},
                {"audit_id": e3.audit_id, "action": e3.action, "entity_type": e3.entity_type, "entity_id": source_entity_id},
                {"audit_id": e4.audit_id, "action": e4.action, "entity_type": e4.entity_type, "entity_id": admin_state["user_id"]},
            ])

    _run(seed())
    yield entries_data

    async def teardown():
        async with _TestSession() as s:
            audit_ids = [e["audit_id"] for e in entries_data]
            await s.execute(delete(AdminAuditLog).where(AdminAuditLog.audit_id.in_(audit_ids)))
            await s.commit()

    _run(teardown())


# ----------------------------------------------------------------------
# 1. Authentication & RBAC
# ----------------------------------------------------------------------


def test_anonymous_cannot_access_audit_list(client):
    res = client.get("/api/v1/admin/audit-logs")
    assert res.status_code == 401


def test_non_admin_cannot_access_audit_list(client, non_admin_state):
    res = client.get("/api/v1/admin/audit-logs", headers=_headers(non_admin_state))
    assert res.status_code == 403


def test_admin_can_access_audit_list(client, admin_state, seeded_audit_entries):
    res = client.get("/api/v1/admin/audit-logs", headers=_headers(admin_state))
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    assert "total" in data
    assert "page" in data
    assert "page_size" in data
    assert "total_pages" in data
    assert data["total"] >= len(seeded_audit_entries)


# ----------------------------------------------------------------------
# 2. Pagination
# ----------------------------------------------------------------------


def test_pagination_parameters(client, admin_state, seeded_audit_entries):
    res = client.get(
        "/api/v1/admin/audit-logs?page=1&page_size=2",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data["items"]) <= 2
    assert data["page"] == 1
    assert data["page_size"] == 2
    assert data["total_pages"] >= 2


def test_pagination_validation(client, admin_state):
    # Invalid page (< 1)
    res = client.get("/api/v1/admin/audit-logs?page=0", headers=_headers(admin_state))
    assert res.status_code == 400
    assert "page must be >= 1" in res.json()["detail"]

    # Invalid page_size (> 100)
    res = client.get("/api/v1/admin/audit-logs?page_size=200", headers=_headers(admin_state))
    assert res.status_code == 400
    assert "page_size must be between 1 and 100" in res.json()["detail"]


# ----------------------------------------------------------------------
# 3. Search
# ----------------------------------------------------------------------


def test_search_by_action(client, admin_state, seeded_audit_entries):
    res = client.get(
        "/api/v1/admin/audit-logs?search=SCHEME_CREATED",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert any(item["action"] == "SCHEME_CREATED" for item in items)


def test_search_by_entity_id(client, admin_state, seeded_audit_entries):
    target_id = str(seeded_audit_entries[0]["entity_id"])
    # Partial UUID search
    prefix = target_id[:8]
    res = client.get(
        f"/api/v1/admin/audit-logs?search={prefix}",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert any(item["entity_id"] == target_id for item in items)


def test_search_by_actor_email(client, admin_state, seeded_audit_entries):
    email = admin_state["email"]
    res = client.get(
        f"/api/v1/admin/audit-logs?search={email}",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert all(item["actor_email"] == email for item in items)


# ----------------------------------------------------------------------
# 4. Filters
# ----------------------------------------------------------------------


def test_filter_by_action(client, admin_state, seeded_audit_entries):
    res = client.get(
        "/api/v1/admin/audit-logs?action=SOURCE_CREATED",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert all(item["action"] == "SOURCE_CREATED" for item in items)


def test_filter_by_entity_type(client, admin_state, seeded_audit_entries):
    res = client.get(
        "/api/v1/admin/audit-logs?entity_type=SOURCE",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert all(item["entity_type"] == "SOURCE" for item in items)


def test_filter_by_outcome(client, admin_state, seeded_audit_entries):
    res = client.get(
        "/api/v1/admin/audit-logs?outcome=DENIED",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert all(item["outcome"] == "DENIED" for item in items)


def test_filter_by_actor_email(client, admin_state, seeded_audit_entries):
    res = client.get(
        f"/api/v1/admin/audit-logs?actor_email={admin_state['email']}",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert all(item["actor_email"] == admin_state["email"] for item in items)


def test_filter_by_date_range(client, admin_state, seeded_audit_entries):
    # Search within the 2026-06-01 window
    from_d = "2026-06-01T00:00:00Z"
    to_d = "2026-06-01T23:59:59Z"
    res = client.get(
        f"/api/v1/admin/audit-logs?from_date={from_d}&to_date={to_d}",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 4
    # Out of range test
    res_empty = client.get(
        "/api/v1/admin/audit-logs?from_date=2025-01-01T00:00:00Z&to_date=2025-01-02T00:00:00Z",
        headers=_headers(admin_state),
    )
    assert res_empty.status_code == 200
    assert len(res_empty.json()["items"]) == 0


# ----------------------------------------------------------------------
# 5. Sorting
# ----------------------------------------------------------------------


def test_sorting_default_newest_first(client, admin_state, seeded_audit_entries):
    res = client.get("/api/v1/admin/audit-logs", headers=_headers(admin_state))
    assert res.status_code == 200
    items = res.json()["items"]
    if len(items) >= 2:
        dates = [item["created_at"] for item in items]
        assert dates == sorted(dates, reverse=True)


def test_sorting_whitelisted_fields(client, admin_state):
    # Valid sort: action asc
    res = client.get(
        "/api/v1/admin/audit-logs?sort_by=action&sort_order=asc",
        headers=_headers(admin_state),
    )
    assert res.status_code == 200

    # Invalid sort column rejected
    res_bad = client.get(
        "/api/v1/admin/audit-logs?sort_by=malicious_sql_injection",
        headers=_headers(admin_state),
    )
    assert res_bad.status_code == 400
    assert "sort_by must be one of" in res_bad.json()["detail"]


# ----------------------------------------------------------------------
# 6. Detail endpoint
# ----------------------------------------------------------------------


def test_get_audit_log_detail_success(client, admin_state, seeded_audit_entries):
    target = seeded_audit_entries[0]
    audit_id = str(target["audit_id"])
    res = client.get(f"/api/v1/admin/audit-logs/{audit_id}", headers=_headers(admin_state))
    assert res.status_code == 200
    data = res.json()
    assert data["audit_id"] == audit_id
    assert data["action"] == "SCHEME_CREATED"
    assert data["entity_type"] == "SCHEME"
    assert data["entity_id"] == str(target["entity_id"])
    assert data["outcome"] == "SUCCESS"
    assert data["after_state"]["scheme_name"] == "Explorer Scholarship"


def test_get_audit_log_detail_404(client, admin_state):
    missing_id = str(uuid.uuid4())
    res = client.get(f"/api/v1/admin/audit-logs/{missing_id}", headers=_headers(admin_state))
    assert res.status_code == 404
    assert "not found" in res.json()["detail"].lower()


def test_get_audit_log_detail_authorization(client, non_admin_state, seeded_audit_entries):
    audit_id = str(seeded_audit_entries[0]["audit_id"])
    # 401 anonymous
    assert client.get(f"/api/v1/admin/audit-logs/{audit_id}").status_code == 401
    # 403 non-admin
    assert client.get(
        f"/api/v1/admin/audit-logs/{audit_id}", headers=_headers(non_admin_state)
    ).status_code == 403


# ----------------------------------------------------------------------
# 7. Data integrity & sanitization
# ----------------------------------------------------------------------


def test_sanitization_masks_sensitive_data(client, admin_state, seeded_audit_entries):
    # Entry 2 was seeded with api_key, token_hash, and user_password
    entry2_id = str(seeded_audit_entries[1]["audit_id"])
    res = client.get(f"/api/v1/admin/audit-logs/{entry2_id}", headers=_headers(admin_state))
    assert res.status_code == 200
    data = res.json()

    # Sensitive fields are masked in response
    assert data["before_state"]["api_key"] == "[REDACTED]"
    assert data["after_state"]["token_hash"] == "[REDACTED]"
    assert data["context"]["user_password"] == "[REDACTED]"
    # Non-sensitive fields are preserved
    assert data["before_state"]["scheme_name"] == "Explorer Scholarship"
    assert data["after_state"]["scheme_name"] == "Explorer Scholarship Plus"
    assert data["context"]["reason"] == "annual update"


# ----------------------------------------------------------------------
# 8. Append-only isolation
# ----------------------------------------------------------------------


def test_audit_endpoints_reject_all_mutations(client, admin_state, seeded_audit_entries):
    audit_id = str(seeded_audit_entries[0]["audit_id"])
    headers = _headers(admin_state)

    # Collection level
    assert client.post("/api/v1/admin/audit-logs", headers=headers, json={}).status_code == 405
    assert client.delete("/api/v1/admin/audit-logs", headers=headers).status_code == 405
    assert client.put("/api/v1/admin/audit-logs", headers=headers, json={}).status_code == 405
    assert client.patch("/api/v1/admin/audit-logs", headers=headers, json={}).status_code == 405

    # Resource level
    assert client.post(f"/api/v1/admin/audit-logs/{audit_id}", headers=headers, json={}).status_code == 405
    assert client.delete(f"/api/v1/admin/audit-logs/{audit_id}", headers=headers).status_code in (404, 405)
    assert client.put(f"/api/v1/admin/audit-logs/{audit_id}", headers=headers, json={}).status_code in (404, 405)
    assert client.patch(f"/api/v1/admin/audit-logs/{audit_id}", headers=headers, json={}).status_code in (404, 405)
