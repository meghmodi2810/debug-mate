"""Tests for distributed Redis store, shared job state, caching, dedup, and rate limiting."""

from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.redis_client import get_redis_store, normalize_redis_url
from app.database.session import init_database, reset_database_state
from app.main import create_app
from app.services.job_manager import _JOBS, execute_pipeline_for_submissions, get_job_status_async
from fastapi.testclient import TestClient


def _make_settings(tmp_path: Path, *, rate_limit: int = 30) -> Settings:
    db_file = (tmp_path / "redis_test.db").resolve().as_posix()
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_file}",
        redis_url="",
        rate_limit_requests_per_minute=rate_limit,
        chroma_persist_directory=str(tmp_path / "chroma"),
        mlflow_tracking_uri=f"file:///{(tmp_path / 'mlruns').as_posix()}",
        google_api_key="test-key-never-expose",
        openai_api_key="",
        groq_api_key="",
    )


def test_normalize_redis_url_handles_upstash_cli_copy_paste() -> None:
    raw = "redis-cli --tls -u redis://default:secret@example.upstash.io:6379"
    assert normalize_redis_url(raw) == "rediss://default:secret@example.upstash.io:6379"
    assert (
        normalize_redis_url('  "rediss://default:pw@host:6379"  ')
        == "rediss://default:pw@host:6379"
    )
    assert normalize_redis_url("") == ""


async def test_shared_job_store_serves_snapshot_when_local_ram_lacks_job() -> None:
    store = get_redis_store()
    store.reset_sync()
    job_id = "cross-node-job-123"
    await store.set_json(
        f"dm:job:{job_id}",
        {
            "job_id": job_id,
            "status": "completed",
            "source_type": "code",
            "mode": "quick",
            "target_label": "app.py",
            "analysis_id": "abc-123",
            "error": None,
            "elapsed_ms": 120.5,
            "steps": [],
        },
        ttl_seconds=60,
    )
    # Simulate Server B where _JOBS has no entry for job_id
    assert job_id not in _JOBS
    snap = await get_job_status_async(job_id)
    assert snap is not None
    assert snap.analysis_id == "abc-123"
    assert snap.status == "completed"


async def test_sha256_scan_deduplication_cache_hits_on_identical_code(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    code = "def mul(a, b):\n    return a * b\n"
    with patch("app.services.job_manager.get_settings", return_value=settings):
        first_resp, _ = await execute_pipeline_for_submissions(
            submissions=[("mul.py", code)],
            submission_type="code",
            title="mul.py",
            mode="quick",
        )
        with patch(
            "app.services.job_manager.run_batch_static_analysis",
            side_effect=AssertionError("Static analysis should be skipped on SHA-256 cache hit"),
        ):
            second_resp, _ = await execute_pipeline_for_submissions(
                submissions=[("mul.py", code)],
                submission_type="code",
                title="mul.py",
                mode="quick",
            )
    assert second_resp.analysis_id == first_resp.analysis_id


def test_history_cache_aside_invalidation_and_rate_limiter(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path, rate_limit=2)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.api.routes.history.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        # 1st scan allowed -> populates DB and invalidates history cache
        r1 = client.post(
            "/api/v1/analyze/code",
            json={"code": "x = 1\n", "filename": "one.py", "mode": "quick"},
        )
        assert r1.status_code == 200
        aid = r1.json()["analysis_id"]

        # Read history (misses then caches) and detail (misses then caches)
        h1 = client.get("/api/v1/history")
        assert h1.status_code == 200
        assert h1.json()["dashboard"]["total_analyses"] == 1

        d1 = client.get(f"/api/v1/analysis/{aid}")
        assert d1.status_code == 200

        # Rename invalidates caches cleanly
        p1 = client.patch(f"/api/v1/analysis/{aid}", json={"title": "Renamed Cached Item"})
        assert p1.status_code == 200
        h2 = client.get("/api/v1/history")
        assert h2.json()["items"][0]["title"] == "Renamed Cached Item"

        # 2nd scan allowed
        r2 = client.post(
            "/api/v1/analyze/code",
            json={"code": "y = 2\n", "filename": "two.py", "mode": "quick"},
        )
        assert r2.status_code == 200

        # 3rd scan within 60s hits sliding-window limit (limit=2) -> 429
        r3 = client.post(
            "/api/v1/analyze/code",
            json={"code": "z = 3\n", "filename": "three.py", "mode": "quick"},
        )
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers

    reset_database_state()
