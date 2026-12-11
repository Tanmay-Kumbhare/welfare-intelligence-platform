"""
Session token security and sliding-window auth rate limiting utilities.

Raw session tokens are issued to the client; only a secure SHA-256 hash
is stored in the database.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.config import get_settings


def issue_raw_token() -> str:
    """Generate a high-entropy URL-safe random token for the client."""
    return secrets.token_urlsafe(48)


def hash_session_token(token: str) -> str:
    """Compute the SHA-256 digest of a raw token for database storage/lookup."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthRateLimiter:
    """Thread-safe sliding-window rate limiter for auth endpoints."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        if max_requests <= 0 or window_seconds <= 0:
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts. Please wait a minute and try again.",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


auth_rate_limiter = AuthRateLimiter()


def client_ip_for_rate_limit(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def enforce_auth_rate_limit(request: Request) -> None:
    """FastAPI dependency enforcing sliding-window limits on login/register/OAuth endpoints."""
    settings = get_settings()
    if getattr(settings, "is_testing", False) and not request.headers.get("x-enforce-rate-limit"):
        return
    max_req = int(getattr(settings, "AUTH_RATE_LIMIT_REQUESTS", 15))
    win_sec = int(getattr(settings, "AUTH_RATE_LIMIT_WINDOW_SECONDS", 60))
    ip = client_ip_for_rate_limit(request)
    route_key = f"{request.url.path}:{ip}"
    auth_rate_limiter.check(route_key, max_requests=max_req, window_seconds=win_sec)
