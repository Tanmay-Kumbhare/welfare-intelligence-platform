"""
Batch 2B Tests: Multilingual Language Detection, Translation & English
Normalization Engine (Stage A-E).

All external APIs (Google Translate, Gemini, Groq, IndicTrans2 weights) are
mocked deterministically — zero paid API calls or network access required.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.services import document_language_service as dls
from app.services.document_language_service import (
    DocumentLanguageError,
    DocumentTranslationError,
    GeminiDocumentTranslator,
    GroqDocumentTranslator,
    detect_document_language,
    detect_snapshot_language,
    get_snapshot_translation_view,
    override_snapshot_language,
    translate_snapshot_document,
    validate_translation_parity,
)
from app.services.translation_service import (
    GoogleCloudTranslationProvider,
    IndicTrans2IndicToEnglishProvider,
    TranslationProvider,
    TranslationProviderError,
    reset_in_memory_translation_state,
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
                full_name=f"B2B {role_name.title()} {marker}",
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


def _make_admin() -> dict:
    return _make_user_with_role("ADMIN", "b2b_admin")


def _make_citizen() -> dict:
    return _make_user_with_role("CITIZEN", "b2b_citizen")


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


async def _drop_sources_async(source_ids: list[uuid.UUID]) -> None:
    if not source_ids:
        return
    async with _TestSession() as s:
        doc_ids = list(
            (
                await s.execute(
                    select(SchemeSourceDocument.source_document_id).where(
                        SchemeSourceDocument.source_id.in_(source_ids)
                    )
                )
            ).scalars().all()
        )
        if doc_ids:
            await s.execute(
                delete(AdminAuditLog).where(
                    AdminAuditLog.entity_type == "SCHEME_SOURCE_DOCUMENT",
                    AdminAuditLog.entity_id.in_(doc_ids),
                )
            )
            await s.execute(
                delete(SchemeSourceContent).where(
                    SchemeSourceContent.source_document_id.in_(doc_ids)
                )
            )
        await s.execute(
            delete(SchemeSourceDocument).where(
                SchemeSourceDocument.source_id.in_(source_ids)
            )
        )
        await s.execute(
            delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
        )
        await s.commit()


async def _seed_snapshot(
    *,
    raw_text: str,
    extracted_text: str | None = None,
    language: str = "en",
    page_map_json: list[dict] | None = None,
    content_type: str = "text/plain; charset=utf-8",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    marker = uuid.uuid4().hex[:8]
    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"Batch2B Source {marker}",
            source_type="GOVERNMENT_PORTAL",
            base_url=f"https://b2b-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.flush()

        doc = SchemeSourceDocument(
            source_id=src.source_id,
            document_name=f"b2b-doc-{marker}",
            document_url=f"https://b2b-{marker}.maharashtra.gov.in/gr.html",
            language=language,
            version=1,
            content_hash=hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
            content_type=content_type,
            processing_status="PROCESSED" if extracted_text else "PENDING",
            ingestion_mode="MANUAL_TEXT_SUBMISSION",
        )
        s.add(doc)
        await s.flush()

        s.add(
            SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="RAW",
                raw_content=raw_text,
                language=language,
                processing_status="PENDING",
                extraction_version="raw-v1",
            )
        )
        ext_id = None
        if extracted_text is not None:
            ext_row = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="EXTRACTED_TEXT",
                raw_content=extracted_text,
                language=language,
                processing_status="PROCESSED",
                extraction_version="extract-v2",
                page_map_json=page_map_json,
            )
            s.add(ext_row)
            await s.flush()
            ext_id = ext_row.content_id

        await s.commit()
        return src.source_id, doc.source_document_id, ext_id


# ----------------------------------------------------------------------
# Stage A: Language Detection Engine
# ----------------------------------------------------------------------


def test_detect_english_marathi_hindi_and_other_indic_scripts():
    en_text = (
        "=== Page 1 ===\n"
        "# Post Matric Scholarship Scheme\n"
        "Applicant must be a permanent resident of Maharashtra and annual family income "
        "should not exceed Rs. 2,50,000."
    )
    en_res = detect_document_language(en_text)
    assert en_res.detected_language == "en"
    assert en_res.detection_method == "UNICODE_SCRIPT"
    assert en_res.confidence is not None and en_res.confidence > 0.9
    assert en_res.is_mixed is False

    mr_text = (
        "अर्जदार हा महाराष्ट्राचा कायमचा रहिवासी असावा. कुटुंबाचे वार्षिक उत्पन्न "
        "रु. २,५०,००० पेक्षा जास्त नसावे. शाळा व महाविद्यालयीन विद्यार्थ्यांसाठी शिष्यवृत्ती मिळेल."
    )
    mr_res = detect_document_language(mr_text)
    assert mr_res.detected_language == "mr"
    assert mr_res.detection_method == "DEVANAGARI_HEURISTIC"
    assert mr_res.confidence is not None and mr_res.confidence > 0.7

    hi_text = (
        "आवेदक भारत का स्थायी निवासी होना चाहिए और परिवार की वार्षिक आय "
        "2.5 लाख रुपए से अधिक नहीं होनी चाहिए। यह छात्रवृत्ति सभी पात्र छात्रों को मिलेगी।"
    )
    hi_res = detect_document_language(hi_text)
    assert hi_res.detected_language == "hi"
    assert hi_res.detection_method == "DEVANAGARI_HEURISTIC"
    assert hi_res.confidence is not None and hi_res.confidence > 0.7

    gu_res = detect_document_language(
        "અરજદાર ગુજરાતનો કાયમી રહેવાસી હોવો જોઈએ અને વાર્ષિક આવક મર્યાદા ૨.૫ લાખ છે."
    )
    assert gu_res.detected_language == "gu"
    assert gu_res.detection_method == "UNICODE_SCRIPT"


def test_detect_ambiguous_devanagari_never_fabricates_confidence_and_supports_detector_hook():
    # Neutral tatsama nouns only — neither Marathi nor Hindi markers distinguish this snippet.
    neutral_deva = "योजना नियम विवरण पत्र अनुदान श्रेणी प्रमाण"
    amb_res = detect_document_language(neutral_deva)
    assert amb_res.ambiguous is True
    assert amb_res.confidence is None  # NEVER fabricate confidence!
    assert amb_res.detection_method == "DEVANAGARI_SCRIPT_AMBIGUOUS"

    # When an external statistical/configured detector disambiguates it cleanly:
    resolved = detect_document_language(
        neutral_deva,
        optional_detector=lambda _txt: ("mr", 0.875),
    )
    assert resolved.detected_language == "mr"
    assert resolved.detection_method == "CONFIGURED_DETECTOR"
    assert resolved.confidence == 0.875
    assert resolved.ambiguous is False


def test_detect_filters_ocr_noise_and_recognizes_mixed_vs_embedded_acronyms():
    # Embedded English acronyms inside Marathi GR must still classify as 'mr', NOT 'mixed'.
    marathi_with_codes = (
        "=== Page 1 ===\n"
        "[Table Row] अर्जदार | SC / ST / OBC प्रवर्गातील असावा | वार्षिक उत्पन्न Rs. 2,50,000 पर्यंत | ~~~ ###\n"
        "https://mahadbt.maharashtra.gov.in/GR2026.pdf वर अर्ज नोंदणी करावी लागेल आणि कागदपत्रे जोडावीत."
    )
    code_res = detect_document_language(marathi_with_codes)
    assert code_res.detected_language == "mr"
    assert code_res.is_mixed is False

    # Substantive English prose + substantive Marathi prose -> genuinely mixed.
    bilingual = (
        "=== Page 1 ===\n"
        "## Post Matric Scholarship\n"
        "Applicant must be a permanent resident of Maharashtra with annual family income below Rs. 2,50,000.\n\n"
        "अर्जदाराने खालील कागदपत्रे सादर करावीत आणि कुटुंबाचे वार्षिक उत्पन्न मर्यादेत असावे."
    )
    mix_res = detect_document_language(bilingual)
    assert mix_res.detected_language == "mixed"
    assert mix_res.is_mixed is True
    assert mix_res.detection_method == "MIXED_SCRIPT_ANALYSIS"
    assert mix_res.confidence is None
    assert set([mix_res.primary_language, *mix_res.secondary_languages]) == {"en", "mr"}


# ----------------------------------------------------------------------
# Stage B: IndicTrans2 Indic->En, Google Cloud, Gemini, Groq & Fallbacks
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_indictrans2_indic_to_english_provider_reuses_architecture():
    reset_in_memory_translation_state()
    seen_calls = []

    class _FakeEncoded(dict):
        def to(self, _dev):
            return self

    class _FakeTokenizer:
        def __call__(self, batch, **_kw):
            return _FakeEncoded({"items": list(batch)})

        def batch_decode(self, generated, **_kw):
            return list(generated)

    class _FakeModel:
        def generate(self, items, **_kw):
            return list(items)

    class _FakeProcessor:
        def preprocess_batch(self, batch, src_lang, tgt_lang):
            seen_calls.append((src_lang, tgt_lang, list(batch)))
            return [f"EN({src_lang}->{tgt_lang})::{item}" for item in batch]

        def postprocess_batch(self, decoded, lang):
            assert lang == "eng_Latn"
            return [item.split("::", 1)[1] for item in decoded]

    class _FakeTorch:
        @staticmethod
        def inference_mode():
            from contextlib import nullcontext

            return nullcontext()

    provider = IndicTrans2IndicToEnglishProvider(
        max_batch_size=2,
        runtime_loader=lambda _p: (_FakeTokenizer(), _FakeModel(), _FakeProcessor(), _FakeTorch()),
    )
    out = await provider.translate_batch(
        ["अर्जदार महाराष्ट्राचा रहिवासी असावा (SC).", "कुटुंबाचे उत्पन्न Rs 250000."],
        target_lang="en",
        source_lang="mr",
    )
    assert len(out) == 2
    assert seen_calls[0][0] == "mar_Deva"
    assert seen_calls[0][1] == "eng_Latn"
    assert "SC" in out[0]


@pytest.mark.asyncio
async def test_gemini_and_groq_translators_use_shared_pooled_client(monkeypatch):
    seen_urls: list[str] = []

    async def fake_post(url: str, headers=None, json=None, timeout=None):
        seen_urls.append(url)
        if "generativelanguage.googleapis.com" in url:
            assert headers["X-goog-api-key"] == "gemini-test-secret"
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": '["Applicant must reside in Maharashtra."]'
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        assert headers["Authorization"] == "Bearer groq-test-secret"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '["Annual income must not exceed Rs. 2,50,000."]'
                        }
                    }
                ]
            },
        )

    fake_client = type("FakeClient", (), {"post": staticmethod(fake_post)})()
    monkeypatch.setattr(dls, "get_shared_async_client", lambda: fake_client)

    gemini = GeminiDocumentTranslator(api_key="gemini-test-secret")
    g_out = await gemini.translate_batch(["अर्जदार महाराष्ट्राचा रहिवासी असावा."], "en", "mr")
    assert g_out == ["Applicant must reside in Maharashtra."]

    groq = GroqDocumentTranslator(api_key="groq-test-secret")
    q_out = await groq.translate_batch(["वार्षिक आय 2,50,000 रुपए से कम होनी चाहिए।"], "en", "hi")
    assert q_out == ["Annual income must not exceed Rs. 2,50,000."]
    assert len(seen_urls) == 2


@pytest.mark.asyncio
async def test_english_bypass_skips_translation_provider_cleanly():
    en_text = (
        "=== Page 1 ===\n\n"
        "# Scholarship Guidelines\n\n"
        "Applicant must be resident of Maharashtra with annual income <= Rs. 2,50,000."
    )
    src_id, doc_id, _ = await _seed_snapshot(
        raw_text=en_text,
        extracted_text=en_text,
        language="en",
        page_map_json=[{"page_number": 1, "method": "PYMUPDF_DIGITAL", "char_count": 90}],
    )

    class _FailIfCalledProvider(TranslationProvider):
        name = "should_never_be_called"

        @property
        def is_configured(self) -> bool:
            return True

        async def translate_batch(self, texts, target_lang, source_lang="hi"):
            raise AssertionError("MT provider must not be called for English bypass")

    try:
        async with _TestSession() as s:
            res = await translate_snapshot_document(
                s,
                doc_id,
                custom_provider=_FailIfCalledProvider(),
                commit_state_transitions=True,
            )
            assert res.reused is False
            assert res.document.translation_status == "PROCESSED"
            assert res.content.translation_provider == "identity_en"
            assert res.warnings == []
            assert "Applicant must be resident of Maharashtra" in res.content.raw_content
            assert res.content.page_map_json is not None
            assert res.content.page_map_json[0]["page_number"] == 1
    finally:
        await _drop_sources_async([src_id])


@pytest.mark.asyncio
async def test_mixed_language_preserves_english_paragraphs_and_translates_indic_only():
    bilingual_text = (
        "=== Page 1 ===\n\n"
        "Applicant must be an enrolled college student with attendance >= 75%.\n\n"
        "अर्जदार हा महाराष्ट्राचा कायमचा रहिवासी असावा आणि वार्षिक उत्पन्न रु. २,५०,००० पेक्षा जास्त नसावे."
    )
    src_id, doc_id, _ = await _seed_snapshot(
        raw_text=bilingual_text,
        extracted_text=bilingual_text,
        language="en",
        page_map_json=[{"page_number": 1, "method": "PYMUPDF_DIGITAL", "char_count": 140}],
    )

    translated_inputs: list[str] = []

    class _MockIndicEn(TranslationProvider):
        name = "mock_indic_en"

        @property
        def is_configured(self) -> bool:
            return True

        async def translate_batch(self, texts, target_lang, source_lang="mr"):
            translated_inputs.extend(texts)
            return [
                "Applicant must be a permanent resident of Maharashtra and annual income should not exceed Rs. 2,50,000."
                for _ in texts
            ]

    try:
        async with _TestSession() as s:
            res = await translate_snapshot_document(
                s,
                doc_id,
                custom_provider=_MockIndicEn(),
                commit_state_transitions=True,
            )
            assert res.document.detected_language == "mixed"
            assert len(translated_inputs) == 1
            assert "attendance >= 75%" not in translated_inputs[0]
            assert "attendance >= 75%" in res.content.raw_content
            assert "permanent resident of Maharashtra" in res.content.raw_content
            assert res.document.translation_status == "PROCESSED"
            assert res.warnings == []
    finally:
        await _drop_sources_async([src_id])


@pytest.mark.asyncio
async def test_offline_fallback_and_partial_batch_fallback_mark_review_required(monkeypatch):
    marathi_text = (
        "अर्जदार हा महाराष्ट्राचा कायमचा रहिवासी असावा.\n\n"
        "कुटुंबाचे वार्षिक उत्पन्न रु. २,५०,००० पर्यंत असावे.\n\n"
        "SC व OBC विद्यार्थ्यांसाठी 40% पेक्षा जास्त गुण आवश्यक आहेत."
    )
    src_id, doc_id, _ = await _seed_snapshot(
        raw_text=marathi_text,
        extracted_text=marathi_text,
        language="mr",
    )

    try:
        # 1. No paid credentials or local IndicTrans2 weights -> deterministic offline fallback
        monkeypatch.delenv("GOOGLE_TRANSLATE_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("HF_TOKEN", raising=False)
        monkeypatch.setattr(
            IndicTrans2IndicToEnglishProvider,
            "_has_hf_cached_token_or_snapshot",
            lambda self: False,
        )
        get_settings.cache_clear()
        monkeypatch.setattr(
            dls,
            "get_settings",
            lambda: Settings(
                DATABASE_URL=get_settings().DATABASE_URL,
                GOOGLE_TRANSLATE_API_KEY="",
                GOOGLE_API_KEY="",
                GROQ_API_KEY="",
                HF_TOKEN="",
                TRANSLATION_MAX_BATCH_SIZE=2,
            ),
        )

        async with _TestSession() as s:
            res = await translate_snapshot_document(
                s, doc_id, commit_state_transitions=True
            )
            assert res.document.translation_status == "REVIEW_REQUIRED"
            assert res.content.translation_provider == "deterministic_local"
            codes = {w["code"] for w in res.warnings}
            assert "LOCAL_FALLBACK_ONLY" in codes
            assert "2,50,000" in res.content.raw_content

        # 2. Partial batch failure (batch 1 succeeds, batch 2 times out) -> keeps partial + REVIEW_REQUIRED
        batch_call = 0

        class _PartialFailProvider(TranslationProvider):
            name = "google_cloud"

            @property
            def is_configured(self) -> bool:
                return True

            async def translate_batch(self, texts, target_lang, source_lang="mr"):
                nonlocal batch_call
                batch_call += 1
                if batch_call == 1:
                    return [
                        "Applicant must be a permanent resident of Maharashtra.",
                        "Annual family income must be up to Rs. 2,50,000.",
                    ][: len(texts)]
                raise asyncio.TimeoutError("Simulated batch 2 timeout")

        async with _TestSession() as s2:
            res2 = await translate_snapshot_document(
                s2,
                doc_id,
                force=True,
                custom_provider=_PartialFailProvider(),
                commit_state_transitions=True,
            )
            assert res2.document.translation_status == "REVIEW_REQUIRED"
            assert "partial_batch_fallback".upper() in {w["code"] for w in res2.warnings}
            assert "permanent resident of Maharashtra" in res2.content.raw_content
    finally:
        get_settings.cache_clear()
        await _drop_sources_async([src_id])


# ----------------------------------------------------------------------
# Stage C: Token & Numerical Parity Validation
# ----------------------------------------------------------------------


def test_parity_validator_passes_unit_equivalents_and_flags_corruption():
    # Exact unit conversion: '२.५० लाख' == '250,000', Devanagari digits normalized cleanly
    src = "GR-2025/09 नुसार अनुसूचित जाती (SC) दिव्यांग (४०%) अर्जदाराचे उत्पन्न रु. २.५० लाख असावे आणि आधार कार्ड 31/03/2026 पर्यंत जोडावे."
    good_en = "Under GR-2025/09, Scheduled Caste (SC) PwD (40%) applicant income limit is Rs. 250,000 and Aadhaar must be submitted by 31/03/2026."
    assert validate_translation_parity(src, good_en) == []

    # Bad translation corrupting income 250,000 -> 25,000, changing 40% -> 50%, dropping date & SC
    bad_en = "Under GR-2025/09, Divyang (50%) applicant income limit is Rs. 25,000 and Aadhaar must be submitted."
    warnings = validate_translation_parity(src, bad_en)
    codes = {w["code"] for w in warnings}
    assert "NUMERIC_VALUE_MISMATCH" in codes
    assert "PERCENTAGE_MISMATCH" in codes
    assert "DATE_TOKEN_MISMATCH" in codes
    assert "CATEGORY_TERM_MISMATCH" in codes


# ----------------------------------------------------------------------
# Stage D & E: Lifecycle, Concurrency Lock, Cancellation, Retry, API & Audit
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifecycle_idempotency_concurrency_409_cancellation_and_safe_failed_retry(
    monkeypatch,
):
    marathi_doc = (
        "=== Page 1 ===\n\n"
        "अर्जदार हा महाराष्ट्राचा कायमचा रहिवासी असावा आणि वार्षिक उत्पन्न रु. २,५०,००० असावे."
    )
    src_id, doc_id, ext_id = await _seed_snapshot(
        raw_text=f"<html><body><p>{marathi_doc}</p></body></html>",
        extracted_text=marathi_doc,
        language="en",
        page_map_json=[{"page_number": 1, "method": "PYMUPDF_DIGITAL", "char_count": 85}],
    )

    try:
        # 1. Cancellation during translation recovers FAILED (never stuck at PROCESSING)
        entered = asyncio.Event()

        class _HangingProvider(TranslationProvider):
            name = "hanging_mt"

            @property
            def is_configured(self) -> bool:
                return True

            async def translate_batch(self, texts, target_lang, source_lang="mr"):
                entered.set()
                await asyncio.sleep(30)
                return list(texts)

        async def run_and_cancel():
            async with _TestSession() as s1:
                await translate_snapshot_document(
                    s1,
                    doc_id,
                    custom_provider=_HangingProvider(),
                    commit_state_transitions=True,
                )

        task = asyncio.create_task(run_and_cancel())
        await asyncio.wait_for(entered.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        async with _TestSession() as s_chk:
            after_cancel = await s_chk.get(SchemeSourceDocument, doc_id)
            assert after_cancel.translation_status == "FAILED"
            assert "cancelled" in (after_cancel.translation_error or "").lower()

        # 2. Paused provider verifies intermediate PROCESSING & concurrent 409 lock!
        started = asyncio.Event()
        release = asyncio.Event()
        observed_states: list[str | None] = []

        class _PausedProvider(TranslationProvider):
            name = "mock_mt"

            @property
            def is_configured(self) -> bool:
                return True

            async def translate_batch(self, texts, target_lang, source_lang="mr"):
                started.set()
                await release.wait()
                return [
                    "Applicant must be a permanent resident of Maharashtra and annual income should be Rs. 2,50,000."
                    for _ in texts
                ]

        paused = _PausedProvider()

        async def worker():
            async with _TestSession() as sw:
                return await translate_snapshot_document(
                    sw,
                    doc_id,
                    custom_provider=paused,
                    commit_state_transitions=True,
                )

        t_ok = asyncio.create_task(worker())
        try:
            await asyncio.wait_for(started.wait(), timeout=5.0)
            async with _TestSession() as s_obs:
                mid = await s_obs.get(SchemeSourceDocument, doc_id)
                observed_states.append(mid.translation_status)
                with pytest.raises(DocumentLanguageError) as lock_exc:
                    await translate_snapshot_document(
                        s_obs,
                        doc_id,
                        custom_provider=paused,
                        commit_state_transitions=True,
                    )
                assert lock_exc.value.status_code == 409
        finally:
            release.set()

        ok_res = await t_ok
        assert observed_states == ["PROCESSING"]
        assert ok_res.document.translation_status == "PROCESSED"
        assert ok_res.content.source_content_id == ext_id
        assert ok_res.content.translation_provider == "mock_mt"
        saved_text = ok_res.content.raw_content

        # 3. Idempotent reuse when force=False
        async with _TestSession() as s_reuse:
            reused = await translate_snapshot_document(
                s_reuse,
                doc_id,
                custom_provider=paused,
                force=False,
                commit_state_transitions=True,
            )
            assert reused.reused is True
            rows = (
                await s_reuse.execute(
                    select(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id == doc_id,
                        SchemeSourceContent.content_type == "NORMALIZED",
                    )
                )
            ).scalars().all()
            assert len(rows) == 1

        # 4. Failed forced retry NEVER destroys EXTRACTED_TEXT or previously valid NORMALIZED!
        class _FatalProvider(TranslationProvider):
            name = "mock_mt"

            @property
            def is_configured(self) -> bool:
                return True

            async def translate_batch(self, texts, target_lang, source_lang="mr"):
                raise TranslationProviderError("Upstream 503 outage")

        async with _TestSession() as s_fail:
            with pytest.raises(DocumentTranslationError, match="Upstream 503 outage"):
                await translate_snapshot_document(
                    s_fail,
                    doc_id,
                    force=True,
                    custom_provider=_FatalProvider(),
                    commit_state_transitions=True,
                )

        async with _TestSession() as s_after:
            doc_after = await s_after.get(SchemeSourceDocument, doc_id)
            assert doc_after.translation_status == "FAILED"
            assert "Upstream 503 outage" in (doc_after.translation_error or "")
            norm_after = (
                await s_after.execute(
                    select(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id == doc_id,
                        SchemeSourceContent.content_type == "NORMALIZED",
                    )
                )
            ).scalar_one()
            assert norm_after.raw_content == saved_text
            ext_after = await s_after.get(SchemeSourceContent, ext_id)
            assert ext_after.raw_content == marathi_doc
    finally:
        await _drop_sources_async([src_id])


def test_http_admin_language_and_translation_endpoints_audit_and_auth(monkeypatch):
    admin = _make_admin()
    citizen = _make_citizen()
    raw_html = (
        "<html><body>"
        "<p>अर्जदार हा महाराष्ट्राचा कायमचा रहिवासी असावा आणि वार्षिक उत्पन्न रु. २,५०,००० पर्यंत असावे.</p>"
        "</body></html>"
    )
    src_id, doc_id, _ = _run_sync(
        _seed_snapshot(
            raw_text=raw_html,
            extracted_text=None,
            language="en",
            content_type="text/html; charset=utf-8",
        )
    )

    try:
        # Configure deterministic Google Cloud transport cleanly via Settings + MockTransport
        def fake_google_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "data": {
                        "translations": [
                            {
                                "translatedText": "Applicant must be a permanent resident of Maharashtra and annual income should be up to Rs. 2,50,000."
                            }
                            for _ in body["q"]
                        ]
                    }
                },
            )

        monkeypatch.setattr(
            dls,
            "get_settings",
            lambda: Settings(
                DATABASE_URL=get_settings().DATABASE_URL,
                GOOGLE_TRANSLATE_API_KEY="mock-secret-should-never-leak",
            ),
        )
        orig_google_init = GoogleCloudTranslationProvider.__init__

        def patched_google_init(self, *args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(fake_google_handler))
            orig_google_init(self, *args, **kwargs)

        monkeypatch.setattr(GoogleCloudTranslationProvider, "__init__", patched_google_init)

        with TestClient(app) as client:
            # 1. Auth checks: 401 anon, 403 citizen
            assert client.post(f"/api/v1/admin/snapshots/{doc_id}/detect-language").status_code == 401
            assert (
                client.post(
                    f"/api/v1/admin/snapshots/{doc_id}/detect-language",
                    headers={"Authorization": f"Bearer {citizen['token']}"},
                ).status_code
                == 403
            )

            # 2. Detect language -> extracts HTML automatically without altering RAW
            d_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/detect-language",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert d_resp.status_code == 200, d_resp.text
            d_json = d_resp.json()
            assert d_json["detected_language"] == "mr"
            assert d_json["language"] == "mr"

            # 3. Admin language override -> persisted & audited; non-forced detect keeps override
            ov_resp = client.patch(
                f"/api/v1/admin/snapshots/{doc_id}/language",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"language": "hi", "reason": "Manual verification test"},
            )
            assert ov_resp.status_code == 200, ov_resp.text
            assert ov_resp.json()["language"] == "hi"
            assert ov_resp.json()["language_overridden"] is True

            # Restore back to 'mr' via force detect
            d_force = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/detect-language?force=true",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert d_force.status_code == 200
            assert d_force.json()["language"] == "mr"
            assert d_force.json()["language_overridden"] is False

            # 4. Translate snapshot via google_cloud -> PROCESSED, reuses cleanly on repeat
            t_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/translate?provider=google_cloud",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert t_resp.status_code == 200, t_resp.text
            t_json = t_resp.json()
            assert t_json["translation_status"] == "PROCESSED"
            assert t_json["translation_provider"] == "google_cloud"
            assert t_json["reused"] is False
            assert t_json["translation_warnings"] == []
            assert "mock-secret-should-never-leak" not in t_resp.text

            t_repeat = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/translate?provider=google_cloud",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert t_repeat.status_code == 200
            assert t_repeat.json()["reused"] is True

            # 5. Retry endpoint forces re-run cleanly
            r_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/translate/retry?provider=google_cloud",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert r_resp.status_code == 200
            assert r_resp.json()["reused"] is False

            # 6. View endpoint exposes RAW, EXTRACTED_TEXT, and English NORMALIZED side-by-side
            view_resp = client.get(
                f"/api/v1/admin/snapshots/{doc_id}/translation",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert view_resp.status_code == 200
            v_json = view_resp.json()
            assert v_json["raw_text"] == raw_html
            assert "अर्जदार हा महाराष्ट्राचा" in v_json["extracted_text"]
            assert "permanent resident of Maharashtra" in v_json["normalized_text"]
            assert v_json["source_content_id"] == v_json["extracted_content_id"]
            assert "mock-secret-should-never-leak" not in view_resp.text

            # 7. Audit logs recorded cleanly
            async def _audit_actions():
                async with _TestSession() as s:
                    rows = (
                        await s.execute(
                            select(AdminAuditLog.action).where(
                                AdminAuditLog.entity_type == "SCHEME_SOURCE_DOCUMENT",
                                AdminAuditLog.entity_id == doc_id,
                            )
                        )
                    ).scalars().all()
                    return set(rows)

            actions = _run_sync(_audit_actions())
            assert {
                "SNAPSHOT_LANGUAGE_DETECTED",
                "SNAPSHOT_LANGUAGE_OVERRIDDEN",
                "SNAPSHOT_TRANSLATED",
                "SNAPSHOT_TRANSLATION_RETRIED",
            }.issubset(actions)
    finally:
        get_settings.cache_clear()
        _run_sync(_drop_sources_async([src_id]))
        _cleanup_user(admin)
        _cleanup_user(citizen)
