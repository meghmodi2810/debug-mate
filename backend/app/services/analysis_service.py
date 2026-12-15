"""Service layer orchestrating validation, AST parsing, and static analysis."""

import time
import uuid
from datetime import UTC, datetime
from typing import Literal

from app.analysis.code_parser import parse_python_code
from app.analysis.static_analysis import run_static_analysis
from app.core.logging import get_logger
from app.schemas.analysis import (
    AnalysisResponse,
    FileAnalysisResult,
    FindingCategory,
    NormalizedFinding,
    SeverityLevel,
)
from app.utils.validators import validate_code_submission, validate_file_count

logger = get_logger(__name__)

SCORING_CRITERIA = (
    "Starts at 100.0 per file; deducts 20.0 (critical), 10.0 (high), 4.0 (medium), and 1.5 (low) "
    "per finding; syntax errors cap file score at 40.0; clamped to [0.0, 100.0]. "
    "Overall score is the arithmetic mean across all analyzed files."
)

SEVERITY_PENALTIES: dict[SeverityLevel, float] = {
    "critical": 20.0,
    "high": 10.0,
    "medium": 4.0,
    "low": 1.5,
}


def _empty_severity_counts() -> dict[SeverityLevel, int]:
    return {"critical": 0, "high": 0, "medium": 0, "low": 0}


def _empty_category_counts() -> dict[FindingCategory, int]:
    return {"bug": 0, "security": 0, "performance": 0, "maintainability": 0}


def _count_findings(
    findings: list[NormalizedFinding],
) -> tuple[dict[SeverityLevel, int], dict[FindingCategory, int]]:
    sev_counts = _empty_severity_counts()
    cat_counts = _empty_category_counts()
    for finding in findings:
        sev_counts[finding.severity] += 1
        cat_counts[finding.category] += 1
    return sev_counts, cat_counts


def _compute_file_score(findings: list[NormalizedFinding], *, syntax_valid: bool) -> float:
    score = 100.0
    for finding in findings:
        score -= SEVERITY_PENALTIES[finding.severity]
    if not syntax_valid:
        score = min(score, 40.0)
    return round(max(0.0, min(100.0, score)), 1)


async def analyze_python_files(
    submissions: list[tuple[str, str | bytes]],
    *,
    max_code_size_bytes: int,
    max_files_per_request: int,
    include_pyright: bool = False,
    include_semgrep: bool = False,
) -> AnalysisResponse:
    """Validate, parse, and statically analyze one or more submitted Python files."""
    started = time.perf_counter()
    validate_file_count(len(submissions), max_files_per_request)

    validated_items: list[tuple[str, str, int]] = []
    seen_filenames: dict[str, int] = {}
    for raw_filename, raw_content in submissions:
        safe_name, source, size_bytes = validate_code_submission(
            raw_content,
            raw_filename,
            max_code_size_bytes,
        )
        # Ensure duplicate uploaded filenames remain distinguishable in the report.
        count = seen_filenames.get(safe_name, 0) + 1
        seen_filenames[safe_name] = count
        effective_name = safe_name if count == 1 else f"{count}_{safe_name}"
        validated_items.append((effective_name, source, size_bytes))

    analysis_id = str(uuid.uuid4())
    file_results: list[FileAnalysisResult] = []
    has_tool_warnings = False

    for filename, source, size_bytes in validated_items:
        file_started = time.perf_counter()
        code_structure = parse_python_code(source, filename=filename)
        findings, tool_statuses = await run_static_analysis(
            source,
            filename,
            code_structure,
            include_pyright=include_pyright,
            include_semgrep=include_semgrep,
        )
        if any(ts.status in {"failed", "timeout"} for ts in tool_statuses):
            has_tool_warnings = True

        sev_counts, cat_counts = _count_findings(findings)
        file_score = _compute_file_score(findings, syntax_valid=code_structure.syntax_valid)
        file_duration_ms = round((time.perf_counter() - file_started) * 1000.0, 2)

        file_results.append(
            FileAnalysisResult(
                filename=filename,
                language="python",
                size_bytes=size_bytes,
                code_structure=code_structure,
                findings=findings,
                tool_statuses=tool_statuses,
                severity_counts=sev_counts,
                category_counts=cat_counts,
                file_score=file_score,
                duration_ms=file_duration_ms,
            )
        )

    total_sev = _empty_severity_counts()
    total_cat = _empty_category_counts()
    total_findings = 0
    for result in file_results:
        total_findings += len(result.findings)
        for sev_key, sev_val in result.severity_counts.items():
            total_sev[sev_key] += sev_val
        for cat_key, cat_val in result.category_counts.items():
            total_cat[cat_key] += cat_val

    overall_score = round(
        sum(item.file_score for item in file_results) / len(file_results),
        1,
    )
    total_duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    status: Literal["completed", "completed_with_warnings", "failed"] = (
        "completed_with_warnings" if has_tool_warnings else "completed"
    )

    logger.info(
        "static_analysis_completed",
        analysis_id=analysis_id,
        file_count=len(file_results),
        total_findings=total_findings,
        overall_score=overall_score,
        duration_ms=total_duration_ms,
    )

    return AnalysisResponse(
        analysis_id=analysis_id,
        status=status,
        language="python",
        created_at=datetime.now(UTC),
        files=file_results,
        total_findings=total_findings,
        severity_counts=total_sev,
        category_counts=total_cat,
        overall_score=overall_score,
        scoring_criteria=SCORING_CRITERIA,
        duration_ms=total_duration_ms,
    )
