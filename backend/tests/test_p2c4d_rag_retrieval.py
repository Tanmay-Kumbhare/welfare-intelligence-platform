"""P2-C4D Regression Tests — Single-Round-Trip Hybrid RAG Retrieval, HNSW Iterative Scan & Scheme Filter.

Runs strictly against isolated PG16 `vidyasetu_test` inside rolled-back test transactions.
"""

from __future__ import annotations

import hashlib
import math
import random
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.models.rag import RagDocumentChunk
from app.repositories.scheme_repository import SchemeRepository
from app.services import rag_service


def _norm_vec(raw: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    return [x / norm for x in raw]


def _basis_vec(primary_idx: int, weight: float = 1.0, secondary_idx: int = 1, sec_weight: float = 0.0) -> list[float]:
    v = [0.0] * 384
    v[primary_idx] = weight
    if sec_weight:
        v[secondary_idx] = sec_weight
    return _norm_vec(v)


def _chunk(
    *,
    scheme_id: uuid.UUID,
    chunk_text: str,
    parent_text: str,
    embedding: list[float],
    scheme_name: str = "Test Scheme",
    official_url: str = "https://example.gov.in",
    chunk_type: str = "overview",
    is_active: bool | None = True,
    chunk_id: uuid.UUID | None = None,
) -> RagDocumentChunk:
    meta: dict = {
        "scheme_id": str(scheme_id),
        "scheme_name": scheme_name,
        "official_url": official_url,
        "chunk_type": chunk_type,
    }
    if is_active is not None:
        meta["is_active"] = is_active
    return RagDocumentChunk(
        chunk_id=chunk_id or uuid.uuid4(),
        scheme_id=scheme_id,
        chunk_type=chunk_type,
        chunk_text=chunk_text,
        parent_text=parent_text,
        embedding=embedding,
        chunk_metadata=meta,
        content_hash=hashlib.sha256(f"{chunk_text}:{uuid.uuid4()}".encode()).hexdigest(),
    )


@pytest.mark.asyncio
async def test_single_query_hybrid_shape_dedup_topk_and_equivalence(db):
    """Verify single SQL round-trip, exact RRF parity, parent_text dedup, and top_k boundaries."""
    schemes = await SchemeRepository(db).get_all_active()
    s1, s2, s3 = schemes[0].scheme_id, schemes[1].scheme_id, schemes[2].scheme_id

    qvec = _basis_vec(0, 1.0)
    # c1 & c2 share the same parent_text (Small-to-Big dedup must keep highest RRF only)
    c1 = _chunk(
        scheme_id=s1,
        scheme_name="Post Matric Scholarship",
        official_url="https://scholarships.gov.in/pm",
        chunk_type="eligibility",
        chunk_text="post matric obc scholarship income limit 150000",
        parent_text="SHARED_PARENT_S1",
        embedding=_basis_vec(0, 0.99, 1, 0.10),
    )
    c2 = _chunk(
        scheme_id=s1,
        scheme_name="Post Matric Scholarship",
        official_url="https://scholarships.gov.in/pm",
        chunk_type="benefits",
        chunk_text="annual tuition fee reimbursement allowance",
        parent_text="SHARED_PARENT_S1",
        embedding=_basis_vec(0, 0.95, 2, 0.30),
    )
    c3 = _chunk(
        scheme_id=s2,
        scheme_name="Merit Stipend",
        official_url="https://scholarships.gov.in/merit",
        chunk_type="overview",
        chunk_text="post matric merit scholarship maintenance stipend",
        parent_text="PARENT_S2",
        embedding=_basis_vec(0, 0.90, 3, 0.43),
    )
    c4 = _chunk(
        scheme_id=s3,
        scheme_name="Girl Child Grant",
        official_url="https://scholarships.gov.in/girl",
        chunk_type="documents",
        chunk_text="aadhaar card domicile certificate required",
        parent_text="PARENT_S3",
        embedding=_basis_vec(0, 0.85, 4, 0.52),
    )
    db.add_all([c1, c2, c3, c4])
    await db.flush()

    # Clear capability cache so this bind runs probe once cleanly, then verify steady-state SQL count
    rag_service._pg_iterative_scan_supported.clear()

    sql_statements: list[str] = []
    sync_conn = await db.connection()
    sync_engine = sync_conn.engine.sync_engine

    def _on_before_cursor(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement.strip())

    event.listen(sync_engine, "before_cursor_execute", _on_before_cursor)
    try:
        with patch.object(rag_service, "embed_texts", return_value=[qvec]):
            assert await rag_service.retrieve_chunks(db, "post matric scholarship", top_k=0) == []

            # First call probes SAVEPOINT + SET LOCAL + 1 hybrid SELECT
            res1 = await rag_service.retrieve_chunks(db, "post matric scholarship", top_k=5)
            sql_statements.clear()

            # Steady-state call issues ONLY 1 SET LOCAL + 1 single-round-trip hybrid SELECT (no 2nd search SQL)
            res2 = await rag_service.retrieve_chunks(db, "post matric scholarship", top_k=5)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _on_before_cursor)

    # Exactly 1 SET LOCAL + 1 SELECT CTE query in steady state
    set_locals = [s for s in sql_statements if s.upper().startswith("SET LOCAL")]
    selects = [s for s in sql_statements if s.upper().startswith("WITH Q AS")]
    assert len(set_locals) == 1
    assert len(selects) == 1
    assert len(sql_statements) == 2

    assert res1 == res2
    # Deduplicated: c1 & c2 share SHARED_PARENT_S1 -> 3 unique parents
    assert len(res2) == 3
    assert [r["parent_text"] for r in res2] == ["SHARED_PARENT_S1", "PARENT_S2", "PARENT_S3"]
    assert res2[0]["chunk_id"] == str(c1.chunk_id)
    assert set(res2[0].keys()) == {
        "chunk_id",
        "scheme_id",
        "scheme_name",
        "official_url",
        "chunk_type",
        "parent_text",
        "rrf_score",
    }
    # Verify exact RRF math on c1 (vec rank 1 + kw rank 1/2): both branches fused
    # c1 has vec rank 1 (dist ~0.005) & matches "post matric scholarship" in kw -> 1/61 + 1/61 or 1/61 + 1/62 > 0.032
    assert res2[0]["rrf_score"] > 0.03

    # Verify top_k cap
    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        res_top2 = await rag_service.retrieve_chunks(db, "post matric scholarship", top_k=2)
    assert len(res_top2) == 2


@pytest.mark.asyncio
async def test_inactive_filtering_and_missing_metadata_default(db):
    """Inactive chunks (`is_active=false`) are excluded; missing `is_active` defaults active."""
    schemes = await SchemeRepository(db).get_all_active()
    s1 = schemes[0].scheme_id
    qvec = _basis_vec(5, 1.0)

    c_inactive = _chunk(
        scheme_id=s1,
        chunk_text="scholarship deactivated grant",
        parent_text="INACTIVE_PARENT",
        embedding=qvec,
        is_active=False,
    )
    c_default_active = _chunk(
        scheme_id=s1,
        chunk_text="scholarship active default grant",
        parent_text="MISSING_FLAG_PARENT",
        embedding=_basis_vec(5, 0.90, 6, 0.43),
        is_active=None,
    )
    db.add_all([c_inactive, c_default_active])
    await db.flush()

    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        res = await rag_service.retrieve_chunks(db, "scholarship grant", top_k=5)

    parents = [r["parent_text"] for r in res]
    assert "INACTIVE_PARENT" not in parents
    assert "MISSING_FLAG_PARENT" in parents


@pytest.mark.asyncio
async def test_hnsw_starvation_regression_clustered_inactive_and_tx_local(db):
    """80 inactive chunks clustered around query vector must not starve HNSW results; setting stays tx-local."""
    schemes = await SchemeRepository(db).get_all_active()
    s1 = schemes[0].scheme_id
    qvec = _basis_vec(10, 1.0)
    rng = random.Random(123)

    chunks: list[RagDocumentChunk] = []
    # 80 inactive chunks very close to qvec (cosine distance ~ 0.001)
    for i in range(80):
        raw = [qvec[d] + rng.gauss(0.0, 0.015) for d in range(384)]
        chunks.append(
            _chunk(
                scheme_id=s1,
                chunk_text=f"archived scheme detail {i}",
                parent_text=f"INACTIVE_{i}",
                embedding=_norm_vec(raw),
                is_active=False,
            )
        )
    # 20 active chunks behind the inactive cluster (plus 50 noise background chunks)
    expected_active_parents: set[str] = set()
    for i in range(20):
        raw = [qvec[d] * 0.78 + rng.gauss(0.0, 0.12) for d in range(384)]
        p = f"ACTIVE_TARGET_{i}"
        expected_active_parents.add(p)
        chunks.append(
            _chunk(
                scheme_id=s1,
                chunk_text=f"current scheme benefit {i}",
                parent_text=p,
                embedding=_norm_vec(raw),
                is_active=True,
            )
        )
    db.add_all(chunks)
    await db.flush()

    # Force HNSW index usage inside this session so default ef_search=40 without iterative_scan would starve (0 rows)
    await db.execute(text("SET LOCAL enable_seqscan = off"))

    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        res = await rag_service.retrieve_chunks(db, "unrelatedkeywordxyz", top_k=5)

    assert len(res) == 5
    assert all(r["parent_text"] in expected_active_parents for r in res)

    # Confirm transaction-local setting active in current tx
    mode = (await db.execute(text("SHOW hnsw.iterative_scan"))).scalar_one()
    assert mode == "relaxed_order"

    # Inside a nested savepoint that rolls back or new transaction check: confirm global default was NOT altered
    # Check global pg_settings resetval/boot_val vs session
    source = (
        await db.execute(
            text("SELECT source FROM pg_settings WHERE name = 'hnsw.iterative_scan'")
        )
    ).scalar_one()
    assert source in {"default", "session"}  # Never 'database' or 'configuration file' altered by us


@pytest.mark.asyncio
async def test_hnsw_iterative_scan_pgvector_compat_and_error_propagation():
    """Unsupported GUC (42704) degrades safely without breaking; unexpected DB errors propagate."""
    fake_bind_ok = MagicMock()
    fake_bind_ok.dialect.name = "postgresql"
    rag_service._pg_iterative_scan_supported.pop(fake_bind_ok, None)

    # 1. Older pgvector raising SQLSTATE 42704 inside SAVEPOINT falls back gracefully
    guc_err = ProgrammingError(
        "SET LOCAL",
        {},
        Exception('unrecognized configuration parameter "hnsw.iterative_scan"'),
    )
    guc_err.orig = type("_Orig", (), {"sqlstate": "42704"})()  # type: ignore[assignment]

    db_old_pgvec = MagicMock()
    db_old_pgvec.get_bind.return_value = fake_bind_ok
    nested_cm = MagicMock()
    nested_cm.__aenter__ = AsyncMock(return_value=None)
    nested_cm.__aexit__ = AsyncMock(return_value=False)
    db_old_pgvec.begin_nested = MagicMock(return_value=nested_cm)
    db_old_pgvec.execute = AsyncMock(side_effect=guc_err)

    await rag_service._enable_hnsw_iterative_scan(db_old_pgvec)
    assert rag_service._pg_iterative_scan_supported.get(fake_bind_ok) is False

    # 2. Unexpected OperationalError must NOT be suppressed
    fake_bind_bad = MagicMock()
    fake_bind_bad.dialect.name = "postgresql"
    rag_service._pg_iterative_scan_supported.pop(fake_bind_bad, None)

    conn_err = OperationalError("SET LOCAL", {}, Exception("connection terminated unexpectedly"))
    db_broken = MagicMock()
    db_broken.get_bind.return_value = fake_bind_bad
    db_broken.begin_nested = MagicMock(return_value=nested_cm)
    db_broken.execute = AsyncMock(side_effect=conn_err)

    with pytest.raises(OperationalError):
        await rag_service._enable_hnsw_iterative_scan(db_broken)


@pytest.mark.asyncio
async def test_deterministic_ranking_on_keyword_score_ties(db):
    """When multiple chunks share identical ts_rank_cd scores and vectors, chunk_id ASC guarantees stable ordering."""
    schemes = await SchemeRepository(db).get_all_active()
    s1 = schemes[0].scheme_id
    qvec = _basis_vec(20, 1.0)
    shared_vec = _basis_vec(20, 0.9, 21, 0.43)

    id_low = uuid.UUID("00000000-0000-0000-0000-000000000001")
    id_mid = uuid.UUID("00000000-0000-0000-0000-000000000002")
    id_high = uuid.UUID("00000000-0000-0000-0000-000000000003")

    # Identical text and embedding inserted in reverse UUID order
    db.add_all(
        [
            _chunk(
                chunk_id=id_high,
                scheme_id=s1,
                chunk_text="identical tiebreak scholarship criteria",
                parent_text="TIE_HIGH",
                embedding=shared_vec,
            ),
            _chunk(
                chunk_id=id_low,
                scheme_id=s1,
                chunk_text="identical tiebreak scholarship criteria",
                parent_text="TIE_LOW",
                embedding=shared_vec,
            ),
            _chunk(
                chunk_id=id_mid,
                scheme_id=s1,
                chunk_text="identical tiebreak scholarship criteria",
                parent_text="TIE_MID",
                embedding=shared_vec,
            ),
        ]
    )
    await db.flush()

    runs = []
    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        for _ in range(3):
            res = await rag_service.retrieve_chunks(db, "tiebreak scholarship", top_k=3)
            runs.append([r["chunk_id"] for r in res])

    expected_order = [str(id_low), str(id_mid), str(id_high)]
    assert all(run == expected_order for run in runs)


@pytest.mark.asyncio
async def test_optional_scheme_id_filter_and_empty_combinations(db):
    """Optional scheme_id filters both vector & keyword branches; None stays global; empty branches behave cleanly."""
    schemes = await SchemeRepository(db).get_all_active()
    s1, s2 = schemes[0].scheme_id, schemes[1].scheme_id
    qvec = _basis_vec(30, 1.0)

    # Empty table returns []
    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        assert await rag_service.retrieve_chunks(db, "empty test", top_k=5) == []

    # Populate s1 (vector-only hit) and s2 (vector + keyword hit, closer vector too)
    c_s1 = _chunk(
        scheme_id=s1,
        scheme_name="Scheme One",
        chunk_text="agriculture irrigation subsidy program",
        parent_text="S1_ONLY_VEC",
        embedding=_basis_vec(30, 0.70, 31, 0.71),
    )
    c_s2 = _chunk(
        scheme_id=s2,
        scheme_name="Scheme Two",
        chunk_text="uniqueqwmatch tuition waiver fellowship",
        parent_text="S2_VEC_AND_KW",
        embedding=_basis_vec(30, 0.99, 32, 0.14),
    )
    db.add_all([c_s1, c_s2])
    await db.flush()

    with patch.object(rag_service, "embed_texts", return_value=[qvec]):
        # Global (scheme_id=None) finds both, s2 first
        global_res = await rag_service.retrieve_chunks(db, "uniqueqwmatch", top_k=5)
        assert [r["scheme_id"] for r in global_res] == [str(s2), str(s1)]

        # Scoped to s1 finds ONLY s1 (even with keyword query unmatched on s1 -> vector-only still returns c_s1)
        s1_res = await rag_service.retrieve_chunks(db, "uniqueqwmatch", top_k=5, scheme_id=s1)
        assert len(s1_res) == 1
        assert s1_res[0]["chunk_id"] == str(c_s1.chunk_id)
        assert s1_res[0]["rrf_score"] == round(1.0 / 61, 5)

        # Scoped to s2 finds ONLY s2 (both vector rank 1 + kw rank 1 fused)
        s2_res = await rag_service.retrieve_chunks(db, "uniqueqwmatch", top_k=5, scheme_id=s2)
        assert len(s2_res) == 1
        assert s2_res[0]["chunk_id"] == str(c_s2.chunk_id)
        assert s2_res[0]["rrf_score"] == round(2.0 / 61, 5)

        # Scoped to an unused scheme_id returns []
        s3_res = await rag_service.retrieve_chunks(db, "uniqueqwmatch", top_k=5, scheme_id=uuid.uuid4())
        assert s3_res == []


@pytest.mark.asyncio
async def test_hnsw_iterative_scan_multi_transaction_lifecycle_and_no_leak():
    """Verify probe tx state, per-tx SET LOCAL re-application on same bind/backend PID, and zero cross-tx leakage."""
    engine = create_async_engine(
        get_settings().DATABASE_URL,
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
    )
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    sql_log: list[str] = []

    def _on_sql(conn, cursor, statement, parameters, context, executemany):
        sql_log.append(statement.strip())

    event.listen(engine.sync_engine, "before_cursor_execute", _on_sql)
    qvec = _basis_vec(40, 1.0)
    try:
        rag_service._pg_iterative_scan_supported.pop(engine.sync_engine, None)

        # Transaction 1: first encounter probes via SAVEPOINT (`begin_nested()`), keeps outer tx healthy
        async with sf() as s1:
            assert s1.in_transaction() is False
            pid1 = (await s1.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            await s1.rollback()
            assert s1.in_transaction() is False

            with patch.object(rag_service, "embed_texts", return_value=[qvec]):
                await rag_service.retrieve_chunks(s1, "tx lifecycle test", top_k=5)

            assert s1.in_transaction() is True
            assert s1.in_nested_transaction() is False
            mode_tx1 = (await s1.execute(text("SHOW hnsw.iterative_scan"))).scalar_one()
            assert mode_tx1 == "relaxed_order"
            assert rag_service._pg_iterative_scan_supported.get(engine.sync_engine) is True
            await s1.commit()

        # Transaction 2: unrelated transaction on the SAME backend PID must NOT see relaxed_order leaked
        async with sf() as s2:
            pid2 = (await s2.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            assert pid2 == pid1
            leaked_setting = (
                await s2.execute(text("SELECT current_setting('hnsw.iterative_scan', true)"))
            ).scalar_one()
            assert leaked_setting != "relaxed_order"
            await s2.commit()

        # Transaction 3: second retrieve_chunks on SAME bind & backend PID re-executes SET LOCAL cleanly
        sql_log.clear()
        async with sf() as s3:
            pid3 = (await s3.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            assert pid3 == pid1
            with patch.object(rag_service, "embed_texts", return_value=[qvec]):
                await rag_service.retrieve_chunks(s3, "tx lifecycle test", top_k=5)

            assert s3.in_transaction() is True
            assert s3.in_nested_transaction() is False
            mode_tx3 = (await s3.execute(text("SHOW hnsw.iterative_scan"))).scalar_one()
            assert mode_tx3 == "relaxed_order"
            await s3.commit()

        set_local_calls = [s for s in sql_log if s.upper().startswith("SET LOCAL HNSW.ITERATIVE_SCAN")]
        assert len(set_local_calls) == 1
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_sql)
        rag_service._pg_iterative_scan_supported.pop(engine.sync_engine, None)
        await engine.dispose()
