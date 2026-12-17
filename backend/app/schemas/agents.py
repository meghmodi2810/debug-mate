"""Pydantic input/output contracts for Debug Mate's LangGraph agents and reports."""

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analysis import (
    CodeStructure,
    FindingCategory,
    NormalizedFinding,
    SeverityLevel,
)
from app.schemas.llm import LLMInvocationMetadata
from app.schemas.ml import FindingMLPrediction

AgentName = Literal[
    "code_analyzer",
    "bug_detector",
    "security_agent",
    "optimization_agent",
    "supervisor",
]
FocusArea = Literal["bugs", "security", "optimization"]


class AgentFinding(BaseModel):
    """Structured finding produced or verified by a specialized AI agent."""

    finding_id: str
    agent_type: AgentName
    category: FindingCategory
    severity: SeverityLevel
    file_path: str
    line_number: int = Field(ge=1)
    title: str
    description: str
    recommendation: str
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    confirmed_by_tool: bool = False
    tool_reference: str | None = None
    citation_urls: list[str] = Field(default_factory=list)
    ml_prediction: FindingMLPrediction | None = None


class CodeAnalyzerLLMOutput(BaseModel):
    """Structured LLM synthesis produced by Agent 1 (Code Analyzer)."""

    purpose_summary: str = Field(
        ..., description="Concise 1-3 sentence summary of what the submitted code does."
    )
    architecture_notes: list[str] = Field(
        default_factory=list,
        description="Key structural notes on classes, functions, and control flow.",
    )
    dependency_notes: list[str] = Field(
        default_factory=list,
        description="Observations about standard library and external package usage.",
    )
    maintainability_observations: list[str] = Field(
        default_factory=list,
        description="Readability, modularity, naming, or docstring observations.",
    )
    risk_areas: list[str] = Field(
        default_factory=list,
        description="High-level bug, security, or performance areas for specialist agents.",
    )
    recommended_focus_areas: list[FocusArea] = Field(
        default_factory=list,
        description="Specialist review domains prioritized for downstream agents.",
    )


class CodeAnalyzerOutput(BaseModel):
    """Full typed output contract returned by Agent 1 (Code Analyzer)."""

    filename: str
    programming_language: Literal["python"] = "python"
    purpose_summary: str
    architecture_notes: list[str] = Field(default_factory=list)
    dependency_notes: list[str] = Field(default_factory=list)
    maintainability_observations: list[str] = Field(default_factory=list)
    risk_areas: list[str] = Field(default_factory=list)
    recommended_focus_areas: list[FocusArea] = Field(default_factory=list)
    code_structure: CodeStructure
    static_findings_count: int = Field(default=0, ge=0)
    llm_used: bool = False
    llm_metadata: LLMInvocationMetadata | None = None


class VerificationResult(BaseModel):
    """Verification summary emitted by the Review Supervisor."""

    total_candidates: int = Field(default=0, ge=0)
    verified_count: int = Field(default=0, ge=0)
    rejected_count: int = Field(default=0, ge=0)
    deduplicated_count: int = Field(default=0, ge=0)
    needs_reanalysis: bool = False
    reanalysis_targets: list[FocusArea] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SpecialistFindingItem(BaseModel):
    """Structured finding item returned by specialist LLM calls before normalization."""

    category: FindingCategory
    severity: SeverityLevel
    line_number: int = Field(ge=1)
    title: str
    description: str
    recommendation: str
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    confirmed_by_tool: bool = False
    tool_reference: str | None = None
    citation_urls: list[str] = Field(default_factory=list)
    ml_prediction: FindingMLPrediction | None = None


class SpecialistAgentLLMResponse(BaseModel):
    """Structured output contract for Bug, Security, and Optimization LLM calls."""

    findings: list[SpecialistFindingItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SupervisorReviewLLMOutput(BaseModel):
    """Structured verification output returned by Agent 5 (Review Supervisor)."""

    executive_summary: str
    rejected_finding_ids: list[str] = Field(
        default_factory=list,
        description="IDs of AI-inferred findings rejected for lacking evidence.",
    )
    severity_overrides: dict[str, SeverityLevel] = Field(
        default_factory=dict,
        description="Optional finding_id -> adjusted severity overrides.",
    )
    verification_notes: list[str] = Field(default_factory=list)


def _default_severity_counts() -> dict[SeverityLevel, int]:
    return {"critical": 0, "high": 0, "medium": 0, "low": 0}


def _default_category_counts() -> dict[FindingCategory, int]:
    return {"bug": 0, "security": 0, "performance": 0, "maintainability": 0}


class FinalReviewReport(BaseModel):
    """Unified review report assembled at the end of the LangGraph workflow."""

    analysis_id: str
    filename: str
    programming_language: Literal["python"] = "python"
    execution_status: str
    summary: str
    code_analysis: CodeAnalyzerOutput | None = None
    findings: list[AgentFinding] = Field(default_factory=list)
    static_findings: list[NormalizedFinding] = Field(default_factory=list)
    verification_results: VerificationResult | None = None
    severity_counts: dict[SeverityLevel, int] = Field(default_factory=_default_severity_counts)
    category_counts: dict[FindingCategory, int] = Field(default_factory=_default_category_counts)
    overall_score: float = Field(default=100.0, ge=0.0, le=100.0)
    citations: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
