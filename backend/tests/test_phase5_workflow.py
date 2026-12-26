"""Unit and live integration tests for Phase 5 multi-agent workflow & supervisor."""

import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from app.agents.supervisor import ReviewSupervisorAgent
from app.core.config import Settings, get_settings
from app.graph.workflow import run_code_review_workflow
from app.llm.providers import list_provider_health
from app.schemas.agents import AgentFinding

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "data" / "sample_code"


async def test_supervisor_rejects_invalid_lines_strips_fake_urls_and_deduplicates() -> None:
    supervisor = ReviewSupervisorAgent(
        settings=Settings(_env_file=None, google_api_key="", groq_api_key="", openai_api_key="")
    )
    code = "a = 1\nb = 2\neval(input())\n"

    tool_finding = AgentFinding(
        finding_id="tool-1",
        agent_type="security_agent",
        category="security",
        severity="critical",
        file_path="app.py",
        line_number=3,
        title="Bandit B307: eval",
        description="Use of possibly insecure function eval.",
        recommendation="Use ast.literal_eval instead.",
        confidence=0.95,
        confirmed_by_tool=True,
        tool_reference="bandit:B307",
        citation_urls=["https://owasp.org/www-community/vulnerabilities/Code_Injection"],
    )
    duplicate_ai_finding = AgentFinding(
        finding_id="ai-dup",
        agent_type="security_agent",
        category="security",
        severity="high",
        file_path="app.py",
        line_number=3,
        title="Bandit B307 eval code injection",
        description="eval executes arbitrary code.",
        recommendation="Avoid eval.",
        confidence=0.8,
        confirmed_by_tool=False,
        citation_urls=["https://hallucinated-example.invalid/bad-link"],
    )
    bad_line_ai_finding = AgentFinding(
        finding_id="ai-bad-line",
        agent_type="bug_detector",
        category="bug",
        severity="medium",
        file_path="app.py",
        line_number=999,
        title="Non-existent line bug",
        description="Hallucinated line number.",
        recommendation="Ignore.",
        confidence=0.7,
        confirmed_by_tool=False,
    )

    verification, report, next_retry = await supervisor.review(
        analysis_id="sup-test-1",
        filename="app.py",
        code=code,
        code_structure=None,
        code_analysis=None,
        static_findings=[],
        bug_findings=[bad_line_ai_finding],
        security_findings=[tool_finding, duplicate_ai_finding],
        optimization_findings=[],
        rag_citations=[],
        retry_count=0,
        max_retries=1,
        errors=[],
        use_llm=False,
    )

    assert next_retry == 0
    assert verification.needs_reanalysis is False
    assert verification.rejected_count == 1
    assert verification.deduplicated_count == 1
    assert len(report.findings) == 1
    assert report.findings[0].finding_id == "tool-1"
    assert report.findings[0].citation_urls == [
        "https://owasp.org/www-community/vulnerabilities/Code_Injection"
    ]


async def test_supervisor_deduplicates_cross_tool_syntax_duplicates() -> None:
    supervisor = ReviewSupervisorAgent(
        settings=Settings(_env_file=None, google_api_key="", groq_api_key="", openai_api_key="")
    )
    code = "def method2(aVariable: str) -> None:\nprint('broken')\n"

    candidates = [
        AgentFinding(
            finding_id="ast-1",
            agent_type="bug_detector",
            category="bug",
            severity="critical",
            file_path="app.py",
            line_number=2,
            title="Python SyntaxError",
            description="expected an indented block",
            recommendation="Fix syntax.",
            confidence=0.99,
            confirmed_by_tool=True,
            tool_reference="ast_parser:SYNTAX-ERROR",
        ),
        AgentFinding(
            finding_id="pylint-1",
            agent_type="bug_detector",
            category="bug",
            severity="high",
            file_path="app.py",
            line_number=2,
            title="Pylint syntax-error",
            description="Parsing failed: expected an indented block",
            recommendation="Address Pylint E0001.",
            confidence=0.9,
            confirmed_by_tool=True,
            tool_reference="pylint:E0001",
        ),
        AgentFinding(
            finding_id="ruff-1",
            agent_type="optimization_agent",
            category="maintainability",
            severity="low",
            file_path="app.py",
            line_number=2,
            title="Ruff invalid-syntax",
            description="Expected an indented block",
            recommendation="Resolve Ruff invalid-syntax.",
            confidence=0.9,
            confirmed_by_tool=True,
            tool_reference="ruff:invalid-syntax",
        ),
        AgentFinding(
            finding_id="ai-1",
            agent_type="bug_detector",
            category="maintainability",
            severity="high",
            file_path="app.py",
            line_number=2,
            title="Missing indentation after function definition",
            description="The print body is not indented.",
            recommendation="Indent the print statement by four spaces under def method2().",
            confidence=0.9,
            confirmed_by_tool=False,
        ),
    ]

    verification, report, _ = await supervisor.review(
        analysis_id="syn-dedup-1",
        filename="app.py",
        code=code,
        code_structure=None,
        code_analysis=None,
        static_findings=[],
        bug_findings=candidates[:2],
        security_findings=[],
        optimization_findings=candidates[2:],
        rag_citations=[],
        retry_count=0,
        max_retries=1,
        errors=[],
        use_llm=False,
    )

    assert len(report.findings) == 1
    assert report.findings[0].severity == "critical"
    assert report.findings[0].confirmed_by_tool is True
    assert "four spaces" in report.findings[0].recommendation
    assert verification.deduplicated_count == 3


async def test_workflow_bounded_conditional_reanalysis_routing() -> None:
    low_conf_critical = AgentFinding(
        finding_id="ai-uncertain-crit",
        agent_type="security_agent",
        category="security",
        severity="critical",
        file_path="sample.py",
        line_number=1,
        title="Uncertain critical security issue",
        description="Needs secondary verification pass.",
        recommendation="Double-check input handling.",
        confidence=0.45,
        confirmed_by_tool=False,
    )

    mock_sec = AsyncMock(return_value=([low_conf_critical], []))
    with patch("app.graph.nodes.SecurityAgent.run", new=mock_sec):
        state = await run_code_review_workflow(
            submitted_code="def greet(name: str) -> str:\n    return f'hi {name}'\n",
            filename="sample.py",
            use_llm=False,
            use_rag=False,
            max_retries=1,
        )

    # Initial pass + exactly 1 bounded re-analysis pass = 2 calls, then terminates cleanly.
    assert mock_sec.await_count == 2
    assert state["retry_count"] == 1
    assert state["execution_status"] == "completed"
    assert state["final_report"] is not None


async def test_parallel_multi_agent_workflow_deterministic_on_multi_issue_code() -> None:
    code = (
        "import hashlib\n\n"
        "def process(items: list[str], bag: list[str] = []) -> str:\n"
        "    for a in items:\n"
        "        for b in items:\n"
        "            if a == b:\n"
        "                bag.append(a)\n"
        "    return hashlib.md5(b'data').hexdigest()\n"
    )
    state = await run_code_review_workflow(
        submitted_code=code,
        filename="multi.py",
        use_llm=False,
        use_rag=False,
    )

    assert state["execution_status"] == "completed"
    report = state["final_report"]
    assert report is not None
    assert {"bug", "security", "performance"}.issubset(
        {f.category for f in report.findings}
    )
    assert report.verification_results is not None
    assert report.verification_results.verified_count == len(report.findings)


@pytest.mark.asyncio
async def test_live_full_five_agent_langgraph_workflow_with_rag() -> None:
    if os.getenv("SKIP_LIVE_LLM_TESTS") == "1":
        pytest.skip("Live LLM integration tests disabled via SKIP_LIVE_LLM_TESTS=1")

    settings = get_settings()
    if not any(p.configured for p in list_provider_health(settings)):
        pytest.skip("No LLM API keys configured in .env")

    vuln_code = (SAMPLES_DIR / "vulnerable_sample.py").read_text(encoding="utf-8")
    state = await run_code_review_workflow(
        submitted_code=vuln_code,
        filename="vulnerable_sample.py",
        use_llm=True,
        use_rag=True,
        max_retries=1,
    )

    assert state["execution_status"] in {"completed", "completed_with_warnings"}
    report = state["final_report"]
    assert report is not None
    assert report.code_analysis is not None
    assert report.code_analysis.llm_used is True
    assert report.category_counts["security"] >= 4
    assert len(report.citations) >= 1
    assert any("owasp.org" in cit for cit in report.citations)
    assert 0.0 <= report.overall_score < 100.0
