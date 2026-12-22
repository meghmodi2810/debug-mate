"""Phase 9 readiness tests: optional S3 PDF archival, IAM policy validity & EC2 bootstrap."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.database.models import AnalysisRecord
from app.database.session import get_session_factory, init_database, reset_database_state
from app.main import create_app
from app.services.s3_service import archive_pdf_report_to_s3
from botocore.exceptions import BotoCoreError
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


async def test_s3_archive_noop_when_bucket_unconfigured(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 's3_noop.db').as_posix()}",
        s3_bucket_name="",
    )
    assert await archive_pdf_report_to_s3("abc-123", b"%PDF-1.4", settings=cfg) is None


def test_pdf_download_archives_to_s3_and_degrades_gracefully(tmp_path: Path) -> None:
    reset_database_state()
    db_file = (tmp_path / "phase9_s3.db").resolve().as_posix()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_file}",
        s3_bucket_name="debug-mate-reports-test",
        aws_region="ap-south-1",
        redis_url="",
    )
    init_database(database_url=settings.database_url, settings=settings)

    mock_s3 = MagicMock()
    stored_objects: dict[str, bytes] = {}

    def _put_object(**kwargs):
        stored_objects[kwargs["Key"]] = kwargs["Body"]

    def _get_object(**kwargs):
        body_mock = MagicMock()
        body_mock.read.return_value = stored_objects[kwargs["Key"]]
        return {"Body": body_mock}

    mock_s3.put_object.side_effect = _put_object
    mock_s3.get_object.side_effect = _get_object

    with (
        patch("app.main.get_settings", return_value=settings),
        patch("app.api.routes.analyze.get_settings", return_value=settings),
        patch("app.services.job_manager.get_settings", return_value=settings),
        patch("app.services.s3_service.get_settings", return_value=settings),
        patch("app.services.s3_service._s3_client", return_value=mock_s3),
        patch("app.main.init_database", return_value=(None, "sqlite")),
        TestClient(create_app()) as client,
    ):
        post_resp = client.post(
            "/api/v1/analyze/code",
            json={"code": "x = 1\n", "filename": "s3_check.py", "mode": "quick"},
        )
        assert post_resp.status_code == 200
        aid = post_resp.json()["analysis_id"]

        # First download generates PDF & archives to S3
        dl1 = client.get(f"/api/v1/reports/{aid}")
        assert dl1.status_code == 200
        assert dl1.content.startswith(b"%PDF")
        assert mock_s3.put_object.call_count == 1

        with get_session_factory()() as db:
            rec = db.get(AnalysisRecord, aid)
            assert rec is not None and rec.report is not None
            assert (rec.report.report_file_path or "").startswith("s3://debug-mate-reports-test/")

        # Second download reads cached PDF directly from S3
        dl2 = client.get(f"/api/v1/reports/{aid}")
        assert dl2.status_code == 200
        assert dl2.content.startswith(b"%PDF")
        assert mock_s3.get_object.call_count == 1

        # Transient S3 error never blocks PDF download
        mock_s3.get_object.side_effect = BotoCoreError()
        dl3 = client.get(f"/api/v1/reports/{aid}")
        assert dl3.status_code == 200
        assert dl3.content.startswith(b"%PDF")

    reset_database_state()


def test_aws_deployment_policies_and_userdata_valid() -> None:
    aws_dir = REPO_ROOT / "deployment" / "aws"
    ec2_policy = json.loads((aws_dir / "iam-ec2-policy.json").read_text(encoding="utf-8"))
    gh_policy = json.loads((aws_dir / "iam-github-deploy-policy.json").read_text(encoding="utf-8"))
    trust_policy = json.loads(
        (aws_dir / "iam-github-oidc-trust-policy.json").read_text(encoding="utf-8")
    )
    assert len(ec2_policy["Statement"]) == 4
    assert len(gh_policy["Statement"]) == 3
    assert trust_policy["Statement"][0]["Action"] == "sts:AssumeRoleWithWebIdentity"

    userdata = (aws_dir / "ec2-user-data.sh").read_text(encoding="utf-8")
    assert "/swapfile" in userdata
    assert "ssm get-parameters-by-path" in userdata
    assert "alembic -c backend/alembic.ini upgrade head" in userdata
    assert "awslogs" in userdata
