"""Shared typed StateGraph state definition for Debug Mate's LangGraph workflow."""

import operator
import uuid
from typing import Annotated, Any, Literal, TypedDict

from app.schemas.agents import (
    AgentFinding,
    CodeAnalyzerOutput,
    FinalReviewReport,
    VerificationResult,
)
from app.schemas.analysis import CodeStructure, NormalizedFinding, ToolExecutionStatus

ExecutionStatus = Literal[
    "pending",
    "validating",
    "analyzing",
    "specialists_running",
    "verifying",
    "completed",
    "completed_with_warnings",
    "failed",
]


class ReviewGraphState(TypedDict, total=False):
    """Shared typed state passed across all nodes in the Debug Mate LangGraph workflow."""

    analysis_id: str
    user_id: str | None
    submitted_code: str
    filename: str
    programming_language: str
    repository_information: dict[str, Any] | None
    use_llm: bool
    use_rag: bool
    validation_passed: bool

    # Phase 2 deterministic analysis context
    code_structure: CodeStructure | None
    static_findings: list[NormalizedFinding]
    tool_statuses: list[ToolExecutionStatus]

    # Agent 1 (Code Analyzer) structured context
    code_analysis: CodeAnalyzerOutput | None

    # Specialist agent outputs (use add reducer so parallel branches combine safely)
    bug_findings: Annotated[list[AgentFinding], operator.add]
    security_findings: Annotated[list[AgentFinding], operator.add]
    optimization_findings: Annotated[list[AgentFinding], operator.add]
    rag_citations: Annotated[list[str], operator.add]

    # Supervisor verification, status, and final output
    verification_results: VerificationResult | None
    execution_status: ExecutionStatus
    final_report: FinalReviewReport | None
    errors: Annotated[list[str], operator.add]
    retry_count: int
    max_retries: int


def create_initial_state(
    *,
    submitted_code: str,
    filename: str = "submitted_code.py",
    programming_language: str = "python",
    user_id: str | None = None,
    analysis_id: str | None = None,
    repository_information: dict[str, Any] | None = None,
    use_llm: bool = True,
    use_rag: bool = True,
    max_retries: int = 1,
) -> ReviewGraphState:
    """Create a cleanly initialized ReviewGraphState with sensible defaults."""
    return ReviewGraphState(
        analysis_id=analysis_id or str(uuid.uuid4()),
        user_id=user_id,
        submitted_code=submitted_code,
        filename=filename,
        programming_language=programming_language,
        repository_information=repository_information,
        use_llm=use_llm,
        use_rag=use_rag,
        validation_passed=False,
        code_structure=None,
        static_findings=[],
        tool_statuses=[],
        code_analysis=None,
        bug_findings=[],
        security_findings=[],
        optimization_findings=[],
        rag_citations=[],
        verification_results=None,
        execution_status="pending",
        final_report=None,
        errors=[],
        retry_count=0,
        max_retries=max_retries,
    )
