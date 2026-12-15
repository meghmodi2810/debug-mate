"""Phase 1 tests for FastAPI health and metrics endpoints."""

from app.main import create_app
from fastapi.testclient import TestClient


def test_health_endpoint_returns_ok() -> None:
    """GET /api/v1/health should return HTTP 200 with expected metadata."""
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["app_name"] == "Debug Mate"
    assert "version" in payload
    assert "environment" in payload
    assert "timestamp" in payload


def test_metrics_endpoint_returns_runtime_counters() -> None:
    """GET /api/v1/metrics should return uptime and request counters."""
    with TestClient(create_app()) as client:
        client.get("/api/v1/health")
        response = client.get("/api/v1/metrics")

    assert response.status_code == 200
    payload = response.json()
    assert payload["uptime_seconds"] >= 0.0
    assert payload["total_requests"] >= 2
    assert payload["total_analyses"] == 0
