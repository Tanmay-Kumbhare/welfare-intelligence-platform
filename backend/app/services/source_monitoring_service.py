"""Interval scheduler and evidence-preserving source change detection."""
from __future__ import annotations

import asyncio
import difflib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.database import AsyncSessionLocal
from app.models.background_job import BackgroundJob
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.models.scheme_source import SchemeSource, SchemeSourceContent, SchemeSourceDocument
from app.models.scheme_source_monitoring import SchemeSourceChange, SchemeSourceMonitorState

logger = logging.getLogger(__name__)


async def schedule_due_source_checks(stop_event: asyncio.Event, *, poll_seconds: int = 60) -> None:
    """Queue due checks through the existing durable SOURCE_DISCOVERY queue."""
    while not stop_event.is_set():
        try:
            async with AsyncSessionLocal() as db:
                now = datetime.now(timezone.utc)
                sources = (await db.execute(select(SchemeSource).where(SchemeSource.status == "ACTIVE"))).scalars().all()
                for source in sources:
                    state = await db.get(SchemeSourceMonitorState, source.source_id, with_for_update=True)
                    due = state is None or state.next_check_at is None or state.next_check_at <= now
                    if not due:
                        continue
                    active = (await db.execute(select(BackgroundJob.job_id).where(
                        BackgroundJob.job_type == "SOURCE_DISCOVERY",
                        BackgroundJob.status.in_(["QUEUED", "RETRY_WAIT", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES"]),
                        BackgroundJob.payload_json["source_id"].astext == str(source.source_id),
                    ).limit(1))).first()
                    if active:
                        continue
                    if state is None:
                        state = SchemeSourceMonitorState(source_id=source.source_id)
                        db.add(state)
                        await db.flush()
                    bucket = now.strftime("%Y%m%d%H")
                    key = f"source-monitor:{source.source_id}:{bucket}"
                    job_id = uuid.uuid4()
                    inserted = await db.execute(insert(BackgroundJob).values(
                        job_id=job_id, job_type="SOURCE_DISCOVERY", status="QUEUED",
                        payload_json={"source_id": str(source.source_id), "resource_id": None, "force": False,
                                      "max_depth": source.crawl_max_depth, "max_pages": source.crawl_page_limit,
                                      "monitoring": True}, idempotency_key=key,
                        attempt_count=0, max_attempts=3,
                    ).on_conflict_do_nothing(index_elements=[BackgroundJob.idempotency_key]).returning(BackgroundJob.job_id))
                    actual_job_id = inserted.scalar_one_or_none()
                    if actual_job_id is None:
                        actual_job_id = (await db.execute(select(BackgroundJob.job_id).where(
                            BackgroundJob.idempotency_key == key
                        ))).scalar_one()
                    state.last_job_id = actual_job_id
                    state.last_status = "QUEUED"
                await db.commit()
        except Exception:
            logger.exception("Government source scheduler iteration failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=max(5, poll_seconds))
        except asyncio.TimeoutError:
            pass


async def previous_source_documents(db, source_id: uuid.UUID) -> dict[str, SchemeSourceDocument]:
    docs = (await db.execute(select(SchemeSourceDocument).where(SchemeSourceDocument.source_id == source_id)
                             .order_by(SchemeSourceDocument.version.desc(), SchemeSourceDocument.retrieved_at.desc()))).scalars().all()
    latest: dict[str, SchemeSourceDocument] = {}
    for doc in docs:
        identity = str(doc.resource_id or doc.document_url)
        latest.setdefault(identity, doc)
    return latest


async def finish_source_monitoring(db, source: SchemeSource, job_id: uuid.UUID,
                                   previous: dict[str, SchemeSourceDocument], result: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
    current = await previous_source_documents(db, source.source_id)
    state = await db.get(SchemeSourceMonitorState, source.source_id, with_for_update=True)
    if state is None:
        state = SchemeSourceMonitorState(source_id=source.source_id)
        db.add(state)
    state.last_checked_at = now
    state.next_check_at = now + timedelta(hours=source.monitor_interval_hours)
    state.last_status = "COMPLETED"
    state.last_job_id = job_id
    state.consecutive_failures = 0
    for identity, doc in current.items():
        old = previous.get(identity)
        if old is not None and (old.source_document_id == doc.source_document_id or old.content_hash == doc.content_hash):
            continue
        extracted = (await db.execute(select(SchemeSourceContent.raw_content).where(
            SchemeSourceContent.source_document_id == doc.source_document_id,
            SchemeSourceContent.content_type.in_(["EXTRACTED_TEXT", "NORMALIZED", "RAW"]),
        ).order_by(SchemeSourceContent.content_type))).scalars().first() or ""
        old_text = ""
        if old:
            old_text = (await db.execute(select(SchemeSourceContent.raw_content).where(
                SchemeSourceContent.source_document_id == old.source_document_id,
                SchemeSourceContent.content_type.in_(["EXTRACTED_TEXT", "NORMALIZED", "RAW"]),
            ).order_by(SchemeSourceContent.content_type))).scalars().first() or ""
        similarity = difflib.SequenceMatcher(None, old_text[:20000], extracted[:20000], autojunk=False).ratio() if old_text and extracted else 0.0
        candidate = (await db.execute(select(SchemeDiscoveryCandidate).join(
            SchemeDiscoveryDocument, SchemeDiscoveryDocument.candidate_id == SchemeDiscoveryCandidate.candidate_id
        ).where(SchemeDiscoveryCandidate.source_id == source.source_id,
                SchemeDiscoveryDocument.source_document_id == doc.source_document_id)
          .order_by(SchemeDiscoveryCandidate.updated_at.desc()).limit(1))).scalar_one_or_none()
        db.add(SchemeSourceChange(
            source_id=source.source_id, resource_id=doc.resource_id,
            previous_document_id=old.source_document_id if old else None,
            current_document_id=doc.source_document_id,
            candidate_id=candidate.candidate_id if candidate else None,
            change_type="UPDATED_DOCUMENT" if old else "NEW_DOCUMENT",
            materiality="NON_MATERIAL" if old and similarity >= 0.985 else "POTENTIAL",
            summary=("A new official source document was discovered." if old is None else
                     "A source document changed; review the compared snapshots before proposing an update."),
            comparison_json={"old_hash": old.content_hash if old else None, "new_hash": doc.content_hash,
                             "old_version": old.version if old else None, "new_version": doc.version,
                             "text_similarity": round(similarity, 4), "old_excerpt": old_text[:500], "new_excerpt": extracted[:500],
                             "automatically_published": False},
        ))
