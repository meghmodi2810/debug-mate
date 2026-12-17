"""Integration tests for Phase 7 database persistence, PDF export, settings, and UI."""

from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.database.session import init_database, reset_database_state
from app.main import create_app
from fastapi.testclient import TestClient


def _make_isolated_settings(tmp_path: Path) -> Settings:
    db_file = (tmp_path / "test_phase7.db").resolve().as_posix()
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_file}",
        google_api_key="fake-secret-key-should-never-leak",
        groq_api_key="",
        openai_api_key="",
    )


def test_persisted_analysis_history_pdf_and_delete_flow(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_isolated_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    sample_code = (
        "import hashlib\n\n"
        "def weak(pw: str) -> str:\n"
        "    return hashlib.md5(pw.encode()).hexdigest()\n"
    )

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.api.routes.settings.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        post_resp = client.post(
            "/api/v1/analyze/code",
            json={"code": sample_code, "filename": "weak_hash.py", "mode": "quick"},
        )
        assert post_resp.status_code == 200
        analysis_id = post_resp.json()["analysis_id"]

        hist_resp = client.get("/api/v1/history")
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert hist["dashboard"]["total_analyses"] == 1
        assert hist["dashboard"]["quick_scans_count"] == 1
        assert hist["dashboard"]["ai_scans_count"] == 0
        assert hist["dashboard"]["avg_duration_ms"] >= 0.0
        assert hist["dashboard"]["security_findings"] >= 1
        assert len(hist["items"]) == 1
        assert hist["items"][0]["analysis_id"] == analysis_id

        detail_resp = client.get(f"/api/v1/analysis/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["filename"] == "weak_hash.py"
        assert detail["total_findings"] >= 1

        pdf_resp = client.get(f"/api/v1/reports/{analysis_id}")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.content.startswith(b"%PDF-")

        del_resp = client.delete(f"/api/v1/analysis/{analysis_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True

        missing_resp = client.get(f"/api/v1/analysis/{analysis_id}")
        assert missing_resp.status_code == 404

    reset_database_state()


def test_settings_endpoint_redacts_keys_and_updates_preferences(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_isolated_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.settings.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        get_resp = client.get("/api/v1/settings")
        assert get_resp.status_code == 200
        assert "fake-secret-key-should-never-leak" not in get_resp.text
        payload = get_resp.json()
        by_name = {p["provider"]: p for p in payload["providers"]}
        assert by_name["gemini"]["configured"] is True
        assert by_name["groq"]["configured"] is False

        patch_resp = client.patch(
            "/api/v1/settings",
            json={"default_primary_llm": "groq", "redact_source_in_traces": False},
        )
        assert patch_resp.status_code == 200
        updated = patch_resp.json()
        assert updated["default_primary_llm"] == "groq"
        assert updated["redact_source_in_traces"] is False

    reset_database_state()


def test_frontend_pages_and_local_vendor_assets_serve_cleanly(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_isolated_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        for route in (
            "/",
            "/dashboard.html",
            "/analyze.html",
            "/results.html",
            "/history.html",
            "/settings.html",
            "/css/styles.css",
            "/js/app.js",
            "/vendor/bootstrap.min.css",
            "/vendor/bootstrap.bundle.min.js",
            "/vendor/chart.umd.min.js",
        ):
            resp = client.get(route)
            assert resp.status_code == 200, f"Expected 200 for {route}, got {resp.status_code}"

    reset_database_state()
