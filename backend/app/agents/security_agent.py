"""Agent 3 (Security Analysis): audits code for OWASP and Python security risks."""

from app.agents.base import (
    format_static_findings_for_prompt,
    llm_item_to_agent_finding,
    retrieve_grounded_docs,
    static_to_agent_finding,
)
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.model_router import ModelRouter
from app.llm.prompts import build_security_agent_prompt
from app.llm.providers import list_provider_health
from app.schemas.agents import AgentFinding, CodeAnalyzerOutput, SpecialistAgentLLMResponse
from app.schemas.analysis import NormalizedFinding

logger = get_logger(__name__)


def _build_security_rag_query(code: str, findings: list[NormalizedFinding]) -> str:
    """Construct a security documentation query tailored to detected patterns & CWEs."""
    terms: list[str] = ["OWASP Python security"]
    lowered = code.lower()
    rule_ids = {f.rule_id for f in findings}

    if "B608" in rule_ids or "select " in lowered or "sqlite" in lowered or "execute(" in lowered:
        terms.append("SQL injection parameterized queries")
    if (
        "B602" in rule_ids
        or "B605" in rule_ids
        or "shell=true" in lowered
        or "os.system" in lowered
    ):
        terms.append("OS command injection subprocess shell")
    if "B301" in rule_ids or "pickle" in lowered or "yaml.load" in lowered:
        terms.append("unsafe deserialization pickle")
    if "B105" in rule_ids or "B106" in rule_ids or "password" in lowered or "secret" in lowered:
        terms.append("secrets management hardcoded credentials")
    if "B307" in rule_ids or "B102" in rule_ids or "eval(" in lowered or "exec(" in lowered:
        terms.append("eval exec code injection")
    if "B324" in rule_ids or "md5" in lowered or "sha1" in lowered:
        terms.append("weak cryptographic hashing md5")
    return " ".join(terms)


class SecurityAgent:
    """Agent 3: performs security auditing grounded in Bandit findings and OWASP docs."""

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
        """Identify confirmed tool vulnerabilities and AI-inferred security weaknesses."""
        security_static = [
            f
            for f in static_findings
            if f.category == "security" or f.tool in {"bandit", "semgrep"}
        ]

        rag_query = _build_security_rag_query(code, security_static)
        rag_context, allowed_urls, citations = retrieve_grounded_docs(
            rag_query,
            topic="owasp",
            top_k=3,
            use_rag=use_rag,
        )

        findings: list[AgentFinding] = [
            static_to_agent_finding(
                sf,
                agent_type="security_agent",
                citation_urls=allowed_urls[:2],
            )
            for sf in security_static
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
        prompt = build_security_agent_prompt()
        messages = prompt.format_messages(
            filename=filename,
            code_summary=summary_text,
            static_findings=format_static_findings_for_prompt(security_static),
            rag_context=rag_context,
            submitted_code=code[:16_000],
        )

        try:
            llm_resp, meta = await self.router.ainvoke_structured(
                messages,
                SpecialistAgentLLMResponse,
                role="security_agent",
                complexity="high",
            )
            allowed_url_set = set(allowed_urls)
            for idx, item in enumerate(llm_resp.findings):
                if item.category != "security":
                    item = item.model_copy(update={"category": "security"})
                converted = llm_item_to_agent_finding(
                    item,
                    agent_type="security_agent",
                    filename=filename,
                    max_line=max_line,
                    allowed_urls=allowed_url_set,
                    index=idx,
                )
                if converted is not None:
                    findings.append(converted)

            logger.info(
                "security_agent_completed",
                filename=filename,
                provider=meta.provider,
                findings_count=len(findings),
            )
        except Exception as exc:
            logger.warning("security_agent_llm_fallback", filename=filename, error=str(exc))

        return findings, citations
