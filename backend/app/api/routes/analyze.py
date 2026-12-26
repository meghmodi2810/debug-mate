"""Code, file, and GitHub repository analysis API routes + live CI/CD job endpoints."""

import asyncio
import json
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis_client import get_redis_store
from app.database.models import User
from app.database.session import get_db
from app.ml.predict import predict_findings_safe
from app.schemas.analysis import (
    AnalysisResponse,
    CodeAnalyzeRequest,
    JobStartResponse,
    RepoAnalyzeRequest,
)
from app.services.analysis_service import analyze_python_files
from app.services.auth_service import (
    GUEST_MAX_FILES,
    get_optional_current_user,
    is_guest_browser_request,
    resolve_scoped_settings,
)
from app.services.github_service import extract_python_files_from_zip_bytes
from app.services.job_manager import (
    ScanJobResponse,
    execute_pipeline_for_submissions,
    get_job_status_async,
    start_scan_job,
)
from app.services.persistence_service import (
    build_feature_inputs_for_response,
    save_static_analysis_to_db,
)
from app.utils.validators import (
    InputValidationError,
    validate_file_count,
    validate_repository_url,
)

router = APIRouter(prefix="/analyze", tags=["Analysis"])


async def enforce_analyze_rate_limit(request: Request) -> None:
    """Apply distributed Redis sliding-window rate limiting on expensive analysis routes."""
    cfg = get_settings()
    limit = max(1, cfg.rate_limit_requests_per_minute)
    forwarded_for = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    client_ip = forwarded_for or (request.client.host if request.client else "unknown")
    allowed, _remaining, retry_after = await get_redis_store().check_rate_limit(
        f"analyze:{client_ip}",
        limit=limit,
        window_seconds=60,
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded ({limit} analyses/minute). Retry in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )


async def _split_and_expand_uploads(
    files: list[UploadFile],
    *,
    max_files: int,
    max_file_bytes: int,
) -> tuple[list[tuple[str, str | bytes]], list[tuple[str, str, int]], str, Literal["file", "zip"]]:
    """Validate uploaded .py and .zip files, expanding ZIP archives safely in memory."""
    if not files:
        raise InputValidationError("At least one file must be uploaded.", status_code=400)

    regular_submissions: list[tuple[str, str | bytes]] = []
    zip_entries: list[tuple[str, str, int]] = []
    zip_names: list[str] = []
    raw_names: list[str] = []

    for upload in files:
        raw_name = (upload.filename or "").strip()
        payload = await upload.read()
        if raw_name.lower().endswith(".zip"):
            if "/" in raw_name or "\\" in raw_name or ".." in raw_name or ":" in raw_name:
                raise InputValidationError(
                    "Invalid archive filename: path traversal characters are not allowed.",
                    status_code=400,
                )
            archive_label = Path(raw_name).name or "project.zip"
            zip_names.append(archive_label)
            raw_names.append(archive_label)
            remaining = max(1, max_files - len(regular_submissions) - len(zip_entries))
            extracted, _ = extract_python_files_from_zip_bytes(
                payload,
                source_label=archive_label,
                max_files=remaining,
                max_file_bytes=max_file_bytes,
                strip_root_dir=False,
            )
            zip_entries.extend(extracted)
        else:
            raw_names.append(raw_name or "file.py")
            regular_submissions.append((raw_name, payload))

    total_count = len(regular_submissions) + len(zip_entries)
    validate_file_count(total_count, max_files)

    source_kind: Literal["file", "zip"] = "zip" if zip_names and not regular_submissions else "file"
    if zip_names and not regular_submissions:
        label = ", ".join(zip_names[:3])
    elif len(raw_names) == 1:
        label = raw_names[0]
    else:
        label = f"{raw_names[0]} (+{len(raw_names) - 1} files)"

    return regular_submissions, zip_entries, label, source_kind


@router.post(
    "/code",
    response_model=AnalysisResponse,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Analyze submitted Python code (quick static or full AI review)",
)
async def analyze_code(
    payload: CodeAnalyzeRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> AnalysisResponse:
    """Validate, analyze, persist, and return normalized review results."""
    settings = get_settings()
    try:
        if payload.mode == "quick" and (payload.include_pyright or payload.include_semgrep):
            response = await analyze_python_files(
                [(payload.filename, payload.code)],
                max_code_size_bytes=settings.max_code_size_bytes,
                max_files_per_request=settings.max_files_per_request,
                include_pyright=payload.include_pyright,
                include_semgrep=payload.include_semgrep,
            )
            feat_map = build_feature_inputs_for_response(response)
            keys = list(feat_map.keys())
            preds = (
                predict_findings_safe([feat_map[k] for k in keys], settings=settings)
                if keys
                else []
            )
            ml_map = {k: p for k, p in zip(keys, preds, strict=True) if p is not None}
            save_static_analysis_to_db(
                db,
                response,
                ml_predictions_by_key=ml_map,
                title=payload.filename,
                submission_type="code",
                input_preview="\n".join(payload.code.splitlines()[:16])[:800],
            )
            await get_redis_store().delete_keys("dm:cache:history")
        else:
            response, _ = await execute_pipeline_for_submissions(
                submissions=[(payload.filename, payload.code)],
                submission_type="code",
                title=payload.filename,
                mode=payload.mode,
            )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if hasattr(request.app.state, "total_analyses"):
        request.app.state.total_analyses += 1
    return response


@router.post(
    "/file",
    response_model=AnalysisResponse,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Upload and analyze one or more Python source files",
)
async def analyze_files(
    request: Request,
    files: Annotated[list[UploadFile], File(description="Python (.py) files or .zip archive.")],
    db: Annotated[Session, Depends(get_db)],
    language: Annotated[Literal["python"], Form()] = "python",
    include_pyright: Annotated[bool, Form()] = False,
    include_semgrep: Annotated[bool, Form()] = False,
    mode: Annotated[Literal["quick", "ai"], Form()] = "quick",
) -> AnalysisResponse:
    """Validate uploaded Python/ZIP files, analyze, persist, and return normalized results."""
    if language != "python":
        raise HTTPException(
            status_code=400,
            detail="Only Python ('python') is supported in Version 1.",
        )

    settings = get_settings()
    try:
        regular_subs, zip_entries, label, source_kind = await _split_and_expand_uploads(
            files,
            max_files=settings.max_files_per_request,
            max_file_bytes=settings.max_code_size_bytes,
        )
        if mode == "quick" and (include_pyright or include_semgrep) and not zip_entries:
            response = await analyze_python_files(
                regular_subs,
                max_code_size_bytes=settings.max_code_size_bytes,
                max_files_per_request=settings.max_files_per_request,
                include_pyright=include_pyright,
                include_semgrep=include_semgrep,
            )
            save_static_analysis_to_db(
                db,
                response,
                title=label,
                submission_type=source_kind,
            )
            await get_redis_store().delete_keys("dm:cache:history")
        else:
            response, _ = await execute_pipeline_for_submissions(
                submissions=regular_subs,
                pre_validated_files=zip_entries,
                submission_type=source_kind,
                title=label,
                mode=mode,
            )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if hasattr(request.app.state, "total_analyses"):
        request.app.state.total_analyses += 1
    return response


@router.post(
    "/repository",
    response_model=AnalysisResponse,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Analyze a public GitHub repository",
)
async def analyze_repository(
    payload: RepoAnalyzeRequest,
    request: Request,
) -> AnalysisResponse:
    """Validate a public GitHub URL (SSRF-safe), extract Python files, and analyze."""
    try:
        response, _ = await execute_pipeline_for_submissions(
            repository_url=payload.repository_url,
            mode=payload.mode,
            max_files=payload.max_files,
        )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if hasattr(request.app.state, "total_analyses"):
        request.app.state.total_analyses += 1
    return response


@router.post(
    "/jobs/code",
    response_model=JobStartResponse,
    status_code=202,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Start an asynchronous CI/CD code scan job",
)
async def start_code_job(
    payload: CodeAnalyzeRequest,
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> JobStartResponse:
    """Launch a code review job in the background and return its job_id."""
    is_guest = is_guest_browser_request(request, current_user)
    if current_user is None and payload.mode == "ai":
        raise HTTPException(
            status_code=403,
            detail=(
                "Sign in to run the 5-Agent AI workflow. Guests can run Quick Static + ML checks."
            ),
        )
    effective_settings, _ = await resolve_scoped_settings(request, current_user, get_settings())
    job_id = start_scan_job(
        source_type="code",
        mode=payload.mode,
        target_label=payload.filename,
        title=payload.filename,
        submissions=[(payload.filename, payload.code)],
        app_state=request.app.state,
        user_id=current_user.id if current_user else None,
        persist_to_db=not is_guest,
        settings_override=effective_settings,
    )
    return JobStartResponse(job_id=job_id)


@router.post(
    "/jobs/file",
    response_model=JobStartResponse,
    status_code=202,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Start an asynchronous CI/CD file or ZIP upload scan job",
)
async def start_file_job(
    request: Request,
    files: Annotated[list[UploadFile], File(description="Python (.py) files or .zip archive.")],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
    mode: Annotated[Literal["quick", "ai"], Form()] = "ai",
) -> JobStartResponse:
    """Validate uploaded .py/.zip files and launch an async scan job with live step tracking."""
    is_guest = is_guest_browser_request(request, current_user)
    if current_user is None and mode == "ai":
        raise HTTPException(
            status_code=403,
            detail=(
                "Sign in to run the 5-Agent AI workflow. Guests can run Quick Static + ML checks."
            ),
        )
    settings = get_settings()
    file_cap = (
        min(settings.max_files_per_request, GUEST_MAX_FILES)
        if current_user is None
        else settings.max_files_per_request
    )
    try:
        regular_subs, zip_entries, label, source_kind = await _split_and_expand_uploads(
            files,
            max_files=file_cap,
            max_file_bytes=settings.max_code_size_bytes,
        )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    effective_settings, _ = await resolve_scoped_settings(request, current_user, settings)
    job_id = start_scan_job(
        source_type=source_kind,
        mode=mode,
        target_label=label,
        submissions=regular_subs,
        pre_validated_files=zip_entries,
        title=label,
        max_files=file_cap,
        app_state=request.app.state,
        user_id=current_user.id if current_user else None,
        persist_to_db=not is_guest,
        settings_override=effective_settings,
    )
    return JobStartResponse(job_id=job_id)


@router.post(
    "/jobs/repository",
    response_model=JobStartResponse,
    status_code=202,
    dependencies=[Depends(enforce_analyze_rate_limit)],
    summary="Start an asynchronous CI/CD GitHub repository scan job",
)
async def start_repository_job(
    payload: RepoAnalyzeRequest,
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> JobStartResponse:
    """Validate GitHub URL syntax early, then run the full repository scan asynchronously."""
    is_guest = is_guest_browser_request(request, current_user)
    if current_user is None and payload.mode == "ai":
        raise HTTPException(
            status_code=403,
            detail=(
                "Sign in to run the 5-Agent AI workflow. Guests can run Quick Static + ML checks."
            ),
        )
    try:
        canonical = validate_repository_url(payload.repository_url, resolve_dns=False)
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    settings = get_settings()
    repo_file_cap = (
        min(payload.max_files, GUEST_MAX_FILES)
        if current_user is None
        else min(payload.max_files, settings.max_files_per_request)
    )
    effective_settings, _ = await resolve_scoped_settings(request, current_user, settings)
    job_id = start_scan_job(
        source_type="repository",
        mode=payload.mode,
        target_label=canonical,
        repository_url=canonical,
        max_files=repo_file_cap,
        app_state=request.app.state,
        user_id=current_user.id if current_user else None,
        persist_to_db=not is_guest,
        settings_override=effective_settings,
    )
    return JobStartResponse(job_id=job_id)


@router.get(
    "/jobs/{job_id}",
    response_model=ScanJobResponse,
    summary="Poll live CI/CD pipeline step status for a scan job",
)
async def poll_scan_job(job_id: str) -> ScanJobResponse:
    """Return live step statuses, durations, logs, and final analysis_id."""
    snapshot = await get_job_status_async(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"Scan job '{job_id}' not found.")
    return snapshot


@router.get(
    "/jobs/{job_id}/stream",
    summary="Stream real-time Server-Sent Events (SSE) for a scan job",
)
async def stream_scan_job(job_id: str, request: Request) -> StreamingResponse:
    """Emit SSE updates via Redis Pub/Sub (multi-node) or local async polling fallback."""
    initial = await get_job_status_async(job_id)
    if initial is None:
        raise HTTPException(status_code=404, detail=f"Scan job '{job_id}' not found.")

    store = get_redis_store()

    async def _event_generator():
        last_payload = initial.model_dump_json()
        yield f"event: step\ndata: {last_payload}\n\n"
        if initial.status in {"completed", "failed"}:
            return

        if store.is_redis_connected:
            async for event in store.subscribe(f"dm:job_events:{job_id}"):
                if await request.is_disconnected():
                    break
                if event:
                    payload = json.dumps(event)
                    if payload != last_payload:
                        last_payload = payload
                        yield f"event: step\ndata: {payload}\n\n"
                    if event.get("status") in {"completed", "failed"}:
                        break
            return

        while True:
            if await request.is_disconnected():
                break
            snapshot = await get_job_status_async(job_id)
            if snapshot is None:
                break
            payload = snapshot.model_dump_json()
            if payload != last_payload:
                last_payload = payload
                yield f"event: step\ndata: {payload}\n\n"
            if snapshot.status in {"completed", "failed"}:
                break
            await asyncio.sleep(0.25)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
