"""Agent 1 (Code Analyzer): parses source structure, metrics, and analysis context."""

import json
from typing import Literal

from app.analysis.code_parser import parse_python_code
from app.analysis.static_analysis import run_static_analysis
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.model_router import ModelRouter
from app.llm.prompts import build_code_analyzer_prompt
from app.llm.providers import list_provider_health
from app.schemas.agents import CodeAnalyzerLLMOutput, CodeAnalyzerOutput, FocusArea
from app.schemas.analysis import CodeStructure, NormalizedFinding, ToolExecutionStatus
from app.schemas.llm import LLMInvocationMetadata

logger = get_logger(__name__)


def _infer_deterministic_focus_areas(
    structure: CodeStructure,
    findings: list[NormalizedFinding],
) -> list[FocusArea]:
    """Derive prioritized downstream specialist focus areas from AST and static findings."""
    areas: list[FocusArea] = []
    if not structure.syntax_valid or any(f.category == "bug" for f in findings):
        areas.append("bugs")
    if any(f.category == "security" for f in findings):
        areas.append("security")
    if (
        structure.metrics.max_complexity >= 11
        or structure.metrics.maintainability_index < 50.0
        or any(f.category in {"performance", "maintainability"} for f in findings)
    ):
        areas.append("optimization")
    return areas or ["bugs", "security", "optimization"]


def _build_deterministic_summary(
    filename: str,
    structure: CodeStructure,
    findings: list[NormalizedFinding],
) -> CodeAnalyzerOutput:
    """Build a reliable CodeAnalyzerOutput from AST metrics and static-analysis evidence."""
    fn_count = len(structure.functions)
    cls_count = len(structure.classes)
    imp_count = len(structure.imports)
    deps = structure.external_dependencies

    if not structure.syntax_valid:
        err = structure.syntax_errors[0] if structure.syntax_errors else None
        purpose = (
            f"Submitted Python file '{filename}' contains a syntax error"
            + (f" on line {err.line_number}: {err.message}." if err else ".")
        )
    else:
        purpose = (
            f"Python module '{filename}' defines {cls_count} class(es), {fn_count} function(s), "
            f"and {imp_count} import statement(s) across {structure.metrics.sloc} source lines."
        )

    arch_notes: list[str] = []
    if structure.classes:
        class_list = ", ".join(c.name for c in structure.classes[:6])
        arch_notes.append(f"Defines classes: {class_list}.")
    if structure.functions:
        fn_list = ", ".join(f.name for f in structure.functions[:8])
        arch_notes.append(f"Defines functions/methods: {fn_list}.")
    if structure.global_variables:
        arch_notes.append(
            f"Module-level symbols: {', '.join(structure.global_variables[:8])}."
        )
    if not arch_notes:
        arch_notes.append("Top-level script without class or function definitions.")

    dep_notes: list[str] = []
    if deps:
        dep_notes.append(f"External dependencies detected: {', '.join(deps)}.")
    else:
        dep_notes.append("Uses Python standard library / local imports only.")

    maint_notes: list[str] = [
        (
            f"Maintainability Index: {structure.metrics.maintainability_index}/100 "
            f"(rank {structure.metrics.maintainability_rank}); "
            f"max cyclomatic complexity: {structure.metrics.max_complexity}."
        )
    ]
    missing_docs = [f.name for f in structure.functions if not f.has_docstring]
    if missing_docs:
        maint_notes.append(
            f"Functions missing docstrings ({len(missing_docs)}): {', '.join(missing_docs[:6])}."
        )

    risk_areas: list[str] = []
    if not structure.syntax_valid:
        risk_areas.append("Invalid Python syntax prevents execution and full AST inspection.")
    sec_count = sum(1 for f in findings if f.category == "security")
    bug_count = sum(1 for f in findings if f.category == "bug")
    if sec_count:
        risk_areas.append(f"Static security scan flagged {sec_count} potential issue(s).")
    if bug_count:
        risk_areas.append(f"Static bug checks flagged {bug_count} potential issue(s).")
    if structure.metrics.max_complexity >= 11:
        risk_areas.append(
            f"High cyclomatic complexity (max CC={structure.metrics.max_complexity}) detected."
        )

    return CodeAnalyzerOutput(
        filename=filename,
        programming_language="python",
        purpose_summary=purpose,
        architecture_notes=arch_notes,
        dependency_notes=dep_notes,
        maintainability_observations=maint_notes,
        risk_areas=risk_areas,
        recommended_focus_areas=_infer_deterministic_focus_areas(structure, findings),
        code_structure=structure,
        static_findings_count=len(findings),
        llm_used=False,
        llm_metadata=None,
    )


def _merge_focus_areas(
    deterministic_areas: list[FocusArea],
    llm_areas: list[FocusArea],
) -> list[FocusArea]:
    """Preserve deterministic focus areas while appending unique LLM-suggested priorities."""
    merged: list[FocusArea] = []
    for area in [*deterministic_areas, *llm_areas]:
        if area not in merged:
            merged.append(area)
    return merged


class CodeAnalyzerAgent:
    """Agent 1 responsible for parsing code and building structured analysis context."""

    def __init__(
        self,
        *,
        router: ModelRouter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.router = router or ModelRouter(settings=self.settings)

    async def analyze(
        self,
        *,
        code: str,
        filename: str = "submitted_code.py",
        language: Literal["python"] = "python",
        use_llm: bool = True,
    ) -> tuple[
        CodeStructure,
        list[NormalizedFinding],
        list[ToolExecutionStatus],
        CodeAnalyzerOutput,
    ]:
        """Parse AST, run static tools, and optionally enrich context via ModelRouter."""
        code_structure = parse_python_code(code, filename=filename)
        static_findings, tool_statuses = await run_static_analysis(
            code,
            filename,
            code_structure,
        )
        baseline = _build_deterministic_summary(filename, code_structure, static_findings)

        has_provider = any(info.configured for info in list_provider_health(self.settings))
        if not use_llm or not has_provider:
            return code_structure, static_findings, tool_statuses, baseline

        prompt = build_code_analyzer_prompt()
        compact_structure = {
            "syntax_valid": code_structure.syntax_valid,
            "syntax_errors": [err.model_dump() for err in code_structure.syntax_errors],
            "classes": [c.model_dump() for c in code_structure.classes],
            "functions": [f.model_dump() for f in code_structure.functions],
            "external_dependencies": code_structure.external_dependencies,
            "metrics": code_structure.metrics.model_dump(),
            "static_findings_summary": [
                {
                    "tool": f.tool,
                    "rule_id": f.rule_id,
                    "category": f.category,
                    "severity": f.severity,
                    "line": f.line_number,
                    "title": f.title,
                }
                for f in static_findings[:25]
            ],
        }
        messages = prompt.format_messages(
            filename=filename,
            code_structure=json.dumps(compact_structure, indent=2),
            submitted_code=code[:16_000],
        )

        llm_metadata: LLMInvocationMetadata | None = None
        try:
            llm_output, llm_metadata = await self.router.ainvoke_structured(
                messages,
                CodeAnalyzerLLMOutput,
                role="code_analyzer",
                complexity="low",
            )
            enriched = CodeAnalyzerOutput(
                filename=filename,
                programming_language=language,
                purpose_summary=llm_output.purpose_summary or baseline.purpose_summary,
                architecture_notes=llm_output.architecture_notes or baseline.architecture_notes,
                dependency_notes=llm_output.dependency_notes or baseline.dependency_notes,
                maintainability_observations=(
                    llm_output.maintainability_observations
                    or baseline.maintainability_observations
                ),
                risk_areas=llm_output.risk_areas or baseline.risk_areas,
                recommended_focus_areas=_merge_focus_areas(
                    baseline.recommended_focus_areas,
                    llm_output.recommended_focus_areas,
                ),
                code_structure=code_structure,
                static_findings_count=len(static_findings),
                llm_used=True,
                llm_metadata=llm_metadata,
            )
            logger.info(
                "code_analyzer_agent_completed",
                filename=filename,
                llm_used=True,
                provider=llm_metadata.provider,
                model=llm_metadata.model_name,
                static_findings=len(static_findings),
            )
            return code_structure, static_findings, tool_statuses, enriched
        except Exception as exc:
            logger.warning(
                "code_analyzer_llm_fallback_to_deterministic",
                filename=filename,
                error=str(exc),
            )
            return code_structure, static_findings, tool_statuses, baseline
