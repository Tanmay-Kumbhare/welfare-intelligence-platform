"""
Manual scheme-source ingestion service.

Flow (Phase 3B slice — deliberately stops at the raw snapshot layer):

    Admin triggers POST /admin/sources/{id}/fetch
        -> ingestion run (RUNNING)
        -> one ingestion ITEM per ACTIVE resource (or one item for the
           source base_url when no resources are registered yet)
        -> HTTP fetch via httpx, recording HTTP evidence
        -> raw content snapshot (tbl_scheme_source_content, type RAW)
        -> SHA-256 content hash + resource/run association
        -> item SUCCEEDED / FAILED / SKIPPED
        -> run COMPLETED (or FAILED with error_summary)

Run scoping is derived from tbl_scheme_ingestion_item: an item names the
resource attempted and the snapshot it produced. That keeps a single source
of truth (no duplicate ingestion_run_id on snapshots) while letting every
run-scoped query filter by the run id via its items.

HARD INVARIANT: this service NEVER writes to tbl_scheme_master,
tbl_scheme_rule_group, or tbl_scheme_eligibility_rule. Candidate-rule
extraction and human review come in later phases.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scheme_source import (
    SchemeIngestionItem,
    SchemeIngestionRun,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)

# Generous but bounded: government portals can be slow, but an admin
# triggered request must never hang a worker indefinitely.
FETCH_TIMEOUT_SECONDS = 20.0
MAX_CONTENT_CHARS = 5_000_000  # ~5 MB of text; refuse absurdly large bodies

# The only fetch method the manual workflow implements today. Resources that
# declare anything else are recorded as SKIPPED rather than silently ignored.
SUPPORTED_FETCH_METHOD = "HTTP_GET"

USER_AGENT = (
    "VidyaSetuIngestionBot/1.0 "
    "(welfare scheme provenance snapshots; manual admin-triggered fetch)"
)


@dataclass
class FetchResult:
    """A successful fetch plus the evidence we are allowed to persist.

    Deliberately excludes request headers/cookies/tokens: only the final URL,
    status, content type and byte length are stored.
    """

    content: str
    http_status: int
    final_url: str
    content_type: str | None
    content_length: int


class IngestionError(Exception):
    """Raised when a fetch cannot produce a usable raw snapshot.

    Carries whatever HTTP evidence was observed so a failed ingestion item
    can still show the status/URL instead of a bare message.
    """

    def __init__(
        self,
        detail: str,
        *,
        http_status: int | None = None,
        final_url: str | None = None,
        content_type: str | None = None,
        content_length: int | None = None,
    ):
        self.detail = detail
        self.http_status = http_status
        self.final_url = final_url
        self.content_type = content_type
        self.content_length = content_length
        super().__init__(detail)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _document_name_for(url: str) -> str:
    """Derive a stable human-readable document name from the fetched URL."""
    parsed = urlparse(url)
    segments = [s for s in parsed.path.split("/") if s]
    if segments:
        candidate = segments[-1]
        # Strip a trailing file extension like .html or .pdf for readability,
        # but keep names short and safe.
        if "." in candidate:
            candidate = candidate.rsplit(".", 1)[0]
        candidate = candidate[:200]
        if candidate:
            return candidate
    return parsed.netloc or "fetched-document"


async def fetch_url(url: str) -> FetchResult:
    """Fetch the URL and return its text plus safe HTTP evidence, or raise.

    Redirects are followed; the final URL is recorded because it is part of
    the audit trail (the response actually came from there).
    """
    if not url or not url.startswith(("http://", "https://")):
        raise IngestionError("Source URL must be an absolute http(s) URL")

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=FETCH_TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise IngestionError(f"Request failed: {exc}") from exc

    content_type = response.headers.get("content-type")
    content_length = len(response.content or b"")
    final_url = str(response.url)
    evidence = {
        "http_status": response.status_code,
        "final_url": final_url,
        "content_type": content_type,
        "content_length": content_length,
    }

    if response.status_code >= 400:
        raise IngestionError(
            f"Source responded with HTTP {response.status_code}", **evidence
        )

    content = response.text
    if not content.strip():
        raise IngestionError("Source responded with an empty body", **evidence)
    if len(content) > MAX_CONTENT_CHARS:
        raise IngestionError(
            f"Response too large to snapshot ({len(content)} chars > {MAX_CONTENT_CHARS})",
            **evidence,
        )

    return FetchResult(
        content=content,
        http_status=response.status_code,
        final_url=final_url,
        content_type=content_type,
        content_length=content_length,
    )


async def fetch_raw_content(url: str) -> str:
    """Compatibility wrapper: fetch the URL and return only the text body."""
    return (await fetch_url(url)).content


async def _next_document_version(
    db: AsyncSession, source_id: uuid.UUID, document_name: str
) -> int:
    """Same document name re-fetched becomes the next version so change
    detection (hash comparison) works across retrievals."""
    max_version = await db.execute(
        select(func.max(SchemeSourceDocument.version)).where(
            SchemeSourceDocument.source_id == source_id,
            SchemeSourceDocument.document_name == document_name,
        )
    )
    return (max_version.scalar_one() or 0) + 1


async def _ingestion_targets(
    db: AsyncSession, source: SchemeSource
) -> list[SchemeSourceResource | None]:
    """Resources this run will attempt.

    ACTIVE resources only; INACTIVE/RETIRED resources are registry history and
    are never fetched. A source with no ACTIVE resources yet keeps the
    original behaviour: fetch its base_url as a single resource-less item.
    """
    resources = (
        await db.execute(
            select(SchemeSourceResource)
            .where(
                SchemeSourceResource.source_id == source.source_id,
                SchemeSourceResource.status == "ACTIVE",
            )
            .order_by(SchemeSourceResource.created_at, SchemeSourceResource.resource_id)
        )
    ).scalars().all()
    if resources:
        return list(resources)
    if not source.base_url:
        raise IngestionError(
            "Source has no base_url and no ACTIVE resources to fetch"
        )
    return [None]


async def run_manual_fetch(
    db: AsyncSession,
    source: SchemeSource,
    scheme_id: uuid.UUID | None = None,
) -> SchemeIngestionRun:
    """
    Execute one manual ingestion run against `source`.

    Creates the run row first (RUNNING), then one item per target. Each item
    records status, HTTP evidence, timing and (on success) the snapshot it
    produced. Snapshots are versioned per (source, document_name), linked to
    their resource, and carry the HTTP evidence columns added in migration
    0008. Scheme/rule tables are never modified.

    Run counters:
      records_discovered = targets attempted
      records_created    = snapshots stored
      records_failed     = failed items
    A run is FAILED only when it produced no snapshot at all; partial failures
    succeed overall but are summarised in error_summary.
    """
    targets = await _ingestion_targets(db, source)

    run = SchemeIngestionRun(source_id=source.source_id, status="RUNNING")
    db.add(run)
    await db.flush()  # assign ingestion_run_id before fetch side effects

    created = 0
    failed = 0
    skipped = 0
    failures: list[str] = []

    for target in targets:
        url = target.resource_url if target is not None else source.base_url
        item = SchemeIngestionItem(
            ingestion_run_id=run.ingestion_run_id,
            resource_id=target.resource_id if target is not None else None,
            status="RUNNING",
            started_at=_utcnow(),
        )
        db.add(item)
        await db.flush()

        if target is not None and (target.fetch_method or SUPPORTED_FETCH_METHOD) != (
            SUPPORTED_FETCH_METHOD
        ):
            item.status = "SKIPPED"
            item.error_detail = (
                f"Unsupported fetch_method '{target.fetch_method}' "
                f"(manual workflow supports {SUPPORTED_FETCH_METHOD})"
            )
            item.completed_at = _utcnow()
            skipped += 1
            failures.append(f"{target.resource_name}: {item.error_detail}")
            await db.flush()
            continue

        try:
            fetched = await fetch_url(url)
        except IngestionError as exc:
            item.status = "FAILED"
            item.error_detail = exc.detail
            item.http_status = exc.http_status
            item.completed_at = _utcnow()
            failed += 1
            failures.append(f"{url}: {exc.detail}")
            await db.flush()
            continue

        content_hash = hashlib.sha256(
            fetched.content.encode("utf-8")
        ).hexdigest()
        # Name stays URL-derived (unchanged from the original one-URL
        # workflow) so re-fetching a document keeps appending versions under
        # one logical name. The resource link lives in resource_id.
        document_name = _document_name_for(fetched.final_url or url or "")[:255]
        version = await _next_document_version(db, source.source_id, document_name)
        now = _utcnow()

        document = SchemeSourceDocument(
            source_id=source.source_id,
            scheme_id=scheme_id,
            document_name=document_name,
            document_url=url,
            language=(target.language if target is not None else None) or "en",
            version=version,
            retrieved_at=now,
            content_hash=content_hash,
            # Retrieval is done; content extraction (future phase) stays PENDING.
            processing_status="PROCESSED",
            resource_id=target.resource_id if target is not None else None,
            http_status=fetched.http_status,
            final_url=fetched.final_url[:1000],
            content_type=(fetched.content_type or "")[:200] or None,
            content_length=fetched.content_length,
        )
        db.add(document)
        await db.flush()  # assign source_document_id

        db.add(
            SchemeSourceContent(
                source_document_id=document.source_document_id,
                content_type="RAW",
                raw_content=fetched.content,
                language=document.language,
                # Raw bytes are preserved verbatim; extraction is a later phase.
                processing_status="PENDING",
                extraction_version="raw-v1",
                retrieved_at=now,
            )
        )

        item.status = "SUCCEEDED"
        item.http_status = fetched.http_status
        item.source_document_id = document.source_document_id
        item.completed_at = now
        created += 1
        if target is not None:
            target.last_checked_at = now
        await db.flush()

    run.records_discovered = len(targets)
    run.records_created = created
    run.records_failed = failed
    run.records_updated = 0
    run.completed_at = _utcnow()
    if created == 0 and (failed or skipped):
        run.status = "FAILED"
        run.error_summary = "; ".join(failures)[:2000]
    else:
        run.status = "COMPLETED"
        if failures:
            run.error_summary = (
                f"{failed} failed, {skipped} skipped of {len(targets)} attempted: "
                + "; ".join(failures)
            )[:2000]
    await db.flush()
    return run
