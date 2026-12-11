"""Queue existing scheme intelligence runs for reviewable discoveries."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.background_job import BackgroundJob
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.models.scheme_intelligence_run import SchemeIntelligenceRun


async def queue_candidate_intelligence(
    db: AsyncSession,
    candidate: SchemeDiscoveryCandidate,
    *,
    requester_user_id: uuid.UUID | None,
    provider: str | None = None,
    force: bool = False,
) -> tuple[SchemeIntelligenceRun, BackgroundJob, bool]:
    """Reuse the governed extraction path and avoid duplicate runs per snapshot set."""
    if candidate.review_status == "EXCLUDED":
        raise ValueError("Excluded discoveries cannot be extracted")

    snapshot_ids = (await db.execute(select(SchemeDiscoveryDocument.source_document_id).where(
        SchemeDiscoveryDocument.candidate_id == candidate.candidate_id,
        SchemeDiscoveryDocument.status == "DOWNLOADED",
        SchemeDiscoveryDocument.source_document_id.is_not(None),
    ))).scalars().all()
    if not snapshot_ids:
        raise ValueError("No downloaded snapshots are available")

    current_snapshot_ids = sorted(str(item) for item in snapshot_ids)
    recent_runs = (await db.execute(select(SchemeIntelligenceRun).where(
        SchemeIntelligenceRun.discovery_candidate_id == candidate.candidate_id,
    ).order_by(SchemeIntelligenceRun.created_at.desc()).limit(10))).scalars().all()
    for prior_run in recent_runs:
        if prior_run.status in {"QUEUED", "EXTRACTING", "VALIDATING"}:
            prior_job = await db.get(BackgroundJob, prior_run.background_job_id)
            if prior_job is not None:
                return prior_run, prior_job, True
        prior_snapshot_ids = sorted(
            item.get("source_document_id", "")
            for item in (prior_run.result_json or {}).get("source_documents", [])
        )
        if (
            not force
            and prior_run.status == "REVIEW_REQUIRED"
            and prior_run.schema_version == "scheme-intelligence-v1"
            and prior_snapshot_ids == current_snapshot_ids
        ):
            prior_job = await db.get(BackgroundJob, prior_run.background_job_id)
            if prior_job is not None:
                return prior_run, prior_job, True

    job_id, run_id = uuid.uuid4(), uuid.uuid4()
    job = BackgroundJob(
        job_id=job_id,
        job_type="SCHEME_INTELLIGENCE",
        status="QUEUED",
        payload_json={"run_id": str(run_id)},
        idempotency_key=f"scheme-intelligence:{candidate.candidate_id}:{uuid.uuid4()}",
        requested_by_user_id=requester_user_id,
        attempt_count=0,
        max_attempts=3,
        progress_json={"stage": "queued", "documents_total": len(snapshot_ids)},
    )
    db.add(job)
    await db.flush()
    run = SchemeIntelligenceRun(
        run_id=run_id,
        discovery_candidate_id=candidate.candidate_id,
        background_job_id=job_id,
        requested_by_user_id=requester_user_id,
        status="QUEUED",
        provider_preference=provider,
        progress_json={"stage": "queued", "documents_total": len(snapshot_ids)},
    )
    db.add(run)
    await db.flush()
    return run, job, False
