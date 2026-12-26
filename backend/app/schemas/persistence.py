"""Pydantic schemas for persisted analyses, history dashboard, and settings endpoints."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.analysis import FindingCategory, SeverityLevel
from app.schemas.llm import ProviderHealthInfo, ProviderName


class PersistedFindingItem(BaseModel):
    """Finding item returned by GET /api/v1/analysis/{id}."""

    id: str
    agent_type: str
    finding_category: FindingCategory
    severity: SeverityLevel
    file_path: str
    line_number: int = Field(ge=1)
    title: str
    description: str
    recommendation: str
    confidence: float = Field(ge=0.0, le=1.0)
    confirmed_by_tool: bool
    tool_reference: str | None = None
    citation_urls: list[str] = Field(default_factory=list)
    ml_category: str | None = None
    ml_severity: str | None = None
    ml_confidence: float | None = None


class ConversationMessageItem(BaseModel):
    """Single message stored inside a CodeSentry analysis conversation."""

    id: str
    role: Literal["user", "assistant"]
    message_kind: str = "chat"
    content: str
    created_at: datetime


class AnalysisDetailResponse(BaseModel):
    """Full persisted analysis detail returned by GET /api/v1/analysis/{id}."""

    analysis_id: str
    filename: str
    title: str = ""
    submission_type: str = "code"
    input_preview: str = ""
    programming_language: str
    analysis_status: str
    overall_score: float = Field(ge=0.0, le=100.0)
    summary: str
    used_ai: bool
    total_findings: int = Field(ge=0)
    severity_counts: dict[SeverityLevel, int]
    category_counts: dict[FindingCategory, int]
    duration_ms: float = Field(ge=0.0)
    created_at: datetime
    completed_at: datetime | None = None
    findings: list[PersistedFindingItem] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    code_analysis: dict[str, Any] | None = None
    verification_results: dict[str, Any] | None = None
    messages: list[ConversationMessageItem] = Field(default_factory=list)


class HistoryItem(BaseModel):
    """Summary row for one past analysis in history and dashboard lists."""

    analysis_id: str
    filename: str
    title: str = ""
    submission_type: str = "code"
    programming_language: str
    analysis_status: str
    overall_score: float = Field(ge=0.0, le=100.0)
    summary: str
    used_ai: bool
    total_findings: int = Field(ge=0)
    high_critical_count: int = Field(ge=0)
    severity_counts: dict[SeverityLevel, int]
    category_counts: dict[FindingCategory, int]
    duration_ms: float = Field(ge=0.0)
    created_at: datetime


class DashboardSummary(BaseModel):
    """Aggregated statistics and chart series computed across persisted analyses."""

    total_analyses: int = Field(ge=0)
    ai_scans_count: int = Field(default=0, ge=0)
    quick_scans_count: int = Field(default=0, ge=0)
    avg_duration_ms: float = Field(default=0.0, ge=0.0)
    average_score: float = Field(ge=0.0, le=100.0)
    total_findings: int = Field(ge=0)
    bugs_identified: int = Field(ge=0)
    security_findings: int = Field(ge=0)
    high_severity_findings: int = Field(ge=0)
    severity_totals: dict[SeverityLevel, int]
    category_totals: dict[FindingCategory, int]
    score_trend: list[dict[str, Any]] = Field(default_factory=list)


class HistoryResponse(BaseModel):
    """Response payload for GET /api/v1/history."""

    dashboard: DashboardSummary
    items: list[HistoryItem] = Field(default_factory=list)


class SettingsResponse(BaseModel):
    """Safe, non-secret settings view for the Settings UI."""

    app_name: str
    app_version: str
    environment: str
    default_primary_llm: ProviderName
    providers: list[ProviderHealthInfo]
    database_backend: str
    redis_backend: str = "in-memory fallback"
    mlflow_model_name: str
    mlflow_model_version: str
    langsmith_tracing: bool
    redact_source_in_traces: bool


class SettingsUpdateRequest(BaseModel):
    """Mutable runtime preferences and optional user-supplied encrypted API keys."""

    default_primary_llm: Literal["gemini", "openai", "groq"] | None = None
    langsmith_tracing: bool | None = None
    redact_source_in_traces: bool | None = None
    api_keys: dict[ProviderName, str] | None = None


class AnalysisRenameRequest(BaseModel):
    """Request body for PATCH /api/v1/analysis/{analysis_id}."""

    title: str = Field(min_length=1, max_length=255)


class FollowUpChatRequest(BaseModel):
    """Request body for POST /api/v1/analysis/{analysis_id}/chat."""

    question: str = Field(min_length=1, max_length=4000)


class FollowUpChatResponse(BaseModel):
    """Persisted user + assistant messages from a follow-up Q&A turn."""

    analysis_id: str
    user_message: ConversationMessageItem
    assistant_message: ConversationMessageItem
    provider: str
    model: str
    used_fallback: bool = False
