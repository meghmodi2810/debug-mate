"""API integration tests for Phase 2 code and file analysis endpoints."""

from pathlib import Path

from app.main import create_app
from fastapi.testclient import TestClient

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "data" / "sample_code"


def test_analyze_code_endpoint_returns_normalized_report_and_updates_metrics() -> None:
    vulnerable_code = (SAMPLES_DIR / "vulnerable_sample.py").read_text(encoding="utf-8")

    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/analyze/code",
            json={"code": vulnerable_code, "filename": "vulnerable_sample.py"},
        )
        metrics_response = client.get("/api/v1/metrics")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"completed", "completed_with_warnings"}
    assert payload["total_findings"] >= 4
    assert payload["severity_counts"]["high"] + payload["severity_counts"]["critical"] >= 1
    assert payload["category_counts"]["security"] >= 4
    assert 0.0 <= payload["overall_score"] < 100.0
    assert len(payload["files"]) == 1
    assert payload["files"][0]["filename"] == "vulnerable_sample.py"

    assert metrics_response.status_code == 200
    assert metrics_response.json()["total_analyses"] == 1


def test_analyze_code_rejects_path_traversal_and_non_python_extension() -> None:
    with TestClient(create_app()) as client:
        traversal_resp = client.post(
            "/api/v1/analyze/code",
            json={"code": "x = 1\n", "filename": "../evil.py"},
        )
        ext_resp = client.post(
            "/api/v1/analyze/code",
            json={"code": "console.log(1);", "filename": "app.js"},
        )

    assert traversal_resp.status_code == 400
    assert ext_resp.status_code == 415


def test_analyze_file_endpoint_supports_multiple_python_uploads() -> None:
    clean_bytes = (SAMPLES_DIR / "clean_sample.py").read_bytes()
    buggy_bytes = (SAMPLES_DIR / "buggy_sample.py").read_bytes()

    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/analyze/file",
            files=[
                ("files", ("clean_sample.py", clean_bytes, "text/x-python")),
                ("files", ("buggy_sample.py", buggy_bytes, "text/x-python")),
            ],
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["files"]) == 2
    assert payload["files"][0]["filename"] == "clean_sample.py"
    assert payload["files"][0]["file_score"] == 100.0
    assert payload["files"][1]["filename"] == "buggy_sample.py"
    assert len(payload["files"][1]["findings"]) >= 3


def test_analyze_file_rejects_invalid_extension_and_binary_payload() -> None:
    with TestClient(create_app()) as client:
        bad_ext = client.post(
            "/api/v1/analyze/file",
            files=[("files", ("notes.txt", b"hello", "text/plain"))],
        )
        binary_file = client.post(
            "/api/v1/analyze/file",
            files=[("files", ("binary.py", b"\x00\x01\x02", "application/octet-stream"))],
        )

    assert bad_ext.status_code == 415
    assert binary_file.status_code == 400
