"""Lifecycle-managed shared httpx.AsyncClient pool bound per asyncio event loop.

Reuses persistent HTTP/HTTPS connection pools across Gemini, Groq, Vision, and
Google Cloud Translation requests within the active FastAPI worker event loop
while remaining safe under strict per-test pytest event loops and lifespan shutdown.
"""

from __future__ import annotations

import asyncio
import threading
import weakref

import httpx

_DEFAULT_LIMITS = httpx.Limits(
    max_connections=32,
    max_keepalive_connections=16,
    keepalive_expiry=30.0,
)
_DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)

_clients_lock = threading.Lock()
_clients_by_loop: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)


def get_shared_async_client() -> httpx.AsyncClient:
    """
    Return the shared open `httpx.AsyncClient` for the current running event loop,
    creating one lazily if needed or if an earlier client was closed.
    """
    loop = asyncio.get_running_loop()
    with _clients_lock:
        client = _clients_by_loop.get(loop)
        if client is not None and not client.is_closed:
            return client
        client = httpx.AsyncClient(
            limits=_DEFAULT_LIMITS,
            timeout=_DEFAULT_TIMEOUT,
        )
        _clients_by_loop[loop] = client
        return client


async def close_shared_async_clients() -> int:
    """
    Close all open shared `httpx.AsyncClient` instances bound to active/current loops.
    Should be invoked during FastAPI lifespan shutdown.
    """
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    to_close: list[httpx.AsyncClient] = []
    with _clients_lock:
        if current_loop is not None:
            current_client = _clients_by_loop.pop(current_loop, None)
            if current_client is not None and not current_client.is_closed:
                to_close.append(current_client)
        # Also drain any remaining closed loops' references cleanly
        stale_loops = [
            lp for lp, cl in list(_clients_by_loop.items())
            if lp.is_closed() or cl.is_closed
        ]
        for lp in stale_loops:
            _clients_by_loop.pop(lp, None)

    closed = 0
    for client in to_close:
        if not client.is_closed:
            await client.aclose()
            closed += 1
    return closed
