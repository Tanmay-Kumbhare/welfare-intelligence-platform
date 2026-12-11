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
import ipaddress
import re
import socket
import ssl
import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin, urlparse

import anyio
import httpcore
from httpcore._backends.anyio import AnyIOBackend
from httpcore._backends.base import SOCKET_OPTION, AsyncNetworkStream
import httpx
import certifi
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.scheme_source import (
    SCHEME_DOCUMENT_TYPES,
    SchemeIngestionItem,
    SchemeIngestionRun,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)
from app.services.document_extraction_service import (
    CURRENT_EXTRACTION_VERSION,
    DocumentExtractionError,
    _looks_like_html,
    extract_pdf_document_async,
    extract_structured_html_async,
)
from app.services.document_service import (
    delete_physical_file,
    resolve_safe_storage_path,
    sanitize_filename,
    write_physical_file,
)
from app.services.multilingual_nlp_service import (
    detect_document_language,
    sanitize_extracted_text,
)
from app.services.rag_service import _extract_pdf_digital_text
from app.utils.async_offload import run_io_bound

# Government portals can take longer than ordinary pages to answer. Fetches
# run in background workers, so allow a bounded minute while keeping stalled
# hosts from holding a worker lease indefinitely.
FETCH_TIMEOUT_SECONDS = 60.0
MAX_CONTENT_BYTES = 5_000_000  # 5 MB raw byte limit per fetched payload
MAX_CONTENT_CHARS = MAX_CONTENT_BYTES
MAX_REDIRECTS = 5

# The only fetch method the manual workflow implements today. Resources that
# declare anything else are recorded as SKIPPED rather than silently ignored.
SUPPORTED_FETCH_METHOD = "HTTP_GET"

_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_NAT64_NETWORKS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)
_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("100.100.100.200"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
    }
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".arpa")

USER_AGENT = (
    "Mozilla/5.0 (compatible; VidyaSetuIngestionBot/1.0; "
    "+https://vidyasetu.gov.in; welfare scheme provenance)"
)
DEFAULT_FETCH_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/pdf,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8,mr;q=0.7",
}


@dataclass
class FetchResult:
    """A successful fetch plus the evidence we are allowed to persist.

    Deliberately excludes request headers/cookies/tokens: only the final URL,
    status, content type and byte length are stored. Binary PDF payloads
    preserve raw bytes and SHA-256 without corrupting them via text decoding.
    """

    content: str
    http_status: int
    final_url: str
    content_type: str | None
    content_length: int
    raw_bytes: bytes | None = None
    content_hash: str | None = None
    is_binary_pdf: bool = False
    submitted_url: str | None = None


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


def _validate_public_ip(
    ip_str: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Reject non-public IPs (private, loopback, link-local, metadata, CGNAT, etc.)."""
    cleaned = ip_str.strip().strip("[]")
    if not cleaned or "%" in cleaned:
        raise IngestionError("Blocked non-public or zone-scoped IP destination")
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError as exc:
        raise IngestionError(f"Invalid destination IP address '{ip_str}'") from exc

    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [addr]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            candidates.append(addr.ipv4_mapped)
        if addr.sixtofour is not None:
            candidates.append(addr.sixtofour)
        if addr.teredo is not None:
            candidates.extend(addr.teredo)

    for candidate in candidates:
        if candidate in _METADATA_IPS:
            raise IngestionError(
                f"Blocked metadata IP destination: {candidate}"
            )
        if isinstance(candidate, ipaddress.IPv4Address) and candidate in _CGNAT_NETWORK:
            raise IngestionError(
                f"Blocked CGNAT IP destination: {candidate}"
            )
        if isinstance(candidate, ipaddress.IPv6Address) and any(
            candidate in net for net in _NAT64_NETWORKS
        ):
            raise IngestionError(
                f"Blocked NAT64 IPv6 destination: {candidate}"
            )
        if (
            candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
            or getattr(candidate, "is_site_local", False)
            or not candidate.is_global
        ):
            raise IngestionError(
                f"Blocked non-public IP destination: {candidate}"
            )
    return addr


def _validate_fetch_url_syntax(url: str) -> str:
    """Validate URL scheme, credentials, and host without modifying path/query."""
    if not url or not url.strip():
        raise IngestionError("Source URL must not be empty")
    raw = url.strip()
    if not raw.lower().startswith(("http://", "https://")):
        raise IngestionError("Source URL must be an absolute http(s) URL")

    parsed = urlparse(raw)
    if parsed.username is not None or parsed.password is not None:
        raise IngestionError("Source URL must not contain embedded credentials")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise IngestionError("Source URL must contain a valid hostname")
    if host in _BLOCKED_HOSTNAMES or any(
        host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES
    ):
        raise IngestionError(f"Blocked internal hostname destination: {host}")

    stripped = host.strip("[]")
    try:
        ipaddress.ip_address(stripped)
    except ValueError:
        pass
    else:
        _validate_public_ip(stripped)
    return raw


def _resolve_and_validate_host(host: str, port: int) -> list[str]:
    """Resolve DNS once and fail closed if any returned address is non-public."""
    stripped = host.strip().strip("[]")
    if not stripped:
        raise IngestionError("Empty destination host")
    if "%" in stripped:
        raise IngestionError("Blocked zone-scoped IP destination")

    try:
        literal = ipaddress.ip_address(stripped)
    except ValueError:
        literal = None

    if literal is not None:
        _validate_public_ip(str(literal))
        return [str(literal)]

    host_lower = stripped.lower().rstrip(".")
    if host_lower in _BLOCKED_HOSTNAMES or any(
        host_lower.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES
    ):
        raise IngestionError(f"Blocked internal hostname destination: {host}")

    try:
        addrinfo = socket.getaddrinfo(
            host, port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise IngestionError(f"DNS resolution failed for '{host}': {exc}") from exc

    resolved_ips: list[str] = []
    seen: set[str] = set()
    for _family, _type, _proto, _canonname, sockaddr in addrinfo:
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        _validate_public_ip(ip_str)
        if ip_str not in seen:
            seen.add(ip_str)
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise IngestionError(f"DNS returned no usable addresses for '{host}'")
    return resolved_ips


class _ValidatedPublicNetworkBackend(AnyIOBackend):
    """httpcore network backend that pins TCP connections to validated public IPs.

    Resolving DNS once inside connect_tcp and dialing the validated IP directly
    prevents TOCTOU / DNS-rebinding attacks while preserving the original
    hostname on the httpcore Origin so TLS SNI and certificate verification use
    the registered domain name.
    """

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> AsyncNetworkStream:
        validated_ips = await anyio.to_thread.run_sync(
            _resolve_and_validate_host, host, port
        )
        last_exc: Exception | None = None
        for ip_addr in validated_ips:
            try:
                return await super().connect_tcp(
                    host=ip_addr,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout, OSError) as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> AsyncNetworkStream:
        raise IngestionError("Unix domain sockets are blocked for remote ingestion")


def _build_secure_transport() -> httpx.AsyncHTTPTransport:
    """Create a verified transport using both OS and Mozilla CA roots.

    Government portals may chain certificates through roots installed in the
    container's OS trust store. Keep Mozilla's certifi roots as well so local
    development and minimal hosts retain the same public CA coverage. Never
    disable hostname or chain verification.
    """
    ssl_context = ssl.create_default_context()
    ssl_context.load_verify_locations(cafile=certifi.where())
    transport = httpx.AsyncHTTPTransport(
        verify=ssl_context,
        trust_env=False,
        proxy=None,
        retries=0,
    )
    transport._pool._network_backend = _ValidatedPublicNetworkBackend()
    return transport


def _is_binary_pdf(content_type: str | None, raw_bytes: bytes) -> bool:
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in ("application/pdf", "application/x-pdf"):
        return True
    return raw_bytes.lstrip()[:5] == b"%PDF-"


def validate_pdf_bytes(
    raw_bytes: bytes,
    *,
    filename: str | None = None,
    max_bytes: int = MAX_CONTENT_BYTES,
) -> tuple[str, int]:
    """Validate uploaded/fetched PDF bytes and return ``(sha256_hex, size_bytes)``."""
    if not raw_bytes:
        raise IngestionError("PDF file must not be empty")
    size = len(raw_bytes)
    if size > max_bytes:
        raise IngestionError(
            f"PDF payload too large ({size} bytes > {max_bytes})",
            http_status=413,
            content_length=size,
        )
    if filename:
        ext = Path(filename).suffix.lower()
        if ext and ext != ".pdf":
            raise IngestionError(
                f"Unsupported file extension '{ext}'; only .pdf is allowed"
            )
    if raw_bytes.lstrip()[:5] != b"%PDF-":
        raise IngestionError(
            "Invalid PDF signature; payload does not begin with %PDF-"
        )
    return hashlib.sha256(raw_bytes).hexdigest(), size


def _write_pdf_if_absent(base_dir: Path, relative_path: str, raw_bytes: bytes) -> bool:
    """Write public scheme GR PDF bytes when target does not already exist; return True if newly created."""
    target_path = resolve_safe_storage_path(base_dir, relative_path)
    if target_path.exists():
        return False
    # Public government scheme PDFs stay plaintext for PyMuPDF page parsing and raw SHA-256 verification.
    write_physical_file(base_dir, relative_path, raw_bytes, encrypt=False)
    return True


async def _store_source_pdf_file_tracked(
    source_id: uuid.UUID,
    source_document_id: uuid.UUID,
    raw_bytes: bytes,
    *,
    filename: str | None = None,
) -> tuple[str, str, int, bool]:
    """Shared persistence helper returning ``(relative_path, sha256, size, created_new)``."""
    content_hash, content_length = validate_pdf_bytes(raw_bytes, filename=filename)
    relative_path = f"scheme_sources/{source_id}/{source_document_id}_{content_hash[:12]}.pdf"
    base_dir = get_settings().document_storage_path
    created_new = await run_io_bound(
        _write_pdf_if_absent, base_dir, relative_path, raw_bytes
    )
    return relative_path, content_hash, content_length, created_new


async def store_source_pdf_file(
    source_id: uuid.UUID,
    source_document_id: uuid.UUID,
    raw_bytes: bytes,
    *,
    filename: str | None = None,
) -> tuple[str, str, int]:
    """Shared persistence helper for URL-fetched and manually uploaded PDFs.

    Returns ``(relative_storage_path, content_hash, content_length)``. Uses
    ``resolve_safe_storage_path`` / ``write_physical_file`` under
    ``settings.document_storage_path``.
    """
    relative_path, content_hash, content_length, _ = (
        await _store_source_pdf_file_tracked(
            source_id,
            source_document_id,
            raw_bytes,
            filename=filename,
        )
    )
    return relative_path, content_hash, content_length


async def extract_source_pdf_text(raw_bytes: bytes, *, max_pages: int = 100) -> str:
    """Extract native text from a PDF using PyMuPDF without blocking the event loop.

    Returns an empty string when no selectable text exists (e.g. scanned PDFs)
    so the snapshot safely persists as PENDING with its stored binary file.
    """
    try:
        return (
            await run_io_bound(_extract_pdf_digital_text, raw_bytes, max_pages)
        ).strip()
    except Exception:
        return ""


async def fetch_url(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    allowed_hosts: set[str] | None = None,
) -> FetchResult:
    """Fetch the exact URL securely and return its text/PDF metadata, or raise.

    Protections enforced:
      - Rejects embedded credentials and non-http(s) URLs.
      - Disables environment proxies (trust_env=False, proxy=None).
      - Resolves DNS once inside _ValidatedPublicNetworkBackend.connect_tcp,
        blocking private/loopback/link-local/metadata/CGNAT/IPv4-mapped targets
        while keeping TLS SNI and hostname certificate verification intact.
      - Follows redirects manually (up to MAX_REDIRECTS), re-validating every
        hop before connecting.
      - Streams responses and aborts immediately when declared Content-Length or
        streamed byte count exceeds MAX_CONTENT_BYTES.
      - Detects binary PDF payloads without UTF-8 corruption and computes raw
        SHA-256 before decoding.
    """
    current_url = _validate_fetch_url_syntax(url)
    active_transport = transport or _build_secure_transport()

    async with httpx.AsyncClient(
        transport=active_transport,
        follow_redirects=False,
        trust_env=False,
        timeout=FETCH_TIMEOUT_SECONDS,
        headers=DEFAULT_FETCH_HEADERS,
    ) as client:
        for hop in range(MAX_REDIRECTS + 1):
            current_url = _validate_fetch_url_syntax(current_url)
            if allowed_hosts is not None:
                current_host = (urlparse(current_url).hostname or "").lower().rstrip(".")
                if not any(current_host == domain or current_host.endswith("." + domain) for domain in allowed_hosts):
                    raise IngestionError("Fetch URL is outside the registered source domain allowlist")
            try:
                async with client.stream("GET", current_url) as response:
                    if response.is_redirect or response.status_code in (
                        301,
                        302,
                        303,
                        307,
                        308,
                    ):
                        location = response.headers.get("location")
                        final_hop_url = str(response.url)
                        if not location:
                            raise IngestionError(
                                f"Redirect HTTP {response.status_code} missing Location header",
                                http_status=response.status_code,
                                final_url=final_hop_url,
                            )
                        if hop >= MAX_REDIRECTS:
                            raise IngestionError(
                                f"Too many redirects (exceeded {MAX_REDIRECTS})",
                                http_status=response.status_code,
                                final_url=final_hop_url,
                            )
                        next_url = urljoin(final_hop_url, location)
                        current_url = _validate_fetch_url_syntax(next_url)
                        if allowed_hosts is not None:
                            next_host = (urlparse(current_url).hostname or "").lower().rstrip(".")
                            if not any(next_host == domain or next_host.endswith("." + domain) for domain in allowed_hosts):
                                raise IngestionError("Redirect target is outside the registered source domain allowlist")
                        await response.aclose()
                        continue

                    content_type = response.headers.get("content-type")
                    final_url = str(response.url)
                    if response.status_code >= 400:
                        raise IngestionError(
                            f"Source responded with HTTP {response.status_code}",
                            http_status=response.status_code,
                            final_url=final_url,
                            content_type=content_type,
                            content_length=0,
                        )

                    raw_len_hdr = response.headers.get("content-length")
                    if raw_len_hdr is not None:
                        try:
                            declared_len = int(raw_len_hdr.strip())
                        except ValueError:
                            declared_len = None
                        if declared_len is not None and declared_len > MAX_CONTENT_BYTES:
                            raise IngestionError(
                                f"Response too large to snapshot ({declared_len} bytes > {MAX_CONTENT_BYTES})",
                                http_status=response.status_code,
                                final_url=final_url,
                                content_type=content_type,
                                content_length=declared_len,
                            )

                    buffer = bytearray()
                    total_bytes = 0
                    try:
                        async for chunk in response.aiter_bytes():
                            if not chunk:
                                continue
                            total_bytes += len(chunk)
                            if total_bytes > MAX_CONTENT_BYTES:
                                raise IngestionError(
                                    f"Response too large to snapshot ({total_bytes} bytes > {MAX_CONTENT_BYTES})",
                                    http_status=response.status_code,
                                    final_url=final_url,
                                    content_type=content_type,
                                    content_length=total_bytes,
                                )
                            buffer.extend(chunk)
                        raw_bytes = bytes(buffer)
                    finally:
                        buffer.clear()
                        await response.aclose()

                    break
            except IngestionError:
                raise
            except httpx.TimeoutException as exc:
                raise IngestionError(
                    f"Request timed out ({type(exc).__name__}) after {FETCH_TIMEOUT_SECONDS:g} seconds"
                ) from exc
            except httpx.HTTPError as exc:
                detail = str(exc).strip() or "no additional transport detail"
                raise IngestionError(f"Request failed ({type(exc).__name__}): {detail}") from exc
        else:
            raise IngestionError(f"Too many redirects (exceeded {MAX_REDIRECTS})")

    content_length = len(raw_bytes)
    evidence = {
        "http_status": response.status_code,
        "final_url": final_url,
        "content_type": content_type,
        "content_length": content_length,
    }
    if content_length == 0:
        raise IngestionError("Source responded with an empty body", **evidence)

    content_hash = hashlib.sha256(raw_bytes).hexdigest()
    if _is_binary_pdf(content_type, raw_bytes):
        return FetchResult(
            content="",
            http_status=response.status_code,
            final_url=final_url,
            content_type=content_type,
            content_length=content_length,
            raw_bytes=raw_bytes,
            content_hash=content_hash,
            is_binary_pdf=True,
            submitted_url=url,
        )

    encoding = response.encoding or "utf-8"
    content = raw_bytes.decode(encoding, errors="replace")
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
        raw_bytes=raw_bytes,
        content_hash=content_hash,
        is_binary_pdf=False,
        submitted_url=url,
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


async def _latest_successful_snapshot(
    db: AsyncSession,
    source_id: uuid.UUID,
    resource_id: uuid.UUID | None,
    document_url: str | None,
) -> SchemeSourceDocument | None:
    """Return the latest non-failed snapshot strictly scoped to one target.

    Resource-scoped checks match by ``resource_id`` (never ``document_name``)
    so distinct resources sharing a filename cannot suppress each other.
    Resource-less base_url runs match by exact ``(source_id, document_url)``.
    """
    stmt = (
        select(SchemeSourceDocument)
        .where(
            SchemeSourceDocument.source_id == source_id,
            SchemeSourceDocument.processing_status.in_(("PROCESSED", "PENDING")),
            SchemeSourceDocument.error_detail.is_(None),
        )
        .order_by(
            SchemeSourceDocument.version.desc(),
            SchemeSourceDocument.retrieved_at.desc(),
            SchemeSourceDocument.created_at.desc(),
        )
        .limit(1)
    )
    if resource_id is not None:
        stmt = stmt.where(SchemeSourceDocument.resource_id == resource_id)
    else:
        stmt = stmt.where(
            SchemeSourceDocument.resource_id.is_(None),
            SchemeSourceDocument.document_url == document_url,
        )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _resolve_document_name_for_target(
    db: AsyncSession,
    source_id: uuid.UUID,
    resource_id: uuid.UUID | None,
    document_url: str,
    base_name: str,
) -> str:
    """Avoid (source_id, document_name, version) collisions across distinct resources.

    Single resources keep appending versions under ``base_name``. When another
    resource under the same source already owns ``base_name``, disambiguate with
    a short deterministic hash of the target identity so both resources keep
    clean independent version sequences.
    """
    existing = (
        await db.execute(
            select(
                SchemeSourceDocument.resource_id,
                SchemeSourceDocument.document_url,
            )
            .where(
                SchemeSourceDocument.source_id == source_id,
                SchemeSourceDocument.document_name == base_name,
            )
            .limit(25)
        )
    ).all()
    if not existing:
        return base_name

    for existing_resource_id, existing_url in existing:
        if resource_id is not None:
            if existing_resource_id != resource_id:
                suffix = hashlib.sha256(str(resource_id).encode("utf-8")).hexdigest()[:8]
                return f"{base_name[:238]}-{suffix}"
        elif existing_resource_id is not None or existing_url != document_url:
            suffix = hashlib.sha256((document_url or "").encode("utf-8")).hexdigest()[:8]
            return f"{base_name[:238]}-{suffix}"
    return base_name


async def _persist_pdf_document_and_content(
    db: AsyncSession,
    *,
    source: SchemeSource,
    raw_bytes: bytes,
    document_name: str,
    document_url: str,
    final_url: str | None,
    source_filename: str,
    ingestion_mode: str,
    resource_id: uuid.UUID | None = None,
    scheme_id: uuid.UUID | None = None,
    document_type: str | None = None,
    language: str = "en",
    published_at: date | None = None,
    http_status: int | None = None,
    content_type: str | None = "application/pdf",
) -> SchemeSourceDocument:
    """Persist a binary PDF to disk and create its DB snapshot + extracted text."""
    doc_id = uuid.uuid4()
    now = _utcnow()
    relative_path, content_hash, content_length, created_new = (
        await _store_source_pdf_file_tracked(
            source.source_id,
            doc_id,
            raw_bytes,
            filename=source_filename,
        )
    )
    safe_name = sanitize_filename(source_filename)[:255]
    if not safe_name.lower().endswith(".pdf"):
        safe_name = f"{safe_name[:251]}.pdf"

    try:
        extracted_body = ""
        ocr_engine: str | None = None
        confidence: float | None = None
        page_map_json: list[dict] | None = None
        extract_err: str | None = None

        try:
            pdf_res = await extract_pdf_document_async(raw_bytes=raw_bytes)
            extracted_body = pdf_res.text
            ocr_engine = pdf_res.ocr_engine
            confidence = pdf_res.confidence
            page_map_json = pdf_res.page_map
        except DocumentExtractionError as exc:
            # Store binary PDF safely as PENDING when digital/OCR extraction
            # cannot complete automatically (e.g. encrypted or blank scan);
            # explicit retries via /snapshots/{id}/extract handle recovery.
            extract_err = exc.detail[:2000]
            extracted_body = ""

        has_text = bool(extracted_body and extracted_body.strip())
        if has_text:
            extracted_body = sanitize_extracted_text(extracted_body)

        explicit_lang = (language or "en").strip()[:10] or "en"
        resolved_lang = (
            detect_document_language(extracted_body, fallback=explicit_lang)
            if explicit_lang == "en" and has_text
            else explicit_lang
        )

        version = await _next_document_version(db, source.source_id, document_name)
        document = SchemeSourceDocument(
            source_document_id=doc_id,
            source_id=source.source_id,
            scheme_id=scheme_id,
            document_name=document_name,
            document_url=document_url[:500],
            document_type=document_type,
            language=resolved_lang[:10] or "en",
            version=version,
            retrieved_at=now,
            published_at=published_at,
            content_hash=content_hash,
            processing_status="PROCESSED" if has_text else "PENDING",
            resource_id=resource_id,
            http_status=http_status,
            final_url=(final_url or document_url)[:1000],
            content_type=(content_type or "application/pdf")[:200],
            content_length=content_length,
            error_detail=None,
            storage_path=relative_path,
            source_filename=safe_name,
            ingestion_mode=ingestion_mode,
        )
        document._created_physical_file = created_new  # type: ignore[attr-defined]
        db.add(document)
        await db.flush()
        if has_text:
            db.add(
                SchemeSourceContent(
                    source_document_id=doc_id,
                    content_type="EXTRACTED_TEXT",
                    raw_content=extracted_body,
                    language=document.language,
                    processing_status="PROCESSED",
                    extraction_version=CURRENT_EXTRACTION_VERSION,
                    ocr_engine=ocr_engine,
                    confidence=confidence,
                    page_map_json=page_map_json,
                    retrieved_at=now,
                )
            )
            await db.flush()
    except Exception:
        if created_new:
            await run_io_bound(
                delete_physical_file,
                get_settings().document_storage_path,
                relative_path,
            )
        raise
    return document


async def ingest_manual_pdf_upload(
    db: AsyncSession,
    *,
    source: SchemeSource,
    raw_bytes: bytes,
    filename: str,
    document_name: str | None = None,
    document_type: str | None = None,
    language: str = "en",
    scheme_id: uuid.UUID | None = None,
    resource_id: uuid.UUID | None = None,
    document_url: str | None = None,
    published_at: date | None = None,
) -> SchemeSourceDocument:
    """Persist an admin-uploaded official PDF using the shared PDF storage pipeline."""
    if document_type is not None and document_type not in SCHEME_DOCUMENT_TYPES:
        raise IngestionError(
            f"document_type must be one of: {', '.join(SCHEME_DOCUMENT_TYPES)}"
        )
    safe_filename = sanitize_filename(filename or "uploaded-document.pdf")
    if not safe_filename.lower().endswith(".pdf"):
        raise IngestionError("Uploaded file must have a .pdf filename")

    base_name = (
        (document_name or "").strip()
        or Path(safe_filename).stem
        or "uploaded-document"
    )[:255]
    ref_url = (document_url or f"upload://{safe_filename}").strip()
    resolved_name = await _resolve_document_name_for_target(
        db,
        source.source_id,
        resource_id,
        ref_url,
        base_name,
    )
    return await _persist_pdf_document_and_content(
        db,
        source=source,
        raw_bytes=raw_bytes,
        document_name=resolved_name,
        document_url=ref_url,
        final_url=ref_url,
        source_filename=safe_filename,
        ingestion_mode="MANUAL_PDF_UPLOAD",
        resource_id=resource_id,
        scheme_id=scheme_id,
        document_type=document_type,
        language=language,
        published_at=published_at,
        http_status=None,
        content_type="application/pdf",
    )


async def ingest_manual_official_text(
    db: AsyncSession,
    *,
    source: SchemeSource,
    document_name: str,
    raw_text: str,
    language: str = "en",
    scheme_id: uuid.UUID | None = None,
    resource_id: uuid.UUID | None = None,
    document_type: str | None = None,
    reference_url: str | None = None,
    published_at: date | None = None,
) -> SchemeSourceDocument:
    """Persist official policy/GR text submitted directly by an admin."""
    cleaned_name = (document_name or "").strip()[:255]
    if not cleaned_name:
        raise IngestionError("document_name is required")
    cleaned_text = (raw_text or "").strip()
    if not cleaned_text:
        raise IngestionError("raw_text must not be empty")
    raw_bytes = cleaned_text.encode("utf-8")
    if len(raw_bytes) > MAX_CONTENT_BYTES:
        raise IngestionError(
            f"Text payload too large ({len(raw_bytes)} bytes > {MAX_CONTENT_BYTES})"
        )
    if document_type is not None and document_type not in SCHEME_DOCUMENT_TYPES:
        raise IngestionError(
            f"document_type must be one of: {', '.join(SCHEME_DOCUMENT_TYPES)}"
        )

    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", cleaned_name).strip("-") or "manual-text"
    doc_url = (reference_url or f"manual://official-text/{slug[:120]}").strip()
    resolved_name = await _resolve_document_name_for_target(
        db,
        source.source_id,
        resource_id,
        doc_url,
        cleaned_name,
    )
    version = await _next_document_version(db, source.source_id, resolved_name)
    now = _utcnow()
    content_hash = hashlib.sha256(raw_bytes).hexdigest()

    document = SchemeSourceDocument(
        source_id=source.source_id,
        scheme_id=scheme_id,
        document_name=resolved_name,
        document_url=doc_url[:500],
        document_type=document_type,
        language=language or "en",
        version=version,
        retrieved_at=now,
        published_at=published_at,
        content_hash=content_hash,
        processing_status="PROCESSED",
        resource_id=resource_id,
        http_status=None,
        final_url=doc_url[:1000],
        content_type="text/plain; charset=utf-8",
        content_length=len(raw_bytes),
        storage_path=None,
        source_filename=None,
        ingestion_mode="MANUAL_TEXT_SUBMISSION",
    )
    db.add(document)
    await db.flush()

    db.add(
        SchemeSourceContent(
            source_document_id=document.source_document_id,
            content_type="RAW",
            raw_content=cleaned_text,
            language=document.language,
            processing_status="PENDING",
            extraction_version="manual-v1",
            retrieved_at=now,
        )
    )
    await db.flush()
    return document


async def run_manual_fetch(
    db: AsyncSession,
    source: SchemeSource,
    scheme_id: uuid.UUID | None = None,
    *,
    resources: list[SchemeSourceResource | None] | None = None,
    force: bool = False,
    allowed_hosts: set[str] | None = None,
    request_delay_seconds: float = 0.0,
) -> SchemeIngestionRun:
    """
    Execute one manual ingestion run against `source` (or explicit `resources`).

    Creates the run row first (RUNNING), then one item per target. Uses
    ``raw_resource_url`` when present on a resource (falling back cleanly to
    ``resource_url``) so query tokens like ``str=`` remain intact on the wire.
    URL-fetched PDFs use the shared persistent storage & extraction pipeline.
    """
    targets = (
        list(resources)
        if resources is not None
        else await _ingestion_targets(db, source)
    )

    run = SchemeIngestionRun(source_id=source.source_id, status="RUNNING")
    db.add(run)
    await db.flush()  # assign ingestion_run_id before fetch side effects

    created = 0
    failed = 0
    skipped = 0
    skipped_unchanged = 0
    failures: list[str] = []
    last_request_by_origin: dict[str, float] = {}

    for target in targets:
        url = (
            (target.raw_resource_url or target.resource_url)
            if target is not None
            else source.base_url
        )
        target_resource_id = target.resource_id if target is not None else None
        item = SchemeIngestionItem(
            ingestion_run_id=run.ingestion_run_id,
            resource_id=target_resource_id,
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
            parsed_target = urlparse(url)
            origin = f"{parsed_target.scheme}://{parsed_target.netloc}"
            delay = max(0.0, min(float(request_delay_seconds), 30.0))
            elapsed = time.monotonic() - last_request_by_origin.get(origin, 0.0)
            if elapsed < delay:
                await asyncio.sleep(delay - elapsed)
            fetched = await fetch_url(url, allowed_hosts=allowed_hosts)
            last_request_by_origin[origin] = time.monotonic()
        except IngestionError as exc:
            last_request_by_origin[origin] = time.monotonic()
            item.status = "FAILED"
            item.error_detail = exc.detail
            item.http_status = exc.http_status
            item.completed_at = _utcnow()
            failed += 1
            failures.append(f"{url}: {exc.detail}")
            await db.flush()
            continue

        raw_for_hash = (
            fetched.raw_bytes
            if fetched.raw_bytes is not None
            else fetched.content.encode("utf-8")
        )
        content_hash = fetched.content_hash or hashlib.sha256(raw_for_hash).hexdigest()
        now = _utcnow()

        latest = await _latest_successful_snapshot(
            db, source.source_id, target_resource_id, url
        )
        if not force and latest is not None and latest.content_hash == content_hash:
            item.status = "SKIPPED"
            item.http_status = fetched.http_status
            item.source_document_id = latest.source_document_id
            item.error_detail = (
                "Unchanged content (SHA-256 checksum matches latest snapshot)"
            )
            item.completed_at = now
            skipped += 1
            skipped_unchanged += 1
            if target is not None:
                target.last_checked_at = now
            await db.flush()
            continue

        submitted_url = fetched.submitted_url or url
        base_name = _document_name_for(fetched.final_url or submitted_url or "")[:255]
        document_name = await _resolve_document_name_for_target(
            db,
            source.source_id,
            target_resource_id,
            submitted_url,
            base_name,
        )

        if fetched.is_binary_pdf:
            raw_pdf_bytes = fetched.raw_bytes or b""
            pdf_filename = f"{base_name or 'document'}.pdf"
            try:
                document = await _persist_pdf_document_and_content(
                    db,
                    source=source,
                    raw_bytes=raw_pdf_bytes,
                    document_name=document_name,
                    document_url=submitted_url,
                    final_url=fetched.final_url,
                    source_filename=pdf_filename,
                    ingestion_mode="URL_FETCH",
                    resource_id=target_resource_id,
                    scheme_id=scheme_id,
                    document_type=None,
                    language=(target.language if target is not None else None) or "en",
                    http_status=fetched.http_status,
                    content_type=fetched.content_type or "application/pdf",
                )
            except IngestionError as exc:
                item.status = "FAILED"
                item.error_detail = exc.detail
                item.http_status = exc.http_status or fetched.http_status
                item.completed_at = _utcnow()
                failed += 1
                failures.append(f"{url}: {exc.detail}")
                await db.flush()
                continue
        else:
            version = await _next_document_version(db, source.source_id, document_name)
            explicit_lang = (target.language if target is not None else None) or "en"
            detected_lang = explicit_lang
            extracted_html = None
            if _looks_like_html(fetched.content_type, fetched.content):
                try:
                    extracted_html = await extract_structured_html_async(
                        fetched.content
                    )
                    if explicit_lang == "en" and extracted_html:
                        detected_lang = detect_document_language(
                            extracted_html, fallback=explicit_lang
                        )
                except DocumentExtractionError:
                    extracted_html = None
            elif explicit_lang == "en":
                detected_lang = detect_document_language(
                    sanitize_extracted_text(fetched.content), fallback=explicit_lang
                )

            document = SchemeSourceDocument(
                source_id=source.source_id,
                scheme_id=scheme_id,
                document_name=document_name,
                document_url=submitted_url[:500],
                language=detected_lang[:10] or "en",
                version=version,
                retrieved_at=now,
                content_hash=content_hash,
                processing_status="PROCESSED",
                resource_id=target_resource_id,
                http_status=fetched.http_status,
                final_url=fetched.final_url[:1000],
                content_type=(fetched.content_type or "")[:200] or None,
                content_length=fetched.content_length,
                ingestion_mode="URL_FETCH",
            )
            db.add(document)
            await db.flush()  # assign source_document_id

            db.add(
                SchemeSourceContent(
                    source_document_id=document.source_document_id,
                    content_type="RAW",
                    raw_content=fetched.content,
                    language=document.language,
                    # Raw bytes are preserved verbatim.
                    processing_status="PENDING",
                    extraction_version="raw-v1",
                    retrieved_at=now,
                )
            )
            if extracted_html:
                db.add(
                    SchemeSourceContent(
                        source_document_id=document.source_document_id,
                        content_type="EXTRACTED_TEXT",
                        raw_content=extracted_html,
                        language=document.language,
                        processing_status="PROCESSED",
                        extraction_version=CURRENT_EXTRACTION_VERSION,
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
    run._skipped_unchanged = skipped_unchanged  # type: ignore[attr-defined]
    if created == 0 and (failed or (skipped and skipped_unchanged == 0)):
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
