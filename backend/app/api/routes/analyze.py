"""Code submission, multi-agent review, and static analysis API endpoints."""

import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.graph.workflow import run_code_review_workflow
from app.ml.predict import predict_findings_safe
from app.schemas.agents import AgentFinding, FinalReviewReport
from app.schemas.analysis import (
    AnalysisResponse,
    CodeAnalyzeRequest,
    CodeStructure,
    FileAnalysisResult,
    FindingCategory,
    NormalizedFinding,
    SeverityLevel,
    ToolExecutionStatus,
)
from app.services.analysis_service import (
    SCORING_CRITERIA,
    analyze_python_files,
)
from app.services.persistence_service import (
    build_feature_inputs_for_response,
    save_ai_report_to_db,
    save_static_analysis_to_db,
)
from app.utils.validators import (
    InputValidationError,
    validate_code_submission,
    validate_file_count,
)

router = APIRouter(prefix="/analyze", tags=["Analysis"])


def _agent_finding_to_normalized(finding: AgentFinding) -> NormalizedFinding:
    """Project a verified AgentFinding onto NormalizedFinding for unified API responses."""
    tool_name = "ast_parser"
    rule_id = "AI-REVIEW"
    if finding.tool_reference and ":" in finding.tool_reference:
        raw_tool, raw_rule = finding.tool_reference.split(":", 1)
        if raw_tool in {"ruff", "pylint", "bandit", "radon", "pyright", "semgrep", "ast_parser"}:
            tool_name = raw_tool
        rule_id = raw_rule.split(" ", 1)[0]

    return NormalizedFinding(
        id=finding.finding_id,
        tool=tool_name,  # type: ignore[arg-type]
        rule_id=rule_id,
        category=finding.category,
        severity=finding.severity,
        confidence=finding.confidence,
        file_path=finding.file_path,
        line_number=finding.line_number,
        title=finding.title,
        description=finding.description,
        recommendation=finding.recommendation,
        confirmed_by_tool=finding.confirmed_by_tool,
    )


async def _run_and_persist_submission(
    submissions: list[tuple[str, str | bytes]],
    *,
    mode: Literal["quick", "ai"],
    include_pyright: bool,
    include_semgrep: bool,
    db: Session,
) -> AnalysisResponse:
    """Validate, execute quick or full AI review, persist results, and return response."""
    settings = get_settings()

    if mode == "quick":
        response = await analyze_python_files(
            submissions,
            max_code_size_bytes=settings.max_code_size_bytes,
            max_files_per_request=settings.max_files_per_request,
            include_pyright=include_pyright,
            include_semgrep=include_semgrep,
        )
        feat_map = build_feature_inputs_for_response(response)
        ml_by_id: dict[str, object] = {}
        if feat_map:
            keys = list(feat_map.keys())
            preds = predict_findings_safe([feat_map[k] for k in keys], settings=settings)
            ml_by_id = {k: p for k, p in zip(keys, preds, strict=True) if p is not None}
        save_static_analysis_to_db(db, response, ml_predictions_by_key=ml_by_id)
        return response

    # Full 5-agent LangGraph AI workflow mode.
    started = time.perf_counter()
    validate_file_count(len(submissions), settings.max_files_per_request)

    validated: list[tuple[str, str, int]] = []
    for raw_name, raw_content in submissions:
        safe_name, source, size_bytes = validate_code_submission(
            raw_content, raw_name, settings.max_code_size_bytes
        )
        validated.append((safe_name, source, size_bytes))

    analysis_id = str(uuid.uuid4())
    created_at = datetime.now(UTC)
    file_results: list[FileAnalysisResult] = []
    combined_findings: list[AgentFinding] = []
    combined_citations: list[str] = []
    summaries: list[str] = []
    last_report: FinalReviewReport | None = None

    for safe_name, source, size_bytes in validated:
        file_started = time.perf_counter()
        state = await run_code_review_workflow(
            submitted_code=source,
            filename=safe_name,
            programming_language="python",
            use_llm=True,
            use_rag=True,
            settings=settings,
        )
        report = state.get("final_report")
        last_report = report
        structure = state.get("code_structure") or CodeStructure()
        statuses: list[ToolExecutionStatus] = list(state.get("tool_statuses") or [])
        agent_findings: list[AgentFinding] = list(report.findings) if report else []

        combined_findings.extend(agent_findings)
        if report:
            summaries.append(report.summary)
            for cit in report.citations:
                if cit not in combined_citations:
                    combined_citations.append(cit)

        norm_findings = [_agent_finding_to_normalized(f) for f in agent_findings]
        sev_counts: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        cat_counts: dict[FindingCategory, int] = {
            "bug": 0,
            "security": 0,
            "performance": 0,
            "maintainability": 0,
        }
        for nf in norm_findings:
            sev_counts[nf.severity] += 1
            cat_counts[nf.category] += 1

        file_score = report.overall_score if report else 100.0
        file_results.append(
            FileAnalysisResult(
                filename=safe_name,
                language="python",
                size_bytes=size_bytes,
                code_structure=structure,
                findings=norm_findings,
                tool_statuses=statuses,
                severity_counts=sev_counts,
                category_counts=cat_counts,
                file_score=file_score,
                duration_ms=round((time.perf_counter() - file_started) * 1000.0, 2),
            )
        )

    total_sev: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    total_cat: dict[FindingCategory, int] = {
        "bug": 0,
        "security": 0,
        "performance": 0,
        "maintainability": 0,
    }
    for fr in file_results:
        for k_sev, v_sev in fr.severity_counts.items():
            total_sev[k_sev] += v_sev
        for k_cat, v_cat in fr.category_counts.items():
            total_cat[k_cat] += v_cat

    overall_score = round(sum(fr.file_score for fr in file_results) / len(file_results), 1)
    total_duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    display_name = ", ".join(fr.filename for fr in file_results)

    merged_report = FinalReviewReport(
        analysis_id=analysis_id,
        filename=display_name,
        programming_language="python",
        execution_status="completed",
        summary=" ".join(summaries) or f"Completed AI review for {display_name}.",
        code_analysis=last_report.code_analysis if len(file_results) == 1 and last_report else None,
        findings=combined_findings,
        verification_results=(
            last_report.verification_results if len(file_results) == 1 and last_report else None
        ),
        severity_counts=total_sev,
        category_counts=total_cat,
        overall_score=overall_score,
        citations=combined_citations,
    )
    save_ai_report_to_db(db, merged_report, duration_ms=total_duration_ms, created_at=created_at)

    return AnalysisResponse(
        analysis_id=analysis_id,
        status="completed",
        language="python",
        created_at=created_at,
        files=file_results,
        total_findings=len(combined_findings),
        severity_counts=total_sev,
        category_counts=total_cat,
        overall_score=overall_score,
        scoring_criteria=SCORING_CRITERIA,
        duration_ms=total_duration_ms,
    )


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
    try:
        response = await _run_and_persist_submission(
            [(payload.filename, payload.code)],
            mode=payload.mode,
            include_pyright=payload.include_pyright,
            include_semgrep=payload.include_semgrep,
            db=db,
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
        raw_bytes = await upload.read()
        submissions.append((upload.filename or "", raw_bytes))

    try:
        response = await _run_and_persist_submission(
            submissions,
            mode=mode,
            include_pyright=include_pyright,
            include_semgrep=include_semgrep,
            db=db,
        )
    except InputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if hasattr(request.app.state, "total_analyses"):
        request.app.state.total_analyses += 1
    return response
