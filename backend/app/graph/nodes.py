"""LangGraph node functions for the Debug Mate code review workflow."""

from typing import Any

from app.agents.code_analyzer import CodeAnalyzerAgent
from app.core.config import get_settings
from app.core.logging import get_logger
from app.graph.state import ReviewGraphState
from app.schemas.agents import FinalReviewReport
from app.services.analysis_service import compute_file_score
from app.utils.validators import InputValidationError, validate_code_submission

logger = get_logger(__name__)


async def input_validation_node(state: ReviewGraphState) -> dict[str, Any]:
    """Validate submitted language, filename, size, and text encoding before analysis."""
    settings = get_settings()
    language = (state.get("programming_language") or "python").lower()
    if language != "python":
        err = f"Unsupported programming language '{language}'. Only Python is supported in v1."
        logger.warning("graph_validation_failed", reason=err)
        return {
            "validation_passed": False,
            "execution_status": "failed",
            "errors": [err],
        }

    raw_code = state.get("submitted_code") or ""
    raw_filename = state.get("filename") or "submitted_code.py"
    try:
        safe_name, clean_source, _ = validate_code_submission(
            raw_code,
            raw_filename,
            settings.max_code_size_bytes,
        )
    except InputValidationError as exc:
        logger.warning("graph_validation_failed", filename=raw_filename, error=exc.message)
        return {
            "validation_passed": False,
            "execution_status": "failed",
            "errors": [exc.message],
        }

    return {
        "validation_passed": True,
        "filename": safe_name,
        "submitted_code": clean_source,
        "execution_status": "analyzing",
    }


async def code_analyzer_node(state: ReviewGraphState) -> dict[str, Any]:
    """Run Agent 1 (Code Analyzer) to build AST, static findings, and analysis context."""
    agent = CodeAnalyzerAgent()
    filename = state.get("filename") or "submitted_code.py"
    code = state.get("submitted_code") or ""
    use_llm = bool(state.get("use_llm", True))

    try:
        structure, static_findings, tool_statuses, code_analysis = await agent.analyze(
            code=code,
            filename=filename,
            language="python",
            use_llm=use_llm,
        )
    except Exception as exc:
        err = f"Code Analyzer failed: {exc}"
        logger.exception("graph_code_analyzer_error", filename=filename, error=str(exc))
        return {
            "execution_status": "failed",
            "errors": [err],
        }

    has_tool_warnings = any(ts.status in {"failed", "timeout"} for ts in tool_statuses)
    next_status = "completed_with_warnings" if has_tool_warnings else "completed"

    return {
        "code_structure": structure,
        "static_findings": static_findings,
        "tool_statuses": tool_statuses,
        "code_analysis": code_analysis,
        "execution_status": next_status,
    }


async def finalize_phase4_report_node(state: ReviewGraphState) -> dict[str, Any]:
    """Assemble the structured Phase 4 Code Analyzer report from graph state."""
    analysis_id = state.get("analysis_id") or "unknown"
    filename = state.get("filename") or "submitted_code.py"
    errors = list(state.get("errors") or [])
    code_analysis = state.get("code_analysis")
    code_structure = state.get("code_structure")
    static_findings = list(state.get("static_findings") or [])

    if not state.get("validation_passed", False) or code_analysis is None:
        report = FinalReviewReport(
            analysis_id=analysis_id,
            filename=filename,
            programming_language="python",
            execution_status="failed",
            summary="Analysis did not complete due to validation or execution errors.",
            code_analysis=code_analysis,
            static_findings=static_findings,
            overall_score=0.0,
            errors=errors,
        )
        return {
            "execution_status": "failed",
            "final_report": report,
        }

    syntax_valid = code_structure.syntax_valid if code_structure else True
    score = compute_file_score(static_findings, syntax_valid=syntax_valid)
    status = state.get("execution_status") or "completed"

    report = FinalReviewReport(
        analysis_id=analysis_id,
        filename=filename,
        programming_language="python",
        execution_status=status,
        summary=code_analysis.purpose_summary,
        code_analysis=code_analysis,
        static_findings=static_findings,
        overall_score=score,
        errors=errors,
    )
    return {
        "execution_status": status,
        "final_report": report,
    }
