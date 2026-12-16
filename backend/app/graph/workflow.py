"""LangGraph StateGraph orchestration with parallel specialist branches and bounded retry."""

from typing import Any, Literal, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.core.config import Settings, get_settings
from app.core.observability import build_langgraph_run_config, langsmith_tracing_session
from app.graph.nodes import (
    bug_detector_node,
    code_analyzer_node,
    finalize_report_node,
    input_validation_node,
    optimization_agent_node,
    security_agent_node,
    supervisor_node,
)
from app.graph.state import ReviewGraphState, create_initial_state

SPECIALIST_NODE_BY_AREA = {
    "bugs": "bug_detector",
    "security": "security_agent",
    "optimization": "optimization_agent",
}


def route_after_validation(
    state: ReviewGraphState,
) -> Literal["code_analyzer", "finalize_report"]:
    """Route valid submissions to Agent 1 and invalid ones directly to finalization."""
    if state.get("validation_passed", False):
        return "code_analyzer"
    return "finalize_report"


def route_after_supervisor(state: ReviewGraphState) -> list[str] | str:
    """Route back to targeted specialist(s) for bounded re-analysis or finalize report."""
    verification = state.get("verification_results")
    if verification is not None and verification.needs_reanalysis:
        targets = [
            SPECIALIST_NODE_BY_AREA[area]
            for area in verification.reanalysis_targets
            if area in SPECIALIST_NODE_BY_AREA
        ]
        if targets:
            return targets
    return "finalize_report"


def build_code_review_graph() -> CompiledStateGraph[Any]:
    """Build and compile the full 5-agent LangGraph StateGraph workflow.

    Flow:
    START -> input_validation -> (valid) -> code_analyzer
      -> [bug_detector, security_agent, optimization_agent] (parallel fan-out)
      -> supervisor -> (conditional bounded re-analysis OR finalize_report) -> END
    """
    graph = StateGraph(ReviewGraphState)

    graph.add_node("input_validation", input_validation_node)
    graph.add_node("code_analyzer", code_analyzer_node)
    graph.add_node("bug_detector", bug_detector_node)
    graph.add_node("security_agent", security_agent_node)
    graph.add_node("optimization_agent", optimization_agent_node)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("finalize_report", finalize_report_node)

    graph.add_edge(START, "input_validation")
    graph.add_conditional_edges(
        "input_validation",
        route_after_validation,
        {
            "code_analyzer": "code_analyzer",
            "finalize_report": "finalize_report",
        },
    )

    # Parallel fan-out from Agent 1 (Code Analyzer) to Agents 2, 3, and 4.
    graph.add_edge("code_analyzer", "bug_detector")
    graph.add_edge("code_analyzer", "security_agent")
    graph.add_edge("code_analyzer", "optimization_agent")

    # Fan-in from all three specialists to Agent 5 (Review Supervisor).
    graph.add_edge("bug_detector", "supervisor")
    graph.add_edge("security_agent", "supervisor")
    graph.add_edge("optimization_agent", "supervisor")

    # Bounded conditional routing from Review Supervisor.
    graph.add_conditional_edges(
        "supervisor",
        route_after_supervisor,
        {
            "bug_detector": "bug_detector",
            "security_agent": "security_agent",
            "optimization_agent": "optimization_agent",
            "finalize_report": "finalize_report",
        },
    )
    graph.add_edge("finalize_report", END)

    return graph.compile()


async def run_code_review_workflow(
    *,
    submitted_code: str,
    filename: str = "submitted_code.py",
    programming_language: str = "python",
    user_id: str | None = None,
    use_llm: bool = True,
    use_rag: bool = True,
    max_retries: int = 1,
    settings: Settings | None = None,
) -> ReviewGraphState:
    """Execute the full multi-agent LangGraph workflow with optional LangSmith tracing."""
    cfg = settings or get_settings()
    compiled = build_code_review_graph()
    initial_state = create_initial_state(
        submitted_code=submitted_code,
        filename=filename,
        programming_language=programming_language,
        user_id=user_id,
        use_llm=use_llm,
        use_rag=use_rag,
        max_retries=max_retries,
    )
    analysis_id = initial_state["analysis_id"]
    run_config = build_langgraph_run_config(
        cfg,
        analysis_id=analysis_id,
        filename=filename,
        user_id=user_id,
    )

    with langsmith_tracing_session(cfg, analysis_id=analysis_id, filename=filename):
        result = cast(
            ReviewGraphState,
            await compiled.ainvoke(initial_state, config=run_config),
        )
    return result


async def run_code_analyzer_workflow(
    *,
    submitted_code: str,
    filename: str = "submitted_code.py",
    programming_language: str = "python",
    user_id: str | None = None,
    use_llm: bool = True,
) -> ReviewGraphState:
    """Backward-compatible wrapper invoking the compiled LangGraph code review workflow."""
    return await run_code_review_workflow(
        submitted_code=submitted_code,
        filename=filename,
        programming_language=programming_language,
        user_id=user_id,
        use_llm=use_llm,
        use_rag=False,
    )
