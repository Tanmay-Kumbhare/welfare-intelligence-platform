"""
Unit and API tests for the controlled multilingual translation foundation.

All external Google Cloud Translation calls are mocked — zero real network
or paid API calls are performed.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import get_db
from app.main import app
from app.services.translation_catalog import (
    INDICTRANS2_SOURCE_LANG,
    INDICTRANS2_TARGET_LANG_MAP,
    SERVER_UI_CATALOG,
    SUPPORTED_LANGUAGE_CODES,
    SUPPORTED_LANGUAGES,
    extract_form_translatable_fields,
    extract_scheme_translatable_fields,
)
from app.services.translation_service import (
    GoogleCloudTranslationProvider,
    IndicTrans2TranslationProvider,
    TranslationRateLimitError,
    TranslationService,
    build_translation_provider,
    reset_in_memory_translation_state,
)


class _DummySession:
    """Minimal async DB stub when testing endpoints without hitting Postgres."""


async def _override_get_db():
    yield _DummySession()


@pytest.fixture(autouse=True)
def _clean_translation_state(monkeypatch):
    reset_in_memory_translation_state()
    # Prevent accidental Redis dependence in unit tests
    from app.cache import cache_service

    monkeypatch.setattr(cache_service, "get_client", AsyncMock(return_value=None))
    monkeypatch.setattr(cache_service, "get", AsyncMock(return_value=None))
    monkeypatch.setattr(cache_service, "set", AsyncMock(return_value=False))
    yield
    reset_in_memory_translation_state()


def _test_settings(**overrides) -> Settings:
    base = {
        "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres",
        "TRANSLATION_ENABLED": True,
        "TRANSLATION_PROVIDER": "google_cloud",
        "GOOGLE_TRANSLATE_API_KEY": "fake-test-key-never-used-live",
        "TRANSLATION_SQLITE_CACHE_PATH": "",
        "TRANSLATION_MAX_BATCH_SIZE": 2,
        "TRANSLATION_MAX_KEYS_PER_REQUEST": 100,
        "TRANSLATION_MAX_CHARS_PER_REQUEST": 15000,
        "TRANSLATION_DAILY_CHAR_LIMIT": 50000,
        "TRANSLATION_MONTHLY_CHAR_LIMIT": 450000,
        "TRANSLATION_RATE_LIMIT_REQUESTS": 30,
        "TRANSLATION_RATE_LIMIT_WINDOW_SECONDS": 60,
    }
    base.update(overrides)
    return Settings(**base)


def test_languages_endpoint_returns_13_languages_and_no_secret():
    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch("app.api.v1.translate.get_settings", return_value=_test_settings()):
            client = TestClient(app)
            resp = client.get("/api/v1/translate/languages")
        assert resp.status_code == 200
        data = resp.json()
        codes = [lang["code"] for lang in data["languages"]]
        assert len(codes) == 13
        assert set(codes) == {
            "en", "hi", "mr", "gu", "bn", "as", "kn", "ml", "or", "pa", "ta", "te", "ur"
        }
        urdu = next(lang for lang in data["languages"] if lang["code"] == "ur")
        assert urdu["dir"] == "rtl"
        assert "fake-test-key" not in resp.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_google_provider_batching_and_html_unescape():
    captured_headers = []
    captured_batches = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        body = json.loads(request.content.decode("utf-8"))
        captured_batches.append(body["q"])
        return httpx.Response(
            200,
            json={
                "data": {
                    "translations": [
                        {"translatedText": f"HI({text}) &amp; &#39;ok&#39;"}
                        for text in body["q"]
                    ]
                }
            },
        )

    transport = httpx.MockTransport(handler)
    settings = _test_settings(TRANSLATION_MAX_BATCH_SIZE=2)
    provider = GoogleCloudTranslationProvider(
        api_key=settings.GOOGLE_TRANSLATE_API_KEY,
        transport=transport,
    )
    service = TranslationService(db=None, settings=settings, provider=provider)

    result = await service.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.schemes", "nav.explore"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )

    # 3 keys with batch size 2 -> 2 provider calls
    assert len(captured_batches) == 2
    assert captured_headers[0]["x-goog-api-key"] == "fake-test-key-never-used-live"
    assert result["fallback_used"] is False
    assert result["direction"] == "ltr"
    assert result["translations"]["nav.home"] == "HI(Home) & 'ok'"
    assert result["cache_misses"] == 3
    assert result["cache_hits"] == 0

    # Second call for same keys hits memory cache -> 0 new provider calls
    result2 = await service.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.schemes", "nav.explore"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert len(captured_batches) == 2
    assert result2["cache_hits"] == 3
    assert result2["cache_misses"] == 0


@pytest.mark.asyncio
async def test_safe_english_fallback_when_unconfigured_or_error_or_quota_exceeded():
    # 1. Unconfigured key
    settings_unconf = _test_settings(GOOGLE_TRANSLATE_API_KEY="")
    service_unconf = TranslationService(db=None, settings=settings_unconf)
    res1 = await service_unconf.resolve_translations(
        target_lang="ur",
        keys=["nav.home", "nav.help"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert res1["direction"] == "rtl"
    assert res1["fallback_used"] is True
    assert res1["fallback_reason"] == "provider_unconfigured"
    assert res1["translations"]["nav.home"] == SERVER_UI_CATALOG["nav.home"]

    # 2. Provider HTTP error
    transport_err = httpx.MockTransport(lambda req: httpx.Response(503, text="unavailable"))
    settings_err = _test_settings()
    provider_err = GoogleCloudTranslationProvider(
        api_key="key", transport=transport_err
    )
    service_err = TranslationService(db=None, settings=settings_err, provider=provider_err)
    res2 = await service_err.resolve_translations(
        target_lang="mr",
        keys=["nav.home"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert res2["fallback_used"] is True
    assert res2["fallback_reason"] == "provider_error"
    assert res2["translations"]["nav.home"] == "Home"

    # 3. Hard daily char usage limit exceeded
    settings_quota = _test_settings(TRANSLATION_DAILY_CHAR_LIMIT=5)
    transport_ok = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"data": {"translations": [{"translatedText": "X"}]}})
    )
    provider_ok = GoogleCloudTranslationProvider(api_key="key", transport=transport_ok)
    service_quota = TranslationService(db=None, settings=settings_quota, provider=provider_ok)
    res3 = await service_quota.resolve_translations(
        target_lang="ta",
        keys=["nav.check_eligibility"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert res3["fallback_used"] is True
    assert res3["fallback_reason"] == "usage_limit_exceeded"
    assert res3["translations"]["nav.check_eligibility"] == "Check Eligibility"


def test_rejects_arbitrary_text_fields_unknown_keys_and_invalid_lang():
    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch("app.api.v1.translate.get_settings", return_value=_test_settings(GOOGLE_TRANSLATE_API_KEY="")):
            client = TestClient(app)

            # Reject arbitrary payload fields (extra="forbid")
            r_arbitrary = client.post(
                "/api/v1/translate/resolve",
                json={"target_lang": "hi", "texts": ["My Aadhaar is 1234"]},
            )
            assert r_arbitrary.status_code == 422

            # Reject unknown translation keys
            r_unknown = client.post(
                "/api/v1/translate/resolve",
                json={"target_lang": "hi", "keys": ["arbitrary.nonexistent.key"]},
            )
            assert r_unknown.status_code == 400

            # Reject unallowlisted form_code
            r_form = client.post(
                "/api/v1/translate/resolve",
                json={"target_lang": "hi", "form_code": "INTERNAL_ADMIN_FORM"},
            )
            assert r_form.status_code == 400

            # Reject unsupported language
            r_lang = client.post(
                "/api/v1/translate/resolve",
                json={"target_lang": "xx", "keys": ["nav.home"]},
            )
            assert r_lang.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_rate_limit_enforced():
    app.dependency_overrides[get_db] = _override_get_db
    try:
        settings = _test_settings(
            GOOGLE_TRANSLATE_API_KEY="",
            TRANSLATION_RATE_LIMIT_REQUESTS=2,
            TRANSLATION_RATE_LIMIT_WINDOW_SECONDS=60,
        )
        with patch("app.services.translation_service.get_settings", return_value=settings):
            client = TestClient(app)
            assert client.post("/api/v1/translate/resolve", json={"target_lang": "en", "keys": ["nav.home"]}).status_code == 200
            assert client.post("/api/v1/translate/resolve", json={"target_lang": "en", "keys": ["nav.home"]}).status_code == 200
            r3 = client.post("/api/v1/translate/resolve", json={"target_lang": "en", "keys": ["nav.home"]})
            assert r3.status_code == 429
            assert "Retry-After" in r3.headers
    finally:
        app.dependency_overrides.clear()


def test_allowlisted_extractors_exclude_sensitive_and_canonical_fields():
    scheme_payload = {
        "scheme_id": str(uuid.uuid4()),
        "scheme_name": "Post Matric Scholarship",
        "department_name": "Social Justice Department",
        "scheme_category": "EDUCATION",
        "target_persona": "STUDENT",
        "status": "ACTIVE",
        "description": "Tuition support for students.",
        "benefit_description": "Full fee reimbursement",
        "official_source_url": "https://mahadbt.maharashtra.gov.in",
        "application_url": "https://mahadbt.maharashtra.gov.in/apply",
        "rule_groups": [
            {
                "group_id": str(uuid.uuid4()),
                "group_name": "Income Criterion",
                "intra_group_operator": "AND",
                "rules": [
                    {
                        "rule_id": str(uuid.uuid4()),
                        "parameter_name": "annual_income",
                        "operator": "<=",
                        "required_value": "250000",
                        "rule_description": "Annual income must be at most Rs 2.5 lakh.",
                        "remedy_template": "Update family income certificate.",
                    }
                ],
            }
        ],
        "documents": [
            {
                "document_id": str(uuid.uuid4()),
                "document_type": "INCOME_CERTIFICATE",
                "description": "Issued by Tahsildar.",
            }
        ],
    }

    extracted = extract_scheme_translatable_fields(scheme_payload)
    assert extracted["scheme_name"] == "Post Matric Scholarship"
    assert "official_source_url" not in extracted
    assert "application_url" not in extracted
    assert "status" not in extracted
    assert "target_persona" not in extracted
    rule_out = extracted["rule_groups"][0]["rules"][0]
    assert "parameter_name" not in rule_out
    assert "operator" not in rule_out
    assert "required_value" not in rule_out
    assert rule_out["rule_description"] == "Annual income must be at most Rs 2.5 lakh."

    form_payload = {
        "form_code": "GENERAL_CITIZEN_PROFILE",
        "version": 3,
        "form_name": "Citizen Welfare Profile",
        "description": "Structured welfare form",
        "sections": [
            {
                "section_id": str(uuid.uuid4()),
                "section_name": "Education",
                "description": "Academic background",
                "questions": [
                    {
                        "question_id": str(uuid.uuid4()),
                        "question_code": "EDU_LEVEL",
                        "profile_field": "education_level",
                        "question_text": "What is your highest education level?",
                        "help_text": "Select completed level.",
                        "placeholder": "Choose one",
                        "options": [
                            {
                                "option_id": str(uuid.uuid4()),
                                "option_code": "GRADUATE",
                                "option_label": "Graduate",
                            }
                        ],
                    }
                ],
            }
        ],
    }

    form_ext = extract_form_translatable_fields(form_payload)
    q_ext = form_ext["sections"][0]["questions"][0]
    assert "question_code" not in q_ext
    assert "profile_field" not in q_ext
    assert q_ext["question_text"] == "What is your highest education level?"
    assert "option_code" not in q_ext["options"][0]
    assert q_ext["options"][0]["option_label"] == "Graduate"


@pytest.mark.asyncio
async def test_resolve_public_scheme_with_mocked_repo_and_provider():
    scheme_id = uuid.uuid4()
    fake_scheme = SimpleNamespace(
        scheme_id=scheme_id,
        scheme_name="Farmers Support Scheme",
        department_name="Agriculture Dept",
        scheme_category="AGRICULTURE",
        description="Direct income support",
        benefit_description="Rs 6000 per year",
        start_date=None,
        status="ACTIVE",
        official_source_url=None,
        application_url=None,
        last_verified_at=None,
        group_combining_operator="AND",
        target_persona="FARMER",
        rule_groups=[],
        documents=[],
    )

    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "data": {
                    "translations": [
                        {"translatedText": f"MR({t})"}
                        for t in json.loads(req.content.decode("utf-8"))["q"]
                    ]
                }
            },
        )
    )
    settings = _test_settings(TRANSLATION_MAX_BATCH_SIZE=20)
    provider = GoogleCloudTranslationProvider(api_key="test-key", transport=transport)
    service = TranslationService(db=_DummySession(), settings=settings, provider=provider)

    with patch(
        "app.services.translation_service.SchemeRepository.get_active_by_ids",
        new=AsyncMock(return_value=[fake_scheme]),
    ):
        res = await service.resolve_translations(
            target_lang="mr",
            keys=["nav.schemes"],
            scheme_ids=[scheme_id],
            include_all_active_schemes=False,
            form_code=None,
            client_key="127.0.0.1",
        )

    assert res["translations"]["nav.schemes"] == "MR(Schemes)"
    assert res["schemes"][str(scheme_id)]["scheme_name"] == "MR(Farmers Support Scheme)"
    assert res["schemes"][str(scheme_id)]["benefit_description"] == "MR(Rs 6000 per year)"


def test_frontend_and_backend_ui_catalog_strict_parity():
    import pathlib
    import re
    from app.schemas.translation import TranslationResolveRequest
    from app.services.translation_catalog import SERVER_UI_CATALOG

    repo_root = pathlib.Path(__file__).resolve().parents[2]
    fe_catalog_path = repo_root / "frontend" / "src" / "i18n" / "defaultCatalog.js"
    fe_text = fe_catalog_path.read_text(encoding="utf-8")
    fe_keys = set(re.findall(r'^\s*"([^"]+)":\s*"', fe_text, re.MULTILINE))
    be_keys = set(SERVER_UI_CATALOG.keys())

    assert fe_keys == be_keys, f"Catalog drift: {fe_keys ^ be_keys}"
    # All UI catalog keys must fit cleanly inside schema max_length & settings limit
    req = TranslationResolveRequest(target_lang="hi", keys=sorted(be_keys))
    assert len(req.keys) == len(be_keys)
    prod_settings = Settings(DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/postgres")
    assert len(req.keys) <= prod_settings.TRANSLATION_MAX_KEYS_PER_REQUEST


def test_indictrans2_default_provider_and_13_language_flores_mappings(monkeypatch):
    for key in (
        "TRANSLATION_PROVIDER",
        "INDICTRANS2_MODEL_ID",
        "GOOGLE_TRANSLATE_API_KEY",
        "INDICTRANS2_QUANTIZE_INT8",
    ):
        monkeypatch.delenv(key, raising=False)
    default_settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/postgres",
    )
    assert default_settings.TRANSLATION_PROVIDER == "indictrans2"
    assert default_settings.INDICTRANS2_MODEL_ID == "ai4bharat/indictrans2-en-indic-dist-200M"
    assert default_settings.GOOGLE_TRANSLATE_API_KEY == ""
    assert default_settings.INDICTRANS2_QUANTIZE_INT8 is True

    provider = build_translation_provider(default_settings)
    assert isinstance(provider, IndicTrans2TranslationProvider)
    assert provider.name == "indictrans2"

    # Zero-RAM free Gemini/Groq provider is selectable via TRANSLATION_PROVIDER=llm_free
    llm_settings = _test_settings(TRANSLATION_PROVIDER="llm_free", GOOGLE_API_KEY="g-test", GROQ_API_KEY="q-test")
    llm_provider = build_translation_provider(llm_settings)
    assert llm_provider.name == "llm_free"
    assert llm_provider.is_configured is True

    # Optional legacy Google Cloud provider remains selectable
    cloud_provider = build_translation_provider(
        _test_settings(TRANSLATION_PROVIDER="google_cloud", GOOGLE_TRANSLATE_API_KEY="")
    )
    assert isinstance(cloud_provider, GoogleCloudTranslationProvider)
    assert cloud_provider.is_configured is False

    # Verify all 13 UI languages map cleanly to official FLORES-200 codes
    assert set(INDICTRANS2_TARGET_LANG_MAP.keys()) == set(SUPPORTED_LANGUAGE_CODES)
    assert INDICTRANS2_SOURCE_LANG == "eng_Latn"
    assert INDICTRANS2_TARGET_LANG_MAP == {
        "en": "eng_Latn",
        "hi": "hin_Deva",
        "mr": "mar_Deva",
        "gu": "guj_Gujr",
        "bn": "ben_Beng",
        "as": "asm_Beng",
        "kn": "kan_Knda",
        "ml": "mal_Mlym",
        "or": "ory_Orya",
        "pa": "pan_Guru",
        "ta": "tam_Taml",
        "te": "tel_Telu",
        "ur": "urd_Arab",
    }


def _make_mock_indictrans2_runtime():
    load_count = 0
    seen_calls = []

    class _FakeEncoded(dict):
        def to(self, _device):
            return self

    class _FakeTokenizer:
        def __call__(self, batch, **_kwargs):
            return _FakeEncoded({"items": list(batch)})

        def batch_decode(self, generated, **_kwargs):
            return list(generated)

    class _FakeModel:
        def generate(self, items, **_kwargs):
            return list(items)

    class _FakeProcessor:
        def preprocess_batch(self, batch, src_lang, tgt_lang):
            seen_calls.append((src_lang, tgt_lang, list(batch)))
            return [f"{tgt_lang}::{item}" for item in batch]

        def postprocess_batch(self, decoded, lang):
            return [item.replace(f"{lang}::", f"{lang}:") for item in decoded]

    class _FakeTorch:
        @staticmethod
        def inference_mode():
            from contextlib import nullcontext

            return nullcontext()

    def loader(_provider):
        nonlocal load_count
        load_count += 1
        return (_FakeTokenizer(), _FakeModel(), _FakeProcessor(), _FakeTorch())

    return loader, lambda: load_count, seen_calls


@pytest.mark.asyncio
async def test_indictrans2_lazy_loading_batching_placeholders_hi_and_mr():
    loader, get_loads, seen_calls = _make_mock_indictrans2_runtime()
    provider = IndicTrans2TranslationProvider(
        max_batch_size=2,
        num_beams=1,
        quantize_int8=True,
        runtime_loader=loader,
    )

    # Lazy loading: model is NOT loaded before first non-English request
    assert get_loads() == 0
    assert provider.is_configured is True

    service = TranslationService(
        db=None,
        settings=_test_settings(TRANSLATION_PROVIDER="indictrans2", TRANSLATION_MAX_BATCH_SIZE=10),
        provider=provider,
    )

    # Hindi translation with CPU micro-batching (3 keys -> 2 provider calls of <=2) and {count} placeholder
    hi_res = await service.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.schemes", "home.cat_schemes_count"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert get_loads() == 1
    assert len(seen_calls) == 2
    assert seen_calls[0][0] == "eng_Latn"
    assert seen_calls[0][1] == "hin_Deva"
    assert hi_res["provider"] == "indictrans2"
    assert hi_res["fallback_used"] is False
    assert hi_res["translations"]["nav.home"] == "hin_Deva:Home"
    assert "{count}" in hi_res["translations"]["home.cat_schemes_count"]

    # Marathi reuses already-loaded model (load_count stays 1)
    mr_res = await service.resolve_translations(
        target_lang="mr",
        keys=["nav.home", "dash.welcome_back"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert get_loads() == 1
    assert seen_calls[-1][1] == "mar_Deva"
    assert mr_res["translations"]["nav.home"] == "mar_Deva:Home"
    assert "{name}" in mr_res["translations"]["dash.welcome_back"]

    # Comma-formatted numeric sentinels (seen in Urdu output) still restore cleanly
    from app.services.translation_service import _protect_placeholders, _restore_placeholders

    protected, mappings = _protect_placeholders("For {persona} citizens")
    assert mappings[0][1] == "{persona}"
    assert _restore_placeholders(protected.replace("99100", "99, 100"), mappings) == "For {persona} citizens"

    technical_text = "DOB and PM-KISAN use DBT for {name}"
    protected, mappings = _protect_placeholders(technical_text)
    assert [original for _, original in mappings] == ["DOB", "PM-KISAN", "DBT", "{name}"]
    assert _restore_placeholders(protected, mappings) == technical_text


@pytest.mark.asyncio
async def test_indictrans2_persistent_sqlite_cache_hits_across_memory_reset(tmp_path):
    db_file = tmp_path / "indic_cache.sqlite3"
    loader, _, seen_calls = _make_mock_indictrans2_runtime()
    provider = IndicTrans2TranslationProvider(max_batch_size=4, runtime_loader=loader)
    settings = _test_settings(
        TRANSLATION_PROVIDER="indictrans2",
        TRANSLATION_SQLITE_CACHE_PATH=str(db_file),
    )

    service1 = TranslationService(db=None, settings=settings, provider=provider)
    first = await service1.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.schemes"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert first["cache_misses"] == 2
    assert len(seen_calls) == 1
    assert db_file.is_file()

    # Clear process memory caches to simulate server restart; SQLite cache must satisfy 100%
    reset_in_memory_translation_state()
    service2 = TranslationService(db=None, settings=settings, provider=provider)
    second = await service2.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.schemes"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert second["cache_hits"] == 2
    assert second["cache_misses"] == 0
    assert second["translations"]["nav.home"] == "hin_Deva:Home"
    assert len(seen_calls) == 1


@pytest.mark.asyncio
async def test_indictrans2_safe_english_fallback_when_unconfigured(monkeypatch, tmp_path):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    # Force empty home / missing model dir so local cache or token never falsely passes
    monkeypatch.setattr(
        IndicTrans2TranslationProvider,
        "_has_hf_cached_token_or_snapshot",
        lambda self: False,
    )
    provider = IndicTrans2TranslationProvider(model_dir=str(tmp_path / "missing_model"))
    assert provider.is_configured is False
    assert "hf_token_or_local_model_dir" in provider.missing_requirements()

    service = TranslationService(
        db=None,
        settings=_test_settings(TRANSLATION_PROVIDER="indictrans2"),
        provider=provider,
    )
    res = await service.resolve_translations(
        target_lang="mr",
        keys=["nav.home", "nav.schemes"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert res["fallback_used"] is True
    assert res["fallback_reason"] == "provider_unconfigured"
    assert res["translations"]["nav.home"] == "Home"
    assert res["translations"]["nav.schemes"] == "Schemes"

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch(
            "app.api.v1.translate.get_settings",
            return_value=_test_settings(
                TRANSLATION_PROVIDER="indictrans2", HF_TOKEN="secret-hf-token"
            ),
        ):
            client = TestClient(app)
            resp = client.get("/api/v1/translate/languages")
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider"] == "indictrans2"
        assert "secret-hf-token" not in resp.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_batch_sqlite_cache_hit_when_redis_unavailable(monkeypatch, tmp_path):
    from app.cache import cache_service

    sqlite_path = str(tmp_path / "batch_fallback.sqlite3")
    reset_in_memory_translation_state()
    monkeypatch.setattr(cache_service, "get_client", AsyncMock(return_value=None))

    class _FakeProvider:
        name = "indictrans2"
        is_configured = True

        async def translate_batch(self, texts, target_lang, source_lang="en"):
            return [f"{target_lang}:{t}" for t in texts]

    settings = _test_settings(
        TRANSLATION_PROVIDER="indictrans2",
        TRANSLATION_SQLITE_CACHE_PATH=sqlite_path,
    )

    # Warm SQLite cache via first service instance
    service1 = TranslationService(
        db=None,
        settings=settings,
        provider=_FakeProvider(),
    )
    warm = await service1.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.explore_schemes"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert warm["cache_misses"] == 2
    assert warm["translations"]["nav.explore_schemes"] == "hi:Explore Schemes"

    # Simulate cold worker with Redis down: memory cache cleared, provider must NOT be called
    reset_in_memory_translation_state()

    class _FailIfCalledProvider:
        name = "indictrans2"
        is_configured = True

        async def translate_batch(self, texts, target_lang, source_lang="en"):
            raise AssertionError("Provider should not be invoked when SQLite batch cache hits")

    service2 = TranslationService(
        db=None,
        settings=settings,
        provider=_FailIfCalledProvider(),
    )
    cold = await service2.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "nav.explore_schemes"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )
    assert cold["cache_hits"] == 2
    assert cold["cache_misses"] == 0
    assert cold["translations"]["nav.home"] == "hi:Home"
    assert cold["translations"]["nav.explore_schemes"] == "hi:Explore Schemes"


@pytest.mark.asyncio
async def test_llm_free_provider_gemini_primary_groq_fallback_and_placeholders():
    from app.services.translation_service import GeminiGroqTranslationProvider

    seen_hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        body = json.loads(request.content.decode("utf-8"))
        if "generativelanguage.googleapis.com" in request.url.host:
            return httpx.Response(503, json={"error": "overloaded"})
        prompt_text = body["messages"][1]["content"]
        items = json.loads(prompt_text)["items"]
        out = []
        for item in items:
            if "{name}" in item:
                out.append("नमस्ते {name}")
            else:
                out.append(f"HI:{item}")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"translations": out})}}]},
        )

    transport = httpx.MockTransport(handler)
    provider = GeminiGroqTranslationProvider(
        google_api_key="gem-key",
        groq_api_key="groq-key",
        transport=transport,
    )
    assert provider.is_configured is True

    service = TranslationService(
        db=None,
        settings=_test_settings(TRANSLATION_PROVIDER="llm_free"),
        provider=provider,
    )
    res = await service.resolve_translations(
        target_lang="hi",
        keys=["nav.home", "dash.welcome_back"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code=None,
        client_key="127.0.0.1",
    )

    assert res["provider"] == "llm_free"
    assert res["fallback_used"] is False
    assert res["translations"]["nav.home"] == "HI:Home"
    assert "{name}" in res["translations"]["dash.welcome_back"]
    assert "generativelanguage.googleapis.com" in seen_hosts
    assert "api.groq.com" in seen_hosts
