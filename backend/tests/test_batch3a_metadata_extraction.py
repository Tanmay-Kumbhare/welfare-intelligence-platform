"""
Batch 3A Tests: Scheme Metadata and Required-Document Extraction Engine.

All external LLM providers (Gemini, Groq) are mocked deterministically via
``httpx.MockTransport`` plugged into ``get_shared_async_client()``. Zero paid API
calls, zero live Supabase access, and clean PG16 cleanup in every test.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme import SchemeDocumentMaster, SchemeMaster
from app.models.scheme_metadata_candidate import (
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.schemas.scheme_metadata_candidate import LLMSchemeMetadataBundle
from app.services import scheme_metadata_extraction_service as smes
from app.services.scheme_metadata_extraction_service import (
    DeterministicMetadataExtractor,
    GeminiMetadataExtractor,
    GroqMetadataExtractor,
    MetadataLLMProviderError,
    SchemeMetadataExtractionError,
    SchemeMetadataExtractionService,
)

_test_db_url = (
    os.environ.get("TEST_DATABASE_URL")
    or get_settings().TEST_DATABASE_URL
    or get_settings().DATABASE_URL
)
_test_engine = create_async_engine(_test_db_url, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run_sync(coro):
    return asyncio.run(coro)


def _make_user_with_role(role_name: str, prefix: str) -> dict:
    marker = uuid.uuid4().hex[:8]
    email = f"{prefix}_{marker}@example.com"

    async def _create():
        async with _TestSession() as s:
            repo = AuthRepository(s)
            user = UserAccount(
                email=email,
                password_hash="not_a_real_hash",
                full_name=f"B3A {role_name.title()} {marker}",
                provider="LOCAL",
            )
            s.add(user)
            await s.flush()
            s.add(UserRole(user_id=user.user_id, role=role_name))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await repo.create_session(user.user_id, token, ttl_hours=1.0)
            await s.commit()
            return {"user_id": user.user_id, "email": email, "token": token}

    return _run_sync(_create())


def _cleanup_user(info: dict) -> None:
    async def _drop():
        async with _TestSession() as s:
            await s.execute(
                delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == info["user_id"])
            )
            await s.execute(
                delete(UserSession).where(UserSession.user_id == info["user_id"])
            )
            await s.execute(
                delete(UserRole).where(UserRole.user_id == info["user_id"])
            )
            await s.execute(
                delete(UserAccount).where(UserAccount.user_id == info["user_id"])
            )
            await s.commit()

    _run_sync(_drop())


async def _drop_artifacts_async(
    *,
    source_ids: list[uuid.UUID] | None = None,
    scheme_ids: list[uuid.UUID] | None = None,
) -> None:
    source_ids = source_ids or []
    scheme_ids = scheme_ids or []
    async with _TestSession() as s:
        doc_ids: list[uuid.UUID] = []
        if source_ids:
            doc_ids = list(
                (
                    await s.execute(
                        select(SchemeSourceDocument.source_document_id).where(
                            SchemeSourceDocument.source_id.in_(source_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
        if doc_ids:
            meta_ids = list(
                (
                    await s.execute(
                        select(SchemeMetadataCandidate.candidate_id).where(
                            SchemeMetadataCandidate.source_document_id.in_(doc_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if meta_ids:
                doc_cand_ids = list(
                    (
                        await s.execute(
                            select(SchemeDocumentCandidate.doc_candidate_id).where(
                                SchemeDocumentCandidate.metadata_candidate_id.in_(meta_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if doc_cand_ids:
                    await s.execute(
                        delete(AdminAuditLog).where(
                            AdminAuditLog.entity_type == "SCHEME_DOCUMENT_CANDIDATE",
                            AdminAuditLog.entity_id.in_(doc_cand_ids),
                        )
                    )
                await s.execute(
                    delete(AdminAuditLog).where(
                        AdminAuditLog.entity_type == "SCHEME_METADATA_CANDIDATE",
                        AdminAuditLog.entity_id.in_(meta_ids),
                    )
                )
            await s.execute(
                delete(AdminAuditLog).where(
                    AdminAuditLog.entity_type == "SCHEME_SOURCE_DOCUMENT",
                    AdminAuditLog.entity_id.in_(doc_ids),
                )
            )
            await s.execute(
                delete(SchemeDocumentCandidate).where(
                    SchemeDocumentCandidate.source_document_id.in_(doc_ids)
                )
            )
            await s.execute(
                delete(SchemeMetadataCandidate).where(
                    SchemeMetadataCandidate.source_document_id.in_(doc_ids)
                )
            )
            await s.execute(
                delete(SchemeSourceContent).where(
                    SchemeSourceContent.source_document_id.in_(doc_ids)
                )
            )
            await s.execute(
                delete(SchemeSourceDocument).where(
                    SchemeSourceDocument.source_document_id.in_(doc_ids)
                )
            )
        if source_ids:
            await s.execute(
                delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
            )
        if scheme_ids:
            await s.execute(
                delete(SchemeDocumentMaster).where(
                    SchemeDocumentMaster.scheme_id.in_(scheme_ids)
                )
            )
            await s.execute(
                delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(scheme_ids))
            )
        await s.commit()


async def _seed_normalized_snapshot(
    *,
    normalized_text: str | None,
    extracted_text: str | None = None,
    raw_text: str | None = None,
    scheme_id: uuid.UUID | None = None,
    doc_language: str = "mr",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, uuid.UUID | None]:
    marker = uuid.uuid4().hex[:8]
    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"B3A Source {marker}",
            source_type="GOVERNMENT_PORTAL",
            base_url=f"https://b3a-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.flush()

        seed_payload = normalized_text or extracted_text or raw_text or "placeholder"
        doc = SchemeSourceDocument(
            source_id=src.source_id,
            scheme_id=scheme_id,
            document_name=f"b3a-gr-{marker}",
            document_url=f"https://b3a-{marker}.maharashtra.gov.in/gr.pdf",
            language=doc_language,
            detected_language=doc_language,
            version=1,
            content_hash=hashlib.sha256(seed_payload.encode("utf-8")).hexdigest(),
            content_type="application/pdf",
            processing_status="PROCESSED" if extracted_text else "PENDING",
            translation_status="PROCESSED" if normalized_text else "PENDING",
            ingestion_mode="URL_FETCH",
        )
        s.add(doc)
        await s.flush()

        ext_id: uuid.UUID | None = None
        norm_id: uuid.UUID | None = None

        if raw_text is not None:
            s.add(
                SchemeSourceContent(
                    source_document_id=doc.source_document_id,
                    content_type="RAW",
                    raw_content=raw_text,
                    language=doc_language,
                    processing_status="PENDING",
                    extraction_version="raw-v1",
                )
            )

        if extracted_text is not None:
            ext_row = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="EXTRACTED_TEXT",
                raw_content=extracted_text,
                language=doc_language,
                processing_status="PROCESSED",
                extraction_version="doc-extract-v1",
            )
            s.add(ext_row)
            await s.flush()
            ext_id = ext_row.content_id

        if normalized_text is not None:
            norm_row = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="NORMALIZED",
                raw_content=normalized_text,
                language="en",
                processing_status="PROCESSED",
                extraction_version="doc-trans-v1",
                source_content_id=ext_id,
                source_text_hash=hashlib.sha256(seed_payload.encode("utf-8")).hexdigest(),
                translation_provider="mock_mt",
                translation_model="mock-v1",
            )
            s.add(norm_row)
            await s.flush()
            norm_id = norm_row.content_id

        await s.commit()
        return src.source_id, doc.source_document_id, ext_id, norm_id


# ----------------------------------------------------------------------
# 1. Deterministic Extractor & Pydantic Contract Tests
# ----------------------------------------------------------------------


def test_deterministic_extractor_extracts_metadata_documents_and_mandatory_evidence():
    normalized_doc = """=== Page 1 ===

# Rajarshi Shahu Maharaj Tuition Fee Reimbursement Scheme
Government Resolution No.: EBC-2025/CR-14
Department: Higher and Technical Education Department, Government of Maharashtra
Scheme Category: EDUCATION

Overview: Provides financial reimbursement of tuition and examination fees for economically backward students pursuing higher education in recognized institutions.

Benefits
- Tuition Fee Waiver: 100% tuition fee waiver up to Rs. 50,000 per year for eligible students.
- Maintenance Allowance: Rs. 10,000 per year for hostel residents.

=== Page 2 ===

How to Apply
Application Mode: Online
Apply online through the official MahaDBT portal at https://mahadbt.maharashtra.gov.in/SchemeData/SchemeData?str=EBC2025
Official Source: https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/Maharashtra/EBC2025.pdf

Important Dates
Opening Date: 01/08/2025
Last Date: 31/03/2026

Required Documents
- Aadhaar Card (Mandatory) - 12-digit UIDAI identity proof
- Income Certificate (Mandatory) - Issued by Tahsildar for annual family income
- Bank Passbook (Optional) - Seeded with Aadhaar if available
- Bonafide Certificate from College Principal
- Disability Certificate (if applicable)

Contact
Helpline: 022-49150800
Email: support.mahadbt@maharashtra.gov.in
"""

    bundle = DeterministicMetadataExtractor().extract(normalized_doc)

    assert bundle.scheme_name is not None
    assert "Rajarshi Shahu Maharaj" in (bundle.scheme_name.value or "")
    assert bundle.scheme_name.evidence is not None
    assert bundle.scheme_name.evidence.page_number == 1

    assert bundle.official_scheme_identifier is not None
    assert bundle.official_scheme_identifier.value == "EBC-2025/CR-14"
    assert bundle.department_name is not None
    assert "Higher and Technical Education" in (bundle.department_name.value or "")
    assert bundle.scheme_category is not None
    assert bundle.scheme_category.value == "EDUCATION"
    assert bundle.target_persona is not None
    assert bundle.target_persona.value == "STUDENT"

    assert len(bundle.benefits) == 2
    assert bundle.benefits[0].amount_numeric == 50000.0
    assert bundle.benefits[0].frequency == "ANNUAL"
    assert bundle.benefits[0].evidence.page_number == 1

    assert bundle.application_mode is not None
    assert bundle.application_mode.value == "ONLINE"
    assert bundle.application_mode.evidence.page_number == 2
    assert bundle.application_url is not None
    assert (
        bundle.application_url.value
        == "https://mahadbt.maharashtra.gov.in/SchemeData/SchemeData?str=EBC2025"
    )
    assert bundle.start_date is not None and bundle.start_date.value == date(2025, 8, 1)
    assert bundle.end_date is not None and bundle.end_date.value == date(2026, 3, 31)
    assert bundle.contact_details is not None
    assert bundle.contact_details.helpline == "022-49150800"
    assert bundle.contact_details.email == "support.mahadbt@maharashtra.gov.in"

    by_name = {d.document_name: d for d in bundle.required_documents}
    assert by_name["Aadhaar Card"].canonical_document_type == "AADHAAR"
    assert by_name["Aadhaar Card"].mandatory_flag is True
    assert by_name["Aadhaar Card"].requirement_level == "MANDATORY"
    assert by_name["Aadhaar Card"].evidence.page_number == 2

    assert by_name["Income Certificate"].canonical_document_type == "INCOME_CERTIFICATE"
    assert by_name["Income Certificate"].mandatory_flag is True

    assert by_name["Bank Passbook"].canonical_document_type == "BANK_PASSBOOK"
    assert by_name["Bank Passbook"].mandatory_flag is False
    assert by_name["Bank Passbook"].requirement_level == "OPTIONAL"

    # No explicit mandatory/optional wording -> NEVER guess mandatory_flag=True!
    assert "Bonafide Certificate from College Principal" in by_name
    assert by_name["Bonafide Certificate from College Principal"].canonical_document_type is None
    assert by_name["Bonafide Certificate from College Principal"].mandatory_flag is None
    assert (
        by_name["Bonafide Certificate from College Principal"].requirement_level
        == "UNSPECIFIED"
    )

    assert by_name["Disability Certificate"].canonical_document_type == "DISABILITY_CERTIFICATE"
    assert by_name["Disability Certificate"].mandatory_flag is None
    assert by_name["Disability Certificate"].requirement_level == "CONDITIONAL"


def test_deterministic_extractor_flags_conflicts_and_missing_without_inventing():
    conflicting_doc = """=== Page 1 ===

# Farmers Support Grant
Apply online only via the state agriculture portal.
Last Date: 31/03/2026

Required Documents:
- Aadhaar Card (Mandatory)

=== Page 2 ===

Note: Applications must be submitted offline only at the Taluka Agriculture Office.
Last Date: 15/05/2026
- Aadhaar Card (Optional)
"""
    bundle = DeterministicMetadataExtractor().extract(conflicting_doc)

    # Conflicting fields MUST stay None rather than silently picking one!
    assert bundle.application_mode is None
    assert bundle.end_date is None
    assert bundle.department_name is None
    assert bundle.application_url is None

    conflict_fields = {c.field_name for c in bundle.conflicts}
    assert "application_mode" in conflict_fields
    assert "end_date" in conflict_fields
    assert any(f.startswith("required_documents.Aadhaar") for f in conflict_fields)

    aadhaar = next(
        d for d in bundle.required_documents if d.canonical_document_type == "AADHAAR"
    )
    assert aadhaar.mandatory_flag is None
    assert aadhaar.requirement_level == "CONDITIONAL"


def test_pydantic_llm_contract_rejects_extra_fields_and_cleans_invalid_enums():
    with pytest.raises(ValidationError):
        LLMSchemeMetadataBundle.model_validate(
            {
                "unexpected_hallucinated_key": "nope",
            }
        )

    bundle = LLMSchemeMetadataBundle.model_validate(
        {
            "scheme_category": {
                "value": "INVALID_CAT",
                "evidence": {"page_number": 1, "evidence_text": "Some scheme"},
            },
            "application_url": {
                "value": "javascript:alert(1)",
                "evidence": {"page_number": 1, "evidence_text": "Some scheme"},
            },
            "required_documents": [
                {
                    "document_name": "Ration Card",
                    "canonical_document_type": "RATION_CARD",
                    "requirement_level": "UNSPECIFIED",
                    "mandatory_flag": True,  # Validator must force None when UNSPECIFIED!
                    "evidence": {"page_number": 1, "evidence_text": "Ration Card"},
                }
            ],
        }
    )
    assert bundle.scheme_category.value is None
    assert bundle.application_url.value is None
    assert bundle.required_documents[0].mandatory_flag is None


# ----------------------------------------------------------------------
# 2. LLM Provider Tests (Gemini & Groq Pooled Client + Fallback)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gemini_and_groq_extractors_use_pooled_client_and_handle_malformed(
    monkeypatch,
):
    captured: list[tuple[str, dict[str, str], dict]] = []

    llm_json = {
        "scheme_name": {
            "value": "Kisan Solar Pump Subsidy",
            "confidence": 0.96,
            "evidence": {
                "page_number": 1,
                "section": "Title",
                "evidence_text": "Kisan Solar Pump Subsidy",
            },
        },
        "department_name": {
            "value": "Department of Agriculture",
            "confidence": 0.92,
            "evidence": {
                "page_number": 1,
                "evidence_text": "Implemented by Department of Agriculture",
            },
        },
        "scheme_category": {
            "value": "AGRICULTURE",
            "confidence": 0.95,
            "evidence": {"page_number": 1, "evidence_text": "solar pump for farmers"},
        },
        "required_documents": [
            {
                "document_name": "7/12 Land Extract",
                "canonical_document_type": "LAND_RECORD",
                "description": "Latest land ownership record",
                "requirement_level": "MANDATORY",
                "mandatory_flag": True,
                "confidence": 0.94,
                "evidence": {
                    "page_number": 1,
                    "evidence_text": "7/12 Land Extract (Mandatory)",
                },
            }
        ],
    }

    async def fake_post(url: str, headers=None, json=None, timeout=None):
        import json as _json

        captured.append((url, dict(headers or {}), dict(json or {})))
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": _json.dumps(llm_json)}]}}
                    ]
                },
            )
        if "api.groq.com" in url:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": _json.dumps(llm_json)}}]
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    pooled_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(500))
    )
    monkeypatch.setattr(pooled_client, "post", fake_post)
    monkeypatch.setattr(smes, "get_shared_async_client", lambda: pooled_client)

    try:
        gem = GeminiMetadataExtractor(api_key="gem-secret-key", model="gemini-test")
        res_gem = await gem.extract_bundle(
            "Kisan Solar Pump Subsidy\nImplemented by Department of Agriculture",
            document_name="solar.pdf",
        )
        assert res_gem.scheme_name.value == "Kisan Solar Pump Subsidy"
        assert res_gem.scheme_category.value == "AGRICULTURE"
        assert res_gem.required_documents[0].canonical_document_type == "LAND_RECORD"

        groq = GroqMetadataExtractor(api_key="groq-secret-key", model="groq-test")
        res_groq = await groq.extract_bundle(
            "Kisan Solar Pump Subsidy\nImplemented by Department of Agriculture",
            document_name="solar.pdf",
        )
        assert res_groq.scheme_name.value == "Kisan Solar Pump Subsidy"
        assert captured[0][1]["X-goog-api-key"] == "gem-secret-key"
        assert (
            captured[0][2]["generationConfig"]["responseMimeType"] == "application/json"
        )
        assert captured[1][1]["Authorization"] == "Bearer groq-secret-key"

        # Malformed LLM output raises controlled MetadataLLMProviderError without leaking key
        async def bad_post(url: str, **kwargs):
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not-json"}]}}]})

        monkeypatch.setattr(pooled_client, "post", bad_post)
        with pytest.raises(MetadataLLMProviderError) as exc_info:
            await gem.extract_bundle("sample text", document_name="bad.pdf")
        assert "gem-secret-key" not in str(exc_info.value)
    finally:
        await pooled_client.aclose()


# ----------------------------------------------------------------------
# 3. Database Provenance, Ungrounded LLM Rejection & Live Scheme Safety
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_requires_normalized_content_retains_extracted_link_and_rejects_hallucinations():
    marathi_extracted = (
        "=== Page 1 ===\n\n"
        "# डॉ. पंजाबराव देशमुख वसतिगृह निर्वाह भत्ता योजना\n"
        "विभाग: उच्च व तंत्र शिक्षण विभाग\n\n"
        "=== Page 2 ===\n\n"
        "आवश्यक कागदपत्रे:\n"
        "- उत्पन्नाचा दाखला (अनिवार्य)"
    )
    english_normalized = (
        "=== Page 1 ===\n\n"
        "# Dr. Panjabrao Deshmukh Hostel Maintenance Allowance Scheme\n"
        "Department: Higher and Technical Education Department\n"
        "Benefits: Rs. 30,000 per year for hostel accommodation.\n\n"
        "=== Page 2 ===\n\n"
        "Required Documents\n"
        "- Income Certificate (Mandatory) - Issued by competent revenue authority"
    )

    # Create a real SchemeMaster row to prove Batch 3A NEVER mutates it!
    scheme_id = uuid.uuid4()
    marker = uuid.uuid4().hex[:8]
    async with _TestSession() as s:
        s.add(
            SchemeMaster(
                scheme_id=scheme_id,
                scheme_name=f"Original Untouched Scheme {marker}",
                department_name="Original Department",
                scheme_category="HOUSING",
                status="ACTIVE",
            )
        )
        await s.commit()

    src_no_norm, doc_no_norm, _, _ = await _seed_normalized_snapshot(
        normalized_text=None,
        extracted_text=marathi_extracted,
        raw_text=marathi_extracted,
    )
    src_id, doc_id, ext_id, norm_id = await _seed_normalized_snapshot(
        normalized_text=english_normalized,
        extracted_text=marathi_extracted,
        raw_text=marathi_extracted,
        scheme_id=scheme_id,
    )

    try:
        # 1. Snapshot without NORMALIZED must raise 422 cleanly
        async with _TestSession() as s1:
            svc1 = SchemeMetadataExtractionService(s1)
            with pytest.raises(SchemeMetadataExtractionError) as exc_422:
                await svc1.extract_metadata_from_snapshot(doc_no_norm)
            assert exc_422.value.status_code == 422

        # 2. Cross-scheme mismatch rejected cleanly
        async with _TestSession() as s_cross:
            svc_cross = SchemeMetadataExtractionService(s_cross)
            with pytest.raises(SchemeMetadataExtractionError) as exc_cross:
                await svc_cross.extract_metadata_from_snapshot(
                    doc_id, scheme_id=uuid.uuid4()
                )
            assert exc_cross.value.status_code == 400

        # 3. Mock LLM returning one grounded field + one hallucinated evidence quote
        class _MixedHallucinatingLLM:
            name = "gemini"
            model_version = "gemini-mock"
            is_configured = True

            async def extract_bundle(self, normalized_text: str, *, document_name: str):
                return LLMSchemeMetadataBundle.model_validate(
                    {
                        "scheme_name": {
                            "value": "Dr. Panjabrao Deshmukh Hostel Maintenance Allowance Scheme",
                            "confidence": 0.96,
                            "evidence": {
                                "page_number": 1,
                                "evidence_text": "Dr. Panjabrao Deshmukh Hostel Maintenance Allowance Scheme",
                            },
                        },
                        "department_name": {
                            "value": "Ministry of Imaginary Affairs",
                            "confidence": 0.99,
                            "evidence": {
                                "page_number": 1,
                                "evidence_text": "Completely fabricated sentence absent from document",
                            },
                        },
                        "required_documents": [
                            {
                                "document_name": "Income Certificate",
                                "canonical_document_type": "INCOME_CERTIFICATE",
                                "description": "Issued by competent revenue authority",
                                "requirement_level": "MANDATORY",
                                "confidence": 0.94,
                                "evidence": {
                                    "page_number": 2,
                                    "evidence_text": "Income Certificate (Mandatory) - Issued by competent revenue authority",
                                },
                            },
                            {
                                "document_name": "Hallucinated Passport",
                                "requirement_level": "MANDATORY",
                                "evidence": {
                                    "page_number": 2,
                                    "evidence_text": "Bring valid international passport not in text",
                                },
                            },
                        ],
                    }
                )

        async with _TestSession() as s2:
            svc2 = SchemeMetadataExtractionService(s2)
            cand, reused = await svc2.extract_metadata_from_snapshot(
                doc_id, custom_llm_extractor=_MixedHallucinatingLLM()
            )
            await s2.commit()

            assert reused is False
            assert cand.normalized_content_id == norm_id
            assert cand.extracted_content_id == ext_id
            assert cand.extraction_method == "LLM"
            assert cand.scheme_name == "Dr. Panjabrao Deshmukh Hostel Maintenance Allowance Scheme"
            # Hallucinated department_name & Hallucinated Passport MUST be rejected!
            assert cand.department_name is None
            assert len(cand.documents) == 1
            assert cand.documents[0].document_name == "Income Certificate"
            assert cand.documents[0].source_page == 2
            assert cand.documents[0].extracted_content_id == ext_id
            assert "उत्पन्नाचा दाखला" in (cand.documents[0].original_evidence_text or "")
            assert cand.field_evidence_json["scheme_name"]["extracted_content_id"] == str(ext_id)
            assert cand.field_evidence_json["scheme_name"]["source_page"] == 1
            assert any(
                c["field_name"] == "department_name"
                for c in (cand.conflicts_json or [])
            )

        # 4. Idempotent reuse on repeat extraction when force=False
        async with _TestSession() as s3:
            svc3 = SchemeMetadataExtractionService(s3)
            cand2, reused2 = await svc3.extract_metadata_from_snapshot(
                doc_id, custom_llm_extractor=_MixedHallucinatingLLM()
            )
            assert reused2 is True
            assert cand2.candidate_id == cand.candidate_id

        # 5. Live SchemeMaster & SchemeDocumentMaster remain 100% untouched!
        async with _TestSession() as s_chk:
            live_scheme = await s_chk.get(SchemeMaster, scheme_id)
            assert live_scheme.scheme_name == f"Original Untouched Scheme {marker}"
            assert live_scheme.department_name == "Original Department"
            assert live_scheme.scheme_category == "HOUSING"
            live_docs = (
                await s_chk.execute(
                    select(SchemeDocumentMaster).where(
                        SchemeDocumentMaster.scheme_id == scheme_id
                    )
                )
            ).scalars().all()
            assert live_docs == []
    finally:
        await _drop_artifacts_async(
            source_ids=[src_no_norm, src_id], scheme_ids=[scheme_id]
        )


# ----------------------------------------------------------------------
# 4. End-to-End Admin HTTP Endpoints, Auth, Review & Audit
# ----------------------------------------------------------------------


def test_http_admin_metadata_extraction_review_and_audit(monkeypatch):
    admin = _make_user_with_role("ADMIN", "b3a_admin")
    citizen = _make_user_with_role("CITIZEN", "b3a_citizen")

    norm_text = (
        "=== Page 1 ===\n\n"
        "# Mahatma Phule Farmer Welfare Scheme\n"
        "Scheme Code: MPF-2026-01\n"
        "Department: Agriculture Department\n"
        "Scheme Category: AGRICULTURE\n"
        "Benefits: Rs. 20,000 per year direct benefit transfer.\n"
        "How to Apply: Both online and offline applications are accepted.\n"
        "Apply at https://aaplesarkar.maharashtra.gov.in/\n"
        "Last Date: 30/06/2026\n\n"
        "Required Documents\n"
        "- Aadhaar Card (Mandatory)\n"
        "- Farmer Land Record 7/12 Extract\n"
    )
    src_id, doc_id, ext_id, norm_id = _run_sync(
        _seed_normalized_snapshot(
            normalized_text=norm_text,
            extracted_text="=== Page 1 ===\n\nमहात्मा फुले शेतकरी कल्याण योजना",
        )
    )

    # Ensure unconfigured settings triggers clean deterministic fallback without secrets
    monkeypatch.setattr(
        smes,
        "get_settings",
        lambda: Settings(
            DATABASE_URL=_test_db_url,
            GOOGLE_API_KEY="",
            GROQ_API_KEY="",
        ),
    )

    try:
        with TestClient(app) as client:
            # 1. Auth checks: 401 anonymous, 403 citizen
            assert (
                client.post(f"/api/v1/admin/snapshots/{doc_id}/extract-metadata").status_code
                == 401
            )
            assert (
                client.post(
                    f"/api/v1/admin/snapshots/{doc_id}/extract-metadata",
                    headers={"Authorization": f"Bearer {citizen['token']}"},
                ).status_code
                == 403
            )

            # 2. Extract metadata via deterministic fallback
            resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-metadata",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "auto"},
            )
            assert resp.status_code == 200, resp.text
            payload = resp.json()
            assert payload["reused"] is False
            cand = payload["candidate"]
            cand_id = cand["candidate_id"]
            assert cand["extraction_method"] == "DETERMINISTIC_FALLBACK"
            assert cand["scheme_name"] == "Mahatma Phule Farmer Welfare Scheme"
            assert cand["official_scheme_identifier"] == "MPF-2026-01"
            assert cand["scheme_category"] == "AGRICULTURE"
            assert cand["application_mode"] == "BOTH"
            assert cand["end_date"] == "2026-06-30"
            assert cand["normalized_content_id"] == str(norm_id)
            assert cand["extracted_content_id"] == str(ext_id)
            assert len(cand["documents"]) == 2

            # Verify 7/12 doc kept mandatory_flag=None because not marked mandatory
            land_doc = next(
                d for d in cand["documents"] if d["canonical_document_type"] == "LAND_RECORD"
            )
            assert land_doc["mandatory_flag"] is None
            assert land_doc["requirement_level"] == "UNSPECIFIED"

            # 3. List + Get detail endpoints
            list_resp = client.get(
                f"/api/v1/admin/snapshots/{doc_id}/metadata-candidates",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1

            global_list = client.get(
                f"/api/v1/admin/metadata-candidates?search=Mahatma",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert global_list.status_code == 200
            assert any(
                item["candidate_id"] == cand_id for item in global_list.json()["items"]
            )

            detail_resp = client.get(
                f"/api/v1/admin/metadata-candidates/{cand_id}",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert detail_resp.status_code == 200
            assert (
                detail_resp.json()["field_evidence_json"]["scheme_name"]["source_page"] == 1
            )

            # 4. Review metadata candidate -> APPROVED (still NEVER creates SchemeMaster!)
            rev_resp = client.post(
                f"/api/v1/admin/metadata-candidates/{cand_id}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "APPROVED", "review_notes": "Verified against GR"},
            )
            assert rev_resp.status_code == 200, rev_resp.text
            assert rev_resp.json()["status"] == "APPROVED"

            # Editing an APPROVED candidate transitions it back to CHANGES_REQUESTED
            edit_resp = client.patch(
                f"/api/v1/admin/metadata-candidates/{cand_id}",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"department_name": "Agriculture and Farmers Welfare Department"},
            )
            assert edit_resp.status_code == 200, edit_resp.text
            assert edit_resp.json()["status"] == "CHANGES_REQUESTED"

            # 5. Update and review document candidate
            doc_edit = client.patch(
                f"/api/v1/admin/document-candidates/{land_doc['doc_candidate_id']}",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"requirement_level": "MANDATORY"},
            )
            assert doc_edit.status_code == 200
            assert doc_edit.json()["mandatory_flag"] is True

            doc_rev = client.post(
                f"/api/v1/admin/document-candidates/{land_doc['doc_candidate_id']}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "APPROVED", "review_notes": "Verified mandatory"},
            )
            assert doc_rev.status_code == 200
            assert doc_rev.json()["status"] == "APPROVED"

            # 6. Verify audit logs and confirm no SchemeMaster row was auto-created
            async def _check_audit_and_no_scheme():
                async with _TestSession() as s:
                    rows = (
                        await s.execute(
                            select(AdminAuditLog.action).where(
                                AdminAuditLog.actor_user_id == admin["user_id"]
                            )
                        )
                    ).scalars().all()
                    auto_schemes = (
                        await s.execute(
                            select(SchemeMaster).where(
                                SchemeMaster.scheme_name == "Mahatma Phule Farmer Welfare Scheme"
                            )
                        )
                    ).scalars().all()
                    return set(rows), auto_schemes

            actions, auto_schemes = _run_sync(_check_audit_and_no_scheme())
            assert {
                "METADATA_EXTRACTION_COMPLETED",
                "METADATA_CANDIDATE_APPROVED",
                "METADATA_CANDIDATE_UPDATED",
                "DOCUMENT_CANDIDATE_UPDATED",
                "DOCUMENT_CANDIDATE_APPROVED",
            }.issubset(actions)
            assert auto_schemes == []
    finally:
        get_settings.cache_clear()
        _run_sync(_drop_artifacts_async(source_ids=[src_id]))
        _cleanup_user(admin)
        _cleanup_user(citizen)


def test_table_rows_llm_502_vs_auto_fallback_and_review_guards(monkeypatch):
    admin = _make_user_with_role("ADMIN", "b3a_edge_admin")
    table_doc = (
        "=== Page 1 ===\n\n"
        "# Mukhyamantri Yuva Swavalamban Yojana\n"
        "Department: Industries, Energy and Labour Department\n"
        "Scheme Category: EMPLOYMENT\n"
        "Application Mode: Offline\n"
        "Required Documents\n"
        "[Table Headers] Document Name | Mandatory | Notes\n"
        "[Table Row] Aadhaar Card | Mandatory | Valid 12-digit ID\n"
        "[Table Row] Udyam Certificate | Optional | If micro-enterprise registered\n"
    )
    src_id, doc_id, _, _ = _run_sync(
        _seed_normalized_snapshot(
            normalized_text=table_doc,
            extracted_text="=== Page 1 ===\n\nमुख्यमंत्री युवा स्वावलंबन योजना",
        )
    )

    try:
        # Configure Gemini key so force_strategy='llm' attempts real Gemini call & hits 503 MockTransport
        monkeypatch.setattr(
            smes,
            "get_settings",
            lambda: Settings(
                DATABASE_URL=_test_db_url,
                GOOGLE_API_KEY="mock-gemini-key-secret",
                GROQ_API_KEY="",
            ),
        )
        pooled = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(503))
        )
        monkeypatch.setattr(smes, "get_shared_async_client", lambda: pooled)

        with TestClient(app) as client:
            # 1. force_strategy='llm' must surface 502 cleanly and never leak API key
            err_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-metadata",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "llm"},
            )
            assert err_resp.status_code == 502
            assert "mock-gemini-key-secret" not in err_resp.text

            # 2. force_strategy='auto' gracefully falls back to deterministic extractor & parses [Table Row]
            ok_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-metadata",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "auto"},
            )
            assert ok_resp.status_code == 200, ok_resp.text
            cand = ok_resp.json()["candidate"]
            cand_id = cand["candidate_id"]
            assert cand["extraction_method"] == "DETERMINISTIC_FALLBACK"
            assert cand["scheme_category"] == "EMPLOYMENT"
            assert cand["application_mode"] == "OFFLINE"

            docs_by_name = {d["document_name"]: d for d in cand["documents"]}
            assert docs_by_name["Aadhaar Card"]["canonical_document_type"] == "AADHAAR"
            assert docs_by_name["Aadhaar Card"]["mandatory_flag"] is True
            assert docs_by_name["Udyam Certificate"]["mandatory_flag"] is False
            assert docs_by_name["Udyam Certificate"]["requirement_level"] == "OPTIONAL"

            # 3. REJECTED -> APPROVED direct jump blocked (400) for both metadata & document candidates
            rej = client.post(
                f"/api/v1/admin/metadata-candidates/{cand_id}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "REJECTED", "review_notes": "Needs revision"},
            )
            assert rej.status_code == 200
            bad_app = client.post(
                f"/api/v1/admin/metadata-candidates/{cand_id}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "APPROVED"},
            )
            assert bad_app.status_code == 400

            udyam_id = docs_by_name["Udyam Certificate"]["doc_candidate_id"]
            assert (
                client.post(
                    f"/api/v1/admin/document-candidates/{udyam_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "REJECTED"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/admin/document-candidates/{udyam_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "APPROVED"},
                ).status_code
                == 400
            )
    finally:
        _run_sync(pooled.aclose())
        get_settings.cache_clear()
        _run_sync(_drop_artifacts_async(source_ids=[src_id]))
        _cleanup_user(admin)
