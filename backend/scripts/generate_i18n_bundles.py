"""
Offline/build-time generator for VidyaSetu lazy frontend i18n JSON bundles
and pre-warmed backend SQLite translation cache.

Generates:
  frontend/src/i18n/locales/<lang>.json
    - ui:      { ui_key: translated_string } covering SERVER_UI_CATALOG
    - strings: { english_string: translated_string } covering ACTIVE schemes & forms

Uses GeminiGroqTranslationProvider (GOOGLE_API_KEY -> GROQ_API_KEY) and
reuses existing locale JSON files + .cache/indictrans2_cache.sqlite3 so only
new or missing strings ever call an API.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import pathlib
import sys
import time
from typing import Any, Dict, List, Set

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.repositories.form_repository import FormRepository  # noqa: E402
from app.repositories.scheme_repository import SchemeRepository  # noqa: E402
from app.schemas.form import FormDetail  # noqa: E402
from app.schemas.scheme import SchemeDetailResponse  # noqa: E402
from app.services.form_service import FormService  # noqa: E402
from app.services.translation_catalog import (  # noqa: E402
    LANGUAGE_METADATA_BY_CODE,
    SERVER_UI_CATALOG,
    SUPPORTED_LANGUAGES,
    collect_strings_from_form_extract,
    collect_strings_from_scheme_extract,
    extract_form_translatable_fields,
    extract_scheme_translatable_fields,
)
from app.services.translation_service import (  # noqa: E402
    GeminiGroqTranslationProvider,
    _UI_TRANSLATION_OVERRIDES,
    _cache_key,
    _sqlite_cache_get_many,
    _sqlite_cache_set_many,
)

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger("generate_i18n_bundles")

LOCALES_DIR = REPO_ROOT / "frontend" / "src" / "i18n" / "locales"
DEFAULT_TARGET_LANGS = [lang["code"] for lang in SUPPORTED_LANGUAGES if lang["code"] != "en"]


def _collect_seed_dynamic_strings() -> List[str]:
    seed_dir = BACKEND_DIR / "seed_data"
    out: List[str] = []

    for filename in ("schemes.json", "schemes_extended.json"):
        path = seed_dir / filename
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("schemes", raw.get("items", [])) if isinstance(raw, dict) else raw
        for s_idx, scheme in enumerate(items or []):
            s_copy = dict(scheme)
            for gi, grp in enumerate(s_copy.get("rule_groups") or []):
                grp.setdefault("group_id", f"seed_g_{s_idx}_{gi}")
                for ri, rule in enumerate(grp.get("rules") or []):
                    rule.setdefault("rule_id", f"seed_r_{s_idx}_{gi}_{ri}")
            for di, doc in enumerate(s_copy.get("documents") or []):
                doc.setdefault("document_id", f"seed_d_{s_idx}_{di}")
            ext = extract_scheme_translatable_fields(s_copy)
            collect_strings_from_scheme_extract(ext, out)

    forms_path = seed_dir / "forms.json"
    if forms_path.is_file():
        raw_forms = json.loads(forms_path.read_text(encoding="utf-8"))
        forms_list = (
            raw_forms.get("forms", [raw_forms]) if isinstance(raw_forms, dict) else raw_forms
        )
        for f_idx, form in enumerate(forms_list or []):
            f_copy = dict(form)
            for si, sec in enumerate(f_copy.get("sections") or []):
                sec.setdefault("section_id", f"seed_s_{f_idx}_{si}")
                for qi, q in enumerate(sec.get("questions") or []):
                    q.setdefault("question_id", f"seed_q_{f_idx}_{si}_{qi}")
                    for oi, opt in enumerate(q.get("options") or []):
                        opt.setdefault("option_id", f"seed_o_{f_idx}_{si}_{qi}_{oi}")
            ext = extract_form_translatable_fields(f_copy)
            collect_strings_from_form_extract(ext, out)

    return out


async def _collect_live_db_dynamic_strings() -> List[str]:
    out: List[str] = []
    try:
        async with AsyncSessionLocal() as db:
            scheme_repo = SchemeRepository(db)
            active_schemes = await scheme_repo.get_all_active()
            for scheme in active_schemes:
                serialized = SchemeDetailResponse.model_validate(scheme).model_dump(mode="json")
                ext = extract_scheme_translatable_fields(serialized)
                collect_strings_from_scheme_extract(ext, out)

            form_repo = FormRepository(db)
            form_obj = await form_repo.get_active_by_code("GENERAL_CITIZEN_PROFILE")
            if form_obj is not None:
                if isinstance(form_obj, dict):
                    serialized_form = form_obj
                elif isinstance(form_obj, FormDetail):
                    serialized_form = form_obj.model_dump(mode="json")
                else:
                    serialized_form = FormService._form_detail(form_obj).model_dump(mode="json")
                ext_form = extract_form_translatable_fields(serialized_form)
                collect_strings_from_form_extract(ext_form, out)
        logger.info("Collected %d dynamic strings from live DB", len(out))
    except Exception as exc:
        logger.warning("Live DB fetch skipped (using seed_data only): %s", exc)
    return out


def _dedupe_preserve(items: List[str]) -> List[str]:
    seen: Set[str] = set()
    res: List[str] = []
    for item in items:
        if isinstance(item, str) and item and item not in seen:
            seen.add(item)
            res.append(item)
    return res


def _resolve_sqlite_path(settings_path: str) -> str:
    if not settings_path:
        return ""
    p = pathlib.Path(settings_path)
    if not p.is_absolute():
        p = BACKEND_DIR / p
    return str(p)


async def generate_for_language(
    lang: str,
    ui_catalog: Dict[str, str],
    dynamic_strings: List[str],
    provider: GeminiGroqTranslationProvider,
    sqlite_path: str,
    chunk_size: int = 45,
) -> Dict[str, Any]:
    LOCALES_DIR.mkdir(parents=True, exist_ok=True)
    out_file = LOCALES_DIR / f"{lang}.json"

    # Reuse existing JSON bundle + SQLite cache to avoid redundant LLM calls
    existing_lookup: Dict[str, str] = {}
    if out_file.is_file():
        try:
            prev = json.loads(out_file.read_text(encoding="utf-8"))
            for k, en_val in ui_catalog.items():
                prev_ui = (prev.get("ui") or {}).get(k)
                if isinstance(prev_ui, str) and prev_ui and (prev_ui != en_val or en_val == "VidyaSetu"):
                    existing_lookup[en_val] = prev_ui
            for src, dst in (prev.get("strings") or {}).items():
                if isinstance(dst, str) and dst and dst != src:
                    existing_lookup[src] = dst
        except Exception as exc:
            logger.warning("[%s] Could not read previous bundle: %s", lang, exc)

    all_unique = _dedupe_preserve(list(ui_catalog.values()) + dynamic_strings)

    if sqlite_path:
        key_map = {_cache_key(provider.name, lang, src): src for src in all_unique}
        disk_hits = _sqlite_cache_get_many(sqlite_path, list(key_map.keys()))
        for ck, dst in disk_hits.items():
            src = key_map.get(ck)
            if src and dst and src not in existing_lookup:
                existing_lookup[src] = dst

    # Preserve brand string identically
    existing_lookup.setdefault("VidyaSetu", "VidyaSetu")

    missing = [src for src in all_unique if src not in existing_lookup]
    logger.info(
        "[%s] %d total unique strings (%d cached, %d to translate)",
        lang,
        len(all_unique),
        len(all_unique) - len(missing),
        len(missing),
    )

    for start in range(0, len(missing), chunk_size):
        batch = missing[start : start + chunk_size]
        translated = None
        last_exc: Exception | None = None
        backoff_schedule = (10.0, 22.0, 38.0, 60.0)
        for attempt in range(5):
            try:
                translated = await provider.translate_batch(batch, target_lang=lang, source_lang="en")
                break
            except Exception as exc:
                last_exc = exc
                wait_s = backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
                logger.warning(
                    "[%s] chunk retry %d (sleeping %.0fs) after error: %s",
                    lang,
                    attempt + 1,
                    wait_s,
                    exc,
                )
                await asyncio.sleep(wait_s)
        if translated is None:
            raise RuntimeError(f"[{lang}] failed batch starting at {start}: {last_exc}")
        pairs = list(zip(batch, translated))
        for src, dst in pairs:
            existing_lookup[src] = dst
        if sqlite_path:
            rows = [
                (_cache_key(provider.name, lang, src), lang, src, dst)
                for src, dst in pairs
            ]
            _sqlite_cache_set_many(sqlite_path, rows)
        logger.info(
            "[%s] translated %d / %d",
            lang,
            min(start + len(batch), len(missing)),
            len(missing),
        )
        await asyncio.sleep(1.0)

    ui_out: Dict[str, str] = {}
    for key, src in ui_catalog.items():
        if (lang, key) in _UI_TRANSLATION_OVERRIDES:
            ui_out[key] = _UI_TRANSLATION_OVERRIDES[(lang, key)]
        else:
            ui_out[key] = existing_lookup.get(src, src)

    strings_out: Dict[str, str] = {
        src: existing_lookup[src]
        for src in dynamic_strings
        if src in existing_lookup and existing_lookup[src]
    }

    payload = {
        "lang": lang,
        "dir": LANGUAGE_METADATA_BY_CODE[lang]["dir"],
        "ui": ui_out,
        "strings": strings_out,
    }
    # Compact minified JSON for smallest CDN transfer & fastest parse
    out_file.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    logger.info("[%s] wrote %s (%d bytes)", lang, out_file.name, out_file.stat().st_size)
    return payload


async def main() -> None:
    parser = argparse.ArgumentParser(description="Generate VidyaSetu static lazy i18n JSON bundles.")
    parser.add_argument(
        "--langs",
        default=",".join(DEFAULT_TARGET_LANGS),
        help="Comma-separated language codes (default: all 12 non-English languages).",
    )
    parser.add_argument("--chunk-size", type=int, default=60, help="Strings per LLM API call.")
    parser.add_argument("--concurrency", type=int, default=1, help="Parallel languages.")
    parser.add_argument(
        "--gemini-model",
        default="gemini-3-flash-preview",
        help="Primary Gemini model for offline bundle generation.",
    )
    args = parser.parse_args()

    target_langs = [c.strip() for c in args.langs.split(",") if c.strip() and c.strip() != "en"]
    settings = get_settings()
    provider = GeminiGroqTranslationProvider(
        google_api_key=settings.GOOGLE_API_KEY,
        groq_api_key=settings.GROQ_API_KEY,
        gemini_model=args.gemini_model,
        groq_model=settings.GROQ_MODEL,
        timeout_seconds=22.0,
        max_items_per_call=args.chunk_size,
    )
    if not provider.is_configured:
        raise SystemExit("ERROR: Set GOOGLE_API_KEY or GROQ_API_KEY in backend/.env first.")

    seed_dyn = _collect_seed_dynamic_strings()
    live_dyn = await _collect_live_db_dynamic_strings()
    dynamic_unique = _dedupe_preserve(live_dyn + seed_dyn)

    sqlite_path = _resolve_sqlite_path(settings.TRANSLATION_SQLITE_CACHE_PATH)
    t0 = time.monotonic()
    sem = asyncio.Semaphore(max(1, args.concurrency))

    async def _run_lang(lang_code: str) -> None:
        async with sem:
            await generate_for_language(
                lang=lang_code,
                ui_catalog=SERVER_UI_CATALOG,
                dynamic_strings=dynamic_unique,
                provider=provider,
                sqlite_path=sqlite_path,
                chunk_size=args.chunk_size,
            )

    await asyncio.gather(*(_run_lang(code) for code in target_langs))
    logger.info("Finished %d language bundles in %.1fs", len(target_langs), time.monotonic() - t0)


if __name__ == "__main__":
    asyncio.run(main())
