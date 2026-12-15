"""Unit and live integration tests for multi-provider LLM abstraction and ModelRouter."""

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.core.config import Settings, get_settings
from app.llm.model_router import ModelRouter
from app.llm.prompts import (
    build_bug_detector_prompt,
    build_code_analyzer_prompt,
    build_optimization_agent_prompt,
    build_security_agent_prompt,
    build_supervisor_prompt,
)
from app.llm.providers import (
    ProviderError,
    ProviderNotConfiguredError,
    list_provider_health,
)
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel


class SampleStructuredFinding(BaseModel):
    category: str
    severity: str
    summary: str


def test_list_provider_health_never_exposes_api_keys() -> None:
    settings = Settings(
        google_api_key="secret-google-key",
        openai_api_key="",
        groq_api_key="secret-groq-key",
    )
    statuses = list_provider_health(settings)
    by_name = {item.provider: item for item in statuses}

    assert by_name["gemini"].configured is True
    assert by_name["openai"].configured is False
    assert by_name["groq"].configured is True

    serialized = str([item.model_dump() for item in statuses])
    assert "secret-google-key" not in serialized
    assert "secret-groq-key" not in serialized


def test_router_candidate_plan_selects_fast_for_low_complexity_and_primary_for_high() -> None:
    settings = Settings(
        google_api_key="g-key",
        openai_api_key="o-key",
        groq_api_key="q-key",
        default_primary_llm="gemini",
    )
    router = ModelRouter(settings=settings)

    low_plan = router.build_candidate_plan(role="code_analyzer", complexity="low")
    assert low_plan[0] == ("groq", True)

    high_plan = router.build_candidate_plan(role="security_agent", complexity="high")
    assert high_plan[0] == ("gemini", False)
    assert ("openai", False) in high_plan
    assert ("groq", False) in high_plan


def test_router_raises_when_no_provider_configured() -> None:
    settings = Settings(
        _env_file=None,
        google_api_key="",
        openai_api_key="",
        groq_api_key="",
    )
    router = ModelRouter(settings=settings)

    with pytest.raises(ProviderNotConfiguredError):
        router.build_candidate_plan()


async def test_router_retries_and_falls_back_to_secondary_provider() -> None:
    settings = Settings(
        _env_file=None,
        google_api_key="g-key",
        groq_api_key="q-key",
        default_primary_llm="gemini",
        llm_max_retries=1,
        llm_request_timeout_seconds=5,
    )
    router = ModelRouter(settings=settings)

    failing_model = MagicMock()
    failing_model.ainvoke = AsyncMock(side_effect=RuntimeError("simulated provider outage"))

    healthy_model = MagicMock()
    healthy_model.ainvoke = AsyncMock(
        return_value=AIMessage(
            content="Fallback succeeded.",
            usage_metadata={"input_tokens": 12, "output_tokens": 5, "total_tokens": 17},
        )
    )

    def _fake_factory(provider: str, **_: object) -> tuple[MagicMock, str]:
        if provider == "gemini":
            return failing_model, "gemini-3.5-flash"
        return healthy_model, "openai/gpt-oss-120b"

    with patch("app.llm.model_router.create_chat_model", side_effect=_fake_factory):
        response = await router.ainvoke_text(
            [HumanMessage(content="Explain a Python bug.")],
            role="bug_detector",
            complexity="medium",
        )

    assert response.content == "Fallback succeeded."
    assert response.metadata.provider == "groq"
    assert response.metadata.fallback_used is True
    assert response.metadata.attempt_count == 3  # 2 Gemini attempts + 1 Groq success
    assert response.metadata.total_tokens == 17


async def test_router_raises_provider_error_when_all_providers_fail() -> None:
    settings = Settings(
        _env_file=None,
        google_api_key="g-key",
        groq_api_key="",
        openai_api_key="",
        default_primary_llm="gemini",
        llm_max_retries=0,
    )
    router = ModelRouter(settings=settings)
    failing_model = MagicMock()
    failing_model.ainvoke = AsyncMock(side_effect=TimeoutError("timed out"))

    with (
        patch(
            "app.llm.model_router.create_chat_model",
            return_value=(failing_model, "gemini-3.5-flash"),
        ),
        pytest.raises(ProviderError),
    ):
        await router.ainvoke_text([HumanMessage(content="Hi")])


def test_prompt_templates_render_with_expected_variables() -> None:
    p1 = build_code_analyzer_prompt().format_messages(
        filename="app.py", code_structure="{}", submitted_code="x = 1"
    )
    p2 = build_bug_detector_prompt().format_messages(
        filename="app.py",
        code_summary="summary",
        static_findings="[]",
        rag_context="doc",
        submitted_code="x = 1",
    )
    p3 = build_security_agent_prompt().format_messages(
        filename="app.py",
        code_summary="summary",
        static_findings="[]",
        rag_context="owasp",
        submitted_code="x = 1",
    )
    p4 = build_optimization_agent_prompt().format_messages(
        filename="app.py",
        code_structure="{}",
        static_findings="[]",
        rag_context="perf",
        submitted_code="x = 1",
    )
    p5 = build_supervisor_prompt().format_messages(
        filename="app.py",
        static_findings="[]",
        specialist_findings="[]",
        rag_context="docs",
        submitted_code="x = 1",
    )
    for msgs in (p1, p2, p3, p4, p5):
        assert len(msgs) == 2


@pytest.mark.asyncio
async def test_live_configured_providers_respond_to_prompts() -> None:
    """Integration test against configured live LLM providers (Gemini & Groq)."""
    if os.getenv("SKIP_LIVE_LLM_TESTS") == "1":
        pytest.skip("Live LLM integration tests disabled via SKIP_LIVE_LLM_TESTS=1")

    settings = get_settings()
    router = ModelRouter(settings=settings)
    configured = [p.provider for p in list_provider_health(settings) if p.configured]
    if not configured:
        pytest.skip("No LLM API keys configured in .env")

    prompt = [HumanMessage(content="Reply with exactly one word: READY")]
    for provider in configured:
        result = await router.ainvoke_text(
            prompt,
            role="general",
            complexity="low",
            preferred_provider=provider,
        )
        assert result.content.strip() != ""
        assert result.metadata.provider == provider
        assert result.metadata.latency_ms > 0.0

    # Also verify structured Pydantic output on the primary configured provider.
    structured, meta = await router.ainvoke_structured(
        [
            HumanMessage(
                content=(
                    "Classify this Python issue: `eval(user_input)` executes arbitrary code. "
                    "Return category='security', severity='critical', and a short summary."
                )
            )
        ],
        SampleStructuredFinding,
        role="security_agent",
        complexity="medium",
    )
    assert structured.category.lower() == "security"
    assert structured.severity.lower() in {"high", "critical"}
    assert len(structured.summary.strip()) > 3
    assert meta.latency_ms > 0.0
