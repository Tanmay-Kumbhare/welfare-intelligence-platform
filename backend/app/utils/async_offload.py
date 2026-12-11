"""Bounded async offloading and concurrency control for CPU-heavy and file I/O work.

Prevents ONNX embedding inference, RapidOCR, PyMuPDF rendering, Tesseract subprocess
calls, and disk/Base64 file operations from blocking the Uvicorn asyncio event loop
while bounding active workers and queue depth so burst traffic fails fast cleanly.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import functools
import threading
from typing import Any, AsyncIterator, Callable, TypeVar
import weakref

from app.config import get_settings

T = TypeVar("T")


class ConcurrencyLimitExceededError(RuntimeError):
    """Raised when a bounded workload gate rejects or times out a waiting request."""


@dataclass
class _LoopGateState:
    limit: int
    semaphore: asyncio.Semaphore = field(init=False)
    active: int = 0
    waiting: int = 0
    max_active_seen: int = 0
    rejected_count: int = 0
    timed_out_count: int = 0
    completed_count: int = 0

    def __post_init__(self) -> None:
        self.semaphore = asyncio.Semaphore(self.limit)


class BoundedAsyncGate:
    """Event-loop-aware concurrency and queue-depth limiter."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._states: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopGateState] = (
            weakref.WeakKeyDictionary()
        )

    def _get_state(self, limit: int) -> _LoopGateState:
        loop = asyncio.get_running_loop()
        safe_limit = max(1, int(limit))
        state = self._states.get(loop)
        if state is None or state.limit != safe_limit:
            # Replace only if idle so existing in-flight permits still release cleanly
            if state is None or (state.active == 0 and state.waiting == 0):
                state = _LoopGateState(limit=safe_limit)
                self._states[loop] = state
        return state

    @asynccontextmanager
    async def acquire(
        self,
        *,
        limit: int,
        max_waiters: int,
        timeout_seconds: float,
    ) -> AsyncIterator[None]:
        state = self._get_state(limit)
        safe_waiters = max(0, int(max_waiters))
        safe_timeout = max(0.01, float(timeout_seconds))

        # Reject immediately when all execution slots are busy and queue is full
        if state.active >= state.limit and state.waiting >= safe_waiters:
            state.rejected_count += 1
            raise ConcurrencyLimitExceededError(
                f"{self.name} capacity reached ({state.active} active, {state.waiting} queued). Please retry shortly."
            )

        state.waiting += 1
        acquired = False
        try:
            try:
                await asyncio.wait_for(state.semaphore.acquire(), timeout=safe_timeout)
                acquired = True
            except asyncio.TimeoutError as exc:
                state.timed_out_count += 1
                raise ConcurrencyLimitExceededError(
                    f"{self.name} timed out waiting in queue after {safe_timeout:.1f}s. Please retry shortly."
                ) from exc
        finally:
            state.waiting -= 1

        state.active += 1
        if state.active > state.max_active_seen:
            state.max_active_seen = state.active
        try:
            yield
        finally:
            state.active -= 1
            state.completed_count += 1
            if acquired:
                state.semaphore.release()

    def stats(self) -> dict[str, Any]:
        try:
            loop = asyncio.get_running_loop()
            state = self._states.get(loop)
        except RuntimeError:
            state = None
        if state is None:
            return {
                "name": self.name,
                "limit": 0,
                "active": 0,
                "waiting": 0,
                "max_active_seen": 0,
                "rejected_count": 0,
                "timed_out_count": 0,
                "completed_count": 0,
            }
        return {
            "name": self.name,
            "limit": state.limit,
            "active": state.active,
            "waiting": state.waiting,
            "max_active_seen": state.max_active_seen,
            "rejected_count": state.rejected_count,
            "timed_out_count": state.timed_out_count,
            "completed_count": state.completed_count,
        }

    def reset_current_loop(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            self._states.pop(loop, None)
        except RuntimeError:
            pass


_executor_lock = threading.Lock()
_cpu_executor: ThreadPoolExecutor | None = None
_cpu_executor_workers: int = 0


def _get_cpu_executor() -> ThreadPoolExecutor:
    """Return lazily created bounded executor for CPU-heavy OCR/PDF/ML workloads."""
    global _cpu_executor, _cpu_executor_workers
    try:
        max_workers = max(1, int(getattr(get_settings(), "CPU_EXECUTOR_MAX_WORKERS", 4)))
    except Exception:
        max_workers = 4

    with _executor_lock:
        if _cpu_executor is None or _cpu_executor_workers != max_workers:
            if _cpu_executor is not None:
                _cpu_executor.shutdown(wait=False, cancel_futures=True)
            _cpu_executor = ThreadPoolExecutor(
                max_workers=max_workers,
                thread_name_prefix="vidyasetu-cpu",
            )
            _cpu_executor_workers = max_workers
        return _cpu_executor


async def run_cpu_bound(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Execute a synchronous CPU-heavy function in the dedicated bounded worker pool."""
    loop = asyncio.get_running_loop()
    executor = _get_cpu_executor()
    call = functools.partial(fn, *args, **kwargs)
    return await loop.run_in_executor(executor, call)


async def run_io_bound(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Execute blocking filesystem/codec work off the asyncio event loop."""
    return await asyncio.to_thread(fn, *args, **kwargs)


def shutdown_cpu_executor(*, wait: bool = False) -> None:
    """Shut down the CPU offload executor cleanly during app lifespan shutdown."""
    global _cpu_executor, _cpu_executor_workers
    with _executor_lock:
        executor = _cpu_executor
        _cpu_executor = None
        _cpu_executor_workers = 0
    if executor is not None:
        executor.shutdown(wait=wait, cancel_futures=not wait)


ocr_workload_gate = BoundedAsyncGate("ocr_workload")
embed_workload_gate = BoundedAsyncGate("embed_workload")


def get_offload_stats() -> dict[str, Any]:
    """Return current bounded executor and gate metrics for diagnostics/tests."""
    with _executor_lock:
        executor_active = _cpu_executor is not None
        workers = _cpu_executor_workers
    return {
        "cpu_executor_active": executor_active,
        "cpu_executor_max_workers": workers,
        "ocr_gate": ocr_workload_gate.stats(),
        "embed_gate": embed_workload_gate.stats(),
    }
