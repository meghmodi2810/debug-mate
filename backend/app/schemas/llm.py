"""Pydantic schemas for multi-provider LLM routing, metadata, and health status."""

from typing import Literal

from pydantic import BaseModel, Field

ProviderName = Literal["gemini", "openai", "groq"]
TaskComplexity = Literal["low", "medium", "high"]
AgentRole = Literal[
    "code_analyzer",
    "bug_detector",
    "security_agent",
    "optimization_agent",
    "supervisor",
    "general",
]


class ProviderHealthInfo(BaseModel):
    """Non-sensitive configuration summary for an LLM provider."""

    provider: ProviderName
    configured: bool
    primary_model: str
    fast_model: str
    source: Literal["custom", "server", "none"] = "none"


class LLMInvocationMetadata(BaseModel):
    """Execution telemetry returned alongside every routed LLM response."""

    provider: ProviderName
    model_name: str
    role: AgentRole = "general"
    complexity: TaskComplexity = "medium"
    latency_ms: float = Field(ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    attempt_count: int = Field(default=1, ge=1)
    fallback_used: bool = False


class LLMTextResponse(BaseModel):
    """Plain-text response from a routed LLM call with execution metadata."""

    content: str
    metadata: LLMInvocationMetadata
