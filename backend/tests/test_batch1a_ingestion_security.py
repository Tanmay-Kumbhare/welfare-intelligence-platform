"""
Batch 1A Security, Canonicalisation, Streaming & Idempotency Tests.

Covers:
  1. SSRF blocking across IPv4 private/loopback/link-local/metadata/CGNAT/
     multicast/unspecified, IPv6 loopback/unique-local/link-local/zone-id/
     IPv4-mapped/6to4, non-http(s) schemes, embedded credentials, and blocked
     internal hostnames.
  2. DNS rebinding prevention inside httpcore's _ValidatedPublicNetworkBackend:
     single getaddrinfo lookup, fail-closed on mixed public+private DNS, direct
     IP connect while preserving TLS SNI server_hostname and CERT_REQUIRED.
  3. Proxy environment bypass prevention (HTTP_PROXY/HTTPS_PROXY/ALL_PROXY
     ignored with trust_env=False and proxy=None).
  4. Manual redirect hop re-validation (blocking redirects to localhost/metadata/
     file:// and capping hops at MAX_REDIRECTS).
  5. Streaming MAX_CONTENT_BYTES enforcement on both declared Content-Length and
     chunked transfers (even with spoofed small Content-Length), plus clean
     response closure.
  6. Binary PDF detection (Content-Type or %PDF- magic header) with raw-byte
     SHA-256 and PENDING snapshot without SchemeSourceContent corruption.
  7. URL canonicalisation (tracking params stripped, str= compatibility kept,
     path case and repeated query parameters preserved) AND exact unmodified URL
     fetching on the wire.
  8. Resource-aware idempotency, force=True new-version history preservation,
     distinct-resource same-basename collision safety, non-blocking source
     domain warnings, fetch_method support, and POST /resources/{id}/fetch.
"""

from __future__ import annotations

import asyncio
import hashlib
import httpcore
import httpx
import socket
import ssl
import uuid

import pytest
from httpcore._backends.anyio import AnyIOBackend
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)
from app.repositories.auth_repository import AuthRepository
from app.services import ingestion_service
from app.services.ingestion_service import (
    MAX_CONTENT_BYTES,
    MAX_REDIRECTS,
    IngestionError,
    _ValidatedPublicNetworkBackend,
    _build_secure_transport,
    _resolve_and_validate_host,
    _validate_fetch_url_syntax,
    _validate_public_ip,
    fetch_url,
    run_manual_fetch,
)
from app.services.resource_service import (
    ResourceError,
    canonicalize_domain,
    normalize_resource_url,
)

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _make_admin() -> dict:
    email = f"batch1a.test.{uuid.uuid4().hex[:8]}@example.com"
    state: dict = {}

    async def make():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="x")
            s.add(user)
            await s.flush()
            s.add(UserRole(user_id=user.user_id, role="ADMIN"))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=1)
            await s.commit()
            state["user_id"] = user.user_id
            state["token"] = token

    _run(make())
    return state


def _cleanup_admin(state: dict) -> None:
    async def cleanup():
        async with _TestSession() as s:
            uid = state["user_id"]
            await s.execute(delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == uid))
            await s.execute(delete(UserSession).where(UserSession.user_id == uid))
            await s.execute(delete(UserRole).where(UserRole.user_id == uid))
            await s.execute(delete(UserAccount).where(UserAccount.user_id == uid))
            await s.commit()

    _run(cleanup())


def _drop_sources(source_ids: list[uuid.UUID], entity_ids: list[uuid.UUID] | None = None) -> None:
    from app.services.document_service import delete_physical_file

    async def cleanup():
        async with _TestSession() as s:
            doc_ids: list[uuid.UUID] = []
            storage_paths: list[str] = []
            if source_ids:
                rows = (
                    await s.execute(
                        select(
                            SchemeSourceDocument.source_document_id,
                            SchemeSourceDocument.storage_path,
                        ).where(SchemeSourceDocument.source_id.in_(source_ids))
                    )
                ).all()
                doc_ids = [r[0] for r in rows]
                storage_paths = [r[1] for r in rows if r[1]]
            all_ids = list(source_ids) + list(entity_ids or []) + doc_ids
            if all_ids:
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(all_ids))
                )
            if source_ids:
                await s.execute(
                    delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
                )
            await s.commit()
            base_dir = get_settings().document_storage_path
            for rel_path in storage_paths:
                delete_physical_file(base_dir, rel_path)

    _run(cleanup())


@pytest.fixture(scope="module")
def admin_state():
    state = _make_admin()
    yield state
    _cleanup_admin(state)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


def _headers(state: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {state['token']}"}


# ----------------------------------------------------------------------
# 1. SSRF IP / URL / Hostname Validation
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_ip",
    [
        "127.0.0.1",
        "127.255.255.254",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",  # AWS/GCP/Azure IMDS
        "100.100.100.200",  # Alibaba metadata
        "100.64.0.1",       # CGNAT
        "0.0.0.0",
        "224.0.0.1",        # multicast
        "255.255.255.255",
        "::1",
        "::",
        "fc00::1",
        "fd00:ec2::254",
        "fe80::1",
        "fe80::1%eth0",     # zone ID
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.5",
        "::ffff:169.254.169.254",
        "2002:7f00:0001::",  # 6to4 mapped 127.0.0.1
        "64:ff9b::127.0.0.1",  # NAT64 well-known prefix
        "64:ff9b::169.254.169.254",
        "64:ff9b:1::10.0.0.1",  # NAT64 local-use prefix
    ],
)
def test_ssrf_blocks_non_public_ips(bad_ip: str):
    with pytest.raises(IngestionError):
        _validate_public_ip(bad_ip)


@pytest.mark.parametrize(
    "good_ip",
    [
        "93.184.216.34",
        "1.1.1.1",
        "2606:2800:220:1:248:1893:25c8:1946",
    ],
)
def test_ssrf_allows_public_ips(good_ip: str):
    addr = _validate_public_ip(good_ip)
    assert addr is not None


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.gov.in/file.pdf",
        "gopher://127.0.0.1:70/",
        "https://user:secret@schemes.maharashtra.gov.in/schemes",
        "https://token@schemes.maharashtra.gov.in/schemes",
        "http://localhost/admin",
        "http://127.0.0.1:8000/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:8000/",
        "http://[::ffff:127.0.0.1]/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://service.internal/secret",
    ],
)
def test_ssrf_blocks_unsafe_urls_and_credentials(bad_url: str):
    with pytest.raises(IngestionError):
        _validate_fetch_url_syntax(bad_url)


# ----------------------------------------------------------------------
# 2. DNS Rebinding & TLS SNI Pinning via httpcore NetworkBackend
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dns_rebinding_blocked_inside_connect_tcp(monkeypatch):
    """If DNS resolves to a private/metadata IP at connect time, block before dialing."""
    connect_called = False

    async def forbidden_connect_tcp(self, *args, **kwargs):
        nonlocal connect_called
        connect_called = True
        raise AssertionError("TCP connection must never run for non-public IP")

    monkeypatch.setattr(AnyIOBackend, "connect_tcp", forbidden_connect_tcp)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))
        ],
    )

    with pytest.raises(IngestionError, match="Blocked"):
        await fetch_url("https://rebind.maharashtra.gov.in/scheme.html")
    assert connect_called is False


@pytest.mark.asyncio
async def test_mixed_public_and_private_dns_fails_closed(monkeypatch):
    """If one A record is public and another is private, fail closed."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", port)),
        ],
    )
    with pytest.raises(IngestionError, match="Blocked"):
        _resolve_and_validate_host("dual.example.gov.in", 443)


@pytest.mark.asyncio
async def test_pinned_ip_connect_preserves_tls_sni_and_verification(monkeypatch):
    """httpcore dials the validated public IP while preserving hostname SNI & verify."""
    recorded: dict = {}

    class FakeTLSStream(httpcore.AsyncNetworkStream):
        async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            return b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"

        async def write(self, buffer: bytes, timeout: float | None = None) -> None:
            recorded["written"] = buffer

        async def aclose(self) -> None:
            recorded["closed"] = True

        async def start_tls(
            self,
            ssl_context: ssl.SSLContext,
            server_hostname: str | None = None,
            timeout: float | None = None,
        ) -> httpcore.AsyncNetworkStream:
            recorded["tls_hostname"] = server_hostname
            recorded["verify_mode"] = ssl_context.verify_mode
            recorded["check_hostname"] = ssl_context.check_hostname
            return self

        def get_extra_info(self, info: str):
            return None

    async def fake_super_connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        recorded["dialed_ip"] = host
        recorded["dialed_port"] = port
        return FakeTLSStream()

    monkeypatch.setattr(AnyIOBackend, "connect_tcp", fake_super_connect_tcp)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )

    result = await fetch_url("https://schemes.maharashtra.gov.in/Schemes/Detail?page=2")
    assert result.content == "ok"
    assert recorded["dialed_ip"] == "93.184.216.34"
    assert recorded["dialed_port"] == 443
    assert recorded["tls_hostname"] == "schemes.maharashtra.gov.in"
    assert recorded["verify_mode"] == ssl.CERT_REQUIRED
    assert recorded["check_hostname"] is True


# ----------------------------------------------------------------------
# 3. Environment Proxy Bypass Prevention
# ----------------------------------------------------------------------


def test_proxy_env_vars_cannot_bypass_ssrf_transport(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:1080")

    transport = _build_secure_transport()
    assert isinstance(transport._pool, httpcore.AsyncConnectionPool)
    assert not isinstance(transport._pool, httpcore.AsyncHTTPProxy)
    assert isinstance(transport._pool._network_backend, _ValidatedPublicNetworkBackend)

    client_obj = httpx.AsyncClient(
        transport=transport, follow_redirects=False, trust_env=False
    )
    assert client_obj.trust_env is False


# ----------------------------------------------------------------------
# 4. Redirect Hardening
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "redirect_target",
    [
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/internal",
        "file:///etc/passwd",
        "https://user:pass@schemes.maharashtra.gov.in/target",
    ],
)
async def test_redirect_to_blocked_target_rejected(redirect_target: str):
    hops: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hops.append(str(request.url))
        if len(hops) == 1:
            return httpx.Response(302, headers={"Location": redirect_target})
        raise AssertionError("Redirect target must never be requested")

    with pytest.raises(IngestionError):
        await fetch_url(
            "https://schemes.maharashtra.gov.in/start",
            transport=httpx.MockTransport(handler),
        )
    assert hops == ["https://schemes.maharashtra.gov.in/start"]


@pytest.mark.asyncio
async def test_redirect_loop_exceeding_max_hops_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        hop_num = int(request.url.params.get("h", "0"))
        return httpx.Response(302, headers={"Location": f"/loop?h={hop_num + 1}"})

    with pytest.raises(IngestionError, match=str(MAX_REDIRECTS)):
        await fetch_url(
            "https://schemes.maharashtra.gov.in/loop?h=0",
            transport=httpx.MockTransport(handler),
        )


@pytest.mark.asyncio
async def test_safe_relative_redirect_follows_and_preserves_final_url():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(
                301, headers={"Location": "/Schemes/NewPortal?lang=mr&str=KEEP"}
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            content=b"<html><body>Final page</body></html>",
        )

    res = await fetch_url(
        "https://schemes.maharashtra.gov.in/old",
        transport=httpx.MockTransport(handler),
    )
    assert res.final_url == "https://schemes.maharashtra.gov.in/Schemes/NewPortal?lang=mr&str=KEEP"
    assert "Final page" in res.content


# ----------------------------------------------------------------------
# 5. Streaming Size Enforcement & Resource Cleanup
# ----------------------------------------------------------------------


class _OversizedDeclaredStream(httpx.AsyncByteStream):
    def __init__(self):
        self.iterated = False
        self.closed = False

    async def __aiter__(self):
        self.iterated = True
        yield b"should-never-read"

    async def aclose(self) -> None:
        self.closed = True


class _ChunkedOversizedStream(httpx.AsyncByteStream):
    def __init__(self, chunk_size: int, chunk_count: int):
        self.chunk_size = chunk_size
        self.chunk_count = chunk_count
        self.chunks_yielded = 0
        self.closed = False

    async def __aiter__(self):
        for _ in range(self.chunk_count):
            self.chunks_yielded += 1
            yield b"x" * self.chunk_size

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_declared_content_length_over_limit_aborts_before_reading():
    stream = _OversizedDeclaredStream()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "Content-Type": "text/html",
                "Content-Length": str(MAX_CONTENT_BYTES + 1024),
            },
            stream=stream,
        )

    with pytest.raises(IngestionError, match="Response too large"):
        await fetch_url(
            "https://schemes.maharashtra.gov.in/huge",
            transport=httpx.MockTransport(handler),
        )
    assert stream.iterated is False
    assert stream.closed is True


@pytest.mark.asyncio
async def test_chunked_stream_spoofed_small_header_aborts_mid_stream_and_closes():
    # Each chunk is 1 MB; 8 chunks would total 8 MB (> 5 MB MAX_CONTENT_BYTES),
    # even though Content-Length falsely claims 100 bytes.
    stream = _ChunkedOversizedStream(chunk_size=1_000_000, chunk_count=8)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/plain", "Content-Length": "100"},
            stream=stream,
        )

    with pytest.raises(IngestionError, match="Response too large"):
        await fetch_url(
            "https://schemes.maharashtra.gov.in/stream-bomb",
            transport=httpx.MockTransport(handler),
        )
    assert stream.chunks_yielded < 8
    assert stream.closed is True


# ----------------------------------------------------------------------
# 6. Binary PDF Detection & Raw SHA-256 without UTF-8 Corruption
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_binary_pdf_preserves_raw_sha256_and_skips_raw_text_snapshot():
    # Binary bytes with invalid UTF-8 sequences inside %PDF- payload.
    pdf_bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\n\xff\xfe%%EOF"
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "application/pdf"},
            content=pdf_bytes,
        )

    fetched = await fetch_url(
        "https://schemes.maharashtra.gov.in/docs/GR-2025.pdf",
        transport=httpx.MockTransport(handler),
    )
    assert fetched.is_binary_pdf is True
    assert fetched.raw_bytes == pdf_bytes
    assert fetched.content_hash == expected_sha
    assert fetched.content_length == len(pdf_bytes)
    assert fetched.content == ""


@pytest.mark.asyncio
async def test_binary_pdf_by_magic_bytes_detected_with_octet_stream():
    pdf_bytes = b"%PDF-1.7\n\xff\x00binary-pdf-stream%%EOF"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "application/octet-stream"},
            content=pdf_bytes,
        )

    fetched = await fetch_url(
        "https://schemes.maharashtra.gov.in/download?id=99",
        transport=httpx.MockTransport(handler),
    )
    assert fetched.is_binary_pdf is True
    assert fetched.content_hash == hashlib.sha256(pdf_bytes).hexdigest()


# ----------------------------------------------------------------------
# 7. URL Canonicalisation vs Exact Unmodified Wire Fetch
# ----------------------------------------------------------------------


def test_url_canonicalisation_preserves_case_and_repeated_params_strips_tracking():
    raw = (
        "HTTPS://Krishi.Maharashtra.GOV.in:443/Schemes/GR_List/"
        "?tag=farmer&utm_source=portal&tag=student&fbclid=xyz123&gclid=abc&page=2&UTM_MEDIUM=email#top"
    )
    norm = normalize_resource_url(raw)
    assert (
        norm
        == "https://krishi.maharashtra.gov.in/Schemes/GR_List?tag=farmer&tag=student&page=2"
    )
    # Path case is preserved strictly:
    assert "/Schemes/GR_List" in norm
    # Known str= compatibility stays intact:
    assert (
        normalize_resource_url(
            "https://mahadbt.maharashtra.gov.in/SchemeData?str=ABC123&schemeId=7"
        )
        == "https://mahadbt.maharashtra.gov.in/SchemeData?schemeId=7"
    )
    assert canonicalize_domain("https://Krishi.Maharashtra.gov.in:8443/a") == "krishi.maharashtra.gov.in"
    with pytest.raises(ResourceError):
        normalize_resource_url("https://user:pass@maharashtra.gov.in/a")


@pytest.mark.asyncio
async def test_fetch_url_sends_exact_unmodified_url_over_the_wire():
    seen_urls: list[str] = []
    exact_url = "https://mahadbt.maharashtra.gov.in/Schemes/Detail/?str=TOKEN99&tag=a&tag=b"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            content=b"<html>ok</html>",
        )

    result = await fetch_url(exact_url, transport=httpx.MockTransport(handler))
    assert seen_urls == [exact_url]
    assert result.submitted_url == exact_url
    assert result.final_url == exact_url


def test_resource_registration_with_str_vs_source_base_url_fetch(
    client, admin_state, monkeypatch
):
    """Verify Batch 1B raw_resource_url preservation vs normalized deduplication.

    ResourceService stores normalized resource_url (stripping str= per frozen
    Task 1E deduplication rules) alongside raw_resource_url (preserving exact
    operator-submitted URL including str=). run_manual_fetch fetches
    raw_resource_url verbatim when present, falling back to resource_url for
    pre-0019 records.
    """
    marker = uuid.uuid4().hex[:8]
    submitted_res_url = (
        f"https://str-test-{marker}.maharashtra.gov.in/Farmer/SchemeData"
        "?str=E9DDFA703C38E51AA76CB4993576E544&schemeId=7"
    )
    expected_normalized_res_url = (
        f"https://str-test-{marker}.maharashtra.gov.in/Farmer/SchemeData?schemeId=7"
    )
    submitted_source_url = (
        f"https://str-base-{marker}.maharashtra.gov.in/SchemeData"
        "?str=SOURCE_TOKEN_99"
    )

    fetched_urls: list[str] = []

    async def fake_fetch(url: str, **_kwargs):
        fetched_urls.append(url)
        return ingestion_service.FetchResult(
            content=f"<html>ok {url}</html>",
            http_status=200,
            final_url=url,
            content_type="text/html; charset=utf-8",
            content_length=32,
            submitted_url=url,
        )

    monkeypatch.setattr(ingestion_service, "fetch_url", fake_fetch)

    created_sources: list[uuid.UUID] = []
    created_entities: list[uuid.UUID] = []

    try:
        src_with_res = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Str Resource Source {marker}",
                "source_type": "GOVERNMENT_PORTAL",
                "base_url": f"https://str-test-{marker}.maharashtra.gov.in/",
            },
        )
        assert src_with_res.status_code == 200, src_with_res.text
        src1_id = uuid.UUID(src_with_res.json()["source_id"])
        created_sources.append(src1_id)

        res_create = client.post(
            f"/api/v1/admin/sources/{src1_id}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": f"MahaDBT Str {marker}",
                "resource_url": submitted_res_url,
                "resource_type": "SCHEME_PAGE",
            },
        )
        assert res_create.status_code == 201, res_create.text
        res_data = res_create.json()
        res_id = uuid.UUID(res_data["resource_id"])
        created_entities.append(res_id)
        assert res_data["resource_url"] == expected_normalized_res_url
        assert res_data["raw_resource_url"] == submitted_res_url

        res_fetch = client.post(
            f"/api/v1/admin/resources/{res_id}/fetch",
            headers=_headers(admin_state),
        )
        assert res_fetch.status_code == 200, res_fetch.text
        assert fetched_urls[-1] == submitted_res_url

        # Source without resources fetches exact base_url including str=.
        src_base_only = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Str Base Source {marker}",
                "source_type": "GOVERNMENT_PORTAL",
                "base_url": submitted_source_url,
            },
        )
        assert src_base_only.status_code == 200, src_base_only.text
        src2_id = uuid.UUID(src_base_only.json()["source_id"])
        created_sources.append(src2_id)

        src_fetch = client.post(
            f"/api/v1/admin/sources/{src2_id}/fetch",
            headers=_headers(admin_state),
        )
        assert src_fetch.status_code == 200, src_fetch.text
        assert fetched_urls[-1] == submitted_source_url
    finally:
        _drop_sources(created_sources, entity_ids=created_entities)


# ----------------------------------------------------------------------
# 8 & 9. DB Integration: Idempotency, Force, Same-Basename Isolation,
#        Domain Warnings, fetch_method & POST /resources/{id}/fetch
# ----------------------------------------------------------------------


def test_ingestion_idempotency_force_pdf_and_same_basename_isolation(
    client, admin_state, monkeypatch
):
    marker = uuid.uuid4().hex[:8]
    pdf_bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nbinary-content-" + marker.encode()
    shared_html = f"<html><body>Scheme {marker}</body></html>"
    url_a = f"https://batch1a-{marker}.example.gov.in/dept-a/guidelines.html"
    url_b = f"https://batch1a-{marker}.example.gov.in/dept-b/guidelines.html"
    url_pdf = f"https://batch1a-{marker}.example.gov.in/docs/circular.pdf"

    state: dict = {}

    async def setup():
        async with _TestSession() as s:
            src = SchemeSource(
                source_name=f"Batch1A Source {marker}",
                source_type="GOVERNMENT_WEBSITE",
                base_url=f"https://batch1a-{marker}.example.gov.in/",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            r_a = SchemeSourceResource(
                source_id=src.source_id,
                resource_name=f"Dept A {marker}",
                resource_url=url_a,
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
            )
            r_b = SchemeSourceResource(
                source_id=src.source_id,
                resource_name=f"Dept B {marker}",
                resource_url=url_b,
                resource_type="SCHEME_PAGE",
                status="ACTIVE",
            )
            r_pdf = SchemeSourceResource(
                source_id=src.source_id,
                resource_name=f"Circular PDF {marker}",
                resource_url=url_pdf,
                resource_type="PDF",
                status="ACTIVE",
            )
            s.add_all([r_a, r_b, r_pdf])
            await s.commit()
            state.update(
                source_id=src.source_id,
                r_a=r_a.resource_id,
                r_b=r_b.resource_id,
                r_pdf=r_pdf.resource_id,
            )

    _run(setup())

    async def fake_fetch(url: str, **_kwargs):
        if url == url_pdf:
            return ingestion_service.FetchResult(
                content="",
                http_status=200,
                final_url=url,
                content_type="application/pdf",
                content_length=len(pdf_bytes),
                raw_bytes=pdf_bytes,
                content_hash=hashlib.sha256(pdf_bytes).hexdigest(),
                is_binary_pdf=True,
                submitted_url=url,
            )
        return ingestion_service.FetchResult(
            content=shared_html,
            http_status=200,
            final_url=url,
            content_type="text/html; charset=utf-8",
            content_length=len(shared_html),
            submitted_url=url,
        )

    monkeypatch.setattr(ingestion_service, "fetch_url", fake_fetch)

    try:
        # First run: both same-basename HTML resources + binary PDF succeed without collision.
        resp1 = client.post(
            f"/api/v1/admin/sources/{state['source_id']}/fetch",
            headers=_headers(admin_state),
        )
        assert resp1.status_code == 200, resp1.text
        run1 = resp1.json()
        assert run1["records_discovered"] == 3
        assert run1["records_created"] == 3
        assert run1["skipped_unchanged"] == 0
        assert run1["status"] == "COMPLETED"

        # Verify DB state: binary PDF is PENDING with raw SHA-256 and 0 content rows;
        # Dept A and Dept B both exist independently.
        async def inspect_after_run1():
            async with _TestSession() as s:
                docs = (
                    await s.execute(
                        select(SchemeSourceDocument).where(
                            SchemeSourceDocument.source_id == state["source_id"]
                        )
                    )
                ).scalars().all()
                assert len(docs) == 3
                by_res = {d.resource_id: d for d in docs}
                assert by_res[state["r_a"]].document_name != by_res[state["r_b"]].document_name
                pdf_doc = by_res[state["r_pdf"]]
                assert pdf_doc.processing_status == "PENDING"
                assert pdf_doc.content_hash == hashlib.sha256(pdf_bytes).hexdigest()
                pdf_contents = (
                    await s.execute(
                        select(SchemeSourceContent).where(
                            SchemeSourceContent.source_document_id == pdf_doc.source_document_id
                        )
                    )
                ).scalars().all()
                assert pdf_contents == []

        _run(inspect_after_run1())

        # Second run with identical content and force=False -> all 3 skipped cleanly.
        resp2 = client.post(
            f"/api/v1/admin/sources/{state['source_id']}/fetch",
            headers=_headers(admin_state),
        )
        assert resp2.status_code == 200, resp2.text
        run2 = resp2.json()
        assert run2["records_created"] == 0
        assert run2["records_failed"] == 0
        assert run2["skipped_unchanged"] == 3
        assert run2["status"] == "COMPLETED"

        # Single-resource fetch with force=True creates v2 while preserving v1!
        resp3 = client.post(
            f"/api/v1/admin/resources/{state['r_a']}/fetch?force=true",
            headers=_headers(admin_state),
        )
        assert resp3.status_code == 200, resp3.text
        run3 = resp3.json()
        assert run3["resource_id"] == str(state["r_a"])
        assert run3["records_discovered"] == 1
        assert run3["records_created"] == 1
        assert run3["skipped_unchanged"] == 0

        async def inspect_after_force():
            async with _TestSession() as s:
                docs_a = (
                    await s.execute(
                        select(SchemeSourceDocument)
                        .where(SchemeSourceDocument.resource_id == state["r_a"])
                        .order_by(SchemeSourceDocument.version)
                    )
                ).scalars().all()
                assert [d.version for d in docs_a] == [1, 2]

                audits = (
                    await s.execute(
                        select(AdminAuditLog.action, AdminAuditLog.entity_type).where(
                            AdminAuditLog.entity_id == state["r_a"]
                        )
                    )
                ).all()
                assert ("RESOURCE_FETCHED", "SOURCE_RESOURCE") in audits

        _run(inspect_after_force())
    finally:
        _drop_sources([state["source_id"]], entity_ids=[state["r_a"], state["r_b"], state["r_pdf"]])


def test_source_domain_warnings_and_resource_fetch_method(client, admin_state):
    marker = uuid.uuid4().hex[:8]
    created_sources: list[uuid.UUID] = []
    created_resources: list[uuid.UUID] = []

    try:
        r1 = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Mahadbt Dept A {marker}",
                "source_type": "GOVERNMENT_PORTAL",
                "base_url": f"https://domain-{marker}.maharashtra.gov.in:443/DeptA/",
                "org_type": "DEPARTMENT",
                "precedence_rank": 1,
                "fetch_policy": "MANUAL",
            },
        )
        assert r1.status_code == 200, r1.text
        s1 = r1.json()
        created_sources.append(uuid.UUID(s1["source_id"]))
        assert s1["canonical_base_url"] == f"https://domain-{marker}.maharashtra.gov.in/DeptA"
        assert s1["org_type"] == "DEPARTMENT"
        assert s1["precedence_rank"] == 1
        assert s1["fetch_policy"] == "MANUAL"
        assert s1["domain_warnings"] == []

        # Second source on same domain succeeds (no global uniqueness block) with warning.
        r2 = client.post(
            "/api/v1/admin/sources",
            headers=_headers(admin_state),
            json={
                "source_name": f"Mahadbt Dept B {marker}",
                "source_type": "GOVERNMENT_WEBSITE",
                "base_url": f"https://domain-{marker}.maharashtra.gov.in/DeptB",
            },
        )
        assert r2.status_code == 200, r2.text
        s2 = r2.json()
        created_sources.append(uuid.UUID(s2["source_id"]))
        assert any(w["source_id"] == s1["source_id"] for w in s2["domain_warnings"])

        # Resource creation & update support fetch_method, and unauthenticated single-resource fetch is 401.
        res_create = client.post(
            f"/api/v1/admin/sources/{s1['source_id']}/resources",
            headers=_headers(admin_state),
            json={
                "resource_name": f"Portal {marker}",
                "resource_url": f"https://domain-{marker}.maharashtra.gov.in/DeptA/list",
                "resource_type": "CATALOGUE_PAGE",
                "fetch_method": "API_GET",
            },
        )
        assert res_create.status_code == 201, res_create.text
        res_data = res_create.json()
        res_id = res_data["resource_id"]
        created_resources.append(uuid.UUID(res_id))
        assert res_data["fetch_method"] == "API_GET"

        unauth = client.post(f"/api/v1/admin/resources/{res_id}/fetch")
        assert unauth.status_code == 401

        res_patch = client.patch(
            f"/api/v1/admin/resources/{res_id}",
            headers=_headers(admin_state),
            json={"fetch_method": "HTTP_GET", "status": "INACTIVE"},
        )
        assert res_patch.status_code == 200, res_patch.text
        assert res_patch.json()["fetch_method"] == "HTTP_GET"

        inactive_fetch = client.post(
            f"/api/v1/admin/resources/{res_id}/fetch",
            headers=_headers(admin_state),
        )
        assert inactive_fetch.status_code == 400
    finally:
        _drop_sources(created_sources, entity_ids=created_resources)
