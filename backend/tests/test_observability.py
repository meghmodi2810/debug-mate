"""Unit tests for LangSmith tracing setup and payload redaction controls."""

from app.core.config import Settings
from app.core.observability import (
    build_langgraph_run_config,
    create_langsmith_client,
    redact_trace_payload,
)


def test_redact_trace_payload_masks_source_and_secrets() -> None:
    raw = {
        "analysis_id": "abc-123",
        "filename": "app.py",
        "submitted_code": "SECRET = '12345'\nprint(SECRET)\n",
        "google_api_key": "AIza-fake-secret",
        "nested": [{"code_snippet": "eval(x)", "line_number": 4}],
    }

    redacted = redact_trace_payload(raw, redact_source=True)
    assert redacted["analysis_id"] == "abc-123"
    assert redacted["filename"] == "app.py"
    assert redacted["google_api_key"] == "[REDACTED_SECRET]"
    assert redacted["submitted_code"].startswith("[REDACTED_SOURCE len=")
    assert "SECRET = '12345'" not in str(redacted)
    assert redacted["nested"][0]["code_snippet"].startswith("[REDACTED_SOURCE len=")
    assert redacted["nested"][0]["line_number"] == 4

    # When source redaction is disabled, source stays visible while API keys stay masked.
    unredacted_source = redact_trace_payload(raw, redact_source=False)
    assert unredacted_source["submitted_code"] == raw["submitted_code"]
    assert unredacted_source["google_api_key"] == "[REDACTED_SECRET]"


def test_langsmith_client_respects_tracing_flag_and_configures_redaction() -> None:
    disabled_settings = Settings(
        _env_file=None,
        langsmith_tracing=False,
        langsmith_api_key="ls-fake-key",
    )
    assert create_langsmith_client(disabled_settings) is None
    disabled_cfg = build_langgraph_run_config(
        disabled_settings, analysis_id="id-1", filename="sample.py"
    )
    assert "callbacks" not in disabled_cfg

    enabled_settings = Settings(
        _env_file=None,
        langsmith_tracing=True,
        langsmith_api_key="ls-fake-key",
        langsmith_project="debug-mate-test",
        redact_source_in_traces=True,
    )
    client = create_langsmith_client(enabled_settings)
    assert client is not None
    assert callable(client._hide_inputs)
    hidden = client._hide_inputs({"submitted_code": "x = 1", "filename": "a.py"})
    assert hidden["submitted_code"].startswith("[REDACTED_SOURCE")
    assert hidden["filename"] == "a.py"

    enabled_cfg = build_langgraph_run_config(
        enabled_settings, analysis_id="id-2", filename="sample.py"
    )
    assert len(enabled_cfg["callbacks"]) == 1
