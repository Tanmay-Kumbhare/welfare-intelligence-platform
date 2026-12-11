"""Bounded, source-scoped discovery of scheme pages and official documents.

This service creates only discovery candidates, source resources and immutable
snapshots through the established ingestion service. It never creates or
publishes citizen-facing scheme records.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scheme import SchemeMaster
from app.models.scheme_source import SchemeIngestionItem, SchemeSource, SchemeSourceDocument, SchemeSourceResource
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.services.ingestion_service import IngestionError, fetch_url, run_manual_fetch
from app.services.resource_service import normalize_resource_url

_SCHEME_WORDS = ("scheme", "yojana", "scholarship", "pension", "subsidy", "welfare", "benefit", "grant", "assistance", "sahayata", "anudan")
_DOC_WORDS = (("GR", "RESOLUTION"), ("GOVERNMENT RESOLUTION", "RESOLUTION"), ("NOTIFICATION", "NOTIFICATION"), ("CIRCULAR", "CIRCULAR"), ("GUIDELINE", "GUIDELINE"), ("GUIDELINES", "GUIDELINE"), ("APPLICATION FORM", "APPLICATION_FORM"), ("FORM", "APPLICATION_FORM"))
_NAV_WORDS = {"home", "about", "contact", "login", "register", "search", "menu", "news", "gallery", "tender", "recruitment", "feedback"}
_SECRET_QUERY_KEYS = {"token", "access_token", "api_key", "apikey", "key", "signature", "sig", "auth", "session", "password", "credential"}


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.heading_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._title = False
        self._heading_depth = 0
        self._anchor_href: str | None = None
        self._anchor_parts: list[str] = []
        self._suppressed = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs_map = dict(attrs)
        if tag in {"script", "style", "noscript", "svg", "template"}:
            self._suppressed += 1
        if self._suppressed:
            return
        if tag == "title":
            self._title = True
        elif tag in {"h1", "h2"}:
            self._heading_depth += 1
        elif tag == "a" and attrs_map.get("href"):
            self._anchor_href = attrs_map["href"]
            self._anchor_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg", "template"} and self._suppressed:
            self._suppressed -= 1
        if self._suppressed:
            return
        if tag == "title":
            self._title = False
        elif tag in {"h1", "h2"} and self._heading_depth:
            self._heading_depth -= 1
        elif tag == "a" and self._anchor_href is not None:
            label = " ".join(" ".join(self._anchor_parts).split())[:500]
            self.links.append((self._anchor_href, label))
            self._anchor_href = None
            self._anchor_parts = []

    def handle_data(self, data: str) -> None:
        if self._suppressed:
            return
        clean = " ".join(data.split())
        if not clean:
            return
        if self._title:
            self.title_parts.append(clean)
        if self._heading_depth:
            self.heading_parts.append(clean)
        if self._anchor_href is not None:
            self._anchor_parts.append(clean)

    @property
    def title(self) -> str:
        return " ".join(" ".join(self.title_parts).split())[:500]

    @property
    def heading(self) -> str:
        return " ".join(" ".join(self.heading_parts).split())[:500]


def _domain_allowed(url: str, domains: set[str]) -> bool:
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _safe_discovered_url(url: str, domains: set[str]) -> str | None:
    url, _fragment = urldefrag(url.strip())
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or parsed.username or parsed.password or not parsed.hostname:
        return None
    if not _domain_allowed(url, domains):
        return None
    if any(key.lower() in _SECRET_QUERY_KEYS for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        return None
    return url[:1000]


def _normalized_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _is_scheme_hint(value: str) -> bool:
    low = (value or "").lower()
    return any(word in low for word in _SCHEME_WORDS)


def _is_name_like(value: str) -> bool:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", value or "")
    low = {word.lower() for word in words}
    return 2 <= len(words) <= 14 and not (low & _NAV_WORDS)


def _document_type(label: str, url: str) -> str | None:
    parsed = urlparse(url)
    combined = f"{label} {parsed.path}".upper()
    for marker, kind in _DOC_WORDS:
        if re.search(rf"(?<![A-Z]){re.escape(marker)}(?![A-Z])", combined):
            return kind
    if parsed.path.lower().endswith(".pdf") or "pdf" in (label or "").lower():
        return "GUIDELINE"
    return None


def _safe_title(value: str, fallback: str) -> str:
    clean = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", value or "")).strip()
    return (clean or fallback or "Scheme information")[:255]


async def _robots_allows(url: str, domains: set[str], cache: dict[str, RobotFileParser | bool]) -> bool:
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in cache:
        robots_url = origin + "/robots.txt"
        try:
            if not _domain_allowed(robots_url, domains):
                cache[origin] = False
            else:
                result = await fetch_url(robots_url, allowed_hosts=domains)
                parser = RobotFileParser(robots_url)
                parser.parse(result.content.splitlines())
                cache[origin] = parser
        except IngestionError as exc:
            # RFC 9309 treats 4xx robots responses as unavailable. Auth denials
            # are kept conservative; 5xx/network errors fail closed.
            cache[origin] = exc.http_status is not None and 400 <= exc.http_status < 500 and exc.http_status not in {401, 403, 429}
        except Exception:
            cache[origin] = False
    policy = cache[origin]
    if policy is True:
        return True
    if policy is False:
        return False
    return policy.can_fetch("VidyaSetuIngestionBot", url)


async def _resource_for(db: AsyncSession, source: SchemeSource, url: str, kind: str, name: str) -> SchemeSourceResource:
    normalized = normalize_resource_url(url)
    existing = (await db.execute(select(SchemeSourceResource).where(
        SchemeSourceResource.source_id == source.source_id,
        SchemeSourceResource.resource_url == normalized,
    ))).scalar_one_or_none()
    if existing is not None:
        if existing.status != "ACTIVE":
            existing.status = "ACTIVE"
        return existing
    resource = SchemeSourceResource(
        source_id=source.source_id,
        resource_name=_safe_title(name, "Discovered government resource")[:500],
        resource_url=normalized,
        raw_resource_url=url,
        resource_type=kind if kind in {"CATALOGUE_PAGE", "SCHEME_PAGE", "PDF"} else "OTHER",
        status="ACTIVE",
        fetch_method="HTTP_GET",
        discovered_at=datetime.now(timezone.utc),
        notes="Discovered by VidyaSetu source crawler; review provenance before publication.",
    )
    db.add(resource)
    await db.flush()
    return resource


async def _existing_scheme_match(db: AsyncSession, name: str) -> tuple[uuid.UUID | None, str, float]:
    key = _normalized_name(name)
    if not key:
        return None, "UNCERTAIN", 0.0
    rows = (await db.execute(select(SchemeMaster.scheme_id, SchemeMaster.scheme_name))).all()
    name_tokens = set(key.split())
    best: tuple[uuid.UUID | None, str, float] = (None, "NEW", 0.0)
    best_score = 0.0
    for scheme_id, existing_name in rows:
        existing_key = _normalized_name(existing_name or "")
        if not existing_key:
            continue
        if existing_key == key:
            return scheme_id, "EXACT_MATCH", 1.0
        other = set(existing_key.split())
        overlap = len(name_tokens & other) / max(1, len(name_tokens | other))
        if overlap >= 0.65 and overlap > best_score:
            best = (scheme_id, "POTENTIAL_DUPLICATE", overlap)
            best_score = overlap
    return best


async def _upsert_candidate(db: AsyncSession, source: SchemeSource, job_id: uuid.UUID,
                            name: str, scheme_url: str, resource: SchemeSourceResource,
                            evidence: dict, *, uncertain: bool = False) -> SchemeDiscoveryCandidate:
    normalized_url = normalize_resource_url(scheme_url)[:1000]
    candidate = (await db.execute(select(SchemeDiscoveryCandidate).where(
        SchemeDiscoveryCandidate.source_id == source.source_id,
        SchemeDiscoveryCandidate.normalized_url == normalized_url,
    ))).scalar_one_or_none()
    name = _safe_title(name, source.seed_scheme_name or "Unidentified scheme")
    matched_id, match_status, confidence = await _existing_scheme_match(db, name)
    if uncertain and match_status == "NEW":
        match_status, confidence = "UNCERTAIN", 0.45
    if candidate is None:
        candidate = SchemeDiscoveryCandidate(
            source_id=source.source_id,
            discovery_job_id=job_id,
            source_resource_id=resource.resource_id,
            matched_scheme_id=matched_id,
            scheme_name=name,
            department_name=source.authority_name,
            scheme_url=scheme_url[:1000],
            normalized_url=normalized_url,
            source_url=(source.canonical_base_url or source.base_url or "")[:1000],
            processing_status="DISCOVERED",
            review_status="DISCOVERED",
            match_status=match_status,
            match_confidence=confidence,
            evidence_json=evidence,
        )
        db.add(candidate)
        await db.flush()
    else:
        candidate.scheme_name = name
        candidate.source_resource_id = resource.resource_id
        candidate.matched_scheme_id = matched_id
        candidate.match_status = match_status
        candidate.match_confidence = confidence
        candidate.evidence_json = evidence
    return candidate


async def _attach_document(db: AsyncSession, candidate: SchemeDiscoveryCandidate,
                           resource: SchemeSourceResource, url: str, title: str, kind: str) -> None:
    existing_urls = (await db.execute(select(SchemeDiscoveryDocument.document_url).where(
        SchemeDiscoveryDocument.candidate_id == candidate.candidate_id,
    ))).scalars().all()
    normalized = normalize_resource_url(url)
    if not any(normalize_resource_url(existing_url) == normalized for existing_url in existing_urls):
        db.add(SchemeDiscoveryDocument(
            candidate_id=candidate.candidate_id,
            resource_id=resource.resource_id,
            document_url=url[:1000],
            document_title=_safe_title(title, "Official document")[:500],
            document_type=kind,
            status="DISCOVERED",
        ))
        await db.flush()


async def discover_source(db: AsyncSession, *, source: SchemeSource, job_id: uuid.UUID,
                          max_depth: int, max_pages: int, progress) -> dict:
    """Crawl authorized portal pages, register candidates/resources, then snapshot them."""
    start_url = source.base_url or ""
    domains = {str(d).lower().rstrip(".") for d in (source.allowed_domains or []) if d}
    if not domains:
        host = urlparse(start_url).hostname
        if host:
            domains.add(host.lower().rstrip("."))
    if not domains or not _domain_allowed(start_url, domains):
        raise ValueError("The registered source URL is outside its allowed-domain scope")
    max_depth = min(5, max(0, int(max_depth)))
    max_pages = min(100, max(1, int(max_pages)))
    queue = deque([(start_url, 0, source.seed_scheme_name or "", "")])
    seen: set[str] = set()
    resources_by_id: dict[uuid.UUID, SchemeSourceResource] = {}
    candidate_ids: set[uuid.UUID] = set()
    robots_cache: dict[str, RobotFileParser | bool] = {}
    last_request: dict[str, float] = {}
    external_skipped = 0
    pages_crawled = 0
    seed_pdf = source.source_kind == "GR_PDF" or urlparse(start_url).path.lower().endswith(".pdf")

    if seed_pdf:
        if not await _robots_allows(start_url, domains, robots_cache):
            raise PermissionError("Robots policy disallows fetching the registered document URL")
        label = source.seed_scheme_name or source.source_name
        resource = await _resource_for(db, source, start_url, "PDF", label)
        resources_by_id[resource.resource_id] = resource
        candidate = await _upsert_candidate(db, source, job_id, label, start_url, resource,
                                            {"method": "REGISTERED_PDF_SOURCE", "url": start_url},
                                            uncertain=not bool(source.seed_scheme_name))
        candidate_ids.add(candidate.candidate_id)
        await _attach_document(db, candidate, resource, start_url, label, "RESOLUTION")
    else:
        await progress("CRAWLING", {"stage": "crawling", "pages_done": 0, "page_limit": max_pages})

    while queue and pages_crawled < max_pages and not seed_pdf:
        url, depth, incoming_label, parent_candidate = queue.popleft()
        safe_url = _safe_discovered_url(url, domains)
        if not safe_url:
            external_skipped += 1
            continue
        identity = normalize_resource_url(safe_url)
        if identity in seen:
            continue
        seen.add(identity)
        if not await _robots_allows(safe_url, domains, robots_cache):
            continue
        origin = f"{urlparse(safe_url).scheme}://{urlparse(safe_url).netloc}"
        delay = max(1.0, float(getattr(robots_cache.get(origin), "crawl_delay", lambda _ua: 0)("VidyaSetuIngestionBot") or 0)) if isinstance(robots_cache.get(origin), RobotFileParser) else 1.0
        elapsed = time.monotonic() - last_request.get(origin, 0.0)
        if elapsed < delay:
            await asyncio.sleep(delay - elapsed)
        try:
            fetched = await fetch_url(safe_url, allowed_hosts=domains)
        except IngestionError:
            last_request[origin] = time.monotonic()
            continue
        last_request[origin] = time.monotonic()
        pages_crawled += 1
        if fetched.is_binary_pdf:
            kind = _document_type(incoming_label or safe_url, safe_url) or "GUIDELINE"
            resource = await _resource_for(db, source, safe_url, "PDF", incoming_label or safe_url)
            resources_by_id[resource.resource_id] = resource
            if parent_candidate:
                candidate = await db.get(SchemeDiscoveryCandidate, uuid.UUID(parent_candidate))
                if candidate:
                    await _attach_document(db, candidate, resource, safe_url, incoming_label, kind)
                    candidate_ids.add(candidate.candidate_id)
            continue
        if not any(token in (fetched.content_type or "").lower() for token in ("html", "xhtml")):
            continue
        parser = _PageParser()
        try:
            parser.feed(fetched.content)
        except Exception:
            continue
        title = parser.heading or parser.title
        root_page = pages_crawled == 1 and depth == 0
        scheme_like = bool(source.seed_scheme_name and root_page) or (
            (source.source_kind == "SCHEME_PAGE" and root_page)
            or (source.source_kind in {"NOTIFICATION", "GR_PDF"} and root_page)
            or _is_scheme_hint(f"{title} {incoming_label} {safe_url}")
        )
        name_like = bool(incoming_label and _is_name_like(incoming_label))
        page_is_candidate = scheme_like or name_like
        page_kind = "SCHEME_PAGE" if page_is_candidate else "CATALOGUE_PAGE"
        page_resource = await _resource_for(db, source, safe_url, page_kind, title or incoming_label or source.source_name)
        resources_by_id[page_resource.resource_id] = page_resource
        current_candidate: SchemeDiscoveryCandidate | None = None
        if page_is_candidate:
            name = source.seed_scheme_name if source.seed_scheme_name and root_page else (title or incoming_label or source.seed_scheme_name or source.source_name)
            current_candidate = await _upsert_candidate(
                db, source, job_id, name, safe_url, page_resource,
                {"method": "PAGE_HEADING_OR_LINK", "heading": title[:500], "parent_url": incoming_label or None},
                uncertain=not scheme_like,
            )
            candidate_ids.add(current_candidate.candidate_id)
            await _attach_document(db, current_candidate, page_resource, safe_url, title, "SCHEME_PAGE")

        for href, label in parser.links:
            resolved = urljoin(fetched.final_url or safe_url, href)
            discovered = _safe_discovered_url(resolved, domains)
            if discovered is None:
                if urlparse(resolved).scheme.lower() in {"http", "https"}:
                    external_skipped += 1
                continue
            doc_kind = _document_type(label, discovered)
            if doc_kind:
                if not await _robots_allows(discovered, domains, robots_cache):
                    continue
                doc_candidate = current_candidate
                if doc_candidate is None and _is_name_like(label):
                    pdf_resource = await _resource_for(db, source, discovered, "PDF", label or discovered)
                    doc_candidate = await _upsert_candidate(
                        db, source, job_id, label, discovered, pdf_resource,
                        {"method": "DOCUMENT_LINK_LABEL", "label": label[:500], "parent_url": safe_url},
                        uncertain=not _is_scheme_hint(label),
                    )
                    candidate_ids.add(doc_candidate.candidate_id)
                if doc_candidate is not None:
                    pdf_resource = await _resource_for(db, source, discovered, "PDF", label or discovered)
                    resources_by_id[pdf_resource.resource_id] = pdf_resource
                    await _attach_document(db, doc_candidate, pdf_resource, discovered, label, doc_kind)
                continue
            if depth >= max_depth or not _is_name_like(label) and not _is_scheme_hint(label):
                continue
            queue.append((discovered, depth + 1, label, str(current_candidate.candidate_id) if current_candidate else ""))

        await progress("DISCOVERING_LINKS", {
            "stage": "discovering_links", "pages_done": pages_crawled, "page_limit": max_pages,
            "queued_links": len(queue), "candidates_found": len(candidate_ids),
            "resources_found": len(resources_by_id), "external_links_skipped": external_skipped,
        })

    await progress("IDENTIFYING_SCHEMES", {
        "stage": "identifying_schemes", "pages_done": pages_crawled,
        "candidates_found": len(candidate_ids), "resources_found": len(resources_by_id),
        "external_links_skipped": external_skipped,
    })
    if not resources_by_id:
        raise ValueError("No in-scope scheme pages or official documents were discovered")

    candidates = (await db.execute(select(SchemeDiscoveryCandidate).where(
        SchemeDiscoveryCandidate.candidate_id.in_(candidate_ids)
    ))).scalars().all() if candidate_ids else []
    for candidate in candidates:
        candidate.processing_status = "DOWNLOADING"
    docs = (await db.execute(select(SchemeDiscoveryDocument).where(
        SchemeDiscoveryDocument.candidate_id.in_(candidate_ids)
    ))).scalars().all() if candidate_ids else []
    for doc in docs:
        doc.status = "DOWNLOADING"
    await db.commit()

    await progress("DOWNLOADING_DOCUMENTS", {
        "stage": "downloading_documents", "pages_done": pages_crawled,
        "candidates_found": len(candidate_ids), "resources_found": len(resources_by_id),
        "documents_total": len(docs), "documents_completed": 0,
        "external_links_skipped": external_skipped,
    })
    robots_delays = [
        float(policy.crawl_delay("VidyaSetuIngestionBot") or 0)
        for policy in robots_cache.values()
        if isinstance(policy, RobotFileParser)
    ]
    run = await run_manual_fetch(
        db, source, resources=list(resources_by_id.values()), force=False,
        allowed_hosts=domains, request_delay_seconds=max([1.0, *robots_delays]),
    )
    items = (await db.execute(select(SchemeIngestionItem).where(
        SchemeIngestionItem.ingestion_run_id == run.ingestion_run_id
    ))).scalars().all()
    item_by_resource = {item.resource_id: item for item in items if item.resource_id}
    for doc in docs:
        item = item_by_resource.get(doc.resource_id)
        if item and item.source_document_id:
            doc.source_document_id = item.source_document_id
            snapshot = await db.get(SchemeSourceDocument, item.source_document_id)
            is_pdf_resource = urlparse(doc.document_url).path.lower().endswith(".pdf") or "pdf" in (doc.document_title or "").lower()
            valid_pdf = snapshot is not None and (snapshot.content_type or "").lower().split(";")[0].strip() == "application/pdf"
            if is_pdf_resource and snapshot is not None and not valid_pdf:
                doc.status = "FAILED"
                doc.error_detail = "The URL did not return a PDF document"
            else:
                doc.status = "DOWNLOADED"
                doc.error_detail = None
        elif item:
            doc.status = "FAILED"
            doc.error_detail = (item.error_detail or "Snapshot was not created")[:1000]
        else:
            doc.status = "FAILED"
            doc.error_detail = "No ingestion item was produced for this resource"
    for candidate in candidates:
        candidate_docs = [doc for doc in docs if doc.candidate_id == candidate.candidate_id]
        candidate.processing_status = "READY_FOR_EXTRACTION" if candidate_docs and all(doc.status == "DOWNLOADED" for doc in candidate_docs) else "FAILED"
        if candidate.processing_status == "FAILED":
            candidate.error_detail = "One or more linked source documents could not be snapshotted"
    await db.commit()
    return {
        "ingestion_run_id": str(run.ingestion_run_id),
        "ingestion_status": run.status,
        "pages_crawled": pages_crawled,
        "candidates_discovered": len(candidate_ids),
        "resources_discovered": len(resources_by_id),
        "documents_snapshotted": sum(1 for doc in docs if doc.status == "DOWNLOADED"),
        "documents_failed": sum(1 for doc in docs if doc.status == "FAILED"),
        "external_links_skipped": external_skipped,
        "candidate_ids": [str(candidate_id) for candidate_id in sorted(candidate_ids, key=str)],
    }
