"""Agent 2 (Bug Detection): identifies syntax, runtime, type, and logical Python bugs."""

from app.agents.base import (
    format_static_findings_for_prompt,
    llm_item_to_agent_finding,
    retrieve_grounded_docs,
    static_to_agent_finding,
)
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.model_router import ModelRouter
from app.llm.prompts import build_bug_detector_prompt
from app.llm.providers import list_provider_health
from app.schemas.agents import AgentFinding, CodeAnalyzerOutput, SpecialistAgentLLMResponse
from app.schemas.analysis import NormalizedFinding

logger = get_logger(__name__)

BUG_RELEVANT_TOOLS = frozenset({"ast_parser", "ruff", "pylint", "pyright"})


def _build_bug_rag_query(code: str, findings: list[NormalizedFinding]) -> str:
    """Build a targeted RAG search query from static bug signals and code patterns."""
    terms: list[str] = ["Python bug handling correctness"]
    if (
        any("B006" in f.rule_id or "dangerous-default" in f.rule_id for f in findings)
        or "=[]" in code
    ):
        terms.append("mutable default argument list")
    if (
        any("E722" in f.rule_id or "bare-except" in f.rule_id for f in findings)
        or "except:" in code
    ):
        terms.append("bare except exception handling")
    if "open(" in code and "with " not in code:
        terms.append("context manager with statement resource leak")
    if "== None" in code or "!= None" in code:
        terms.append("identity comparison is None")
    return " ".join(terms)


class BugDetectorAgent:
    """Agent 2: detects runtime, syntax, logic, and type issues grounded in Python docs."""

    def __init__(
        self,
        *,
        router: ModelRouter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.router = router or ModelRouter(settings=self.settings)

    async def run(
        self,
        *,
        code: str,
        filename: str,
        code_analysis: CodeAnalyzerOutput | None,
        static_findings: list[NormalizedFinding],
        use_llm: bool = True,
        use_rag: bool = True,
    ) -> tuple[list[AgentFinding], list[str]]:
        """Analyze code for bugs using deterministic tool evidence, RAG, and LLM reasoning."""
        relevant_static = [
            f
            for f in static_findings
            if f.category == "bug" or (f.tool in BUG_RELEVANT_TOOLS and f.category != "security")
        ]

        rag_query = _build_bug_rag_query(code, relevant_static)
        rag_context, allowed_urls, citations = retrieve_grounded_docs(
            rag_query,
            topic="python_docs",
            top_k=3,
            use_rag=use_rag,
        )

        findings: list[AgentFinding] = [
            static_to_agent_finding(
                sf,
                agent_type="bug_detector",
                citation_urls=allowed_urls[:2] if sf.category == "bug" else [],
            )
            for sf in relevant_static
            if sf.category == "bug"
        ]

        has_provider = any(info.configured for info in list_provider_health(self.settings))
        if not use_llm or not has_provider:
            return findings, citations

        max_line = max(1, len(code.splitlines()))
        summary_text = (
            code_analysis.purpose_summary
            if code_analysis is not None
            else f"Python file {filename}"
        )
        prompt = build_bug_detector_prompt()
        messages = prompt.format_messages(
            filename=filename,
            code_summary=summary_text,
            static_findings=format_static_findings_for_prompt(relevant_static),
            rag_context=rag_context,
            submitted_code=code[:16_000],
        )

        try:
            llm_resp, meta = await self.router.ainvoke_structured(
                messages,
                SpecialistAgentLLMResponse,
                role="bug_detector",
                complexity="high",
            )
            allowed_url_set = set(allowed_urls)
            for idx, item in enumerate(llm_resp.findings):
                if item.category != "bug":
                    item = item.model_copy(update={"category": "bug"})
                converted = llm_item_to_agent_finding(
                    item,
                    agent_type="bug_detector",
                    filename=filename,
                    max_line=max_line,
                    allowed_urls=allowed_url_set,
                    index=idx,
                )
                if converted is not None:
                    findings.append(converted)

            logger.info(
                "bug_detector_agent_completed",
                filename=filename,
                provider=meta.provider,
                findings_count=len(findings),
            )
        except Exception as exc:
            logger.warning("bug_detector_llm_fallback", filename=filename, error=str(exc))

        return findings, citations
