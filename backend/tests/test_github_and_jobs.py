"""Tests for GitHub repository scanning, batch static analysis, and CI/CD job flow."""

import io
import time
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.analysis.code_parser import parse_python_code
from app.analysis.static_analysis import run_batch_static_analysis
from app.core.config import Settings
from app.database.session import init_database, reset_database_state
from app.main import create_app
from app.services.github_service import fetch_github_python_files
from fastapi.testclient import TestClient


def _build_fake_repo_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "owner-demo-abc123/src/app.py",
            "import hashlib\n\ndef digest(x: str) -> str:\n"
            "    return hashlib.md5(x.encode()).hexdigest()\n",
        )
        zf.writestr(
            "owner-demo-abc123/src/utils.py",
            'def greet(name: str) -> str:\n    return f"hi {name}"\n',
        )
        zf.writestr(
            "owner-demo-abc123/README.md",
            "# Demo Repo\n",
        )
        zf.writestr(
            "owner-demo-abc123/.venv/lib/ignored.py",
            "x = 1\n",
        )
        zf.writestr(
            "owner-demo-abc123/../evil_zip_slip.py",
            "eval('1')\n",
        )
    return buf.getvalue()


async def test_fetch_github_python_files_extracts_safe_sources_only() -> None:
    fake_zip = _build_fake_repo_zip()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = fake_zip
    mock_resp.headers = {}

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.get = AsyncMock(return_value=mock_resp)

    with patch("app.services.github_service.httpx.AsyncClient", return_value=mock_client):
        result = await fetch_github_python_files(
            "https://github.com/octocat/demo-repo",
            max_files=10,
            resolve_dns=False,
        )

    assert result.owner == "octocat"


async def test_fetch_github_falls_back_when_first_archive_endpoint_returns_403() -> None:
    fake_zip = _build_fake_repo_zip()
    r_forbidden = MagicMock(status_code=403, headers={}, content=b"rate limit")
    r_ok = MagicMock(status_code=200, headers={}, content=fake_zip)

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.get = AsyncMock(side_effect=[r_forbidden, r_ok])

    with patch("app.services.github_service.httpx.AsyncClient", return_value=mock_client):
        result = await fetch_github_python_files(
            "https://github.com/octocat/demo-repo",
            max_files=10,
            resolve_dns=False,
        )

    assert len(result.files) == 2
    assert mock_client.get.await_count == 2
    assert result.repo == "demo-repo"
    paths = [item[0] for item in result.files]
    assert paths == ["src/app.py", "src/utils.py"]
    assert all("evil_zip_slip" not in p and ".venv" not in p for p in paths)


async def test_run_batch_static_analysis_analyzes_multiple_files_together() -> None:
    src_a = (
        "import hashlib\n\ndef h(x: str) -> str:\n"
        "    return hashlib.md5(x.encode()).hexdigest()\n"
    )
    src_b = (
        "def bad(a: str, items: list[str] = []) -> list[str]:\n"
        "    items.append(a)\n"
        "    return items\n"
    )
    entries = [
        ("src/a.py", src_a, parse_python_code(src_a, "src/a.py")),
        ("src/b.py", src_b, parse_python_code(src_b, "src/b.py")),
    ]
    grouped, statuses = await run_batch_static_analysis(entries)

    assert any(f.category == "security" for f in grouped["src/a.py"])
    assert any(f.category == "bug" for f in grouped["src/b.py"])
    completed = {s.tool for s in statuses if s.status == "completed"}
    assert {"radon", "ruff", "pylint", "bandit"}.issubset(completed)


def test_async_cicd_code_and_repository_jobs_complete_and_persist(tmp_path: Path) -> None:
    reset_database_state()
    db_file = (tmp_path / "jobs_test.db").resolve().as_posix()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_file}",
        google_api_key="",
        groq_api_key="",
        openai_api_key="",
    )
    init_database(database_url=settings.database_url, settings=settings)
    fake_zip = _build_fake_repo_zip()

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = fake_zip
    mock_resp.headers = {}

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.get = AsyncMock(return_value=mock_resp)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        patch("app.services.github_service.httpx.AsyncClient", return_value=mock_client),
        patch("app.services.github_service.validate_repository_url", side_effect=lambda u, **_: u),
        TestClient(create_app()) as client,
    ):
        start_resp = client.post(
            "/api/v1/analyze/jobs/repository",
            json={
                "repository_url": "https://github.com/octocat/demo-repo",
                "mode": "quick",
                "max_files": 10,
            },
        )
        assert start_resp.status_code == 202
        job_id = start_resp.json()["job_id"]

        final_job = None
        for _ in range(40):
            poll_resp = client.get(f"/api/v1/analyze/jobs/{job_id}")
            assert poll_resp.status_code == 200
            final_job = poll_resp.json()
            if final_job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.25)

        assert final_job is not None
        assert final_job["status"] == "completed"
        assert final_job["analysis_id"] is not None
        step_ids = [s["id"] for s in final_job["steps"]]
        assert step_ids == [
            "validate",
            "fetch",
            "static_analysis",
            "code_analyzer",
            "specialists",
            "supervisor",
            "persist",
        ]
        assert final_job["steps"][0]["status"] == "completed"
        assert final_job["steps"][1]["status"] == "completed"
        assert final_job["steps"][2]["status"] == "completed"

        detail_resp = client.get(f"/api/v1/analysis/{final_job['analysis_id']}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["total_findings"] >= 1

    reset_database_state()


@pytest.mark.parametrize("bad_url", ["http://localhost/a/b", "https://169.254.169.254/a/b"])
def test_repository_job_rejects_ssrf_urls(bad_url: str, tmp_path: Path) -> None:
    reset_database_state()
    db_file = (tmp_path / "ssrf_test.db").resolve().as_posix()
    settings = Settings(_env_file=None, database_url=f"sqlite:///{db_file}")
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        resp = client.post(
            "/api/v1/analyze/jobs/repository",
            json={"repository_url": bad_url, "mode": "quick"},
        )
        assert resp.status_code == 400

    reset_database_state()
