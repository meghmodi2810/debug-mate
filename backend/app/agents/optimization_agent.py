"""Agent 4 (Code Optimization): detects complexity, algorithmic, and maintainability issues."""

import ast
import json

from app.agents.base import (
    format_static_findings_for_prompt,
    llm_item_to_agent_finding,
    make_agent_finding_id,
    retrieve_grounded_docs,
    static_to_agent_finding,
)
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.model_router import ModelRouter
from app.llm.prompts import build_optimization_agent_prompt
from app.llm.providers import list_provider_health
from app.schemas.agents import AgentFinding, CodeAnalyzerOutput, SpecialistAgentLLMResponse
from app.schemas.analysis import CodeStructure, NormalizedFinding

logger = get_logger(__name__)


def _detect_nested_loop_patterns(code: str, filename: str) -> list[AgentFinding]:
    """Detect deterministic nested-loop O(n^2) AST patterns without executing code."""
    try:
        tree = ast.parse(code, filename=filename)
    except SyntaxError:
        return []

    findings: list[AgentFinding] = []
    seen_lines: set[int] = set()

    def _visit(node: ast.AST, loop_depth: int) -> None:
        is_loop = isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        next_depth = loop_depth + 1 if is_loop else loop_depth
        if is_loop and loop_depth >= 1:
            line = getattr(node, "lineno", 1)
            if line not in seen_lines:
                seen_lines.add(line)
                findings.append(
                    AgentFinding(
                        finding_id=make_agent_finding_id(
                            "optimization_agent", "nested-loop", filename, line
                        ),
                        agent_type="optimization_agent",
                        category="performance",
                        severity="medium",
                        file_path=filename,
                        line_number=line,
                        title="Nested loop may cause quadratic O(n^2) time complexity",
                        description=(
                            "Detected a nested loop construct that can scale quadratically "
                            "as input size grows."
                        ),
                        recommendation=(
                            "Consider indexing lookup values into a set or dict (O(1) lookup) "
                            "or using collections.Counter if checking duplicates/membership."
                        ),
                        confidence=0.85,
                        confirmed_by_tool=True,
                        tool_reference="ast_parser:NESTED-LOOP",
                        citation_urls=[],
                    )
                )
        for child in ast.iter_child_nodes(node):
            _visit(child, next_depth)

    _visit(tree, 0)
    return findings


def _build_optimization_rag_query(
    code: str,
    structure: CodeStructure | None,
    findings: list[NormalizedFinding],
) -> str:
    terms: list[str] = ["Python performance optimization maintainability"]
    if "for " in code:
        terms.append("nested loops set dict membership lookup")
    if "+=" in code:
        terms.append("string concatenation join")
    if (structure and structure.metrics.max_complexity >= 11) or any(
        f.tool == "radon" for f in findings
    ):
        terms.append("cyclomatic complexity refactoring guard clauses")
    return " ".join(terms)


class OptimizationAgent:
    """Agent 4: identifies performance bottlenecks, complexity, and maintainability wins."""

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
        code_structure: CodeStructure | None,
        code_analysis: CodeAnalyzerOutput | None,
        static_findings: list[NormalizedFinding],
        use_llm: bool = True,
        use_rag: bool = True,
    ) -> tuple[list[AgentFinding], list[str]]:
        """Analyze complexity metrics, AST loop patterns, and LLM optimization suggestions."""
        opt_static = [
            f
            for f in static_findings
            if f.tool == "radon" or f.category in {"performance", "maintainability"}
        ]

        rag_query = _build_optimization_rag_query(code, code_structure, opt_static)
        rag_context, allowed_urls, citations = retrieve_grounded_docs(
            rag_query,
            topic="best_practices",
            top_k=3,
            use_rag=use_rag,
        )

        findings: list[AgentFinding] = [
            static_to_agent_finding(
                sf,
                agent_type="optimization_agent",
                citation_urls=allowed_urls[:2],
            )
            for sf in opt_static
        ]
        for loop_finding in _detect_nested_loop_patterns(code, filename):
            findings.append(loop_finding.model_copy(update={"citation_urls": allowed_urls[:1]}))

        has_provider = any(info.configured for info in list_provider_health(self.settings))
        if not use_llm or not has_provider:
            return findings, citations

        max_line = max(1, len(code.splitlines()))
        metrics_payload = (
            code_structure.metrics.model_dump() if code_structure is not None else {}
        )
        structure_summary = {
            "metrics": metrics_payload,
            "functions": [
                {
                    "name": fn.name,
                    "lineno": fn.lineno,
                    "cyclomatic_complexity": fn.cyclomatic_complexity,
                    "has_docstring": fn.has_docstring,
                }
                for fn in (code_structure.functions if code_structure else [])
            ],
            "analyzer_observations": (
                code_analysis.maintainability_observations if code_analysis else []
            ),
        }

        prompt = build_optimization_agent_prompt()
        messages = prompt.format_messages(
            filename=filename,
            code_structure=json.dumps(structure_summary, indent=2),
            static_findings=format_static_findings_for_prompt(opt_static),
            rag_context=rag_context,
            submitted_code=code[:16_000],
        )

        try:
            llm_resp, meta = await self.router.ainvoke_structured(
                messages,
                SpecialistAgentLLMResponse,
                role="optimization_agent",
                complexity="medium",
            )
            allowed_url_set = set(allowed_urls)
            for idx, item in enumerate(llm_resp.findings):
                if item.category not in {"performance", "maintainability"}:
                    item = item.model_copy(update={"category": "maintainability"})
                converted = llm_item_to_agent_finding(
                    item,
                    agent_type="optimization_agent",
                    filename=filename,
                    max_line=max_line,
                    allowed_urls=allowed_url_set,
                    index=idx,
                )
                if converted is not None:
                    findings.append(converted)

            logger.info(
                "optimization_agent_completed",
                filename=filename,
                provider=meta.provider,
                findings_count=len(findings),
            )
        except Exception as exc:
            logger.warning("optimization_agent_llm_fallback", filename=filename, error=str(exc))

        return findings, citations
