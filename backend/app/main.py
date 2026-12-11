"""
FastAPI application entry point.
"""

from contextlib import asynccontextmanager
import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.v1.router import api_router
from app.config import get_settings
from app.database import get_db_pool_stats
from app.services.cache_service import cache_service
from app.utils.async_offload import shutdown_cpu_executor
from app.utils.http_client import close_shared_async_clients

logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan context: initialize and cleanup resources."""
    # 1. Startup: initialize Redis connection pool (best-effort)
    try:
        health = await cache_service.health()
        if health.get("status") == "connected":
            logger.info(
                "Redis cache connected at %s:%s/%s",
                health.get("host"),
                health.get("port"),
                health.get("db"),
            )
        else:
            logger.warning(
                "Redis unavailable on startup (%s). App will bypass cache and query PostgreSQL directly.",
                health.get("reason", "unknown"),
            )
    except Exception as exc:
        logger.warning("Redis initialization error: %s (bypassing cache)", exc)

    worker_stop = asyncio.Event()
    worker_task = None
    monitor_scheduler_task = None
    if settings.BACKGROUND_JOBS_ENABLED and not settings.is_testing:
        from app.services.background_job_service import run_worker
        worker_task = asyncio.create_task(run_worker(worker_stop), name="vidyasetu-background-jobs")
        if settings.SOURCE_MONITORING_SCHEDULER_ENABLED:
            from app.services.source_monitoring_service import schedule_due_source_checks

            monitor_scheduler_task = asyncio.create_task(
                schedule_due_source_checks(worker_stop),
                name="vidyasetu-source-monitor-scheduler",
            )
        else:
            logger.info(
                "Automatic source monitoring scheduler is disabled; manual checks remain available."
            )

    yield

    if worker_task is not None:
        worker_stop.set()
        try:
            await asyncio.wait_for(worker_task, timeout=10)
        except asyncio.TimeoutError:
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
    if monitor_scheduler_task is not None:
        monitor_scheduler_task.cancel()
        await asyncio.gather(monitor_scheduler_task, return_exceptions=True)

    # 2. Shutdown: cleanly close Redis connection pool and dispose DB engine
    try:
        await close_shared_async_clients()
        logger.info("Shared HTTP client pool closed cleanly.")
    except Exception as exc:
        logger.warning("Error closing shared HTTP client pool: %s", exc)

    try:
        await cache_service.close()
        logger.info("Redis connection pool closed cleanly.")
    except Exception as exc:
        logger.warning("Error closing Redis connection pool: %s", exc)

    try:
        from app.database import engine

        await engine.dispose()
    except Exception as exc:
        logger.warning("Error disposing database engine: %s", exc)

    try:
        shutdown_cpu_executor(wait=False)
    except Exception as exc:
        logger.warning("Error shutting down CPU offload executor: %s", exc)


app = FastAPI(
    title="Welfare Intelligence Platform API",
    description="API for evaluating citizen eligibility for welfare schemes.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# GZip compression for larger JSON responses (kept inside CORS middleware).
# compresslevel=4 cuts zlib CPU ~2x vs Starlette's default level 9 with ~9.4x ratio.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)

# CORS middleware for frontend communication (supports HttpOnly credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Accept-Language"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """Attach standard browser & API cache-prevention security headers."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    if request.url.path.startswith(("/api/v1/auth", "/api/v1/citizens", "/api/v1/documents")):
        response.headers.setdefault("Cache-Control", "no-store")
    return response

# Include API v1 router
app.include_router(api_router, prefix="/api/v1")


@app.get("/", tags=["Health"])
async def root():
    """Provide a friendly landing response for the API service root."""
    return {
        "service": "VidyaSetu Welfare Intelligence Platform API",
        "status": "running",
        "message": "The backend API is running.",
        "docs": "/docs",
        "health": "/health",
        "api_base": "/api/v1",
    }


@app.get("/health", tags=["Health"])
async def health_check():
    """Health check endpoint with Redis diagnostics (credentials redacted)."""
    redis_health = await cache_service.health()
    return {
        "status": "ok",
        "database": get_db_pool_stats(),
        "cache": {
            "type": "redis",
            "redis_status": redis_health.get("status"),
            "redis_host": redis_health.get("host"),
            "redis_port": redis_health.get("port"),
            "redis_db": redis_health.get("db"),
            "circuit_open": redis_health.get("circuit_open", False),
            "hits": redis_health.get("hits", 0),
            "misses": redis_health.get("misses", 0),
            "sets": redis_health.get("sets", 0),
            "errors": redis_health.get("errors", 0),
            "invalidations": redis_health.get("invalidations", 0),
            "lock_contentions": redis_health.get("lock_contentions", 0),
        },
    }
