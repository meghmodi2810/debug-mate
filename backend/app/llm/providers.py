"""Replaceable multi-provider LLM abstraction supporting Gemini, OpenAI, and Groq."""

from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.schemas.llm import ProviderHealthInfo, ProviderName

# Approximate USD cost per 1M tokens (input_usd_per_1m, output_usd_per_1m) for telemetry.
MODEL_COST_PER_1M_TOKENS: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.08, 0.30),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.08, 0.30),
}


class ProviderError(RuntimeError):
    """Base error raised for LLM provider configuration or invocation issues."""


class ProviderNotConfiguredError(ProviderError):
    """Raised when an LLM provider is requested without a configured API key."""


@dataclass(frozen=True)
class ProviderConfig:
    """Resolved non-secret model specification for a provider."""

    provider: ProviderName
    primary_model: str
    fast_model: str
    api_key: str

    @property
    def is_configured(self) -> bool:
        """Return True when a non-empty API key is configured."""
        return bool(self.api_key.strip())


def get_provider_configs(settings: Settings | None = None) -> dict[ProviderName, ProviderConfig]:
    """Build non-cached provider configs from application settings."""
    cfg = settings or get_settings()
    return {
        "gemini": ProviderConfig(
            provider="gemini",
            primary_model=cfg.gemini_model,
            fast_model=cfg.gemini_fast_model,
            api_key=cfg.google_api_key,
        ),
        "openai": ProviderConfig(
            provider="openai",
            primary_model=cfg.openai_model,
            fast_model=cfg.openai_fast_model,
            api_key=cfg.openai_api_key,
        ),
        "groq": ProviderConfig(
            provider="groq",
            primary_model=cfg.groq_model,
            fast_model=cfg.groq_fast_model,
            api_key=cfg.groq_api_key,
        ),
    }


def list_provider_health(settings: Settings | None = None) -> list[ProviderHealthInfo]:
    """Return safe, key-redacted configuration status for all supported providers."""
    configs = get_provider_configs(settings)
    return [
        ProviderHealthInfo(
            provider=name,
            configured=info.is_configured,
            primary_model=info.primary_model,
            fast_model=info.fast_model,
        )
        for name, info in configs.items()
    ]


def create_chat_model(
    provider: ProviderName,
    *,
    model_name: str | None = None,
    use_fast_model: bool = False,
    temperature: float = 0.1,
    timeout_seconds: int | None = None,
    settings: Settings | None = None,
) -> tuple[BaseChatModel, str]:
    """Instantiate a LangChain chat model for the specified provider.

    Retries are delegated to ``ModelRouter`` (``max_retries=0`` at provider level)
    so timeouts and fallback ordering stay predictable.
    """
    cfg = settings or get_settings()
    provider_cfg = get_provider_configs(cfg)[provider]
    if not provider_cfg.is_configured:
        raise ProviderNotConfiguredError(
            f"Provider '{provider}' is not configured (missing API key in environment)."
        )

    resolved_model = model_name or (
        provider_cfg.fast_model if use_fast_model else provider_cfg.primary_model
    )
    timeout = float(timeout_seconds or cfg.llm_request_timeout_seconds)
    secret_key = SecretStr(provider_cfg.api_key.strip())

    if provider == "gemini":
        chat_model: BaseChatModel = ChatGoogleGenerativeAI(
            model=resolved_model,
            google_api_key=secret_key,
            temperature=temperature,
            timeout=timeout,
            max_retries=0,
        )
        return chat_model, resolved_model

    if provider == "openai":
        chat_model = ChatOpenAI(
            model=resolved_model,
            api_key=secret_key,
            temperature=temperature,
            timeout=timeout,
            max_retries=0,
        )
        return chat_model, resolved_model

    if provider == "groq":
        chat_model = ChatGroq(
            model=resolved_model,
            api_key=secret_key,
            temperature=temperature,
            timeout=timeout,
            max_retries=0,
        )
        return chat_model, resolved_model

    raise ProviderError(f"Unsupported LLM provider: {provider}")


def extract_token_usage(message: Any) -> tuple[int, int, int]:
    """Extract (input_tokens, output_tokens, total_tokens) from a LangChain message."""
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict):
        in_tok = max(0, int(usage.get("input_tokens") or 0))
        out_tok = max(0, int(usage.get("output_tokens") or 0))
        total_tok = max(in_tok + out_tok, int(usage.get("total_tokens") or 0))
        return in_tok, out_tok, total_tok

    resp_meta = getattr(message, "response_metadata", None)
    if isinstance(resp_meta, dict):
        token_usage = resp_meta.get("token_usage") or resp_meta.get("usage") or {}
        if isinstance(token_usage, dict):
            in_tok = max(
                0,
                int(token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0),
            )
            out_tok = max(
                0,
                int(
                    token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0
                ),
            )
            total_tok = max(in_tok + out_tok, int(token_usage.get("total_tokens") or 0))
            return in_tok, out_tok, total_tok

    return 0, 0, 0


def estimate_cost_usd(model_name: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate call cost in USD using the configured per-million-token reference rates."""
    in_rate, out_rate = MODEL_COST_PER_1M_TOKENS.get(model_name, (0.0, 0.0))
    cost = (input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate
    return round(cost, 8)
