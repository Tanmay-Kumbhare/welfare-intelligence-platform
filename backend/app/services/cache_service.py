"""
Dedicated Redis Cache Service for VidyaSetu.

Provides async Redis caching with:
  - Cache-aside read/write helpers
  - JSON serialization for Pydantic models, dicts, lists, UUIDs, datetimes
  - Graceful Redis connection failure handling (bypasses cache to PostgreSQL)
  - Structured logging for cache hits, misses, sets, and invalidations
  - Centralized key builders and invalidation hooks
"""

import asyncio
import inspect
import json
import logging
import random
import time as _time
import uuid
import weakref
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any, Awaitable, Callable, Optional, Sequence
from urllib.parse import urlparse

import redis.asyncio as aioredis
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
    MaxConnectionsError,
)
from pydantic import BaseModel

from app.auth.crypto import decrypt_field, encrypt_field
from app.config import get_settings

logger = logging.getLogger(__name__)

# Key prefixes following the project specification
PREFIX = "vidyasetu"
KEY_SCHEMES_LIST = f"{PREFIX}:schemes:list"
KEY_FORMS_LIST_PREFIX = f"{PREFIX}:forms:list"
PREFIX_SCHEMES = f"{PREFIX}:schemes:"
PREFIX_FORMS = f"{PREFIX}:forms:"
PREFIX_CITIZENS = f"{PREFIX}:citizens:"
PREFIX_CITIZEN_FACTS = f"{PREFIX}:citizen_facts:"
PREFIX_ELIGIBILITY = f"{PREFIX}:eligibility:"
PREFIX_RECOMMENDATIONS = f"{PREFIX}:recommendations:"
RECOMMENDATIONS_CACHE_VERSION = "v1"
RECOMMENDATIONS_CACHE_TTL_SECONDS = 45
PREFIX_ADMIN_STATS = f"{PREFIX}:admin:stats:"
ADMIN_STATS_CACHE_VERSION = "v1"
ADMIN_STATS_CACHE_TTL_SECONDS = 20

# Generation / epoch keys for atomic anti-stale write-back protection
KEY_ADMIN_STATS_EPOCH = f"{PREFIX}:epoch:admin:stats"
KEY_SCHEMES_EPOCH = f"{PREFIX}:epoch:schemes"
KEY_RECOMMENDATIONS_GLOBAL_EPOCH = f"{PREFIX}:epoch:recommendations:global"
PREFIX_RECOMMENDATIONS_CITIZEN_EPOCH = f"{PREFIX}:epoch:recommendations:citizen:"
PREFIX_LOCK = f"{PREFIX}:lock:"

_SET_IF_EPOCH_LUA = """
for i = 2, #KEYS do
  local cur = redis.call("get", KEYS[i])
  if not cur then
    cur = "0"
  end
  if tostring(cur) ~= tostring(ARGV[i + 1]) then
    return 0
  end
end
redis.call("set", KEYS[1], ARGV[1], "EX", tonumber(ARGV[2]))
return 1
"""

_RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
  return redis.call("del", KEYS[1])
end
return 0
"""


def _sanitize_redis_target(redis_url: str) -> dict[str, Any]:
    """Extract safe connection metadata without exposing credentials or full URLs."""
    try:
        parsed = urlparse(redis_url)
        db_raw = (parsed.path or "").lstrip("/")
        return {
            "host": parsed.hostname,
            "port": parsed.port or 6379,
            "db": db_raw or "0",
        }
    except Exception:
        return {"host": None, "port": None, "db": None}


class JSONEncoder(json.JSONEncoder):
    """Custom JSON encoder supporting Pydantic models, UUIDs, dates, decimals, and enums."""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, BaseModel):
            return obj.model_dump(mode="json")
        if isinstance(obj, uuid.UUID):
            return str(obj)
        if isinstance(obj, (datetime, date, time)):
            return obj.isoformat()
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, Enum):
            return obj.value
        if hasattr(obj, "__dict__"):
            return obj.__dict__
        return super().default(obj)


def _is_sensitive_cache_key(key: str) -> bool:
    return key.startswith((PREFIX_CITIZENS, PREFIX_CITIZEN_FACTS, PREFIX_ELIGIBILITY))


def _serialize(value: Any, *, encrypt: bool = False) -> str:
    raw = json.dumps(value, cls=JSONEncoder)
    if encrypt:
        return json.dumps({"_vsetu_enc": encrypt_field(raw, context="redis_cache")})
    return raw


def _deserialize(payload: str) -> Any:
    parsed = json.loads(payload)
    if isinstance(parsed, dict) and "_vsetu_enc" in parsed and len(parsed) == 1:
        decrypted = decrypt_field(parsed["_vsetu_enc"], context="redis_cache")
        return json.loads(decrypted) if decrypted is not None else None
    return parsed


def _is_pool_exhaustion_error(exc: Exception) -> bool:
    """Return True when failure came from local Redis pool saturation, not transport outage."""
    if isinstance(exc, MaxConnectionsError):
        return True
    return isinstance(exc, RedisConnectionError) and "No connection available" in str(exc)


class RedisCacheService:
    """Async Redis cache service with graceful degradation and metric tracking."""

    def __init__(self, outage_cooldown_seconds: float = 2.0) -> None:
        self._client: Optional[aioredis.Redis] = None
        self._pool: Optional[aioredis.ConnectionPool] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client_url: Optional[str] = None
        self._client_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
            weakref.WeakKeyDictionary()
        )
        self._local_inflight: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, dict[str, Any]]
        ] = weakref.WeakKeyDictionary()
        self._outage_cooldown_seconds: float = outage_cooldown_seconds
        self._outage_until: float = 0.0
        self._hits = 0
        self._misses = 0
        self._sets = 0
        self._errors = 0
        self._pool_exhaustions = 0
        self._invalidations = 0
        self._stale_write_skips = 0
        self._lock_acquires = 0
        self._lock_contentions = 0
        self._lock_timeouts = 0
        self._circuit_open_bypasses = 0

    def _is_circuit_open(self) -> bool:
        return self._outage_until > 0.0 and _time.monotonic() < self._outage_until

    def _record_success(self) -> None:
        if self._outage_until != 0.0:
            self._outage_until = 0.0

    def _handle_redis_error(self, op: str, exc: Exception, key: str = "") -> None:
        self._errors += 1
        target_info = f" key={key}" if key else ""
        if _is_pool_exhaustion_error(exc):
            self._pool_exhaustions += 1
            logger.warning(
                "Redis connection pool saturated on %s%s: %s (bypassing cache without tripping circuit breaker)",
                op,
                target_info,
                type(exc).__name__,
            )
            return
        if isinstance(exc, (aioredis.RedisError, TimeoutError, OSError)) and self._outage_cooldown_seconds > 0:
            self._outage_until = _time.monotonic() + self._outage_cooldown_seconds
        logger.warning("Redis cache error on %s%s: %s (bypassing cache)", op, target_info, type(exc).__name__)

    def _get_client_lock(self, loop: Optional[asyncio.AbstractEventLoop]) -> Optional[asyncio.Lock]:
        if loop is None:
            return None
        lock = self._client_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._client_locks[loop] = lock
        return lock

    def _get_loop_inflight(
        self, loop: Optional[asyncio.AbstractEventLoop]
    ) -> Optional[dict[str, dict[str, Any]]]:
        if loop is None:
            return None
        inflight = self._local_inflight.get(loop)
        if inflight is None:
            inflight = {}
            self._local_inflight[loop] = inflight
        return inflight

    @property
    def enabled(self) -> bool:
        try:
            settings = get_settings()
            return bool(getattr(settings, "REDIS_CACHE_ENABLED", True) and getattr(settings, "CACHE_ENABLED", True))
        except Exception:
            return True

    @property
    def redis_url(self) -> str:
        try:
            return str(getattr(get_settings(), "REDIS_URL", "redis://localhost:6379/0"))
        except Exception:
            return "redis://localhost:6379/0"

    async def get_client(self, *, bypass_circuit: bool = False) -> Optional[aioredis.Redis]:
        """Lazy-initialize or return existing Redis client safely across concurrent coroutines."""
        if not self.enabled:
            return None
        if not bypass_circuit and self._is_circuit_open():
            self._circuit_open_bypasses += 1
            return None
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        target_url = self.redis_url
        if (
            self._client is not None
            and self._loop == current_loop
            and self._client_url == target_url
        ):
            return self._client

        lock = self._get_client_lock(current_loop)
        if lock is not None:
            async with lock:
                if (
                    self._client is not None
                    and self._loop == current_loop
                    and self._client_url == target_url
                ):
                    return self._client
                return self._create_client_unlocked(current_loop, target_url)
        return self._create_client_unlocked(current_loop, target_url)

    def _pool_config(self) -> tuple[int, bool, float, float, float]:
        try:
            settings = get_settings()
            max_conn = max(1, int(getattr(settings, "REDIS_POOL_MAX_CONNECTIONS", 64)))
            blocking = bool(getattr(settings, "REDIS_POOL_BLOCKING", True))
            pool_timeout = max(0.01, float(getattr(settings, "REDIS_POOL_TIMEOUT_SECONDS", 0.25)))
            sock_connect = max(0.05, float(getattr(settings, "REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 0.5)))
            sock_timeout = max(0.1, float(getattr(settings, "REDIS_SOCKET_TIMEOUT_SECONDS", 1.5)))
            return max_conn, blocking, pool_timeout, sock_connect, sock_timeout
        except Exception:
            return 64, True, 0.25, 0.5, 1.5

    def _pool_metrics(self) -> dict[str, Any]:
        pool = self._pool
        if pool is None:
            return {
                "pool_type": None,
                "pool_max_connections": None,
                "pool_in_use_connections": 0,
                "pool_available_connections": 0,
            }
        in_use = len(getattr(pool, "_in_use_connections", ()) or ())
        avail = len(getattr(pool, "_available_connections", ()) or ())
        return {
            "pool_type": type(pool).__name__,
            "pool_max_connections": getattr(pool, "max_connections", None),
            "pool_in_use_connections": in_use,
            "pool_available_connections": avail,
        }

    def _create_client_unlocked(
        self,
        current_loop: Optional[asyncio.AbstractEventLoop],
        target_url: Optional[str] = None,
    ) -> Optional[aioredis.Redis]:
        url = target_url or self.redis_url
        max_conn, blocking, pool_timeout, sock_connect, sock_timeout = self._pool_config()
        try:
            if blocking:
                self._pool = aioredis.BlockingConnectionPool.from_url(
                    url,
                    encoding="utf-8",
                    decode_responses=True,
                    max_connections=max_conn,
                    timeout=pool_timeout,
                    socket_connect_timeout=sock_connect,
                    socket_timeout=sock_timeout,
                )
            else:
                self._pool = aioredis.ConnectionPool.from_url(
                    url,
                    encoding="utf-8",
                    decode_responses=True,
                    max_connections=max_conn,
                    socket_connect_timeout=sock_connect,
                    socket_timeout=sock_timeout,
                )
            self._client = aioredis.Redis(connection_pool=self._pool)
            self._loop = current_loop
            self._client_url = url
            return self._client
        except Exception as exc:
            self._handle_redis_error("INIT", exc)
            return None

    async def close(self) -> None:
        """Close connection pool cleanly during application shutdown."""
        self._outage_until = 0.0
        self._client_url = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception as exc:
                logger.warning("Error closing Redis client: %s", type(exc).__name__)
            self._client = None
        if self._pool is not None:
            try:
                await self._pool.disconnect()
            except Exception as exc:
                logger.warning("Error closing Redis pool: %s", type(exc).__name__)
            self._pool = None

    async def get(self, key: str, *, count_miss: bool = True) -> Optional[Any]:
        """
        Fetch deserialized value from Redis.
        Returns None on cache miss, expiry, Redis failure, or if cache is disabled.
        """
        if not self.enabled:
            return None
        try:
            client = await self.get_client()
            if client is None:
                return None
            raw = await client.get(key)
            self._record_success()
            if raw is None:
                if count_miss:
                    self._misses += 1
                    logger.info("CACHE MISS key=%s", key)
                return None
            self._hits += 1
            logger.info("CACHE HIT  key=%s", key)
            return _deserialize(raw)
        except Exception as exc:
            self._handle_redis_error("GET", exc, key=key)
            return None

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> bool:
        """
        Store serialized JSON value in Redis with TTL.
        Returns True on success, False on failure.
        """
        if not self.enabled:
            return False
        try:
            client = await self.get_client()
            if client is None:
                return False
            if ttl is None:
                try:
                    ttl = int(get_settings().CACHE_TTL_SECONDS)
                except Exception:
                    ttl = 300
            if ttl <= 0:
                return False
            payload = _serialize(value, encrypt=_is_sensitive_cache_key(key))
            await client.set(key, payload, ex=ttl)
            self._record_success()
            self._sets += 1
            logger.info("CACHE SET  key=%s ttl=%s", key, ttl)
            return True
        except Exception as exc:
            self._handle_redis_error("SET", exc, key=key)
            return False

    async def mget(
        self,
        keys: Sequence[str],
        *,
        count_stats: bool = True,
        chunk_size: int = 500,
    ) -> list[Optional[Any]]:
        """
        Fetch multiple deserialized values from Redis via chunked MGET calls.
        Returns a positional list aligned with `keys` (`None` on miss/error/outage).
        """
        key_list = list(keys)
        if not key_list:
            return []
        if not self.enabled:
            return [None] * len(key_list)
        try:
            client = await self.get_client()
            if client is None:
                return [None] * len(key_list)
            step = max(1, int(chunk_size))
            results: list[Optional[Any]] = []
            for start in range(0, len(key_list), step):
                chunk = key_list[start : start + step]
                raw_vals = await client.mget(*chunk)
                self._record_success()
                for raw in raw_vals:
                    if raw is None:
                        if count_stats:
                            self._misses += 1
                        results.append(None)
                        continue
                    try:
                        val = _deserialize(raw)
                        if count_stats:
                            self._hits += 1
                        results.append(val)
                    except Exception:
                        if count_stats:
                            self._misses += 1
                        results.append(None)
            return results
        except Exception as exc:
            self._handle_redis_error("MGET", exc)
            return [None] * len(key_list)

    async def set_many(
        self,
        items: dict[str, Any] | Sequence[tuple[str, Any]],
        ttl: Optional[int] = None,
        *,
        chunk_size: int = 500,
    ) -> int:
        """
        Store multiple JSON-serialized key/value pairs using chunked non-transactional pipelines.
        Returns the count of keys successfully written.
        """
        pairs = list(items.items()) if isinstance(items, dict) else list(items)
        if not pairs or not self.enabled:
            return 0
        if ttl is None:
            try:
                ttl = int(get_settings().CACHE_TTL_SECONDS)
            except Exception:
                ttl = 300
        if ttl <= 0:
            return 0
        try:
            client = await self.get_client()
            if client is None:
                return 0
            serialized = [(k, _serialize(v)) for k, v in pairs]
            step = max(1, int(chunk_size))
            written = 0
            for start in range(0, len(serialized), step):
                chunk = serialized[start : start + step]
                async with client.pipeline(transaction=False) as pipe:
                    for key, payload in chunk:
                        pipe.set(key, payload, ex=ttl)
                    await pipe.execute()
                self._record_success()
                self._sets += len(chunk)
                written += len(chunk)
            return written
        except Exception as exc:
            self._handle_redis_error("SET_MANY", exc)
            return 0

    async def get_epochs(self, *epoch_keys: str) -> Optional[tuple[str, ...]]:
        """Read current generation epochs from Redis. Returns None when cache is disabled/unavailable."""
        if not self.enabled or not epoch_keys:
            return None if not self.enabled else ()
        try:
            client = await self.get_client()
            if client is None:
                return None
            if len(epoch_keys) == 1:
                raw = await client.get(epoch_keys[0])
                self._record_success()
                return (str(raw) if raw is not None else "0",)
            values = await client.mget(*epoch_keys)
            self._record_success()
            return tuple(str(v) if v is not None else "0" for v in values)
        except Exception as exc:
            self._handle_redis_error("GET_EPOCHS", exc)
            return None

    async def get_epoch(self, epoch_key: str) -> Optional[str]:
        epochs = await self.get_epochs(epoch_key)
        return epochs[0] if epochs else None

    async def bump_epoch(self, *epoch_keys: str) -> int:
        """Advance generation counters in Redis so in-flight older reads cannot populate stale values."""
        if not self.enabled or not epoch_keys:
            return 0
        try:
            client = await self.get_client()
            if client is None:
                return 0
            bumped = 0
            for ek in epoch_keys:
                await client.incr(ek)
                bumped += 1
            self._record_success()
            return bumped
        except Exception as exc:
            self._handle_redis_error("BUMP_EPOCH", exc)
            return 0

    async def set_if_epoch(
        self,
        key: str,
        value: Any,
        *,
        ttl: Optional[int] = None,
        expected_epochs: Sequence[tuple[str, str]] = (),
    ) -> bool:
        """Atomically cache `value` only if every `(epoch_key, expected)` matches current Redis state."""
        if not expected_epochs:
            return await self.set(key, value, ttl=ttl)
        if not self.enabled:
            return False
        try:
            client = await self.get_client()
            if client is None:
                return False
            if ttl is None:
                try:
                    ttl = int(get_settings().CACHE_TTL_SECONDS)
                except Exception:
                    ttl = 300
            if ttl <= 0:
                return False
            payload = _serialize(value)
            if not hasattr(client, "eval"):
                await client.set(key, payload, ex=ttl)
                self._record_success()
                self._sets += 1
                return True
            keys = [key, *[ek for ek, _ in expected_epochs]]
            args = [payload, str(ttl), *[str(ev) for _, ev in expected_epochs]]
            written = await client.eval(_SET_IF_EPOCH_LUA, len(keys), *keys, *args)
            self._record_success()
            if int(written or 0) == 1:
                self._sets += 1
                logger.info("CACHE SET  key=%s ttl=%s", key, ttl)
                return True
            self._stale_write_skips += 1
            logger.info("CACHE SKIP_STALE_SET key=%s", key)
            return False
        except Exception as exc:
            self._handle_redis_error("SET_IF_EPOCH", exc, key=key)
            return False

    async def delete(self, key: str) -> bool:
        """Delete single key from Redis."""
        try:
            client = await self.get_client()
            if client is None:
                return False
            count = await client.delete(key)
            self._record_success()
            if count > 0:
                logger.info("CACHE INVALIDATE key=%s", key)
            return count > 0
        except Exception as exc:
            self._handle_redis_error("DELETE", exc, key=key)
            return False

    async def delete_prefix(self, prefix: str) -> int:
        """Delete all keys matching the prefix via scan_iter."""
        try:
            client = await self.get_client()
            if client is None:
                return 0
            keys = []
            async for k in client.scan_iter(match=f"{prefix}*"):
                keys.append(k)
            if not keys:
                self._record_success()
                return 0
            count = await client.delete(*keys)
            self._record_success()
            logger.info("CACHE INVALIDATE_PREFIX prefix=%s removed=%s", prefix, count)
            return count
        except Exception as exc:
            self._handle_redis_error("DELETE_PREFIX", exc, key=prefix)
            return 0

    async def clear_all(self) -> int:
        """Clear all vidyasetu cache keys."""
        return await self.delete_prefix(f"{PREFIX}:")

    async def acquire_lock(self, key: str, lock_ttl_ms: int = 5000) -> Optional[str]:
        """Attempt non-blocking Redis lock acquisition for `key`. Returns owner token or None."""
        if not self.enabled or self._is_circuit_open():
            return None
        try:
            client = await self.get_client()
            if client is None:
                return None
            token = uuid.uuid4().hex
            lock_key = f"{PREFIX_LOCK}{key}"
            acquired = await client.set(lock_key, token, nx=True, px=max(lock_ttl_ms, 500))
            self._record_success()
            if acquired:
                self._lock_acquires += 1
                return token
            return None
        except Exception as exc:
            self._handle_redis_error("ACQUIRE_LOCK", exc, key=key)
            return None

    async def release_lock(self, key: str, token: str) -> bool:
        """Safely release Redis lock only if still owned by `token` (Lua CAS)."""
        if not token or not self.enabled:
            return False
        try:
            client = await self.get_client(bypass_circuit=True)
            if client is None:
                return False
            lock_key = f"{PREFIX_LOCK}{key}"
            if hasattr(client, "eval"):
                res = await client.eval(_RELEASE_LOCK_LUA, 1, lock_key, token)
                self._record_success()
                return int(res or 0) == 1
            current = await client.get(lock_key)
            if current == token:
                await client.delete(lock_key)
                return True
            return False
        except Exception as exc:
            self._handle_redis_error("RELEASE_LOCK", exc, key=key)
            return False

    async def health(self) -> dict[str, Any]:
        """Diagnostic health check for Redis connectivity without exposing credentials."""
        target = _sanitize_redis_target(self.redis_url)
        try:
            client = await self.get_client(bypass_circuit=True)
            if client is None:
                return {
                    "status": "unavailable",
                    "reason": "Client initialization failed",
                    "host": target["host"],
                    "port": target["port"],
                    "db": target["db"],
                    "circuit_open": self._is_circuit_open(),
                    "hits": self._hits,
                    "misses": self._misses,
                    "sets": self._sets,
                    "errors": self._errors,
                    "pool_exhaustions": self._pool_exhaustions,
                    "invalidations": self._invalidations,
                    "stale_write_skips": self._stale_write_skips,
                    "lock_acquires": self._lock_acquires,
                    "lock_contentions": self._lock_contentions,
                    "lock_timeouts": self._lock_timeouts,
                    "circuit_open_bypasses": self._circuit_open_bypasses,
                    **self._pool_metrics(),
                }
            pong = await client.ping()
            if pong:
                self._record_success()
            return {
                "status": "connected" if pong else "unreachable",
                "ping": "PONG" if pong else str(pong),
                "host": target["host"],
                "port": target["port"],
                "db": target["db"],
                "circuit_open": self._is_circuit_open(),
                "hits": self._hits,
                "misses": self._misses,
                "sets": self._sets,
                "errors": self._errors,
                "pool_exhaustions": self._pool_exhaustions,
                "invalidations": self._invalidations,
                "stale_write_skips": self._stale_write_skips,
                "lock_acquires": self._lock_acquires,
                "lock_contentions": self._lock_contentions,
                "lock_timeouts": self._lock_timeouts,
                "circuit_open_bypasses": self._circuit_open_bypasses,
                **self._pool_metrics(),
            }
        except Exception as exc:
            self._handle_redis_error("HEALTH", exc)
            return {
                "status": "unavailable",
                "reason": "Redis connection error",
                "host": target["host"],
                "port": target["port"],
                "db": target["db"],
                "circuit_open": self._is_circuit_open(),
                "hits": self._hits,
                "misses": self._misses,
                "sets": self._sets,
                "errors": self._errors,
                "pool_exhaustions": self._pool_exhaustions,
                "invalidations": self._invalidations,
                "stale_write_skips": self._stale_write_skips,
                "lock_acquires": self._lock_acquires,
                "lock_contentions": self._lock_contentions,
                "lock_timeouts": self._lock_timeouts,
                "circuit_open_bypasses": self._circuit_open_bypasses,
                **self._pool_metrics(),
            }

    async def stats(self) -> dict[str, Any]:
        """Cache hit/miss/observability counters and keys summary."""
        keys = []
        try:
            client = await self.get_client()
            if client is not None:
                async for k in client.scan_iter(match=f"{PREFIX}:*"):
                    keys.append(k)
        except Exception:
            pass
        return {
            "hits": self._hits,
            "misses": self._misses,
            "sets": self._sets,
            "errors": self._errors,
            "pool_exhaustions": self._pool_exhaustions,
            "invalidations": self._invalidations,
            "stale_write_skips": self._stale_write_skips,
            "lock_acquires": self._lock_acquires,
            "lock_contentions": self._lock_contentions,
            "lock_timeouts": self._lock_timeouts,
            "circuit_open_bypasses": self._circuit_open_bypasses,
            "circuit_open": self._is_circuit_open(),
            **self._pool_metrics(),
            "entries": len(keys),
            "keys": sorted(keys),
        }

    async def _is_valid_cached(
        self,
        cached: Any,
        validate_cached: Optional[Callable[[Any], Any]],
    ) -> bool:
        if cached is None:
            return False
        if validate_cached is None:
            return True
        res = validate_cached(cached)
        if inspect.isawaitable(res):
            return bool(await res)
        return bool(res)

    async def singleflight_get_or_set(
        self,
        key: str,
        compute_fn: Callable[[], Awaitable[Any]],
        *,
        ttl: Optional[int] = None,
        validate_cached: Optional[Callable[[Any], Any]] = None,
        epoch_keys: Sequence[str] = (),
        lock_ttl_ms: int = 5000,
        wait_timeout_ms: int = 1500,
    ) -> Any:
        """
        Coalesced cache-aside read with:
        1) In-process singleflight event coalescing
        2) Bounded Redis NX/PX distributed lock for cross-worker stampede protection
        3) Atomic epoch check on SET (`set_if_epoch`) to prevent stale write-backs
        4) Graceful PostgreSQL fallback on Redis outage, lock contention timeout, or lock error.
        """
        if not self.enabled:
            return await compute_fn()

        cached = await self.get(key)
        if await self._is_valid_cached(cached, validate_cached):
            return cached

        if self._is_circuit_open():
            return await compute_fn()

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        inflight = self._get_loop_inflight(loop)
        if inflight is not None and key in inflight:
            self._lock_contentions += 1
            leader_flight = inflight[key]
            try:
                await asyncio.wait_for(
                    leader_flight["done"].wait(),
                    timeout=max(wait_timeout_ms, 50) / 1000.0,
                )
            except asyncio.TimeoutError:
                self._lock_timeouts += 1
                return await compute_fn()
            retry_cached = await self.get(key, count_miss=False)
            if await self._is_valid_cached(retry_cached, validate_cached):
                return retry_cached
            return await compute_fn()

        flight: Optional[dict[str, Any]] = None
        if inflight is not None:
            flight = {"done": asyncio.Event()}
            inflight[key] = flight

        lock_token: Optional[str] = None
        try:
            lock_token = await self.acquire_lock(key, lock_ttl_ms=lock_ttl_ms)
            if lock_token is not None:
                # Re-check cache after acquiring lock in case another worker just populated it.
                retry_cached = await self.get(key, count_miss=False)
                if await self._is_valid_cached(retry_cached, validate_cached):
                    return retry_cached

                expected_vals = await self.get_epochs(*epoch_keys) if epoch_keys else ()
                result = await compute_fn()
                if result is not None:
                    if epoch_keys and expected_vals is not None and len(expected_vals) == len(epoch_keys):
                        await self.set_if_epoch(
                            key,
                            result,
                            ttl=ttl,
                            expected_epochs=list(zip(epoch_keys, expected_vals)),
                        )
                    else:
                        await self.set(key, result, ttl=ttl)
                return result

            # Either another process holds the Redis lock OR Redis lock errored/unavailable.
            if self._is_circuit_open():
                return await compute_fn()

            client = await self.get_client()
            if client is None:
                return await compute_fn()

            # Another worker holds `vidyasetu:lock:{key}`; wait bounded time for cache population.
            lock_key = f"{PREFIX_LOCK}{key}"
            try:
                lock_exists = bool(await client.exists(lock_key))
            except Exception as exc:
                self._handle_redis_error("LOCK_EXISTS", exc, key=key)
                return await compute_fn()

            if lock_exists:
                self._lock_contentions += 1
                deadline = _time.monotonic() + (max(wait_timeout_ms, 50) / 1000.0)
                timed_out = True
                while _time.monotonic() < deadline:
                    await asyncio.sleep(0.02 + random.uniform(0.0, 0.015))
                    retry_cached = await self.get(key, count_miss=False)
                    if await self._is_valid_cached(retry_cached, validate_cached):
                        return retry_cached
                    if self._is_circuit_open():
                        return await compute_fn()
                    try:
                        if not await client.exists(lock_key):
                            timed_out = False
                            break
                    except Exception as exc:
                        self._handle_redis_error("LOCK_POLL", exc, key=key)
                        return await compute_fn()
                if timed_out:
                    self._lock_timeouts += 1

            # Final cache check in case lock holder committed & released between get and exists.
            post_lock_cached = await self.get(key, count_miss=False)
            if await self._is_valid_cached(post_lock_cached, validate_cached):
                return post_lock_cached

            # Fallback compute cleanly after bounded wait or lock release without key
            return await compute_fn()
        finally:
            if lock_token is not None:
                await self.release_lock(key, lock_token)
            if inflight is not None and inflight.get(key) is flight and flight is not None:
                inflight.pop(key, None)
                flight["done"].set()

    async def get_or_set(
        self,
        key: str,
        fetch_fn: Callable[[], Awaitable[Any]],
        ttl: Optional[int] = None,
    ) -> Any:
        """Cache-aside helper with singleflight protection: returns cached value or computes and caches it."""
        return await self.singleflight_get_or_set(key, fetch_fn, ttl=ttl)


# Singleton instance
cache_service = RedisCacheService()


# ----------------------------------------------------------------------
# Canonical Key Builders
# ----------------------------------------------------------------------

def schemes_all_key() -> str:
    return KEY_SCHEMES_LIST


def schemes_filter_key(
    q: Optional[str] = None,
    persona: Optional[str] = None,
    income: Optional[float] = None,
    state: Optional[str] = None,
    age: Optional[int] = None,
    category: Optional[str] = None,
    skip: int = 0,
    limit: Optional[int] = None,
) -> str:
    parts = [
        f"q={q or ''}",
        f"p={persona or ''}",
        f"i={income if income is not None else ''}",
        f"s={state or ''}",
        f"a={age if age is not None else ''}",
        f"c={category or ''}",
        f"sk={skip}",
        f"lm={limit or ''}",
    ]
    return f"{KEY_SCHEMES_LIST}:filter:{'&'.join(parts)}"


def scheme_detail_key(scheme_id: uuid.UUID | str) -> str:
    return f"{PREFIX_SCHEMES}{scheme_id}"


def scheme_rules_key(scheme_id: uuid.UUID | str) -> str:
    return f"{PREFIX_SCHEMES}rules:{scheme_id}"


def forms_list_key(target_citizen_type: Optional[str] = None) -> str:
    return f"{KEY_FORMS_LIST_PREFIX}:{target_citizen_type or 'all'}"


def form_active_key(form_code: str) -> str:
    return f"{PREFIX_FORMS}{form_code}"


def citizen_key(citizen_id: uuid.UUID | str) -> str:
    return f"{PREFIX_CITIZENS}{citizen_id}"


def citizen_facts_key(citizen_id: uuid.UUID | str) -> str:
    return f"{PREFIX_CITIZEN_FACTS}{citizen_id}"


def eligibility_result_key(citizen_id: uuid.UUID | str, version: int | str = 1) -> str:
    return f"{PREFIX_ELIGIBILITY}{citizen_id}:{version}"


def recommendations_key(
    citizen_id: uuid.UUID | str,
    version: str = RECOMMENDATIONS_CACHE_VERSION,
) -> str:
    return f"{PREFIX_RECOMMENDATIONS}{version}:{citizen_id}"


def admin_stats_key(version: str = ADMIN_STATS_CACHE_VERSION) -> str:
    return f"{PREFIX_ADMIN_STATS}{version}"


def recommendations_citizen_epoch_key(citizen_id: uuid.UUID | str) -> str:
    return f"{PREFIX_RECOMMENDATIONS_CITIZEN_EPOCH}{citizen_id}"


# ----------------------------------------------------------------------
# Cache Invalidation Hooks
# ----------------------------------------------------------------------

async def invalidate_schemes() -> int:
    """Invalidate scheme list and all scheme detail/rules cache keys."""
    await cache_service.bump_epoch(KEY_SCHEMES_EPOCH)
    removed = await cache_service.delete_prefix(PREFIX_SCHEMES)
    cache_service._invalidations += 1
    return removed


async def invalidate_form(form_code: Optional[str] = None) -> int:
    """Invalidate active form definition or all form keys."""
    cache_service._invalidations += 1
    if form_code:
        deleted = await cache_service.delete(form_active_key(form_code))
        list_deleted = await cache_service.delete_prefix(KEY_FORMS_LIST_PREFIX)
        return (1 if deleted else 0) + list_deleted
    return await cache_service.delete_prefix(PREFIX_FORMS)


async def invalidate_citizen_facts(citizen_id: uuid.UUID | str) -> int:
    """Invalidate cached profile facts for a citizen."""
    cache_service._invalidations += 1
    deleted = await cache_service.delete(citizen_facts_key(citizen_id))
    return 1 if deleted else 0


async def invalidate_citizen(citizen_id: uuid.UUID | str) -> int:
    """
    Invalidate all cached data for a citizen:
    - Profile cache (vidyasetu:citizens:{id})
    - Facts cache (vidyasetu:citizen_facts:{id})
    - Eligibility results cache (vidyasetu:eligibility:{id}:*)
    """
    cache_service._invalidations += 1
    del_profile = await cache_service.delete(citizen_key(citizen_id))
    del_facts = await cache_service.delete(citizen_facts_key(citizen_id))
    del_elig = await cache_service.delete_prefix(f"{PREFIX_ELIGIBILITY}{citizen_id}")
    return (1 if del_profile else 0) + (1 if del_facts else 0) + del_elig


async def invalidate_recommendations_for_citizen(citizen_id: uuid.UUID | str) -> int:
    """Invalidate cached recommendations for a single citizen."""
    await cache_service.bump_epoch(recommendations_citizen_epoch_key(citizen_id))
    deleted = await cache_service.delete(recommendations_key(citizen_id))
    cache_service._invalidations += 1
    return 1 if deleted else 0


async def invalidate_all_recommendations() -> int:
    """Invalidate cached recommendations for all citizens (e.g., scheme/rule change)."""
    await cache_service.bump_epoch(KEY_RECOMMENDATIONS_GLOBAL_EPOCH)
    removed = await cache_service.delete_prefix(PREFIX_RECOMMENDATIONS)
    cache_service._invalidations += 1
    return removed


async def invalidate_admin_stats() -> int:
    """Invalidate cached admin dashboard statistics and advance generation epoch."""
    await cache_service.bump_epoch(KEY_ADMIN_STATS_EPOCH)
    removed = await cache_service.delete_prefix(PREFIX_ADMIN_STATS)
    cache_service._invalidations += 1
    return removed


_POST_COMMIT_REC_CITIZENS = "_post_commit_rec_citizens"
_POST_COMMIT_REC_ALL = "_post_commit_rec_all"
_POST_COMMIT_ADMIN_STATS = "_post_commit_admin_stats"
_POST_COMMIT_SCHEMES = "_post_commit_schemes"


def _session_info(db: Any) -> Optional[dict[str, Any]]:
    info = getattr(db, "info", None)
    return info if isinstance(info, dict) else None


def defer_recommendations_invalidation(db: Any, citizen_id: uuid.UUID | str) -> None:
    """Queue citizen recommendations invalidation to execute only after DB commit."""
    info = _session_info(db)
    if info is None or citizen_id is None:
        return
    citizens = info.setdefault(_POST_COMMIT_REC_CITIZENS, set())
    citizens.add(str(citizen_id))


def defer_all_recommendations_invalidation(db: Any) -> None:
    """Queue global recommendations invalidation to execute only after DB commit."""
    info = _session_info(db)
    if info is None:
        return
    info[_POST_COMMIT_REC_ALL] = True


def defer_admin_stats_invalidation(db: Any) -> None:
    """Queue admin dashboard stats invalidation to execute only after DB commit."""
    info = _session_info(db)
    if info is None:
        return
    info[_POST_COMMIT_ADMIN_STATS] = True


def defer_schemes_invalidation(db: Any) -> None:
    """Queue scheme reference cache invalidation to execute only after DB commit."""
    info = _session_info(db)
    if info is None:
        return
    info[_POST_COMMIT_SCHEMES] = True


def clear_post_commit_cache_invalidations(db: Any) -> None:
    """Discard queued cache invalidations when a transaction rolls back or fails."""
    info = _session_info(db)
    if info is None:
        return
    info.pop(_POST_COMMIT_REC_CITIZENS, None)
    info.pop(_POST_COMMIT_REC_ALL, None)
    info.pop(_POST_COMMIT_ADMIN_STATS, None)
    info.pop(_POST_COMMIT_SCHEMES, None)


async def flush_post_commit_cache_invalidations(db: Any) -> int:
    """Execute queued cache invalidations strictly after a successful DB commit."""
    info = _session_info(db)
    if info is None:
        return 0
    inv_schemes = bool(info.pop(_POST_COMMIT_SCHEMES, False))
    inv_all = bool(info.pop(_POST_COMMIT_REC_ALL, False))
    inv_stats = bool(info.pop(_POST_COMMIT_ADMIN_STATS, False))
    citizens = info.pop(_POST_COMMIT_REC_CITIZENS, None) or set()
    removed = 0
    if inv_schemes:
        removed += await invalidate_schemes()
    if inv_all:
        removed += await invalidate_all_recommendations()
    else:
        for cid in citizens:
            removed += await invalidate_recommendations_for_citizen(cid)
    if inv_stats:
        removed += await invalidate_admin_stats()
    return removed

