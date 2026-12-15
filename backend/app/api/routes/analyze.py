"""Code submission and static analysis API endpoints."""

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from app.core.config import get_settings
from app.schemas.analysis import AnalysisResponse, CodeAnalyzeRequest
from app.services.analysis_service import analyze_python_files
from app.utils.validators import InputValidationError

router = APIRouter(prefix="/analyze", tags=["Analysis"])


@router.post(
    "/code",
    response_model=AnalysisResponse,
    summary="Parse and statically analyze submitted Python code",
)
async def analyze_code(payload: CodeAnalyzeRequest, request: Request) -> AnalysisResponse:
    """Validate, AST-parse, and run deterministic static analysis on submitted Python code."""
    settings = get_settings()
    try:
        response = await analyze_python_files(
            [(payload.filename, payload.code)],
            max_code_size_bytes=settings.max_code_size_bytes,
            max_files_per_request=settings.max_files_per_request,
            include_pyright=payload.include_pyright,
            include_semgrep=payload.include_semgrep,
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
    language: Annotated[Literal["python"], Form()] = "python",
    include_pyright: Annotated[bool, Form()] = False,
    include_semgrep: Annotated[bool, Form()] = False,
) -> AnalysisResponse:
    """Validate uploaded Python files, parse AST, and return normalized static findings."""
    if language != "python":
        raise HTTPException(
            status_code=400,
            detail="Only Python ('python') is supported in Version 1.",
        )

    settings = get_settings()
    submissions: list[tuple[str, str | bytes]] = []
    for upload in files:
        raw_bytes = await upload.read()
        submissions.append((upload.filename or "", raw_bytes))

    try:
        response = await analyze_python_files(
            submissions,
            max_code_size_bytes=settings.max_code_size_bytes,
            max_files_per_request=settings.max_files_per_request,
            include_pyright=include_pyright,
            include_semgrep=include_semgrep,
        )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if hasattr(request.app.state, "total_analyses"):
        request.app.state.total_analyses += 1
    return response
