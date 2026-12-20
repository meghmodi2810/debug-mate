"""Optional Amazon S3 archival for generated PDF review reports."""

import asyncio
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _s3_client(region: str) -> Any:
    return boto3.client("s3", region_name=region)


def _upload_sync(
    bucket: str,
    key: str,
    pdf_bytes: bytes,
    region: str,
) -> str:
    client = _s3_client(region)
    client.put_object(
        Bucket=bucket,
        Key=key,
        Body=pdf_bytes,
        ContentType="application/pdf",
        ServerSideEncryption="AES256",
    )
    return f"s3://{bucket}/{key}"


def _download_sync(s3_uri: str, region: str) -> bytes | None:
    if not s3_uri.startswith("s3://"):
        return None
    bucket_and_key = s3_uri[len("s3://") :]
    if "/" not in bucket_and_key:
        return None
    bucket, key = bucket_and_key.split("/", 1)
    client = _s3_client(region)
    obj = client.get_object(Bucket=bucket, Key=key)
    body = obj["Body"].read()
    return bytes(body)


async def archive_pdf_report_to_s3(
    analysis_id: str,
    pdf_bytes: bytes,
    *,
    settings: Settings | None = None,
) -> str | None:
    """Upload PDF bytes to S3 when S3_BUCKET_NAME is set; fail soft on transient S3 issues."""
    cfg = settings or get_settings()
    bucket = cfg.s3_bucket_name.strip()
    if not bucket:
        return None
    key = f"reports/{analysis_id}/debug-mate-report-{analysis_id[:8]}.pdf"
    try:
        uri = await asyncio.to_thread(_upload_sync, bucket, key, pdf_bytes, cfg.aws_region)
        logger.info("s3_report_archived", analysis_id=analysis_id, uri=uri)
        return uri
    except (BotoCoreError, ClientError, OSError) as exc:
        logger.warning("s3_report_archive_skipped", analysis_id=analysis_id, reason=str(exc))
        return None


async def fetch_archived_pdf_from_s3(
    s3_uri: str | None,
    *,
    settings: Settings | None = None,
) -> bytes | None:
    """Retrieve previously archived PDF bytes from S3, returning None on miss/error."""
    if not s3_uri or not s3_uri.startswith("s3://"):
        return None
    cfg = settings or get_settings()
    try:
        return await asyncio.to_thread(_download_sync, s3_uri, cfg.aws_region)
    except (BotoCoreError, ClientError, OSError) as exc:
        logger.warning("s3_report_fetch_skipped", uri=s3_uri, reason=str(exc))
        return None
