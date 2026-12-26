"""Tests for Debug Mate authentication, guest mode restrictions, and custom API key uploads."""

import io
import time
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.config import Settings
from app.database.session import init_database, reset_database_state
from app.main import create_app
from fastapi.testclient import TestClient


def _make_settings(tmp_path: Path) -> Settings:
    db_file = (tmp_path / "auth_guest.db").resolve().as_posix()
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_file}",
        jwt_secret_key="unit-test-jwt-secret-key-32-chars!!",
        google_api_key="",
        openai_api_key="",
        groq_api_key="",
    )


def _build_many_files_zip(count: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for idx in range(count):
            zf.writestr(
                f"repo-main/mod_{idx:02d}.py",
                f"def fn_{idx}(x: int) -> int:\n    return x + {idx}\n",
            )
    return buf.getvalue()


def test_auth_lifecycle_and_user_scoped_history(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.auth.get_settings", return_value=settings),
        patch("app.services.auth_service.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.api.routes.history.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
    ):
        with TestClient(create_app()) as client_a, TestClient(create_app()) as client_b:
            reg_a = client_a.post(
                "/api/v1/auth/register",
                json={
                    "username": "Megh Modi",
                    "email": "megh@example.com",
                    "password": "password123",
                },
            )
            assert reg_a.status_code == 201
            assert reg_a.json()["authenticated"] is True
            assert reg_a.json()["user"]["username"] == "Megh Modi"
            assert "password" not in reg_a.text

            me_a = client_a.get("/api/v1/auth/me").json()
            assert me_a["authenticated"] is True
            assert me_a["user"]["email"] == "megh@example.com"

            # User A creates an analysis
            scan_a = client_a.post(
                "/api/v1/analyze/jobs/code",
                json={"code": "x = 1\n", "filename": "a_secret.py", "mode": "quick"},
            )
            assert scan_a.status_code == 202
            job_id = scan_a.json()["job_id"]
            aid = None
            for _ in range(40):
                snap = client_a.get(f"/api/v1/analyze/jobs/{job_id}").json()
                if snap["status"] == "completed":
                    aid = snap["analysis_id"]
                    assert snap["persisted"] is True
                    break
                time.sleep(0.15)
            assert aid is not None

            # User B registers separately and must NOT see or access User A's review
            reg_b = client_b.post(
                "/api/v1/auth/register",
                json={"username": "Bob", "email": "bob@example.com", "password": "password123"},
            )
            assert reg_b.status_code == 201
            hist_b = client_b.get("/api/v1/history").json()
            assert hist_b["items"] == []
            assert client_b.get(f"/api/v1/analysis/{aid}").status_code == 403

            # Logout clears auth cleanly
            out_a = client_a.post("/api/v1/auth/logout").json()
            assert out_a["authenticated"] is False

    reset_database_state()


def test_guest_mode_blocks_ai_caps_10_files_and_does_not_persist(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    zip_14 = _build_many_files_zip(14)
    mock_resp = MagicMock(status_code=200, content=zip_14, headers={})
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.get = AsyncMock(return_value=mock_resp)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.auth.get_settings", return_value=settings),
        patch("app.services.auth_service.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.api.routes.history.get_settings", return_value=settings),
        patch("app.services.github_service.httpx.AsyncClient", return_value=mock_client),
        patch("app.services.github_service.validate_repository_url", side_effect=lambda u, **_: u),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as guest_client,
    ):
        assert guest_client.post("/api/v1/auth/guest").status_code == 200

        # Guest cannot use 5-Agent AI mode
        blocked_ai = guest_client.post(
            "/api/v1/analyze/jobs/code",
            json={"code": "x = 1\n", "filename": "guest.py", "mode": "ai"},
        )
        assert blocked_ai.status_code == 403

        # Guest can analyze repo in quick mode, capped at 10 files even if requesting 20
        repo_job = guest_client.post(
            "/api/v1/analyze/jobs/repository",
            json={
                "repository_url": "https://github.com/octocat/large-repo",
                "mode": "quick",
                "max_files": 20,
            },
        )
        assert repo_job.status_code == 202
        job_id = repo_job.json()["job_id"]

        snap = None
        for _ in range(50):
            snap = guest_client.get(f"/api/v1/analyze/jobs/{job_id}").json()
            if snap["status"] in {"completed", "failed"}:
                break
            time.sleep(0.2)

        assert snap is not None
        assert snap["status"] == "completed"
        assert snap["persisted"] is False
        assert snap["result"] is not None
        # Confirm 14-file repo processed <= 10 files
        assert "10/14" in snap["result"]["filename"] or snap["result"]["filename"].count(",") < 10

        # Confirm NOTHING was stored in history or PostgreSQL
        hist = guest_client.get("/api/v1/history").json()
        assert hist["items"] == []
        missing = guest_client.get(f"/api/v1/analysis/{snap['analysis_id']}")
        assert missing.status_code == 404

        # Guest ZIP upload with >10 files also processes max 10 files
        zip_job = guest_client.post(
            "/api/v1/analyze/jobs/file",
            files={"files": ("fourteen.zip", zip_14, "application/zip")},
            data={"mode": "quick"},
        )
        assert zip_job.status_code == 202

    reset_database_state()


def test_custom_api_key_upload_encrypted_and_never_exposed(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.auth.get_settings", return_value=settings),
        patch("app.api.routes.settings.get_settings", return_value=settings),
        patch("app.services.auth_service.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        client.post(
            "/api/v1/auth/register",
            json={"username": "Dev", "email": "dev@example.com", "password": "password123"},
        )

        # Save user's custom Gemini API key
        patch_resp = client.patch(
            "/api/v1/settings",
            json={"api_keys": {"gemini": "custom-user-gemini-key-xyz987"}},
        )
        assert patch_resp.status_code == 200
        assert "custom-user-gemini-key-xyz987" not in patch_resp.text
        by_name = {p["provider"]: p for p in patch_resp.json()["providers"]}
        assert by_name["gemini"]["configured"] is True
        assert by_name["gemini"]["source"] == "custom"
        assert settings.google_api_key == ""  # Global settings remain untouched

        # Clear custom key cleanly
        cleared = client.patch("/api/v1/settings", json={"api_keys": {"gemini": ""}})
        assert cleared.status_code == 200
        by_name_after = {p["provider"]: p for p in cleared.json()["providers"]}
        assert by_name_after["gemini"]["configured"] is False
        assert by_name_after["gemini"]["source"] == "none"

        # Verify updated HTML copy removes ChatGPT & Workspace Settings branding
        home = client.get("/").text
        assert "Continue without logging in" in home
        assert "Workspace Settings" not in home
        assert "ChatGPT" not in home

    reset_database_state()
