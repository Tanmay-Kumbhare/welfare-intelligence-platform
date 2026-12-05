"""
Chunk 1 — admin security + audit foundation tests.

Covers:
  - role safeguards (self-demotion blocked, last-admin logic) and their audit
    records, including DENIED attempts;
  - append-only audit trail: actor/action/entity/timestamp present, no
    credential material stored, no mutation routes exposed;
  - audit/mutation transaction coupling (a failed audit write aborts the
    mutation);
  - source URL validation parity between POST and PATCH, and clean 409s for
    duplicate source names;
  - scheme verification-path bypass (last_verified_at is not writable via
    PATCH) and SCHEME_VERIFIED audit coverage;
  - /admin/stats never exposes internal exception text.

SAFETY: unit/service tests run inside a rolled-back transaction. HTTP tests
create real throwaway users/schemes/sources and delete them (and the audit
rows they produced) in finally blocks. Seeded data is never modified.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.v1.admin import admin_revocation_denial, admin_stats
from app.config import get_settings
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme import SchemeMaster
from app.models.scheme_source import SchemeSource
from app.services.admin_audit_service import (
    OUTCOME_DENIED,
    AdminAuditService,
    roles_state,
    rule_state,
    scheme_state,
    source_state,
)

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db():
    """Async session whose transaction is always rolled back."""
    async with _TestSession() as session:
        try:
            yield session
        finally:
            await session.rollback()


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


# ----------------------------------------------------------------------
# Throwaway admin accounts (real rows, cleaned up)
# ----------------------------------------------------------------------


def _make_user(roles: tuple[str, ...] = ("ADMIN",)) -> dict:
    from app.repositories.auth_repository import AuthRepository

    email = f"audit.test.{uuid.uuid4().hex[:10]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="x")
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
            ids = [state["user_id"] for state in states]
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
def admin_state() -> dict:
    state = _make_user(("ADMIN",))
    yield state
    _cleanup(state)


def _audit_rows(action: str, entity_id: uuid.UUID) -> list[AdminAuditLog]:
    async def fetch():
        async with _TestSession() as s:
            result = await s.execute(
                select(AdminAuditLog)
                .where(
                    AdminAuditLog.action == action,
                    AdminAuditLog.entity_id == entity_id,
                )
                .order_by(AdminAuditLog.created_at)
            )
            return list(result.scalars().all())

    return _run(fetch())


# ----------------------------------------------------------------------
# Unit: pure revocation policy
# ----------------------------------------------------------------------


class TestRevocationPolicy:
    def test_self_demotion_is_denied_even_with_other_admins(self):
        actor = uuid.uuid4()
        assert admin_revocation_denial(actor, actor, admin_count=5) == "SELF_DEMOTION"

    def test_last_admin_is_denied(self):
        assert admin_revocation_denial(uuid.uuid4(), uuid.uuid4(), 1) == "LAST_ADMIN"

    def test_other_admin_with_company_is_allowed(self):
        assert admin_revocation_denial(uuid.uuid4(), uuid.uuid4(), 2) is None


# ----------------------------------------------------------------------
# Unit: snapshots are safe + JSON-serializable
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_snapshots_are_json_safe_and_secret_free(db: AsyncSession):
    user = UserAccount(
        email=f"snapshot.{uuid.uuid4().hex[:8]}@example.com",
        provider="LOCAL",
        password_hash="super-secret-hash",
    )
    db.add(user)
    await db.flush()

    roles = roles_state(user, {"ADMIN"})
    assert roles["roles"] == ["ADMIN"]
    assert roles["user_id"] == str(user.user_id)
    assert "password_hash" not in roles
    assert "super-secret-hash" not in str(roles)

    scheme = SchemeMaster(
        scheme_name="Audit Snapshot Probe",
        status="ACTIVE",
        last_verified_at=date(2026, 1, 2),
    )
    db.add(scheme)
    await db.flush()

    snapshot = scheme_state(scheme)
    assert snapshot["scheme_id"] == str(scheme.scheme_id)
    assert snapshot["last_verified_at"] == "2026-01-02"  # date -> ISO string
    assert "password" not in str(snapshot).lower()

    # rule_state tolerates a partially-populated object without raising.
    assert rule_state(None) is None
    assert source_state(None) is None


@pytest.mark.asyncio
async def test_audit_service_writes_actor_action_entity_and_timestamp(db: AsyncSession):
    actor = UserAccount(
        email=f"writer.{uuid.uuid4().hex[:8]}@example.com",
        provider="LOCAL",
        password_hash="x",
    )
    db.add(actor)
    await db.flush()

    entry = await AdminAuditService(db).record(
        actor=actor,
        action="TEST_ACTION",
        entity_type="TEST_ENTITY",
        entity_id=actor.user_id,
        before={"a": 1},
        after={"a": 2},
        context={"why": "unit"},
    )

    assert entry.actor_user_id == actor.user_id
    assert entry.actor_email == actor.email
    assert entry.action == "TEST_ACTION"
    assert entry.entity_type == "TEST_ENTITY"
    assert entry.entity_id == actor.user_id
    assert entry.before_state == {"a": 1}
    assert entry.after_state == {"a": 2}
    assert entry.context == {"why": "unit"}
    assert entry.outcome == "SUCCESS"
    assert entry.created_at is not None
    assert isinstance(entry.created_at, datetime)
    assert entry.created_at.tzinfo is not None


def test_audit_service_source_and_rule_snapshots_exclude_credentials():
    from app.models.scheme import SchemeEligibilityRule

    rule = SchemeEligibilityRule(
        scheme_id=uuid.uuid4(),
        group_id=uuid.uuid4(),
        parameter_name="age",
        operator="GTE",
        required_value="18",
    )
    snapshot = rule_state(rule)
    assert snapshot["parameter_name"] == "age"
    assert "token" not in str(snapshot).lower()
    assert "password" not in str(snapshot).lower()


# ----------------------------------------------------------------------
# HTTP: role safeguards + audit
# ----------------------------------------------------------------------


def test_self_demotion_blocked_and_audited(client, admin_state):
    response = client.patch(
        f"/api/v1/admin/users/{admin_state['user_id']}/roles",
        headers=_headers(admin_state),
        json={"roles": []},
    )
    assert response.status_code == 400
    assert "own administrator" in response.json()["detail"]

    # Role is unchanged in the database.
    async def roles():
        async with _TestSession() as s:
            result = await s.execute(
                select(UserRole.role).where(
                    UserRole.user_id == admin_state["user_id"]
                )
            )
            return set(result.scalars().all())

    assert "ADMIN" in _run(roles())

    # The denied attempt is a security event: it IS recorded, with DENIED.
    rows = _audit_rows("ADMIN_ROLE_CHANGE_DENIED", admin_state["user_id"])
    assert rows, "self-demotion attempt was not audited"
    assert rows[-1].outcome == OUTCOME_DENIED
    assert rows[-1].context["reason"] == "SELF_DEMOTION"


def test_admin_grant_and_revoke_are_audited(client, admin_state):
    target = _make_user(())
    try:
        response = client.patch(
            f"/api/v1/admin/users/{target['user_id']}/roles",
            headers=_headers(admin_state),
            json={"roles": ["ADMIN"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["roles"] == ["ADMIN"]

        granted = _audit_rows("ADMIN_GRANTED", target["user_id"])
        assert len(granted) == 1
        assert granted[0].actor_user_id == admin_state["user_id"]
        assert granted[0].after_state["roles"] == ["ADMIN"]
        assert "password_hash" not in str(granted[0].after_state)

        # Duplicate role names are de-duplicated instead of inserted twice.
        response = client.patch(
            f"/api/v1/admin/users/{target['user_id']}/roles",
            headers=_headers(admin_state),
            json={"roles": ["ADMIN", "ADMIN"]},
        )
        assert response.status_code == 200
        assert response.json()["roles"] == ["ADMIN"]

        response = client.patch(
            f"/api/v1/admin/users/{target['user_id']}/roles",
            headers=_headers(admin_state),
            json={"roles": []},
        )
        assert response.status_code == 200, response.text

        revoked = _audit_rows("ADMIN_REVOKED", target["user_id"])
        assert len(revoked) == 1
        assert revoked[0].before_state["roles"] == ["ADMIN"]
        assert revoked[0].after_state["roles"] == []
    finally:
        _cleanup(target)


def test_unknown_roles_rejected(client, admin_state):
    response = client.patch(
        f"/api/v1/admin/users/{admin_state['user_id']}/roles",
        headers=_headers(admin_state),
        json={"roles": ["SUPERUSER"]},
    )
    assert response.status_code == 400
    assert "Unknown roles" in response.json()["detail"]


def test_audit_log_has_no_mutation_routes(client):
    """The trail is append-only from the API's perspective."""
    admin = _make_user(("ADMIN",))
    try:
        path = f"/api/v1/admin/audit-logs/{uuid.uuid4()}"
        for method in ("patch", "put", "delete"):
            call = getattr(client, method)
            response = (
                call(path, headers=_headers(admin))
                if method == "delete"
                else call(path, headers=_headers(admin), json={})
            )
            assert response.status_code in (404, 405), (method, response.status_code)
    finally:
        _cleanup(admin)


# ----------------------------------------------------------------------
# HTTP: schemes — audit coverage + verification bypass
# ----------------------------------------------------------------------


def test_scheme_lifecycle_is_audited_and_verification_cannot_be_bypassed(
    client, admin_state
):
    headers = _headers(admin_state)
    name = f"Audit Scheme {uuid.uuid4().hex[:8]}"
    scheme_id = None
    audit_entity_ids: list[uuid.UUID] = []
    try:
        response = client.post(
            "/api/v1/admin/schemes", headers=headers, json={"scheme_name": name}
        )
        assert response.status_code == 201, response.text
        scheme_id = response.json()["scheme_id"]
        audit_entity_ids.append(uuid.UUID(scheme_id))

        created = _audit_rows("SCHEME_CREATED", uuid.UUID(scheme_id))
        assert len(created) == 1
        assert created[0].actor_user_id == admin_state["user_id"]
        assert created[0].after_state["scheme_name"] == name

        # Update is audited with before/after.
        response = client.patch(
            f"/api/v1/admin/schemes/{scheme_id}",
            headers=headers,
            json={"description": "audited edit"},
        )
        assert response.status_code == 200, response.text
        updated = _audit_rows("SCHEME_UPDATED", uuid.UUID(scheme_id))
        assert len(updated) == 1
        assert updated[0].after_state["description"] == "audited edit"

        # Verification-path bypass: last_verified_at may not be smuggled in
        # through the generic metadata PATCH.
        response = client.patch(
            f"/api/v1/admin/schemes/{scheme_id}",
            headers=headers,
            json={"last_verified_at": "2026-01-01"},
        )
        assert response.status_code == 400
        assert "verify" in response.json()["detail"].lower()

        # The dedicated verify route is the only writer and is audited.
        response = client.post(
            f"/api/v1/admin/schemes/{scheme_id}/verify",
            headers=headers,
            json={"verified_on": "2026-01-01"},
        )
        assert response.status_code == 200, response.text
        verified = _audit_rows("SCHEME_VERIFIED", uuid.UUID(scheme_id))
        assert len(verified) == 1
        assert verified[0].context["verified_on"] == "2026-01-01"

        response = client.post(
            f"/api/v1/admin/schemes/{scheme_id}/archive", headers=headers
        )
        assert response.status_code == 200, response.text
        assert _audit_rows("SCHEME_ARCHIVED", uuid.UUID(scheme_id))

        response = client.post(
            f"/api/v1/admin/schemes/{scheme_id}/restore", headers=headers
        )
        assert response.status_code == 200, response.text
        assert _audit_rows("SCHEME_RESTORED", uuid.UUID(scheme_id))

        response = client.delete(f"/api/v1/admin/schemes/{scheme_id}", headers=headers)
        assert response.status_code == 200, response.text
        deleted = _audit_rows("SCHEME_DELETED", uuid.UUID(scheme_id))
        assert len(deleted) == 1
        # The row is gone; the audit snapshot keeps what it was.
        assert deleted[0].before_state["scheme_name"] == name
        scheme_id = None  # the scheme row itself is already gone
    finally:
        async def cleanup():
            async with _TestSession() as s:
                # Audit rows written by this test are test artifacts; remove
                # them so the dev trail only holds real admin actions.
                await s.execute(
                    delete(AdminAuditLog).where(
                        AdminAuditLog.entity_id.in_(audit_entity_ids)
                    )
                )
                if scheme_id is not None:
                    await s.execute(
                        delete(SchemeMaster).where(
                            SchemeMaster.scheme_id == uuid.UUID(scheme_id)
                        )
                    )
                await s.commit()

        _run(cleanup())


def test_failed_audit_write_aborts_the_mutation(client, admin_state, monkeypatch):
    """A mutation must never commit without its audit row."""
    name = f"Atomicity Probe {uuid.uuid4().hex[:8]}"

    async def boom(self, **kwargs):
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(AdminAuditService, "record", boom)

    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as failing:
        response = failing.post(
            "/api/v1/admin/schemes",
            headers=_headers(admin_state),
            json={"scheme_name": name},
        )
    assert response.status_code == 500

    async def exists():
        async with _TestSession() as s:
            result = await s.execute(
                select(SchemeMaster.scheme_id).where(SchemeMaster.scheme_name == name)
            )
            return result.scalar_one_or_none()

    assert _run(exists()) is None


# ----------------------------------------------------------------------
# HTTP: sources — URL validation parity + duplicate handling
# ----------------------------------------------------------------------


def test_source_url_validation_and_duplicate_conflict(client, admin_state):
    headers = _headers(admin_state)
    name = f"Audit Source {uuid.uuid4().hex[:8]}"
    source_id = None
    try:
        # POST rejects a non-http scheme exactly like PATCH must.
        response = client.post(
            "/api/v1/admin/sources",
            headers=headers,
            json={
                "source_name": f"{name} bad",
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": "ftp://example.gov.in/",
            },
        )
        assert response.status_code == 400

        response = client.post(
            "/api/v1/admin/sources",
            headers=headers,
            json={
                "source_name": name,
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": "https://example.gov.in/",
            },
        )
        assert response.status_code == 200, response.text
        source_id = response.json()["source_id"]
        assert _audit_rows("SOURCE_CREATED", uuid.UUID(source_id))

        # PATCH applies the same validator (audit finding: PATCH accepted junk).
        response = client.patch(
            f"/api/v1/admin/sources/{source_id}",
            headers=headers,
            json={"base_url": "javascript:alert(1)"},
        )
        assert response.status_code == 400

        # Duplicate names are a clean 409, never a 500.
        response = client.post(
            "/api/v1/admin/sources",
            headers=headers,
            json={
                "source_name": name,
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": "https://example.gov.in/",
            },
        )
        assert response.status_code == 409
        assert "already exists" in response.json()["detail"]

        other = client.post(
            "/api/v1/admin/sources",
            headers=headers,
            json={
                "source_name": f"{name} b",
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": "https://example.gov.in/b",
            },
        )
        assert other.status_code == 200, other.text
        other_id = other.json()["source_id"]
        try:
            response = client.patch(
                f"/api/v1/admin/sources/{other_id}",
                headers=headers,
                json={"source_name": name},
            )
            assert response.status_code == 409
        finally:

            async def drop_other():
                async with _TestSession() as s:
                    await s.execute(
                        delete(AdminAuditLog).where(
                            AdminAuditLog.entity_id == uuid.UUID(other_id)
                        )
                    )
                    await s.execute(
                        delete(SchemeSource).where(
                            SchemeSource.source_id == uuid.UUID(other_id)
                        )
                    )
                    await s.commit()

            _run(drop_other())
    finally:
        if source_id is not None:

            async def cleanup():
                async with _TestSession() as s:
                    await s.execute(
                        delete(AdminAuditLog).where(
                            AdminAuditLog.entity_id == uuid.UUID(source_id)
                        )
                    )
                    await s.execute(
                        delete(SchemeSource).where(
                            SchemeSource.source_id == uuid.UUID(source_id)
                        )
                    )
                    await s.commit()

            _run(cleanup())


# ----------------------------------------------------------------------
# Stats: no internal exception leakage
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_stats_hides_internal_exception_text():
    from fastapi import HTTPException

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError(
                "password=hunter2 host=internal-db-01 connection refused"
            )

    with pytest.raises(HTTPException) as excinfo:
        await admin_stats(db=BrokenSession())

    assert excinfo.value.status_code == 500
    detail = str(excinfo.value.detail)
    assert "hunter2" not in detail
    assert "internal-db-01" not in detail
    assert detail == "Platform statistics could not be loaded."
