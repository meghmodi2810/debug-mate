"""LangGraph node functions for the multi-agent Debug Mate code review workflow."""

from typing import Any

from app.agents.bug_detector import BugDetectorAgent
from app.agents.code_analyzer import CodeAnalyzerAgent
from app.agents.optimization_agent import OptimizationAgent
from app.agents.security_agent import SecurityAgent
from app.agents.supervisor import ReviewSupervisorAgent
from app.core.config import get_settings
from app.core.logging import get_logger
from app.graph.state import ReviewGraphState
from app.schemas.agents import FinalReviewReport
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

    return {
        "code_structure": structure,
        "static_findings": static_findings,
        "tool_statuses": tool_statuses,
        "code_analysis": code_analysis,
        "execution_status": "specialists_running",
    }


async def bug_detector_node(state: ReviewGraphState) -> dict[str, Any]:
    """Run Agent 2 (Bug Detector) in parallel specialist branch."""
    agent = BugDetectorAgent()
    try:
        findings, citations = await agent.run(
            code=state.get("submitted_code") or "",
            filename=state.get("filename") or "submitted_code.py",
            code_analysis=state.get("code_analysis"),
            static_findings=list(state.get("static_findings") or []),
            use_llm=bool(state.get("use_llm", True)),
            use_rag=bool(state.get("use_rag", True)),
        )
        return {"bug_findings": findings, "rag_citations": citations}
    except Exception as exc:
        logger.exception("graph_bug_detector_error", error=str(exc))
        return {"bug_findings": [], "errors": [f"Bug Detector failed: {exc}"]}


async def security_agent_node(state: ReviewGraphState) -> dict[str, Any]:
    """Run Agent 3 (Security Analyst) in parallel specialist branch."""
    agent = SecurityAgent()
    try:
        findings, citations = await agent.run(
            code=state.get("submitted_code") or "",
            filename=state.get("filename") or "submitted_code.py",
            code_analysis=state.get("code_analysis"),
            static_findings=list(state.get("static_findings") or []),
            use_llm=bool(state.get("use_llm", True)),
            use_rag=bool(state.get("use_rag", True)),
        )
        return {"security_findings": findings, "rag_citations": citations}
    except Exception as exc:
        logger.exception("graph_security_agent_error", error=str(exc))
        return {"security_findings": [], "errors": [f"Security Agent failed: {exc}"]}


async def optimization_agent_node(state: ReviewGraphState) -> dict[str, Any]:
    """Run Agent 4 (Optimization Specialist) in parallel specialist branch."""
    agent = OptimizationAgent()
    try:
        findings, citations = await agent.run(
            code=state.get("submitted_code") or "",
            filename=state.get("filename") or "submitted_code.py",
            code_structure=state.get("code_structure"),
            code_analysis=state.get("code_analysis"),
            static_findings=list(state.get("static_findings") or []),
            use_llm=bool(state.get("use_llm", True)),
            use_rag=bool(state.get("use_rag", True)),
        )
        return {"optimization_findings": findings, "rag_citations": citations}
    except Exception as exc:
        logger.exception("graph_optimization_agent_error", error=str(exc))
        return {"optimization_findings": [], "errors": [f"Optimization Agent failed: {exc}"]}


async def supervisor_node(state: ReviewGraphState) -> dict[str, Any]:
    """Run Agent 5 (Review Supervisor) to verify findings, deduplicate, and route."""
    supervisor = ReviewSupervisorAgent()
    verification, report, next_retry = await supervisor.review(
        analysis_id=state.get("analysis_id") or "unknown",
        filename=state.get("filename") or "submitted_code.py",
        code=state.get("submitted_code") or "",
        code_structure=state.get("code_structure"),
        code_analysis=state.get("code_analysis"),
        static_findings=list(state.get("static_findings") or []),
        bug_findings=list(state.get("bug_findings") or []),
        security_findings=list(state.get("security_findings") or []),
        optimization_findings=list(state.get("optimization_findings") or []),
        rag_citations=list(state.get("rag_citations") or []),
        retry_count=int(state.get("retry_count") or 0),
        max_retries=int(state.get("max_retries") or 1),
        errors=list(state.get("errors") or []),
        use_llm=bool(state.get("use_llm", True)),
    )

    status = "verifying" if verification.needs_reanalysis else report.execution_status
    return {
        "verification_results": verification,
        "final_report": report,
        "retry_count": next_retry,
        "execution_status": status,
    }


async def finalize_report_node(state: ReviewGraphState) -> dict[str, Any]:
    """Finalize the workflow report (handling invalid inputs cleanly)."""
    analysis_id = state.get("analysis_id") or "unknown"
    filename = state.get("filename") or "submitted_code.py"
    errors = list(state.get("errors") or [])

    if not state.get("validation_passed", False):
        report = FinalReviewReport(
            analysis_id=analysis_id,
            filename=filename,
            programming_language="python",
            execution_status="failed",
            summary="Analysis did not complete due to validation errors.",
            code_analysis=state.get("code_analysis"),
            static_findings=list(state.get("static_findings") or []),
            overall_score=0.0,
            errors=errors,
        )
        return {
            "execution_status": "failed",
            "final_report": report,
        }

    existing_report = state.get("final_report")
    if existing_report is not None:
        return {
            "execution_status": existing_report.execution_status,
            "final_report": existing_report,
        }

    return {"execution_status": "completed"}
