"""Unit and live integration tests for Phase 4 LangGraph foundation & Agent 1."""

import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from app.agents.code_analyzer import CodeAnalyzerAgent
from app.core.config import Settings, get_settings
from app.graph.workflow import run_code_analyzer_workflow
from app.llm.providers import list_provider_health
from app.schemas.agents import CodeAnalyzerLLMOutput
from app.schemas.llm import LLMInvocationMetadata

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "data" / "sample_code"


async def test_graph_rejects_invalid_input_via_conditional_route() -> None:
    traversal_state = await run_code_analyzer_workflow(
        submitted_code="x = 1\n",
        filename="../secret.py",
        use_llm=False,
    )
    assert traversal_state["validation_passed"] is False
    assert traversal_state["execution_status"] == "failed"
    assert traversal_state["code_analysis"] is None
    assert len(traversal_state["errors"]) >= 1
    assert traversal_state["final_report"] is not None
    assert traversal_state["final_report"].execution_status == "failed"
    assert traversal_state["final_report"].overall_score == 0.0

    lang_state = await run_code_analyzer_workflow(
        submitted_code="console.log('hi');",
        filename="app.py",
        programming_language="javascript",
        use_llm=False,
    )
    assert lang_state["validation_passed"] is False
    assert lang_state["execution_status"] == "failed"


async def test_graph_code_analyzer_deterministic_mode() -> None:
    vuln_code = (SAMPLES_DIR / "vulnerable_sample.py").read_text(encoding="utf-8")
    state = await run_code_analyzer_workflow(
        submitted_code=vuln_code,
        filename="vulnerable_sample.py",
        use_llm=False,
    )

    assert state["validation_passed"] is True
    assert state["execution_status"] == "completed"
    assert state["code_structure"] is not None
    assert len(state["static_findings"]) >= 4

    analysis = state["code_analysis"]
    assert analysis is not None
    assert analysis.llm_used is False
    assert "security" in analysis.recommended_focus_areas
    assert analysis.static_findings_count == len(state["static_findings"])

    report = state["final_report"]
    assert report is not None
    assert report.execution_status == "completed"
    assert 0.0 <= report.overall_score < 100.0


async def test_code_analyzer_agent_uses_structured_llm_when_mocked() -> None:
    settings = Settings(_env_file=None, google_api_key="fake-key", groq_api_key="")
    agent = CodeAnalyzerAgent(settings=settings)
    clean_code = (SAMPLES_DIR / "clean_sample.py").read_text(encoding="utf-8")

    fake_llm_out = CodeAnalyzerLLMOutput(
        purpose_summary="Calculates tax-inclusive order totals for OrderItem records.",
        architecture_notes=["Uses frozen OrderItem dataclass and pure helper function."],
        dependency_notes=["Uses standard-library dataclasses only."],
        maintainability_observations=["Clean typing and concise docstrings."],
        risk_areas=["Validate negative unit prices or quantities if needed."],
        recommended_focus_areas=["bugs"],
    )
    fake_meta = LLMInvocationMetadata(
        provider="gemini",
        model_name="gemini-3.5-flash-lite",
        role="code_analyzer",
        complexity="low",
        latency_ms=120.5,
        input_tokens=150,
        output_tokens=45,
        total_tokens=195,
    )

    with patch.object(
        agent.router,
        "ainvoke_structured",
        new=AsyncMock(return_value=(fake_llm_out, fake_meta)),
    ):
        _, _, _, output = await agent.analyze(
            code=clean_code,
            filename="clean_sample.py",
            use_llm=True,
        )

    assert output.llm_used is True
    assert output.llm_metadata is not None
    assert output.llm_metadata.provider == "gemini"
    assert "order totals" in output.purpose_summary.lower()
    assert "bugs" in output.recommended_focus_areas


async def test_code_analyzer_agent_falls_back_gracefully_on_llm_error() -> None:
    settings = Settings(_env_file=None, google_api_key="fake-key", groq_api_key="")
    agent = CodeAnalyzerAgent(settings=settings)
    clean_code = (SAMPLES_DIR / "clean_sample.py").read_text(encoding="utf-8")

    with patch.object(
        agent.router,
        "ainvoke_structured",
        new=AsyncMock(side_effect=RuntimeError("simulated llm outage")),
    ):
        _, _, _, output = await agent.analyze(
            code=clean_code,
            filename="clean_sample.py",
            use_llm=True,
        )

    assert output.llm_used is False
    assert output.llm_metadata is None
    assert "clean_sample.py" in output.purpose_summary


@pytest.mark.asyncio
async def test_live_langgraph_code_analyzer_workflow() -> None:
    if os.getenv("SKIP_LIVE_LLM_TESTS") == "1":
        pytest.skip("Live LLM integration tests disabled via SKIP_LIVE_LLM_TESTS=1")

    settings = get_settings()
    if not any(p.configured for p in list_provider_health(settings)):
        pytest.skip("No LLM API keys configured in .env")

    inefficient_code = (SAMPLES_DIR / "inefficient_sample.py").read_text(encoding="utf-8")
    state = await run_code_analyzer_workflow(
        submitted_code=inefficient_code,
        filename="inefficient_sample.py",
        use_llm=True,
    )

    assert state["validation_passed"] is True
    assert state["execution_status"] in {"completed", "completed_with_warnings"}

    analysis = state["code_analysis"]
    assert analysis is not None
    assert analysis.llm_used is True
    assert analysis.llm_metadata is not None
    assert analysis.llm_metadata.provider in {"gemini", "groq", "openai"}
    assert len(analysis.purpose_summary.strip()) > 10
    assert "optimization" in analysis.recommended_focus_areas

    report = state["final_report"]
    assert report is not None
    assert report.code_analysis is not None
    assert len(report.static_findings) >= 1
