"""Durable PostgreSQL job queue and worker for admin source ingestion."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.auth import UserAccount
from app.models.background_job import BackgroundJob, BackgroundJobAttempt
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.models.scheme_intelligence_run import SchemeIntelligenceRun
from app.models.scheme_source import SchemeIngestionItem, SchemeSource, SchemeSourceResource
from app.models.scheme_source_monitoring import SchemeSourceMonitorState
from app.services.ingestion_service import IngestionError, run_manual_fetch
from app.services.admin_audit_service import AdminAuditService

logger = logging.getLogger(__name__)
LEASE_MINUTES = 30
LEASE_HEARTBEAT_SECONDS = 60


def _sanitize_error(value: str | None) -> str:
    """Avoid persisting URL query strings that may contain signed access tokens."""
    safe = re.sub(r"(https?://[^\s?#]+)\?[^\s#]+", r"\1?[REDACTED]", value or "Job failed")
    return safe[:1500]


def _retryable_ingestion_failure(detail: str | None) -> bool:
    value = (detail or "").lower()
    if re.search(r"http[^\n]{0,40}\b(408|425|429|500|502|503|504)\b", value):
        return True
    return any(token in value for token in (
        "timeout", "timed out", "temporarily", "connection reset", "dns resolution",
        "request failed (connecterror)", "request failed (networkerror)",
        "request failed (readerror)", "request failed (remoteprotocolerror)",
    ))


def job_out(job: BackgroundJob, *, include_attempts: bool = False) -> dict:
    result = {
        "job_id": job.job_id,
        "job_type": job.job_type,
        "status": job.status,
        "payload": job.payload_json,
        "attempt_count": job.attempt_count,
        "max_attempts": job.max_attempts,
        "available_at": job.available_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "result": job.result_json,
        "progress": job.progress_json,
        "retry_parent_job_id": job.retry_parent_job_id,
        "last_error": job.last_error,
        "created_at": job.created_at,
    }
    if include_attempts:
        result["attempts"] = [
            {"attempt_number": a.attempt_number, "status": a.status, "started_at": a.started_at,
             "completed_at": a.completed_at, "error_code": a.error_code, "error_detail": a.error_detail}
            for a in job.attempts
        ]
    return result


async def enqueue_ingestion_job(db: AsyncSession, *, job_type: str, source_id: uuid.UUID, resource_id: uuid.UUID | None,
                                force: bool, requester: UserAccount, idempotency_key: str) -> BackgroundJob:
    payload = {"source_id": str(source_id), "resource_id": str(resource_id) if resource_id else None, "force": force}
    insert_result = await db.execute(
        insert(BackgroundJob)
        .values(job_id=uuid.uuid4(), job_type=job_type, status="QUEUED", payload_json=payload,
                idempotency_key=idempotency_key, requested_by_user_id=requester.user_id,
                attempt_count=0, max_attempts=3)
        .on_conflict_do_nothing(index_elements=[BackgroundJob.idempotency_key])
        .returning(BackgroundJob.job_id)
    )
    job_id = insert_result.scalar_one_or_none()
    if job_id is None:
        job = (await db.execute(select(BackgroundJob).where(BackgroundJob.idempotency_key == idempotency_key))).scalar_one_or_none()
        if job is None or job.requested_by_user_id != requester.user_id:
            raise ValueError("Idempotency key is already in use")
        if job.job_type != job_type or job.payload_json != payload:
            raise ValueError("Idempotency key was previously used for a different request")
        return job
    job = await db.get(BackgroundJob, job_id)
    assert job is not None
    return job


async def _claim_one() -> tuple[uuid.UUID, int] | None:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        stmt = (select(BackgroundJob)
                .where(or_(
                    ((BackgroundJob.status.in_(["QUEUED", "RETRY_WAIT"])) & (BackgroundJob.available_at <= now)),
                    ((BackgroundJob.status.in_(["RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING"])) & (BackgroundJob.lease_until < now)),
                ))
                .order_by(BackgroundJob.available_at, BackgroundJob.created_at)
                .limit(1).with_for_update(skip_locked=True))
        job = (await db.execute(stmt)).scalar_one_or_none()
        if job is None:
            return None
        if job.job_type not in {"SOURCE_FETCH", "RESOURCE_FETCH", "SOURCE_DISCOVERY", "SCHEME_INTELLIGENCE"}:
            job.status = "FAILED"
            job.completed_at = now
            job.last_error = "Unsupported job type"
            job.lease_until = None
            await db.commit()
            return None
        if job.status not in {"QUEUED", "RETRY_WAIT"}:
            old_attempt = (await db.execute(select(BackgroundJobAttempt).where(
                BackgroundJobAttempt.job_id == job.job_id,
                BackgroundJobAttempt.attempt_number == job.attempt_count,
                BackgroundJobAttempt.status == "RUNNING",
            ))).scalar_one_or_none()
            if old_attempt is not None:
                old_attempt.status = "FAILED"
                old_attempt.completed_at = now
                old_attempt.error_code = "LEASE_EXPIRED"
                old_attempt.error_detail = "Worker lease expired before the attempt completed"
            if job.attempt_count >= job.max_attempts:
                job.status = "FAILED"
                job.completed_at = now
                job.lease_until = None
                job.last_error = "Worker lease expired after the final allowed attempt"
                await db.commit()
                return None
        job.attempt_count += 1
        job.status = "RUNNING"
        job.started_at = job.started_at or now
        job.lease_until = now + timedelta(minutes=LEASE_MINUTES)
        attempt = BackgroundJobAttempt(job_id=job.job_id, attempt_number=job.attempt_count, status="RUNNING")
        db.add(attempt)
        await db.commit()
        return job.job_id, job.attempt_count


async def _execute(job_id: uuid.UUID, attempt_number: int) -> None:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        job = (await db.execute(select(BackgroundJob).where(BackgroundJob.job_id == job_id))).scalar_one()
        payload = job.payload_json
        if job.job_type == "SCHEME_INTELLIGENCE":
            run_id = uuid.UUID(payload["run_id"])
            run = await db.get(SchemeIntelligenceRun, run_id)
            if run is None or run.background_job_id != job_id:
                raise ValueError("Scheme intelligence run is missing or mismatched")

            async def progress(status: str, progress_json: dict) -> None:
                async with AsyncSessionLocal() as progress_db:
                    await progress_db.execute(update(BackgroundJob).where(BackgroundJob.job_id == job_id)
                        .values(status=status, progress_json=progress_json,
                                lease_until=datetime.now(timezone.utc) + timedelta(minutes=LEASE_MINUTES)))
                    await progress_db.execute(update(SchemeIntelligenceRun).where(SchemeIntelligenceRun.run_id == run_id)
                        .values(status=status, progress_json=progress_json))
                    await progress_db.commit()

            run.started_at = datetime.now(timezone.utc)
            run.status = "EXTRACTING"
            await db.commit()
            from app.services.scheme_intelligence_pipeline_service import run_scheme_intelligence

            result = await run_scheme_intelligence(db, run_id=run_id, progress=progress)
            job = await db.get(BackgroundJob, job_id)
            attempt = (await db.execute(select(BackgroundJobAttempt).where(
                BackgroundJobAttempt.job_id == job_id, BackgroundJobAttempt.attempt_number == attempt_number
            ))).scalar_one()
            job.status = "SUCCEEDED"
            job.progress_json = {"stage": "review_required", "documents_done": len(result["source_documents"]),
                                 "documents_total": len(result["source_documents"])}
            job.result_json = result
            job.completed_at = datetime.now(timezone.utc)
            job.lease_until = None
            attempt.status = "SUCCEEDED"
            attempt.completed_at = job.completed_at
            await db.commit()
            return

        source_id = uuid.UUID(payload["source_id"])
        source = await db.get(SchemeSource, source_id)
        if source is None or source.status != "ACTIVE":
            raise ValueError("Source is missing or inactive")
        if job.job_type == "SOURCE_DISCOVERY":
            async def progress(status: str, payload_progress: dict) -> None:
                # Deployments that have not yet applied migration 0035 still
                # have VARCHAR(20). Keep the detailed phase in progress_json
                # and use the already-valid RUNNING status until the schema is
                # widened; this prevents a crawl from dying mid-download.
                persisted_status = status if len(status) <= 20 else "RUNNING"
                async with AsyncSessionLocal() as progress_db:
                    await progress_db.execute(
                        update(BackgroundJob)
                        .where(BackgroundJob.job_id == job_id, BackgroundJob.status != "FAILED")
                        .values(status=persisted_status, progress_json=payload_progress,
                                lease_until=datetime.now(timezone.utc) + timedelta(minutes=LEASE_MINUTES))
                    )
                    await progress_db.commit()

            monitoring = bool(payload.get("monitoring"))
            prior_documents = None
            if monitoring:
                from app.services.source_monitoring_service import previous_source_documents
                state = await db.get(SchemeSourceMonitorState, source.source_id, with_for_update=True)
                if state is None:
                    state = SchemeSourceMonitorState(source_id=source.source_id)
                    db.add(state)
                state.last_status = "RUNNING"
                state.last_job_id = job_id
                prior_documents = await previous_source_documents(db, source.source_id)
                await db.commit()
            await progress("CRAWLING", {"stage": "crawling", "pages_done": 0})
            from app.services.scheme_source_discovery_service import discover_source

            result = await discover_source(
                db,
                source=source,
                job_id=job_id,
                max_depth=int(payload.get("max_depth", source.crawl_max_depth or 2)),
                max_pages=int(payload.get("max_pages", source.crawl_page_limit or 30)),
                progress=progress,
            )
            await progress("IDENTIFYING_SCHEMES", {
                "stage": "queueing_extraction_reviews",
                "candidates_found": result["candidates_discovered"],
                "documents_completed": result["documents_snapshotted"],
            })
            from app.services.scheme_intelligence_queue_service import queue_candidate_intelligence

            extraction_runs = []
            for candidate_id in result.get("candidate_ids", []):
                candidate = await db.get(SchemeDiscoveryCandidate, uuid.UUID(candidate_id))
                if candidate is None or candidate.processing_status != "READY_FOR_EXTRACTION" or candidate.review_status == "EXCLUDED":
                    continue
                try:
                    run, _extraction_job, reused = await queue_candidate_intelligence(
                        db, candidate, requester_user_id=job.requested_by_user_id,
                    )
                except ValueError:
                    continue
                extraction_runs.append({"candidate_id": candidate_id, "run_id": str(run.run_id), "reused": reused})
                if not reused:
                    actor = await db.get(UserAccount, job.requested_by_user_id) if job.requested_by_user_id else None
                    await AdminAuditService(db).record(
                        actor=actor,
                        action="SCHEME_INTELLIGENCE_QUEUED",
                        entity_type="SCHEME_DISCOVERY_CANDIDATE",
                        entity_id=candidate.candidate_id,
                        after={"job_id": str(run.background_job_id), "run_id": str(run.run_id),
                               "trigger": "SOURCE_DISCOVERY"},
                    )
            result["extraction_runs_queued"] = len(extraction_runs)
            result["extraction_runs"] = extraction_runs
            if monitoring and prior_documents is not None:
                from app.services.source_monitoring_service import finish_source_monitoring
                await finish_source_monitoring(db, source, job_id, prior_documents, result)
            job = await db.get(BackgroundJob, job_id)
            attempt = (await db.execute(select(BackgroundJobAttempt).where(
                BackgroundJobAttempt.job_id == job_id, BackgroundJobAttempt.attempt_number == attempt_number
            ))).scalar_one()
            job.status = "SUCCEEDED"
            job.progress_json = {"stage": "completed", "pages_done": result["pages_crawled"],
                                 "candidates_found": result["candidates_discovered"],
                                 "documents_completed": result["documents_snapshotted"],
                                 "documents_failed": result["documents_failed"],
                                 "extraction_runs_queued": result["extraction_runs_queued"]}
            job.result_json = result
            job.last_error = None
            job.completed_at = datetime.now(timezone.utc)
            job.lease_until = None
            attempt.status = "SUCCEEDED"
            attempt.completed_at = job.completed_at
            await db.commit()
            return

        resource_id = payload.get("resource_id")
        resources = None
        if job.job_type == "RESOURCE_FETCH" and not resource_id:
            raise ValueError("Resource fetch job is missing its resource ID")
        if job.job_type == "SOURCE_FETCH" and resource_id:
            raise ValueError("Source fetch job cannot be scoped to one resource")
        if resource_id:
            resource = await db.get(SchemeSourceResource, uuid.UUID(resource_id))
            if resource is None or resource.source_id != source_id or resource.status != "ACTIVE":
                raise ValueError("Resource is missing, inactive, or belongs to another source")
            resources = [resource]
        allowed_hosts = set(source.allowed_domains or []) or None
        run = await run_manual_fetch(db, source, resources=resources, force=bool(payload.get("force", False)), allowed_hosts=allowed_hosts)
        result = {"ingestion_run_id": str(run.ingestion_run_id), "status": run.status,
                  "records_discovered": run.records_discovered, "records_created": run.records_created,
                  "records_failed": run.records_failed, "error_summary": run.error_summary}
        success = run.status == "COMPLETED"
        if resource_id and success:
            items = (await db.execute(select(SchemeIngestionItem).where(
                SchemeIngestionItem.ingestion_run_id == run.ingestion_run_id,
                SchemeIngestionItem.resource_id == uuid.UUID(resource_id),
            ))).scalars().all()
            snapshot_id = next((item.source_document_id for item in items if item.source_document_id), None)
            if snapshot_id:
                docs = (await db.execute(select(SchemeDiscoveryDocument).where(
                    SchemeDiscoveryDocument.resource_id == uuid.UUID(resource_id)
                ))).scalars().all()
                for discovered_doc in docs:
                    discovered_doc.source_document_id = snapshot_id
                    discovered_doc.status = "DOWNLOADED"
                    discovered_doc.error_detail = None
        await db.flush()
        job = await db.get(BackgroundJob, job_id)
        attempt = (await db.execute(select(BackgroundJobAttempt).where(
            BackgroundJobAttempt.job_id == job_id, BackgroundJobAttempt.attempt_number == attempt_number
        ))).scalar_one()
        attempt.status = "SUCCEEDED" if success else "FAILED"
        attempt.completed_at = now
        if success:
            job.status = "SUCCEEDED"
            job.result_json = result
            job.last_error = None
            job.completed_at = now
        else:
            detail = result.get("error_summary") or "Ingestion run failed"
            await _mark_failure(job, attempt, detail, retryable=_retryable_ingestion_failure(detail), now=now)
        job.lease_until = None
        await db.commit()


async def _mark_failure(job: BackgroundJob, attempt: BackgroundJobAttempt, detail: str,
                        *, retryable: bool, now: datetime) -> None:
    clean = _sanitize_error(detail)
    attempt.status = "FAILED"
    attempt.completed_at = now
    attempt.error_code = "INGESTION_FAILED" if retryable else "VALIDATION_FAILED"
    attempt.error_detail = clean
    job.last_error = clean
    job.lease_until = None
    if retryable and job.attempt_count < job.max_attempts:
        job.status = "RETRY_WAIT"
        job.available_at = now + timedelta(seconds=min(300, 15 * (2 ** (job.attempt_count - 1))))
    else:
        job.status = "FAILED"
        job.completed_at = now


async def _record_exception(job_id: uuid.UUID, attempt_number: int, exc: Exception) -> None:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        job = await db.get(BackgroundJob, job_id)
        attempt = (await db.execute(select(BackgroundJobAttempt).where(
            BackgroundJobAttempt.job_id == job_id, BackgroundJobAttempt.attempt_number == attempt_number
        ))).scalar_one_or_none()
        if job is None or attempt is None:
            return
        retryable = not isinstance(exc, (ValueError, PermissionError))
        if isinstance(exc, IngestionError):
            retryable = exc.http_status is None or _retryable_ingestion_failure(str(exc))
        await _mark_failure(job, attempt, str(exc), retryable=retryable, now=now)
        if job.job_type == "SCHEME_INTELLIGENCE":
            try:
                run_id = uuid.UUID(job.payload_json.get("run_id", ""))
                run = await db.get(SchemeIntelligenceRun, run_id)
                if run is not None:
                    run.status = "FAILED" if job.status == "FAILED" else "EXTRACTING"
                    run.error_detail = _sanitize_error(str(exc))
                    run.completed_at = now if job.status == "FAILED" else None
            except (ValueError, TypeError):
                logger.exception("Could not associate failed intelligence job %s with its run", job_id)
        if job.job_type == "SOURCE_DISCOVERY" and job.payload_json.get("monitoring"):
            state = await db.get(SchemeSourceMonitorState, uuid.UUID(job.payload_json["source_id"]), with_for_update=True)
            if state is not None and job.status == "FAILED":
                state.last_status = "FAILED"
                state.consecutive_failures += 1
                state.next_check_at = now + timedelta(hours=min(24, 2 ** min(state.consecutive_failures, 5)))
        await db.commit()


async def run_worker(stop_event: asyncio.Event) -> None:
    """Poll the durable queue; row locks/leases allow multiple API instances safely."""
    logger.info("Background ingestion worker started")
    while not stop_event.is_set():
        try:
            claimed = await _claim_one()
            if claimed is None:
                await asyncio.wait_for(stop_event.wait(), timeout=max(0.25, get_settings().BACKGROUND_JOB_POLL_SECONDS))
                continue
            job_id, attempt_number = claimed
            heartbeat = asyncio.create_task(_heartbeat(job_id), name=f"job-heartbeat-{job_id}")
            try:
                await _execute(job_id, attempt_number)
            except asyncio.CancelledError:
                await _record_interruption(job_id, attempt_number)
                raise
            except Exception as exc:
                # Provider errors can include request URLs with credentials. Persist a
                # sanitized summary and keep the traceback out of application logs.
                logger.error("Background ingestion job %s failed (%s): %s", job_id,
                             type(exc).__name__, _sanitize_error(str(exc)))
                await _record_exception(job_id, attempt_number, exc)
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background job polling failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=max(0.25, get_settings().BACKGROUND_JOB_POLL_SECONDS))
            except asyncio.TimeoutError:
                pass
    logger.info("Background ingestion worker stopped")


async def _record_interruption(job_id: uuid.UUID, attempt_number: int) -> None:
    """Release an interrupted lease promptly and preserve the interrupted attempt."""
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        job = await db.get(BackgroundJob, job_id)
        attempt = (await db.execute(select(BackgroundJobAttempt).where(
            BackgroundJobAttempt.job_id == job_id,
            BackgroundJobAttempt.attempt_number == attempt_number,
            BackgroundJobAttempt.status == "RUNNING",
        ))).scalar_one_or_none()
        if job is None or attempt is None:
            return
        message = "Worker was interrupted; job can be reclaimed safely"
        attempt.status = "FAILED"
        attempt.completed_at = now
        attempt.error_code = "WORKER_INTERRUPTED"
        attempt.error_detail = message
        job.last_error = message
        job.lease_until = None
        if job.attempt_count < job.max_attempts:
            job.status = "RETRY_WAIT"
            job.available_at = now + timedelta(seconds=5)
        else:
            job.status = "FAILED"
            job.completed_at = now
        if job.job_type == "SCHEME_INTELLIGENCE":
            try:
                run_id = uuid.UUID(job.payload_json.get("run_id", ""))
                run = await db.get(SchemeIntelligenceRun, run_id)
                if run is not None:
                    run.status = "EXTRACTING" if job.status == "RETRY_WAIT" else "FAILED"
                    run.error_detail = message
                    run.completed_at = now if job.status == "FAILED" else None
            except (ValueError, TypeError):
                logger.exception("Could not associate interrupted intelligence job %s with its run", job_id)
        if job.job_type == "SOURCE_DISCOVERY" and job.payload_json.get("monitoring"):
            state = await db.get(SchemeSourceMonitorState, uuid.UUID(job.payload_json["source_id"]), with_for_update=True)
            if state is not None:
                state.last_status = "FAILED" if job.status == "FAILED" else "QUEUED"
                if job.status == "FAILED":
                    state.consecutive_failures += 1
                    state.next_check_at = now + timedelta(hours=min(24, 2 ** min(state.consecutive_failures, 5)))
        await db.commit()


async def _heartbeat(job_id: uuid.UUID) -> None:
    """Extend the lease while an ingestion run is legitimately in progress."""
    while True:
        await asyncio.sleep(LEASE_HEARTBEAT_SECONDS)
        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(BackgroundJob)
                    .where(BackgroundJob.job_id == job_id, BackgroundJob.status.in_(
                        ["RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING"]
                    ))
                    .values(lease_until=datetime.now(timezone.utc) + timedelta(minutes=LEASE_MINUTES))
                )
                await db.commit()
        except Exception:
            logger.exception("Could not renew background job lease %s", job_id)
