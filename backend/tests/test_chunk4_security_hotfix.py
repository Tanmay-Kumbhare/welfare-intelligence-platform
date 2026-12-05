"""
Chunk 4 — Security + Integrity Hotfix regression tests.

Covers:
  - Fix 1: Block anonymous citizen-data access
    * Unauthenticated calls to citizen-scoped endpoints return 401 Unauthorized
    * Authenticated citizen can access own citizen resources (200 OK)
    * Authenticated citizen cannot access another citizen's resources (403 Forbidden)
    * Admin role bypasses the citizen ownership guard

  - Fix 2: Eliminate unsafe cross-source provenance fallback
    * latest_document_for_scheme returns explicitly linked document only
    * When no document is linked, returns None (never another scheme's or active source's document)
    * Even if another active source has a newer document, the scheme's explicitly linked doc is returned
    * Admin latest-document-sentences returns 404 safely when no document is linked
    * link_rule rejects linking a rule to a document belonging to another scheme (400)

  - Fix 3: Immutability of frozen, active, and historical forms
    * Mutable form (DRAFT) allows question PATCH (200 OK) + audit logging
    * Frozen form (RETIRED) rejects question PATCH (400 Bad Request)
    * Published form (ACTIVE) rejects question PATCH (400 Bad Request)
    * Historical version (version < max version) rejects question PATCH (400 Bad Request)
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.citizen import CitizenMaster
from app.models.form import FormDefinition, FormQuestion, FormSection
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.models.scheme_source import SchemeSource, SchemeSourceContent, SchemeSourceDocument
from app.repositories.auth_repository import AuthRepository
from app.services.rule_provenance_service import ProvenanceError, RuleProvenanceService

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _make_user_with_role(role: str | None) -> dict:
    email = f"chunk4.test.{uuid.uuid4().hex[:8]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="hash")
            s.add(user)
            await s.flush()
            if role:
                s.add(UserRole(user_id=user.user_id, role=role))
            repo = AuthRepository(s)
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await repo.create_session(user.user_id, token, ttl_hours=1)
            await s.commit()
            state["user_id"] = user.user_id
            state["token"] = token

    _run(make())
    return state


def _make_citizen_user() -> dict:
    email = f"chunk4.citizen.{uuid.uuid4().hex[:8]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="hash")
            s.add(user)
            await s.flush()
            repo = AuthRepository(s)
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await repo.create_session(user.user_id, token, ttl_hours=1)

            citizen = CitizenMaster(
                owning_user_id=user.user_id,
                full_name=f"Chunk4 Citizen {uuid.uuid4().hex[:6]}",
                date_of_birth=datetime(1995, 5, 20).date(),
                gender="FEMALE",
                citizen_type="GENERAL",
            )
            s.add(citizen)
            await s.commit()

            state["user_id"] = user.user_id
            state["citizen_id"] = citizen.citizen_id
            state["token"] = token

    _run(make())
    return state


def _cleanup_user(state: dict) -> None:
    async def cleanup():
        async with _TestSession() as s:
            if "citizen_id" in state:
                await s.execute(
                    delete(CitizenMaster).where(CitizenMaster.citizen_id == state["citizen_id"])
                )
            await s.execute(
                delete(UserSession).where(UserSession.user_id == state["user_id"])
            )
            await s.execute(
                delete(UserRole).where(UserRole.user_id == state["user_id"])
            )
            await s.execute(
                delete(UserAccount).where(UserAccount.user_id == state["user_id"])
            )
            await s.commit()

    _run(cleanup())


@pytest.fixture(scope="module")
def admin_token() -> str:
    state = _make_user_with_role("ADMIN")
    yield state["token"]
    _cleanup_user(state)


@pytest.fixture(scope="module")
def citizen_user_a() -> dict:
    state = _make_citizen_user()
    yield state
    _cleanup_user(state)


@pytest.fixture(scope="module")
def citizen_user_b() -> dict:
    state = _make_citizen_user()
    yield state
    _cleanup_user(state)


# ======================================================================
# FIX 1 — ANONYMOUS CITIZEN-DATA ACCESS BLOCKED (P0)
# ======================================================================


class TestFix1AnonymousCitizenAccessBlocked:
    def test_anonymous_profile_read_returns_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res = client.get(f"/api/v1/citizens/{cid}")
        assert res.status_code == 401
        assert res.json()["detail"] == "Not authenticated"

    def test_anonymous_profile_update_returns_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res = client.put(f"/api/v1/citizens/{cid}", json={"full_name": "Hacked Name"})
        assert res.status_code == 401

    def test_anonymous_education_endpoints_return_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res_list = client.get(f"/api/v1/citizens/{cid}/education")
        assert res_list.status_code == 401

        res_create = client.post(
            f"/api/v1/citizens/{cid}/education",
            json={
                "level": "UNDERGRADUATE",
                "passing_year": 2020,
            },
        )
        assert res_create.status_code == 401

    def test_anonymous_profile_audit_returns_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res = client.get(f"/api/v1/citizens/audit/{cid}")
        assert res.status_code == 401

    def test_anonymous_document_endpoints_return_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res_reqs = client.get(f"/api/v1/documents/requirements/{cid}")
        assert res_reqs.status_code == 401

        res_upload = client.post(
            f"/api/v1/documents/upload/{cid}",
            json={
                "requirement_type": "AADHAAR",
                "filename": "aadhaar.pdf",
                "content_type": "application/pdf",
                "content_base64": "JVBERi0xLjQK",
            },
        )
        assert res_upload.status_code == 401

        res_delete = client.delete(f"/api/v1/documents/{cid}/{uuid.uuid4()}")
        assert res_delete.status_code == 401

    def test_anonymous_simulate_returns_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res = client.post(
            f"/api/v1/eligibility/simulate/{cid}",
            json={"overrides": {"annual_income": 50000}},
        )
        assert res.status_code == 401

    def test_anonymous_submission_endpoints_return_401(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        res_create = client.post(
            "/api/v1/forms/GENERAL_CITIZEN_PROFILE/submissions",
            json={"citizen_id": str(cid), "answers": []},
        )
        assert res_create.status_code == 401

        sub_id = uuid.uuid4()
        res_get = client.get(f"/api/v1/forms/submissions/{sub_id}?citizen_id={cid}")
        assert res_get.status_code == 401

        res_put = client.put(
            f"/api/v1/forms/submissions/{sub_id}",
            json={"citizen_id": str(cid), "answers": []},
        )
        assert res_put.status_code == 401

    def test_authenticated_citizen_reads_own_profile(self, client, citizen_user_a):
        cid = citizen_user_a["citizen_id"]
        token = citizen_user_a["token"]
        res = client.get(
            f"/api/v1/citizens/{cid}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        assert res.json()["citizen_id"] == str(cid)

    def test_authenticated_citizen_cannot_read_other_citizen_profile(
        self, client, citizen_user_a, citizen_user_b
    ):
        other_cid = citizen_user_b["citizen_id"]
        token_a = citizen_user_a["token"]
        res = client.get(
            f"/api/v1/citizens/{other_cid}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert res.status_code == 403
        assert "own citizen profile" in res.json()["detail"].lower()

    def test_authenticated_citizen_cannot_access_other_citizen_documents(
        self, client, citizen_user_a, citizen_user_b
    ):
        other_cid = citizen_user_b["citizen_id"]
        token_a = citizen_user_a["token"]
        res = client.get(
            f"/api/v1/documents/requirements/{other_cid}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert res.status_code == 403

    def test_admin_bypasses_same_citizen_ownership_guard(
        self, client, admin_token, citizen_user_a
    ):
        cid = citizen_user_a["citizen_id"]
        res = client.get(
            f"/api/v1/citizens/{cid}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert res.status_code == 200
        assert res.json()["citizen_id"] == str(cid)


# ======================================================================
# FIX 2 — ELIMINATE CROSS-SOURCE PROVENANCE FALLBACK (P0)
# ======================================================================


class TestFix2CrossSourceProvenanceFallbackRemoved:
    @pytest.mark.asyncio
    async def test_provenance_explicit_link_vs_fallback(self):
        """
        Verify:
        1. Scheme A explicitly linked to Source A doc -> returns Source A doc.
        2. Scheme B with no linked doc -> returns None (never Source A doc).
        3. Scheme A has older doc, Source B has newer doc -> returns Scheme A's doc.
        """
        async with _TestSession() as s:
            source_a = SchemeSource(
                source_name=f"Source A {uuid.uuid4().hex[:6]}",
                base_url="https://example.gov.in/source_a",
                source_type="GOVERNMENT_PORTAL",
                status="ACTIVE",
            )
            source_b = SchemeSource(
                source_name=f"Source B {uuid.uuid4().hex[:6]}",
                base_url="https://example.gov.in/source_b",
                source_type="GOVERNMENT_PORTAL",
                status="ACTIVE",
            )
            s.add_all([source_a, source_b])
            await s.flush()

            scheme_a = SchemeMaster(
                official_scheme_identifier=f"SCHEME_A_{uuid.uuid4().hex[:6]}",
                scheme_name="Scheme Alpha",
                status="ACTIVE",
            )
            scheme_b = SchemeMaster(
                official_scheme_identifier=f"SCHEME_B_{uuid.uuid4().hex[:6]}",
                scheme_name="Scheme Beta (No Docs)",
                status="ACTIVE",
            )
            s.add_all([scheme_a, scheme_b])
            await s.flush()

            doc_a = SchemeSourceDocument(
                source_id=source_a.source_id,
                scheme_id=scheme_a.scheme_id,
                document_name="Doc A (Scheme A Linked)",
                document_url="https://example.gov.in/doc_a.pdf",
                version=1,
                retrieved_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
            )
            # doc_b is newer and belongs to source_b (unrelated or linked to scheme_b)
            doc_b = SchemeSourceDocument(
                source_id=source_b.source_id,
                scheme_id=None,  # Unlinked or unrelated to scheme_a
                document_name="Doc B (Newer, Unrelated)",
                document_url="https://example.gov.in/doc_b.pdf",
                version=1,
                retrieved_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
            s.add_all([doc_a, doc_b])
            await s.flush()

            prov_service = RuleProvenanceService(s)

            # 1. Scheme A has linked doc -> doc_a returned (even though doc_b is newer!)
            result_a = await prov_service.latest_document_for_scheme(scheme_a.scheme_id)
            assert result_a is not None
            assert result_a.source_document_id == doc_a.source_document_id

            # 2. Scheme B has NO linked doc -> returns None (safe failure, NEVER doc_a or doc_b!)
            result_b = await prov_service.latest_document_for_scheme(scheme_b.scheme_id)
            assert result_b is None

            # Roll back so no test data lingers
            await s.rollback()

    def test_admin_latest_document_sentences_returns_404_when_no_linked_doc(
        self, client, admin_token
    ):
        """When a scheme has no explicitly linked snapshot document, API returns 404."""
        # Create a throwaway scheme with no documents
        scheme_id: uuid.UUID | None = None

        async def setup():
            nonlocal scheme_id
            async with _TestSession() as s:
                scheme = SchemeMaster(
                    official_scheme_identifier=f"NODOC_{uuid.uuid4().hex[:6]}",
                    scheme_name="No Document Scheme",
                    status="ACTIVE",
                )
                s.add(scheme)
                await s.commit()
                scheme_id = scheme.scheme_id

        _run(setup())

        try:
            res = client.get(
                f"/api/v1/admin/provenance/schemes/{scheme_id}/latest-document-sentences",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert res.status_code == 404
            assert "no snapshot document linked" in res.json()["detail"].lower()
        finally:
            async def teardown():
                async with _TestSession() as s:
                    await s.execute(
                        delete(SchemeMaster).where(SchemeMaster.scheme_id == scheme_id)
                    )
                    await s.commit()

            _run(teardown())

    @pytest.mark.asyncio
    async def test_link_rule_rejects_document_not_linked_to_scheme(self):
        """link_rule must reject citations pointing to a document from a different scheme."""
        async with _TestSession() as s:
            source = SchemeSource(
                source_name=f"Src {uuid.uuid4().hex[:6]}",
                base_url="https://example.gov.in/s",
                source_type="GOVERNMENT_PORTAL",
                status="ACTIVE",
            )
            scheme_1 = SchemeMaster(
                official_scheme_identifier=f"S1_{uuid.uuid4().hex[:6]}",
                scheme_name="Scheme 1",
                status="ACTIVE",
            )
            scheme_2 = SchemeMaster(
                official_scheme_identifier=f"S2_{uuid.uuid4().hex[:6]}",
                scheme_name="Scheme 2",
                status="ACTIVE",
            )
            s.add_all([source, scheme_1, scheme_2])
            await s.flush()

            # Group + Rule for scheme_1
            group = SchemeRuleGroup(
                scheme_id=scheme_1.scheme_id,
                group_name="Group 1",
                intra_group_operator="AND",
                group_priority=1,
            )
            s.add(group)
            await s.flush()

            rule = SchemeEligibilityRule(
                scheme_id=scheme_1.scheme_id,
                group_id=group.group_id,
                parameter_name="age",
                operator=">=",
                required_value="18",
                rule_priority=1,
            )
            s.add(rule)
            await s.flush()

            # Document explicitly linked to scheme_2
            doc_for_scheme_2 = SchemeSourceDocument(
                source_id=source.source_id,
                scheme_id=scheme_2.scheme_id,
                document_name="Doc for Scheme 2",
                document_url="https://example.gov.in/doc2.html",
                version=1,
            )
            s.add(doc_for_scheme_2)
            await s.flush()

            content = SchemeSourceContent(
                source_document_id=doc_for_scheme_2.source_document_id,
                content_type="EXTRACTED_TEXT",
                raw_content="[0] The applicant must be 18 years of age or older to qualify.",
            )
            s.add(content)
            await s.flush()

            service = RuleProvenanceService(s)

            # Attempting to link rule from scheme_1 to document of scheme_2 must be rejected!
            with pytest.raises(ProvenanceError) as exc_info:
                await service.link_rule(
                    rule_id=rule.rule_id,
                    source_document_id=doc_for_scheme_2.source_document_id,
                    sentence_index=0,
                )
            assert "not linked to this scheme" in str(exc_info.value).lower()

            await s.rollback()


# ======================================================================
# FIX 3 — FROZEN / HISTORICAL FORM IMMUTABILITY (P0)
# ======================================================================


class TestFix3FrozenFormImmutability:
    def test_mutable_form_question_patch_succeeds(self, client, admin_token):
        """DRAFT form question can be modified via PATCH, and writes an audit log."""
        question_id: uuid.UUID | None = None
        form_id: uuid.UUID | None = None

        async def setup():
            nonlocal question_id, form_id
            async with _TestSession() as s:
                form = FormDefinition(
                    form_code=f"DRAFT_FORM_{uuid.uuid4().hex[:6]}",
                    form_name="Draft Test Form",
                    version=1,
                    status="DRAFT",  # Mutable
                )
                s.add(form)
                await s.flush()
                form_id = form.form_id

                section = FormSection(
                    form_id=form.form_id,
                    section_code="SEC_1",
                    section_name="Section 1",
                    display_order=1,
                )
                s.add(section)
                await s.flush()

                question = FormQuestion(
                    section_id=section.section_id,
                    question_code="Q_DRAFT",
                    question_text="Original Draft Question Text",
                    question_type="text",
                    data_type="STRING",
                    display_order=1,
                )
                s.add(question)
                await s.commit()
                question_id = question.question_id

        _run(setup())

        try:
            res = client.patch(
                f"/api/v1/admin/forms/questions/{question_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"question_text": "Updated Draft Question Text", "placeholder": "Enter text"},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["question_text"] == "Updated Draft Question Text"
            assert body["placeholder"] == "Enter text"

            # Verify audit log was recorded
            async def verify_audit():
                async with _TestSession() as s:
                    audit = (
                        await s.execute(
                            select(AdminAuditLog).where(
                                AdminAuditLog.entity_id == question_id,
                                AdminAuditLog.action == "FORM_QUESTION_UPDATED",
                            )
                        )
                    ).scalars().first()
                    assert audit is not None
                    assert audit.after_state.get("question_text") == "Updated Draft Question Text"

            _run(verify_audit())
        finally:
            async def teardown():
                async with _TestSession() as s:
                    await s.execute(
                        delete(AdminAuditLog).where(AdminAuditLog.entity_id == question_id)
                    )
                    await s.execute(
                        delete(FormDefinition).where(FormDefinition.form_id == form_id)
                    )
                    await s.commit()

            _run(teardown())

    def test_frozen_retired_form_question_patch_rejected(self, client, admin_token):
        """Question on a RETIRED form cannot be modified (HTTP 400)."""
        question_id: uuid.UUID | None = None
        form_id: uuid.UUID | None = None

        async def setup():
            nonlocal question_id, form_id
            async with _TestSession() as s:
                form = FormDefinition(
                    form_code=f"RETIRED_FORM_{uuid.uuid4().hex[:6]}",
                    form_name="Retired Test Form",
                    version=1,
                    status="RETIRED",  # Frozen
                )
                s.add(form)
                await s.flush()
                form_id = form.form_id

                section = FormSection(
                    form_id=form.form_id,
                    section_code="SEC_RET",
                    section_name="Retired Section",
                    display_order=1,
                )
                s.add(section)
                await s.flush()

                question = FormQuestion(
                    section_id=section.section_id,
                    question_code="Q_RET",
                    question_text="Retired Question Text",
                    question_type="text",
                    data_type="STRING",
                    display_order=1,
                )
                s.add(question)
                await s.commit()
                question_id = question.question_id

        _run(setup())

        try:
            res = client.patch(
                f"/api/v1/admin/forms/questions/{question_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"question_text": "Attempted Mutation"},
            )
            assert res.status_code == 400
            assert "cannot modify question on retired form" in res.json()["detail"].lower()
        finally:
            async def teardown():
                async with _TestSession() as s:
                    await s.execute(
                        delete(FormDefinition).where(FormDefinition.form_id == form_id)
                    )
                    await s.commit()

            _run(teardown())

    def test_active_published_form_question_patch_rejected(self, client, admin_token):
        """Question on an ACTIVE (published) form cannot be modified (HTTP 400)."""
        question_id: uuid.UUID | None = None
        form_id: uuid.UUID | None = None

        async def setup():
            nonlocal question_id, form_id
            async with _TestSession() as s:
                form = FormDefinition(
                    form_code=f"ACTIVE_FORM_{uuid.uuid4().hex[:6]}",
                    form_name="Active Test Form",
                    version=1,
                    status="ACTIVE",  # Published / live
                )
                s.add(form)
                await s.flush()
                form_id = form.form_id

                section = FormSection(
                    form_id=form.form_id,
                    section_code="SEC_ACT",
                    section_name="Active Section",
                    display_order=1,
                )
                s.add(section)
                await s.flush()

                question = FormQuestion(
                    section_id=section.section_id,
                    question_code="Q_ACT",
                    question_text="Active Question Text",
                    question_type="text",
                    data_type="STRING",
                    display_order=1,
                )
                s.add(question)
                await s.commit()
                question_id = question.question_id

        _run(setup())

        try:
            res = client.patch(
                f"/api/v1/admin/forms/questions/{question_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"question_text": "Attempted Mutation on Live Form"},
            )
            assert res.status_code == 400
            assert "cannot modify question on active form" in res.json()["detail"].lower()
        finally:
            async def teardown():
                async with _TestSession() as s:
                    await s.execute(
                        delete(FormDefinition).where(FormDefinition.form_id == form_id)
                    )
                    await s.commit()

            _run(teardown())

    def test_historical_version_question_patch_rejected(self, client, admin_token):
        """Question on a historical version (version < max(version)) is rejected (HTTP 400)."""
        question_id: uuid.UUID | None = None
        form_code = f"HIST_FORM_{uuid.uuid4().hex[:6]}"

        async def setup():
            nonlocal question_id
            async with _TestSession() as s:
                # v1: older version
                v1 = FormDefinition(
                    form_code=form_code,
                    form_name="Versioned Form v1",
                    version=1,
                    status="DRAFT",  # Even if status was DRAFT, v1 is superseded by v2
                )
                # v2: newer version
                v2 = FormDefinition(
                    form_code=form_code,
                    form_name="Versioned Form v2",
                    version=2,
                    status="ACTIVE",
                )
                s.add_all([v1, v2])
                await s.flush()

                section = FormSection(
                    form_id=v1.form_id,
                    section_code="SEC_V1",
                    section_name="Section v1",
                    display_order=1,
                )
                s.add(section)
                await s.flush()

                question = FormQuestion(
                    section_id=section.section_id,
                    question_code="Q_HIST",
                    question_text="Historical Question Text",
                    question_type="text",
                    data_type="STRING",
                    display_order=1,
                )
                s.add(question)
                await s.commit()
                question_id = question.question_id

        _run(setup())

        try:
            res = client.patch(
                f"/api/v1/admin/forms/questions/{question_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"question_text": "Attempted Mutation on Historical v1"},
            )
            assert res.status_code == 400
            assert "cannot modify question on historical form" in res.json()["detail"].lower()
        finally:
            async def teardown():
                async with _TestSession() as s:
                    await s.execute(
                        delete(FormDefinition).where(FormDefinition.form_code == form_code)
                    )
                    await s.commit()

            _run(teardown())
