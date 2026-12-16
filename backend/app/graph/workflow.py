"""LangGraph StateGraph compilation and invocation helpers for Debug Mate."""

from typing import Any, Literal, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph.nodes import (
    code_analyzer_node,
    finalize_phase4_report_node,
    input_validation_node,
)
from app.graph.state import ReviewGraphState, create_initial_state


def route_after_validation(
    state: ReviewGraphState,
) -> Literal["code_analyzer", "finalize_report"]:
    """Route valid submissions to Agent 1 and invalid ones directly to finalization."""
    if state.get("validation_passed", False):
        return "code_analyzer"
    return "finalize_report"


def build_code_review_graph() -> CompiledStateGraph[Any]:
    """Build and compile the Phase 4 LangGraph StateGraph skeleton."""
    graph = StateGraph(ReviewGraphState)

    graph.add_node("input_validation", input_validation_node)
    graph.add_node("code_analyzer", code_analyzer_node)
    graph.add_node("finalize_report", finalize_phase4_report_node)

    graph.add_edge(START, "input_validation")
    graph.add_conditional_edges(
        "input_validation",
        route_after_validation,
        {
            "code_analyzer": "code_analyzer",
            "finalize_report": "finalize_report",
        },
    )
    graph.add_edge("code_analyzer", "finalize_report")
    graph.add_edge("finalize_report", END)

    return graph.compile()


async def run_code_analyzer_workflow(
    *,
    submitted_code: str,
    filename: str = "submitted_code.py",
    programming_language: str = "python",
    user_id: str | None = None,
    use_llm: bool = True,
) -> ReviewGraphState:
    """Execute the compiled Phase 4 LangGraph workflow and return final graph state."""
    compiled = build_code_review_graph()
    initial_state = create_initial_state(
        submitted_code=submitted_code,
        filename=filename,
        programming_language=programming_language,
        user_id=user_id,
        use_llm=use_llm,
    )
    result = cast(ReviewGraphState, await compiled.ainvoke(initial_state))
    return result
