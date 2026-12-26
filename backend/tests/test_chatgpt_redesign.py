"""Tests for the CodeSentry AI ChatGPT-style redesign & supporting backend APIs."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.core.config import Settings
from app.database.session import init_database, reset_database_state
from app.llm.providers import ProviderNotConfiguredError
from app.main import create_app
from app.schemas.llm import LLMInvocationMetadata, LLMTextResponse
from app.services.job_manager import start_scan_job
from fastapi.testclient import TestClient


def _make_settings(tmp_path: Path) -> Settings:
    db_path = (tmp_path / "redesign_test.db").resolve().as_posix()
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path}",
        chroma_persist_directory=str(tmp_path / "chroma"),
        mlflow_tracking_uri=f"file:///{(tmp_path / 'mlruns').as_posix()}",
        google_api_key="secret-test-key-never-expose",
        openai_api_key="",
        groq_api_key="",
    )


def _build_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_zip_upload_extracts_python_preserves_paths_and_blocks_zip_slip(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    zip_bytes = _build_zip(
        {
            "src/app.py": b"import subprocess\nsubprocess.run('ls', shell=True)\n",
            "../escape.py": b"print('should be skipped safely')\n",
            "README.md": b"# ignored\n",
        }
    )

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        resp = client.post(
            "/api/v1/analyze/file",
            files={"files": ("my_project.zip", zip_bytes, "application/zip")},
            data={"mode": "quick"},
        )
        assert resp.status_code == 200
        body = resp.json()
        analyzed_names = [f["filename"] for f in body["files"]]
        assert analyzed_names == ["src/app.py"]

        detail = client.get(f"/api/v1/analysis/{body['analysis_id']}").json()
        assert detail["submission_type"] == "zip"
        assert detail["title"] == "my_project.zip"
        assert len(detail["messages"]) == 2
        assert detail["messages"][0]["role"] == "user"
        assert detail["messages"][1]["role"] == "assistant"

        # Empty / binary-only ZIP should cleanly return 400
        empty_zip = _build_zip({"notes.txt": b"no python here"})
        bad_resp = client.post(
            "/api/v1/analyze/file",
            files={"files": ("no_py.zip", empty_zip, "application/zip")},
            data={"mode": "quick"},
        )
        assert bad_resp.status_code == 400

    reset_database_state()


def test_conversation_rename_and_grounded_followup_chat(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    sample_code = (
        "import sqlite3\n"
        "def find_user(uid):\n"
        "    conn = sqlite3.connect('app.db')\n"
        "    return conn.execute(f\"SELECT * FROM users WHERE id = '{uid}'\").fetchall()\n"
    )

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        submit = client.post(
            "/api/v1/analyze/code",
            json={
                "code": sample_code,
                "filename": "db_queries.py",
                "language": "python",
                "mode": "quick",
            },
        )
        assert submit.status_code == 200
        analysis_id = submit.json()["analysis_id"]

        # Rename conversation
        renamed = client.patch(
            f"/api/v1/analysis/{analysis_id}",
            json={"title": "Auth Query Security Audit"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Auth Query Security Audit"

        # History search finds by updated title
        hist = client.get("/api/v1/history", params={"search": "Security Audit"}).json()
        assert len(hist["items"]) == 1
        assert hist["items"][0]["analysis_id"] == analysis_id

        # Grounded follow-up Q&A calls ModelRouter with persisted context
        mock_reply = LLMTextResponse(
            content="Use parameterized queries on line 4 of `db_queries.py`.",
            metadata=LLMInvocationMetadata(
                provider="gemini",
                model_name="gemini-3.5-flash-lite",
                latency_ms=42.0,
            ),
        )
        with patch(
            "app.services.followup_service.ModelRouter.ainvoke_text",
            new=AsyncMock(return_value=mock_reply),
        ) as mock_llm:
            chat_resp = client.post(
                f"/api/v1/analysis/{analysis_id}/chat",
                json={"question": "How do I fix the SQL issue?"},
            )
            assert chat_resp.status_code == 200
            chat_data = chat_resp.json()
            assert "parameterized queries" in chat_data["assistant_message"]["content"]
            assert chat_data["provider"] == "gemini"
            sent_messages = mock_llm.call_args.args[0]
            assert "db_queries.py" in sent_messages[0].content

        # Verify persisted chat messages reload cleanly
        reopened = client.get(f"/api/v1/analysis/{analysis_id}").json()
        chat_msgs = [m for m in reopened["messages"] if m["message_kind"] == "chat"]
        assert len(chat_msgs) == 2

        # Missing provider keys return actionable 503 instead of fabricating output
        with patch(
            "app.services.followup_service.ModelRouter.ainvoke_text",
            new=AsyncMock(side_effect=ProviderNotConfiguredError("No keys configured")),
        ):
            unconfigured = client.post(
                f"/api/v1/analysis/{analysis_id}/chat",
                json={"question": "Summarize again"},
            )
            assert unconfigured.status_code == 503

    reset_database_state()


def test_sse_stream_and_redesigned_frontend_modules_serve_cleanly(tmp_path: Path) -> None:
    reset_database_state()
    settings = _make_settings(tmp_path)
    init_database(database_url=settings.database_url, settings=settings)

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        for route in (
            "/",
            "/css/styles.css",
            "/js/highlight.js",
            "/js/api.js",
            "/js/report.js",
            "/js/app.js",
            "/vendor/bootstrap.min.css",
            "/vendor/bootstrap.bundle.min.js",
            "/vendor/chart.umd.min.js",
        ):
            resp = client.get(route)
            assert resp.status_code == 200
            assert "secret-test-key-never-expose" not in resp.text

        index_resp = client.get("/")
        assert "What should we review today?" in index_resp.text
        assert "Debug Mate" in index_resp.text
        assert "CodeSentry" not in index_resp.text
        assert "no-store" in index_resp.headers.get("cache-control", "")

        report_js = client.get("/js/report.js").text
        assert "Show details" in report_js

        dash_resp = client.get("/dashboard.html")
        assert dash_resp.status_code == 200
        assert "What should we review today?" in dash_resp.text
        assert 'http-equiv="refresh"' not in dash_resp.text

        # Quick async job stream emits valid JSON SSE frames through completion
        with patch("app.services.job_manager.get_settings", return_value=settings):
            import asyncio

            async def _run_sse_check() -> list[dict]:
                job_id = start_scan_job(
                    source_type="code",
                    mode="quick",
                    target_label="sse_test.py",
                    submissions=[("sse_test.py", "def add(a, b):\n    return a + b\n")],
                )
                for _ in range(40):
                    await asyncio.sleep(0.15)
                    snap = client.get(f"/api/v1/analyze/jobs/{job_id}").json()
                    if snap["status"] in {"completed", "failed"}:
                        break
                sse_resp = client.get(f"/api/v1/analyze/jobs/{job_id}/stream")
                assert sse_resp.status_code == 200
                frames = []
                for line in sse_resp.text.splitlines():
                    if line.startswith("data: "):
                        frames.append(json.loads(line[6:]))
                return frames

            frames = asyncio.run(_run_sse_check())
            assert frames
            assert frames[-1]["status"] == "completed"
            assert frames[-1]["analysis_id"]

    reset_database_state()
