"""Grounded follow-up Q&A service using stored analysis context and ModelRouter."""

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.core.config import Settings, get_settings
from app.llm.model_router import ModelRouter
from app.schemas.llm import LLMTextResponse
from app.schemas.persistence import AnalysisDetailResponse


def _build_grounded_context(detail: AnalysisDetailResponse) -> str:
    """Serialize persisted report summary, metrics, and findings into concise prompt context."""
    findings_lines: list[str] = []
    for idx, f in enumerate(detail.findings[:40], start=1):
        origin = "tool-confirmed" if f.confirmed_by_tool else "AI-inferred"
        ref = f" [{f.tool_reference}]" if f.tool_reference else ""
        findings_lines.append(
            f"{idx}. [{f.severity.upper()} | {f.finding_category} | {origin}{ref}] "
            f"{f.title} ({f.file_path}:{f.line_number})\n"
            f"   Why/Detail: {f.description}\n"
            f"   Fix: {f.recommendation}"
        )

    if not findings_lines:
        findings_lines.append("No findings were reported in this analysis.")

    code_notes = ""
    if detail.code_analysis:
        ca: dict[str, Any] = detail.code_analysis
        concerns = ca.get("maintainability_concerns") or []
        summary = ca.get("architecture_summary") or ""
        if summary or concerns:
            code_notes = (
                f"\nCode Structure Notes: {summary}\n"
                f"Maintainability Concerns: {'; '.join(str(c) for c in concerns[:10])}\n"
            )

    citations_block = ""
    if detail.citations:
        citations_block = "\nReference URLs:\n" + "\n".join(f"- {u}" for u in detail.citations[:10])

    target_name = detail.title or detail.filename
    return (
        f"Analysis ID: {detail.analysis_id}\n"
        f"Target: {target_name} ({detail.submission_type}, {detail.programming_language})\n"
        f"Status: {detail.analysis_status} | Used AI: {detail.used_ai}\n"
        f"Overall Score: {detail.overall_score}/100 "
        f"(Severity weights: critical=-20, high=-10, medium=-5, low=-2, invalid syntax=-35)\n"
        f"Severity Counts: {detail.severity_counts}\n"
        f"Category Counts: {detail.category_counts}\n"
        f"Executive Summary: {detail.summary}\n"
        f"{code_notes}"
        f"\nReported Findings ({len(detail.findings)} total):\n"
        + "\n".join(findings_lines)
        + citations_block
    )


async def answer_followup_question(
    detail: AnalysisDetailResponse,
    question: str,
    *,
    settings_override: Settings | None = None,
) -> LLMTextResponse:
    """Answer a user's follow-up question strictly grounded in stored analysis context."""
    settings = settings_override or get_settings()
    router = ModelRouter(settings=settings)
    grounded = _build_grounded_context(detail)

    messages: list[BaseMessage] = [
        SystemMessage(
            content=(
                "You are Debug Mate, a senior software engineering assistant helping "
                "a developer understand a completed code review.\n"
                "Rules:\n"
                "1. Ground every answer ONLY in the stored analysis context provided below.\n"
                "2. Cite exact file paths, line numbers, severities, and tool vs AI-inferred "
                "origin when relevant.\n"
                "3. Do NOT invent findings, file paths, or metrics not present in the context.\n"
                "4. Provide clear, actionable explanations and concrete code fixes when asked.\n\n"
                f"=== STORED ANALYSIS CONTEXT ===\n{grounded}"
            )
        )
    ]

    # Include prior conversational follow-ups (skipping the initial bulky submission/report turns)
    chat_history = [m for m in detail.messages if m.message_kind == "chat"][-8:]
    for msg in chat_history:
        if msg.role == "user":
            messages.append(HumanMessage(content=msg.content))
        else:
            messages.append(AIMessage(content=msg.content))

    messages.append(HumanMessage(content=question.strip()))

    return await router.ainvoke_text(
        messages,
        role="general",
        complexity="medium",
        preferred_provider=settings.default_primary_llm,
        temperature=0.2,
    )
