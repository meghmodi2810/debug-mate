"""Pydantic schemas for code submission, AST parsing, and normalized static analysis."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

SeverityLevel = Literal["low", "medium", "high", "critical"]
FindingCategory = Literal["bug", "security", "performance", "maintainability"]
FindingSource = Literal[
    "ruff",
    "pylint",
    "bandit",
    "radon",
    "pyright",
    "semgrep",
    "ast_parser",
]


class SyntaxIssue(BaseModel):
    """Details of a Python syntax error discovered during AST parsing."""

    message: str
    line_number: int = Field(ge=1)
    offset: int | None = Field(default=None, ge=1)
    text: str | None = None


class ImportInfo(BaseModel):
    """Structured import statement extracted from Python AST."""

    module: str | None = None
    names: list[str] = Field(default_factory=list)
    aliases: dict[str, str] = Field(default_factory=dict)
    is_from_import: bool = False
    lineno: int = Field(ge=1)
    is_stdlib: bool | None = None


class FunctionInfo(BaseModel):
    """Structured function or method definition extracted from Python AST."""

    name: str
    args: list[str] = Field(default_factory=list)
    defaults_count: int = Field(default=0, ge=0)
    decorators: list[str] = Field(default_factory=list)
    return_annotation: str | None = None
    is_async: bool = False
    lineno: int = Field(ge=1)
    end_lineno: int | None = Field(default=None, ge=1)
    has_docstring: bool = False
    cyclomatic_complexity: int | None = Field(default=None, ge=1)
    complexity_rank: str | None = None


class ClassInfo(BaseModel):
    """Structured class definition extracted from Python AST."""

    name: str
    bases: list[str] = Field(default_factory=list)
    decorators: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)
    lineno: int = Field(ge=1)
    end_lineno: int | None = Field(default=None, ge=1)
    has_docstring: bool = False


class ComplexityMetrics(BaseModel):
    """Raw line counts, cyclomatic complexity, and maintainability metrics."""

    loc: int = Field(default=0, ge=0)
    lloc: int = Field(default=0, ge=0)
    sloc: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    multi: int = Field(default=0, ge=0)
    blank: int = Field(default=0, ge=0)
    average_complexity: float = Field(default=0.0, ge=0.0)
    max_complexity: int = Field(default=0, ge=0)
    maintainability_index: float = Field(default=100.0, ge=0.0, le=100.0)
    maintainability_rank: Literal["A", "B", "C"] = "A"


class CodeStructure(BaseModel):
    """Structured AST and metric summary for a submitted Python source file."""

    syntax_valid: bool = True
    syntax_errors: list[SyntaxIssue] = Field(default_factory=list)
    imports: list[ImportInfo] = Field(default_factory=list)
    functions: list[FunctionInfo] = Field(default_factory=list)
    classes: list[ClassInfo] = Field(default_factory=list)
    global_variables: list[str] = Field(default_factory=list)
    external_dependencies: list[str] = Field(default_factory=list)
    metrics: ComplexityMetrics = Field(default_factory=ComplexityMetrics)


class NormalizedFinding(BaseModel):
    """Unified static-analysis or parser finding across all analysis tools."""

    id: str
    tool: FindingSource
    rule_id: str
    category: FindingCategory
    severity: SeverityLevel
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    file_path: str
    line_number: int = Field(ge=1)
    end_line_number: int | None = Field(default=None, ge=1)
    column: int | None = Field(default=None, ge=1)
    end_column: int | None = Field(default=None, ge=1)
    title: str
    description: str
    code_snippet: str | None = None
    recommendation: str
    cwe_id: str | None = None
    confirmed_by_tool: bool = True


class ToolExecutionStatus(BaseModel):
    """Execution status and timing metadata for a single static-analysis tool."""

    tool: str
    status: Literal["completed", "skipped", "failed", "timeout"]
    findings_count: int = Field(default=0, ge=0)
    duration_ms: float = Field(default=0.0, ge=0.0)
    error: str | None = None


class FileAnalysisResult(BaseModel):
    """Static analysis and AST parsing result for a single file."""

    filename: str
    language: Literal["python"] = "python"
    size_bytes: int = Field(ge=0)
    code_structure: CodeStructure
    findings: list[NormalizedFinding] = Field(default_factory=list)
    tool_statuses: list[ToolExecutionStatus] = Field(default_factory=list)
    severity_counts: dict[SeverityLevel, int]
    category_counts: dict[FindingCategory, int]
    file_score: float = Field(ge=0.0, le=100.0)
    duration_ms: float = Field(ge=0.0)


class CodeAnalyzeRequest(BaseModel):
    """Request payload for POST /api/v1/analyze/code."""

    code: str = Field(..., min_length=1, description="Python source code to analyze.")
    filename: str = Field(
        default="submitted_code.py",
        min_length=1,
        max_length=255,
        description="Logical filename for the submitted snippet (must end with .py).",
    )
    language: Literal["python"] = "python"
    include_pyright: bool = Field(
        default=False,
        description="Run optional Pyright type-checking pass if installed.",
    )
    include_semgrep: bool = Field(
        default=False,
        description="Run optional Semgrep security scan if installed.",
    )
    mode: Literal["quick", "ai"] = Field(
        default="quick",
        description="'quick' runs deterministic tools only; 'ai' runs full 5-agent LangGraph.",
    )


class RepoAnalyzeRequest(BaseModel):
    """Request payload for POST /api/v1/analyze/repository."""

    repository_url: str = Field(
        ...,
        min_length=10,
        max_length=512,
        description="Public GitHub repository URL (https://github.com/<owner>/<repo>).",
    )
    mode: Literal["quick", "ai"] = Field(default="ai")
    max_files: int = Field(default=15, ge=1, le=20)


class JobStartResponse(BaseModel):
    """Response returned when launching an asynchronous CI/CD scan job."""

    job_id: str
    status: Literal["running"] = "running"


class AnalysisResponse(BaseModel):
    """Unified response payload returned by code and file analysis endpoints."""

    analysis_id: str
    status: Literal["completed", "completed_with_warnings", "failed"]
    language: Literal["python"] = "python"
    created_at: datetime
    files: list[FileAnalysisResult]
    total_findings: int = Field(ge=0)
    severity_counts: dict[SeverityLevel, int]
    category_counts: dict[FindingCategory, int]
    overall_score: float = Field(ge=0.0, le=100.0)
    scoring_criteria: str
    duration_ms: float = Field(ge=0.0)
