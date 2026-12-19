"""Pydantic schemas for health and metrics endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response payload for GET /api/v1/health."""

    status: Literal["ok", "degraded"] = "ok"
    app_name: str
    version: str
    environment: str
    redis_connected: bool = False
    redis_backend: str = "in-memory fallback"
    timestamp: datetime


class MetricsResponse(BaseModel):
    """Response payload for GET /api/v1/metrics."""

    uptime_seconds: float = Field(ge=0.0)
    total_requests: int = Field(ge=0)
    total_analyses: int = Field(ge=0)
    environment: str
