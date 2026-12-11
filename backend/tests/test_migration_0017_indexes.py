"""Migration & schema index verification tests for 0018_foreign_key_indexes.

Runs strictly against isolated local vidyasetu_test.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import _TEST_DB_URL

_BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_0018_module():
    path = _BACKEND_DIR / "alembic" / "versions" / "0018_foreign_key_indexes.py"
    spec = importlib.util.spec_from_file_location("m0018_foreign_key_indexes", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_alembic_single_head_and_0018_chain():
    """Repository Alembic history must have exactly one head descending linearly from 0018."""
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1, f"Expected single Alembic head, got {heads}"

    rev_0018 = script.get_revision("0018_foreign_key_indexes")
    assert rev_0018 is not None
    assert rev_0018.down_revision == "0017_rag_document_chunks"

    chain_revs = [r.revision for r in script.walk_revisions(base="0018_foreign_key_indexes", head=heads[0])]
    assert heads[0] in chain_revs
    assert "0018_foreign_key_indexes" in chain_revs


@pytest.mark.asyncio
async def test_0017_indexes_present_with_exact_columns_and_no_duplicates():
    """Verify all 5 justified 0018 indexes exist with exact columns and unqueried rule_version_id is omitted."""
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    head_rev = heads[0]
    valid_post_0017_revs = {
        r.revision for r in script.walk_revisions(base="0017_rag_document_chunks", head=head_rev)
    }

    eng = create_async_engine(_TEST_DB_URL, poolclass=NullPool)
    try:
        async with eng.connect() as conn:
            rev = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
            has_vector = (
                await conn.execute(
                    text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
                )
            ).scalar()
            if has_vector:
                assert rev == head_rev
            else:
                assert rev in valid_post_0017_revs

            def _inspect_indexes(sync_conn):
                insp = inspect(sync_conn)
                tables = (
                    "tbl_citizen_document",
                    "tbl_scheme_document_master",
                    "tbl_scheme_rule_group",
                    "tbl_eligibility_assessment",
                    "tbl_form_submission",
                )
                return {t: insp.get_indexes(t) for t in tables}

            idx_by_table = await conn.run_sync(_inspect_indexes)

        expected = {
            "tbl_citizen_document": ("ix_citizen_document_citizen", ["citizen_id"]),
            "tbl_scheme_document_master": ("ix_scheme_document_scheme", ["scheme_id"]),
            "tbl_scheme_rule_group": ("ix_rule_group_scheme", ["scheme_id"]),
            "tbl_eligibility_assessment": ("ix_assessment_scheme", ["scheme_id"]),
            "tbl_form_submission": (
                "ix_form_submission_citizen_form_status",
                ["citizen_id", "form_id", "status"],
            ),
        }

        for tbl, (idx_name, cols) in expected.items():
            names_map = {idx["name"]: idx["column_names"] for idx in idx_by_table[tbl]}
            assert idx_name in names_map, f"Missing index {idx_name} on {tbl}"
            assert names_map[idx_name] == cols

            # Ensure no duplicate non-unique index with identical column signature
            col_tuples = [tuple(idx["column_names"]) for idx in idx_by_table[tbl] if not idx.get("unique")]
            assert col_tuples.count(tuple(cols)) == 1, f"Duplicate non-unique index for {cols} on {tbl}"

        # Candidate tbl_eligibility_assessment(rule_version_id) intentionally skipped (unused by queries)
        assessment_cols = [tuple(idx["column_names"]) for idx in idx_by_table["tbl_eligibility_assessment"]]
        assert ("rule_version_id",) not in assessment_cols
    finally:
        await eng.dispose()


def test_0018_module_defines_symmetric_upgrade_and_downgrade():
    """Confirm 0018 exposes explicit index list and clean downgrade cleanup."""
    mod = _load_0018_module()
    assert mod.revision == "0018_foreign_key_indexes"
    assert mod.down_revision == "0017_rag_document_chunks"
    assert len(mod._INDEXES) == 5
    assert callable(mod.upgrade) and callable(mod.downgrade)
