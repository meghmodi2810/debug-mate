"""Shared utilities for specialist analysis agents (RAG retrieval, mapping, grounding)."""

import hashlib
import json

from app.core.logging import get_logger
from app.rag.retrieval import DocumentationRetriever, format_rag_context
from app.schemas.agents import AgentFinding, AgentName, SpecialistFindingItem
from app.schemas.analysis import NormalizedFinding

logger = get_logger(__name__)


def make_agent_finding_id(
    agent_type: str,
    title: str,
    file_path: str,
    line_number: int,
    index: int = 0,
) -> str:
    """Create a deterministic short finding ID for specialist agent outputs."""
    raw = f"{agent_type}:{file_path}:{line_number}:{title}:{index}"
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def retrieve_grounded_docs(
    query: str,
    *,
    topic: str,
    top_k: int = 2,
    use_rag: bool = True,
) -> tuple[str, list[str], list[str]]:
    """Retrieve grounded RAG context, allowed URLs, and citation strings safely."""
    if not use_rag or not query.strip():
        return "No documentation retrieved.", [], []

    try:
        retriever = DocumentationRetriever()
        passages = retriever.retrieve(query, top_k=top_k, topic=topic)
        context = format_rag_context(passages)
        urls: list[str] = []
        citations: list[str] = []
        for passage in passages:
            if passage.metadata.url and passage.metadata.url not in urls:
                urls.append(passage.metadata.url)
            if passage.citation and passage.citation not in citations:
                citations.append(passage.citation)
        return context, urls, citations
    except Exception as exc:
        logger.warning("rag_retrieval_skipped", topic=topic, error=str(exc))
        return "Documentation retrieval unavailable for this run.", [], []


def static_to_agent_finding(
    finding: NormalizedFinding,
    *,
    agent_type: AgentName,
    citation_urls: list[str] | None = None,
) -> AgentFinding:
    """Convert a deterministic NormalizedFinding into a specialist AgentFinding."""
    urls = list(citation_urls or [])
    tool_ref = f"{finding.tool}:{finding.rule_id}"
    if finding.cwe_id:
        tool_ref = f"{tool_ref} ({finding.cwe_id})"

    return AgentFinding(
        finding_id=f"tool-{finding.id}",
        agent_type=agent_type,
        category=finding.category,
        severity=finding.severity,
        file_path=finding.file_path,
        line_number=finding.line_number,
        title=finding.title,
        description=finding.description,
        recommendation=finding.recommendation,
        confidence=finding.confidence,
        confirmed_by_tool=True,
        tool_reference=tool_ref,
        citation_urls=urls,
    )


def llm_item_to_agent_finding(
    item: SpecialistFindingItem,
    *,
    agent_type: AgentName,
    filename: str,
    max_line: int,
    allowed_urls: set[str],
    index: int,
) -> AgentFinding | None:
    """Convert an LLM-proposed finding into a validated AgentFinding or reject invalid lines."""
    if item.line_number < 1 or item.line_number > max(1, max_line):
        return None
    if not item.title.strip() or not item.description.strip():
        return None

    grounded_urls = [url for url in item.citation_urls if url in allowed_urls]
    return AgentFinding(
        finding_id=make_agent_finding_id(
            agent_type, item.title.strip(), filename, item.line_number, index
        ),
        agent_type=agent_type,
        category=item.category,
        severity=item.severity,
        file_path=filename,
        line_number=item.line_number,
        title=item.title.strip(),
        description=item.description.strip(),
        recommendation=item.recommendation.strip() or "Review and refactor this section.",
        confidence=round(min(0.95, max(0.1, item.confidence)), 2),
        confirmed_by_tool=False,
        tool_reference=item.tool_reference,
        citation_urls=grounded_urls,
    )


def format_static_findings_for_prompt(findings: list[NormalizedFinding]) -> str:
    """Render static-analysis findings into compact JSON for specialist LLM prompts."""
    if not findings:
        return "[]"
    compact = [
        {
            "tool": f.tool,
            "rule_id": f.rule_id,
            "category": f.category,
            "severity": f.severity,
            "line_number": f.line_number,
            "title": f.title,
            "description": f.description,
            "cwe_id": f.cwe_id,
        }
        for f in findings[:25]
    ]
    return json.dumps(compact, indent=2)
