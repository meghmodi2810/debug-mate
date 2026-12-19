"""Health check and basic application metrics endpoints."""

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.core.redis_client import get_redis_store
from app.schemas.health import HealthResponse, MetricsResponse

router = APIRouter(tags=["System"])


@router.get("/health", response_model=HealthResponse, summary="Application health check")
async def health_check() -> HealthResponse:
    """Verify the backend service is running and responsive."""
    settings = get_settings()
    store = get_redis_store()
    redis_ok = await store.ping()
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        redis_connected=redis_ok,
        redis_backend=store.backend_label,
        timestamp=datetime.now(UTC),
    )


@router.get("/metrics", response_model=MetricsResponse, summary="Basic application metrics")
async def get_metrics(request: Request) -> MetricsResponse:
    """Return lightweight runtime metrics for monitoring."""
    settings = get_settings()
    started_at: float = getattr(request.app.state, "started_at", time.monotonic())
    total_requests: int = getattr(request.app.state, "total_requests", 0)
    total_analyses: int = getattr(request.app.state, "total_analyses", 0)

    return MetricsResponse(
        uptime_seconds=round(max(0.0, time.monotonic() - started_at), 3),
        total_requests=total_requests,
        total_analyses=total_analyses,
        environment=settings.app_env,
    )
