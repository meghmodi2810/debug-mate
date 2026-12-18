"""Model router selecting providers by task complexity with timeouts, retries, and fallbacks."""

import asyncio
import json
import time
from typing import Any, TypeVar

from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.providers import (
    ProviderError,
    ProviderNotConfiguredError,
    create_chat_model,
    estimate_cost_usd,
    extract_token_usage,
    get_provider_configs,
)
from app.schemas.llm import (
    AgentRole,
    LLMInvocationMetadata,
    LLMTextResponse,
    ProviderName,
    TaskComplexity,
)

logger = get_logger(__name__)
TModel = TypeVar("TModel", bound=BaseModel)


def _coerce_message_text(content: Any) -> str:
    """Normalize LangChain AIMessage.content (str or content blocks) into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "\n".join(parts)
    return str(content)


def _is_immediate_failover_error(exc: Exception) -> bool:
    """Return True for timeouts, capacity 503s, or rate-limit 429s that merit instant failover."""
    if isinstance(exc, TimeoutError):
        return True
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "503",
            "unavailable",
            "429",
            "rate_limit",
            "rate limit",
            "resource_exhausted",
        )
    )


def _extract_json_object(raw_text: str) -> str:
    """Extract JSON object substring from a markdown or plain-text LLM reply."""
    cleaned = raw_text.strip()
    if "```" in cleaned:
        for part in cleaned.split("```"):
            candidate = part.strip()
            if candidate.startswith("json"):
                candidate = candidate[4:].strip()
            if candidate.startswith("{") and candidate.endswith("}"):
                return candidate
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


class ModelRouter:
    """Routes LLM requests across configured providers with bounded retries and fallbacks."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def build_candidate_plan(
        self,
        *,
        role: AgentRole = "general",
        complexity: TaskComplexity = "medium",
        preferred_provider: ProviderName | None = None,
    ) -> list[tuple[ProviderName, bool]]:
        """Return ordered ``(provider, use_fast_model)`` candidates based on availability & task.

        - Low-complexity or analyzer/summarization tasks prefer fast models (Groq if configured,
          otherwise primary provider's fast model).
        - High-complexity, security, bug, or supervisor tasks prefer the configured primary LLM
          (e.g., Gemini or OpenAI), with remaining configured providers as fallbacks.
        """
        configs = get_provider_configs(self.settings)
        configured = {name for name, cfg in configs.items() if cfg.is_configured}
        if not configured:
            raise ProviderNotConfiguredError(
                "No LLM provider API keys are configured. Set GOOGLE_API_KEY, OPENAI_API_KEY, "
                "or GROQ_API_KEY in .env."
            )

        primary = self.settings.default_primary_llm
        use_fast = complexity == "low" or role in {"code_analyzer", "optimization_agent"}

        if preferred_provider is not None:
            ordered_providers: list[ProviderName] = [preferred_provider]
        elif use_fast and "groq" in configured:
            ordered_providers = ["groq", primary, "openai", "gemini"]
        elif complexity == "high" and "openai" in configured and primary != "openai":
            ordered_providers = [primary, "openai", "groq"]
        else:
            ordered_providers = [primary, "openai", "gemini", "groq"]

        plan: list[tuple[ProviderName, bool]] = []
        seen: set[ProviderName] = set()
        for provider in ordered_providers:
            if provider in seen or provider not in configured:
                continue
            seen.add(provider)
            plan.append((provider, use_fast))

        if not plan:
            raise ProviderNotConfiguredError(
                f"Preferred provider '{preferred_provider}' is not configured."
            )
        return plan

    async def ainvoke_text(
        self,
        messages: list[BaseMessage],
        *,
        role: AgentRole = "general",
        complexity: TaskComplexity = "medium",
        preferred_provider: ProviderName | None = None,
        temperature: float = 0.1,
    ) -> LLMTextResponse:
        """Invoke an LLM for text output using bounded retries, timeouts, and fallback."""
        plan = self.build_candidate_plan(
            role=role,
            complexity=complexity,
            preferred_provider=preferred_provider,
        )
        max_attempts_per_provider = 1 + max(0, self.settings.llm_max_retries)
        timeout = float(self.settings.llm_request_timeout_seconds)

        errors: list[str] = []
        total_attempts = 0

        for provider_idx, (provider, use_fast) in enumerate(plan):
            chat_model, model_name = create_chat_model(
                provider,
                use_fast_model=use_fast,
                temperature=temperature,
                timeout_seconds=int(timeout),
                settings=self.settings,
            )
            for attempt in range(1, max_attempts_per_provider + 1):
                total_attempts += 1
                started = time.perf_counter()
                try:
                    raw_response = await asyncio.wait_for(
                        chat_model.ainvoke(messages),
                        timeout=timeout,
                    )
                    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                    in_tok, out_tok, total_tok = extract_token_usage(raw_response)
                    cost_usd = estimate_cost_usd(model_name, in_tok, out_tok)
                    text = _coerce_message_text(getattr(raw_response, "content", raw_response))

                    metadata = LLMInvocationMetadata(
                        provider=provider,
                        model_name=model_name,
                        role=role,
                        complexity=complexity,
                        latency_ms=latency_ms,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=total_tok,
                        estimated_cost_usd=cost_usd,
                        attempt_count=total_attempts,
                        fallback_used=provider_idx > 0,
                    )
                    logger.info(
                        "llm_invocation_succeeded",
                        provider=provider,
                        model=model_name,
                        role=role,
                        latency_ms=latency_ms,
                        total_tokens=total_tok,
                        fallback_used=metadata.fallback_used,
                    )
                    return LLMTextResponse(content=text, metadata=metadata)
                except Exception as exc:
                    exc_text = str(exc) or type(exc).__name__
                    err_detail = f"{provider}/{model_name} attempt {attempt}: {exc_text}"
                    errors.append(err_detail)
                    logger.warning(
                        "llm_invocation_failed",
                        provider=provider,
                        model=model_name,
                        attempt=attempt,
                        error=exc_text,
                    )
                    if _is_immediate_failover_error(exc):
                        break
                    if attempt < max_attempts_per_provider:
                        await asyncio.sleep(min(1.0, 0.3 * attempt))

        raise ProviderError(
            "All configured LLM providers failed: " + " | ".join(errors)
        )

    async def ainvoke_structured(
        self,
        messages: list[BaseMessage],
        output_schema: type[TModel],
        *,
        role: AgentRole = "general",
        complexity: TaskComplexity = "medium",
        preferred_provider: ProviderName | None = None,
        temperature: float = 0.0,
    ) -> tuple[TModel, LLMInvocationMetadata]:
        """Invoke an LLM with structured Pydantic output, timeouts, retries, and fallback."""
        plan = self.build_candidate_plan(
            role=role,
            complexity=complexity,
            preferred_provider=preferred_provider,
        )
        max_attempts_per_provider = 1 + max(0, self.settings.llm_max_retries)
        timeout = float(self.settings.llm_request_timeout_seconds)

        errors: list[str] = []
        total_attempts = 0

        for provider_idx, (provider, use_fast) in enumerate(plan):
            chat_model, model_name = create_chat_model(
                provider,
                use_fast_model=use_fast,
                temperature=temperature,
                timeout_seconds=int(timeout),
                settings=self.settings,
            )
            structured_runner = chat_model.with_structured_output(
                output_schema,
                include_raw=True,
            )
            for attempt in range(1, max_attempts_per_provider + 1):
                total_attempts += 1
                started = time.perf_counter()
                try:
                    raw_bundle = await asyncio.wait_for(
                        structured_runner.ainvoke(messages),
                        timeout=timeout,
                    )
                    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

                    if isinstance(raw_bundle, dict) and "parsed" in raw_bundle:
                        parsed = raw_bundle["parsed"]
                        raw_msg = raw_bundle.get("raw")
                        parsing_err = raw_bundle.get("parsing_error")
                        if parsing_err is not None or parsed is None:
                            raise ValueError(f"Structured output parsing failed: {parsing_err}")
                    else:
                        parsed = raw_bundle
                        raw_msg = None

                    if not isinstance(parsed, output_schema):
                        parsed = output_schema.model_validate(parsed)

                    in_tok, out_tok, total_tok = extract_token_usage(raw_msg)
                    cost_usd = estimate_cost_usd(model_name, in_tok, out_tok)
                    metadata = LLMInvocationMetadata(
                        provider=provider,
                        model_name=model_name,
                        role=role,
                        complexity=complexity,
                        latency_ms=latency_ms,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=total_tok,
                        estimated_cost_usd=cost_usd,
                        attempt_count=total_attempts,
                        fallback_used=provider_idx > 0,
                    )
                    return parsed, metadata
                except Exception as exc:
                    exc_text = str(exc) or type(exc).__name__
                    err_detail = f"{provider}/{model_name} attempt {attempt}: {exc_text}"
                    errors.append(err_detail)
                    logger.warning(
                        "llm_structured_invocation_failed",
                        provider=provider,
                        model=model_name,
                        attempt=attempt,
                        error=exc_text,
                    )
                    if "tool_use_failed" in exc_text.lower():
                        try:
                            schema_str = json.dumps(output_schema.model_json_schema())
                            json_messages = [
                                *messages,
                                HumanMessage(
                                    content=(
                                        "Return ONLY valid JSON matching this schema "
                                        f"(no markdown): {schema_str}"
                                    )
                                ),
                            ]
                            raw_msg = await asyncio.wait_for(
                                chat_model.ainvoke(json_messages),
                                timeout=timeout,
                            )
                            raw_text = _coerce_message_text(getattr(raw_msg, "content", raw_msg))
                            parsed = output_schema.model_validate_json(
                                _extract_json_object(raw_text)
                            )
                            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                            in_tok, out_tok, total_tok = extract_token_usage(raw_msg)
                            meta = LLMInvocationMetadata(
                                provider=provider,
                                model_name=model_name,
                                role=role,
                                complexity=complexity,
                                latency_ms=latency_ms,
                                input_tokens=in_tok,
                                output_tokens=out_tok,
                                total_tokens=total_tok,
                                estimated_cost_usd=estimate_cost_usd(model_name, in_tok, out_tok),
                                attempt_count=total_attempts,
                                fallback_used=provider_idx > 0,
                            )
                            return parsed, meta
                        except Exception:
                            pass

                    if _is_immediate_failover_error(exc):
                        break
                    if attempt < max_attempts_per_provider:
                        await asyncio.sleep(min(1.0, 0.3 * attempt))

        raise ProviderError(
            "All configured LLM providers failed structured output: " + " | ".join(errors)
        )
