"""LangSmith tracing configuration and configurable source-code redaction controls."""

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tracers import LangChainTracer
from langsmith import Client, tracing_context

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

SOURCE_KEYS = frozenset({"submitted_code", "code", "raw_code", "code_snippet", "source"})
SECRET_KEYS = frozenset(
    {
        "api_key",
        "google_api_key",
        "openai_api_key",
        "groq_api_key",
        "langsmith_api_key",
        "jwt_secret_key",
        "password",
        "secret",
        "token",
        "authorization",
    }
)


def _redact_text_marker(label: str, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:10]
    return f"[{label} len={len(text)} sha256={digest}]"


def redact_trace_payload(payload: Any, *, redact_source: bool = True) -> Any:
    """Recursively redact proprietary source code and secrets from trace payloads."""
    if isinstance(payload, dict):
        sanitized: dict[str, Any] = {}
        for key, value in payload.items():
            lower_key = str(key).lower()
            if lower_key in SECRET_KEYS:
                sanitized[key] = "[REDACTED_SECRET]"
            elif redact_source and lower_key in SOURCE_KEYS and isinstance(value, str):
                sanitized[key] = _redact_text_marker("REDACTED_SOURCE", value)
            else:
                sanitized[key] = redact_trace_payload(value, redact_source=redact_source)
        return sanitized

    if isinstance(payload, list):
        return [redact_trace_payload(item, redact_source=redact_source) for item in payload]

    return payload


def create_langsmith_client(settings: Settings | None = None) -> Client | None:
    """Create a LangSmith Client with payload redaction when tracing is enabled."""
    cfg = settings or get_settings()
    if not cfg.langsmith_tracing or not cfg.langsmith_api_key.strip():
        return None

    def _hide_payload(data: dict[str, Any]) -> dict[str, Any]:
        result = redact_trace_payload(data, redact_source=cfg.redact_source_in_traces)
        return result if isinstance(result, dict) else {"redacted": True}

    return Client(
        api_url=cfg.langsmith_endpoint,
        api_key=cfg.langsmith_api_key.strip(),
        hide_inputs=_hide_payload,
        hide_outputs=_hide_payload,
    )


def build_langgraph_run_config(
    settings: Settings | None = None,
    *,
    analysis_id: str,
    filename: str,
    user_id: str | None = None,
) -> RunnableConfig:
    """Build LangGraph runnable config with optional LangSmith tracer and metadata."""
    cfg = settings or get_settings()
    metadata: dict[str, Any] = {
        "analysis_id": analysis_id,
        "filename": filename,
        "user_id": user_id or "anonymous",
        "redact_source_in_traces": cfg.redact_source_in_traces,
    }
    config: RunnableConfig = {
        "run_name": "debug-mate-review",
        "tags": ["debug-mate", cfg.app_env],
        "metadata": metadata,
    }

    client = create_langsmith_client(cfg)
    if client is not None:
        tracer = LangChainTracer(
            project_name=cfg.langsmith_project,
            client=client,
            tags=["debug-mate", cfg.app_env],
            metadata=metadata,
        )
        config["callbacks"] = [tracer]

    return config


@contextmanager
def langsmith_tracing_session(
    settings: Settings | None = None,
    *,
    analysis_id: str,
    filename: str,
) -> Iterator[bool]:
    """Context manager enabling scoped LangSmith tracing with redaction when configured."""
    cfg = settings or get_settings()
    client = create_langsmith_client(cfg)
    if client is None:
        yield False
        return

    with tracing_context(
        enabled=True,
        project_name=cfg.langsmith_project,
        client=client,
        tags=["debug-mate", cfg.app_env],
        metadata={
            "analysis_id": analysis_id,
            "filename": filename,
            "redact_source_in_traces": cfg.redact_source_in_traces,
        },
    ):
        logger.info(
            "langsmith_tracing_enabled",
            project=cfg.langsmith_project,
            redact_source=cfg.redact_source_in_traces,
            analysis_id=analysis_id,
        )
        yield True
