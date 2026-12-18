"""Code, file, and GitHub repository analysis API routes + live CI/CD job endpoints."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.ml.predict import predict_findings_safe
from app.schemas.analysis import (
    AnalysisResponse,
    CodeAnalyzeRequest,
    JobStartResponse,
    RepoAnalyzeRequest,
)
from app.services.analysis_service import analyze_python_files
from app.services.job_manager import (
    ScanJobResponse,
    execute_pipeline_for_submissions,
    get_job_status,
    start_scan_job,
)
from app.services.persistence_service import (
    build_feature_inputs_for_response,
    save_static_analysis_to_db,
)
from app.utils.validators import InputValidationError, validate_repository_url

router = APIRouter(prefix="/analyze", tags=["Analysis"])


@router.post(
    "/code",
    response_model=AnalysisResponse,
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
            save_static_analysis_to_db(db, response, ml_predictions_by_key=ml_map)
        else:
            response, _ = await execute_pipeline_for_submissions(
                submissions=[(payload.filename, payload.code)],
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
    summary="Upload and analyze one or more Python source files",
)
async def analyze_files(
    request: Request,
    files: Annotated[list[UploadFile], File(description="One or more Python (.py) files.")],
    db: Annotated[Session, Depends(get_db)],
    language: Annotated[Literal["python"], Form()] = "python",
    include_pyright: Annotated[bool, Form()] = False,
    include_semgrep: Annotated[bool, Form()] = False,
    mode: Annotated[Literal["quick", "ai"], Form()] = "quick",
) -> AnalysisResponse:
    """Validate uploaded Python files, analyze, persist, and return normalized results."""
    if language != "python":
        raise HTTPException(
            status_code=400,
            detail="Only Python ('python') is supported in Version 1.",
        )

    submissions: list[tuple[str, str | bytes]] = []
    for upload in files:
        submissions.append((upload.filename or "", await upload.read()))

    settings = get_settings()
    try:
        if mode == "quick" and (include_pyright or include_semgrep):
            response = await analyze_python_files(
                submissions,
                max_code_size_bytes=settings.max_code_size_bytes,
                max_files_per_request=settings.max_files_per_request,
                include_pyright=include_pyright,
                include_semgrep=include_semgrep,
            )
            save_static_analysis_to_db(db, response)
        else:
            response, _ = await execute_pipeline_for_submissions(
                submissions=submissions,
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
    summary="Start an asynchronous CI/CD code scan job",
)
async def start_code_job(payload: CodeAnalyzeRequest, request: Request) -> JobStartResponse:
    """Launch a code review job in the background and return its job_id."""
    job_id = start_scan_job(
        source_type="code",
        mode=payload.mode,
        target_label=payload.filename,
        submissions=[(payload.filename, payload.code)],
        app_state=request.app.state,
    )
    return JobStartResponse(job_id=job_id)


@router.post(
    "/jobs/file",
    response_model=JobStartResponse,
    status_code=202,
    summary="Start an asynchronous CI/CD file upload scan job",
)
async def start_file_job(
    request: Request,
    files: Annotated[list[UploadFile], File(description="One or more Python (.py) files.")],
    mode: Annotated[Literal["quick", "ai"], Form()] = "ai",
) -> JobStartResponse:
    """Read uploaded files and launch an async scan job with live step tracking."""
    submissions: list[tuple[str, str | bytes]] = []
    for upload in files:
        submissions.append((upload.filename or "", await upload.read()))
    label = ", ".join(name or "file.py" for name, _ in submissions[:3])
    job_id = start_scan_job(
        source_type="file",
        mode=mode,
        target_label=label or "uploaded_files.py",
        submissions=submissions,
        app_state=request.app.state,
    )
    return JobStartResponse(job_id=job_id)


@router.post(
    "/jobs/repository",
    response_model=JobStartResponse,
    status_code=202,
    summary="Start an asynchronous CI/CD GitHub repository scan job",
)
async def start_repository_job(
    payload: RepoAnalyzeRequest,
    request: Request,
) -> JobStartResponse:
    """Validate GitHub URL syntax early, then run the full repository scan asynchronously."""
    try:
        canonical = validate_repository_url(payload.repository_url, resolve_dns=False)
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    job_id = start_scan_job(
        source_type="repository",
        mode=payload.mode,
        target_label=canonical,
        repository_url=canonical,
        max_files=payload.max_files,
        app_state=request.app.state,
    )
    return JobStartResponse(job_id=job_id)


@router.get(
    "/jobs/{job_id}",
    response_model=ScanJobResponse,
    summary="Poll live CI/CD pipeline step status for a scan job",
)
async def poll_scan_job(job_id: str) -> ScanJobResponse:
    """Return live step statuses, durations, logs, and final analysis_id."""
    snapshot = get_job_status(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"Scan job '{job_id}' not found.")
    return snapshot
