"""Agent 5 (Review Supervisor): verifies, deduplicates, resolves conflicts, and finalizes."""

import json
import re
from urllib.parse import urlparse

from app.agents.base import format_static_findings_for_prompt, static_to_agent_finding
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.model_router import ModelRouter
from app.llm.prompts import build_supervisor_prompt
from app.llm.providers import list_provider_health
from app.ml.predict import predict_findings_safe
from app.schemas.agents import (
    AgentFinding,
    CodeAnalyzerOutput,
    FinalReviewReport,
    FocusArea,
    SupervisorReviewLLMOutput,
    VerificationResult,
)
from app.schemas.analysis import (
    CodeStructure,
    FindingCategory,
    NormalizedFinding,
    SeverityLevel,
)
from app.schemas.ml import FindingFeatureInput

logger = get_logger(__name__)

SEVERITY_RANK: dict[SeverityLevel, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}
SEVERITY_PENALTIES: dict[SeverityLevel, float] = {
    "critical": 20.0,
    "high": 10.0,
    "medium": 4.0,
    "low": 1.5,
}
TRUSTED_DOC_HOSTS = frozenset(
    {
        "docs.python.org",
        "peps.python.org",
        "cheatsheetseries.owasp.org",
        "owasp.org",
        "bandit.readthedocs.io",
    }
)


_NOISE_TOKENS = frozenset(
    {
        "ruff",
        "pylint",
        "bandit",
        "radon",
        "python",
        "parser",
        "ast",
        "rule",
        "error",
        "warning",
        "invalid",
        "incorrect",
        "missing",
    }
)
_CONCEPT_GROUPS: dict[str, frozenset[str]] = {
    "syntax": frozenset(
        {
            "syntax",
            "syntaxerror",
            "indent",
            "indented",
            "indentation",
            "guard",
            "semicolon",
            "e0001",
            "e703",
        }
    ),
    "unused_import": frozenset({"f401", "w0611"}),
    "unused_variable": frozenset({"f841", "w0612"}),
    "naming": frozenset({"c0103", "snakecase", "snake", "camelcase", "naming"}),
}


def _normalize_title_tokens(text: str) -> set[str]:
    """Split camelCase/identifiers into meaningful lowercase alphanumeric tokens."""
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    raw = set(re.findall(r"[a-z0-9]{2,}", expanded.lower()))
    filtered = raw - _NOISE_TOKENS
    return filtered or raw


def _canonical_concept(finding: AgentFinding) -> str | None:
    ref = (finding.tool_reference or "").lower()
    if any(m in ref for m in ("syntax-error", "invalid-syntax", "e0001", "e703")):
        return "syntax"
    if any(m in ref for m in ("f401", "w0611", "unused-import")):
        return "unused_import"
    if any(m in ref for m in ("f841", "w0612", "unused-variable")):
        return "unused_variable"
    if any(m in ref for m in ("c0103", "invalid-name")):
        return "naming"

    text_lower = f"{finding.title} {finding.description}".lower()
    if "unused import" in text_lower or ("unused" in text_lower and "import" in text_lower):
        return "unused_import"
    if "unused variable" in text_lower or (
        "assigned to" in text_lower and "never used" in text_lower
    ):
        return "unused_variable"
    if "snake_case" in text_lower or "naming convention" in text_lower:
        return "naming"

    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text_lower)
    words = set(re.findall(r"[a-z0-9]+", expanded))
    for concept, markers in _CONCEPT_GROUPS.items():
        if words & markers:
            return concept
    return None


def _filter_trusted_urls(urls: list[str]) -> list[str]:
    """Keep only HTTPS URLs pointing to trusted documentation hosts."""
    valid: list[str] = []
    for url in urls:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host in TRUSTED_DOC_HOSTS and url not in valid:
            valid.append(url)
    return valid


def _are_duplicate_findings(first: AgentFinding, second: AgentFinding) -> bool:
    """Return True if two findings refer to the same underlying issue."""
    if first.finding_id == second.finding_id:
        return True
    if first.file_path != second.file_path:
        return False
    if abs(first.line_number - second.line_number) > 1:
        return False
    if first.tool_reference and first.tool_reference == second.tool_reference:
        return True

    # Different tools and AI agents sometimes classify syntax, unused imports/vars,
    # or naming conventions differently across bug vs maintainability — collapse cleanly.
    concept_a = _canonical_concept(first)
    concept_b = _canonical_concept(second)
    if concept_a is not None and concept_a == concept_b:
        return True

    if first.category != second.category:
        return False

    tokens_a = _normalize_title_tokens(first.title)
    tokens_b = _normalize_title_tokens(second.title)
    if not tokens_a or not tokens_b:
        return False
    overlap = len(tokens_a & tokens_b) / min(len(tokens_a), len(tokens_b))
    return overlap >= 0.5


def _pick_preferred_finding(existing: AgentFinding, incoming: AgentFinding) -> AgentFinding:
    """Resolve conflicts between duplicate findings, keeping tool backing + richest fix advice."""
    merged_urls = list(existing.citation_urls)
    for url in incoming.citation_urls:
        if url not in merged_urls:
            merged_urls.append(url)

    # Prefer deterministic tool-confirmed findings, then higher severity, then confidence.
    existing_score = (
        1 if existing.confirmed_by_tool else 0,
        -SEVERITY_RANK[existing.severity],
        existing.confidence,
    )
    incoming_score = (
        1 if incoming.confirmed_by_tool else 0,
        -SEVERITY_RANK[incoming.severity],
        incoming.confidence,
    )
    winner, loser = (
        (incoming, existing) if incoming_score > existing_score else (existing, incoming)
    )
    updates: dict[str, object] = {"citation_urls": merged_urls}
    # If the deterministic winner has a generic message, adopt the richer explanation/fix.
    if len(loser.recommendation) > len(winner.recommendation) + 20:
        updates["recommendation"] = loser.recommendation
    return winner.model_copy(update=updates)


def _compute_agent_report_score(
    findings: list[AgentFinding],
    *,
    syntax_valid: bool,
) -> float:
    """Compute final 0-100 review score from verified findings and syntax validity."""
    score = 100.0
    for finding in findings:
        score -= SEVERITY_PENALTIES[finding.severity]
    if not syntax_valid:
        score = min(score, 40.0)
    return round(max(0.0, min(100.0, score)), 1)


def _count_agent_findings(
    findings: list[AgentFinding],
) -> tuple[dict[SeverityLevel, int], dict[FindingCategory, int]]:
    sev: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    cat: dict[FindingCategory, int] = {
        "bug": 0,
        "security": 0,
        "performance": 0,
        "maintainability": 0,
    }
    for finding in findings:
        sev[finding.severity] += 1
        cat[finding.category] += 1
    return sev, cat


class ReviewSupervisorAgent:
    """Agent 5: coordinates specialists, verifies evidence, deduplicates, and writes report."""

    def __init__(
        self,
        *,
        router: ModelRouter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.router = router or ModelRouter(settings=self.settings)

    async def review(
        self,
        *,
        analysis_id: str,
        filename: str,
        code: str,
        code_structure: CodeStructure | None,
        code_analysis: CodeAnalyzerOutput | None,
        static_findings: list[NormalizedFinding],
        bug_findings: list[AgentFinding],
        security_findings: list[AgentFinding],
        optimization_findings: list[AgentFinding],
        rag_citations: list[str],
        retry_count: int,
        max_retries: int,
        errors: list[str],
        use_llm: bool = True,
    ) -> tuple[VerificationResult, FinalReviewReport, int]:
        """Verify specialist findings, check bounded re-analysis, and build final report."""
        total_lines = max(1, len(code.splitlines()))
        raw_candidates: list[AgentFinding] = [
            *bug_findings,
            *security_findings,
            *optimization_findings,
        ]

        # Ensure deterministic static findings are always preserved even if a branch failed.
        seen_tool_ids = {f.finding_id for f in raw_candidates if f.confirmed_by_tool}
        for sf in static_findings:
            expected_id = f"tool-{sf.id}"
            if expected_id not in seen_tool_ids:
                raw_candidates.append(
                    static_to_agent_finding(sf, agent_type="supervisor")
                )

        total_candidates = len(raw_candidates)
        valid_candidates: list[AgentFinding] = []
        rejected_count = 0
        notes: list[str] = []

        for candidate in raw_candidates:
            has_text = bool(candidate.title.strip() and candidate.description.strip())
            line_valid = 1 <= candidate.line_number <= total_lines
            if not has_text or (not candidate.confirmed_by_tool and not line_valid):
                rejected_count += 1
                notes.append(
                    f"Rejected unverified finding '{candidate.title}' "
                    f"(line {candidate.line_number} outside 1..{total_lines})."
                )
                continue

            clamped_line = min(max(1, candidate.line_number), total_lines)
            clean_urls = _filter_trusted_urls(candidate.citation_urls)
            valid_candidates.append(
                candidate.model_copy(
                    update={"line_number": clamped_line, "citation_urls": clean_urls}
                )
            )

        deduped: list[AgentFinding] = []
        deduplicated_count = 0
        for candidate in valid_candidates:
            matched_idx: int | None = None
            for idx, existing in enumerate(deduped):
                if _are_duplicate_findings(existing, candidate):
                    matched_idx = idx
                    break
            if matched_idx is not None:
                deduped[matched_idx] = _pick_preferred_finding(deduped[matched_idx], candidate)
                deduplicated_count += 1
            else:
                deduped.append(candidate)

        # Bounded conditional re-analysis check.
        reanalysis_targets: list[FocusArea] = []
        if retry_count < max_retries:
            low_conf_criticals = [
                f
                for f in deduped
                if not f.confirmed_by_tool and f.severity == "critical" and f.confidence < 0.65
            ]
            for f in low_conf_criticals:
                target: FocusArea = (
                    "security"
                    if f.category == "security"
                    else "bugs"
                    if f.category == "bug"
                    else "optimization"
                )
                if target not in reanalysis_targets:
                    reanalysis_targets.append(target)

            if any(sf.category == "security" for sf in static_findings) and not security_findings:
                if "security" not in reanalysis_targets:
                    reanalysis_targets.append("security")
            if any(sf.category == "bug" for sf in static_findings) and not bug_findings:
                if "bugs" not in reanalysis_targets:
                    reanalysis_targets.append("bugs")

        if reanalysis_targets:
            notes.append(
                f"Routing targeted re-analysis (pass {retry_count + 1}/{max_retries}) "
                f"to: {', '.join(reanalysis_targets)}."
            )
            verification = VerificationResult(
                total_candidates=total_candidates,
                verified_count=len(deduped),
                rejected_count=rejected_count,
                deduplicated_count=deduplicated_count,
                needs_reanalysis=True,
                reanalysis_targets=reanalysis_targets,
                notes=notes,
            )
            # Placeholder report before final pass.
            placeholder = FinalReviewReport(
                analysis_id=analysis_id,
                filename=filename,
                programming_language="python",
                execution_status="verifying",
                summary="Re-analysis requested by Review Supervisor.",
                code_analysis=code_analysis,
                findings=deduped,
                static_findings=static_findings,
                verification_results=verification,
                errors=errors,
            )
            return verification, placeholder, retry_count + 1

        # Optional Supervisor LLM refinement pass when no re-analysis loop is pending.
        executive_summary = (
            code_analysis.purpose_summary
            if code_analysis is not None
            else f"Completed multi-agent review for {filename}."
        )
        has_provider = any(info.configured for info in list_provider_health(self.settings))
        if use_llm and has_provider and deduped:
            candidate_payload = [
                {
                    "finding_id": f.finding_id,
                    "agent_type": f.agent_type,
                    "category": f.category,
                    "severity": f.severity,
                    "line_number": f.line_number,
                    "confirmed_by_tool": f.confirmed_by_tool,
                    "title": f.title,
                    "description": f.description,
                }
                for f in deduped[:30]
            ]
            prompt = build_supervisor_prompt()
            messages = prompt.format_messages(
                filename=filename,
                static_findings=format_static_findings_for_prompt(static_findings),
                specialist_findings=json.dumps(candidate_payload, indent=2),
                rag_context="\n".join(rag_citations[:12]) or "None",
                submitted_code=code[:16_000],
            )
            try:
                sup_out, meta = await self.router.ainvoke_structured(
                    messages,
                    SupervisorReviewLLMOutput,
                    role="supervisor",
                    complexity="high",
                )
                rejected_ids = set(sup_out.rejected_finding_ids)
                refined: list[AgentFinding] = []
                for finding in deduped:
                    # Never discard deterministic static-tool-confirmed findings.
                    if not finding.confirmed_by_tool and finding.finding_id in rejected_ids:
                        rejected_count += 1
                        continue
                    override_sev = sup_out.severity_overrides.get(finding.finding_id)
                    if not finding.confirmed_by_tool and override_sev is not None:
                        finding = finding.model_copy(update={"severity": override_sev})
                    refined.append(finding)
                deduped = refined
                if sup_out.executive_summary.strip():
                    executive_summary = sup_out.executive_summary.strip()
                notes.extend(sup_out.verification_notes)
                logger.info(
                    "supervisor_llm_verification_completed",
                    filename=filename,
                    provider=meta.provider,
                    verified_count=len(deduped),
                )
            except Exception as exc:
                logger.warning("supervisor_llm_fallback", filename=filename, error=str(exc))

        deduped.sort(key=lambda f: (SEVERITY_RANK[f.severity], f.line_number, f.agent_type))

        # Attach supporting ML classifier predictions (never overrides static tool evidence).
        if deduped:
            code_lines = code.splitlines()
            feature_items = [
                FindingFeatureInput(
                    tool=(
                        finding.tool_reference.split(":", 1)[0]
                        if finding.tool_reference
                        else "llm_review"
                    ),
                    rule_id=(
                        finding.tool_reference.split(":", 1)[1].split(" ", 1)[0]
                        if finding.tool_reference and ":" in finding.tool_reference
                        else "LLM-INFERRED"
                    ),
                    title=finding.title,
                    description=finding.description,
                    code_snippet=(
                        code_lines[finding.line_number - 1].strip()
                        if 1 <= finding.line_number <= len(code_lines)
                        else ""
                    ),
                    confirmed_by_tool=finding.confirmed_by_tool,
                )
                for finding in deduped
            ]
            ml_preds = predict_findings_safe(feature_items, settings=self.settings)
            enriched_findings: list[AgentFinding] = []
            for finding, ml_pred in zip(deduped, ml_preds, strict=True):
                if ml_pred is not None:
                    finding = finding.model_copy(update={"ml_prediction": ml_pred})
                    if (
                        not finding.confirmed_by_tool
                        and ml_pred.category_confidence >= 0.75
                        and ml_pred.predicted_category != finding.category
                    ):
                        notes.append(
                            f"ML classifier advisory on '{finding.title}': predicted "
                            f"category={ml_pred.predicted_category} "
                            f"(confidence={ml_pred.category_confidence:.2f}) vs "
                            f"agent={finding.category}."
                        )
                enriched_findings.append(finding)
            deduped = enriched_findings

        syntax_valid = code_structure.syntax_valid if code_structure else True
        overall_score = _compute_agent_report_score(deduped, syntax_valid=syntax_valid)
        sev_counts, cat_counts = _count_agent_findings(deduped)

        unique_citations: list[str] = []
        for cit in rag_citations:
            if cit and cit not in unique_citations:
                unique_citations.append(cit)

        if not deduped and syntax_valid:
            executive_summary = (
                f"{executive_summary} No bugs, security vulnerabilities, or major complexity "
                "issues were detected."
            )
        elif deduped:
            executive_summary = (
                f"{executive_summary} Verified {len(deduped)} finding(s) "
                f"(critical={sev_counts['critical']}, high={sev_counts['high']}, "
                f"medium={sev_counts['medium']}, low={sev_counts['low']})."
            )

        verification = VerificationResult(
            total_candidates=total_candidates,
            verified_count=len(deduped),
            rejected_count=rejected_count,
            deduplicated_count=deduplicated_count,
            needs_reanalysis=False,
            reanalysis_targets=[],
            notes=notes,
        )
        final_report = FinalReviewReport(
            analysis_id=analysis_id,
            filename=filename,
            programming_language="python",
            execution_status="completed_with_warnings" if errors else "completed",
            summary=executive_summary.strip(),
            code_analysis=code_analysis,
            findings=deduped,
            static_findings=static_findings,
            verification_results=verification,
            severity_counts=sev_counts,
            category_counts=cat_counts,
            overall_score=overall_score,
            citations=unique_citations,
            errors=errors,
        )
        return verification, final_report, retry_count
