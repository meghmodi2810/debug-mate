"""Pydantic schemas for the Phase 6 Traditional ML finding classifier and MLflow runs."""

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analysis import FindingCategory, SeverityLevel

MLModelType = Literal["logistic_regression", "random_forest"]


class FindingFeatureInput(BaseModel):
    """Structured finding attributes fed into the ML finding classifier."""

    tool: str = "llm_review"
    rule_id: str = "LLM-INFERRED"
    title: str
    description: str
    code_snippet: str = ""
    confirmed_by_tool: bool = False


class FindingMLPrediction(BaseModel):
    """Supporting category and severity predictions from a registered MLflow model version."""

    predicted_category: FindingCategory
    category_confidence: float = Field(ge=0.0, le=1.0)
    category_probabilities: dict[str, float] = Field(default_factory=dict)
    predicted_severity: SeverityLevel
    severity_confidence: float = Field(ge=0.0, le=1.0)
    severity_probabilities: dict[str, float] = Field(default_factory=dict)
    model_name: str
    model_version: str


class TargetEvaluationMetrics(BaseModel):
    """Classification metrics and confusion matrix for one target (category or severity)."""

    model_type: MLModelType
    target: Literal["category", "severity"]
    split: Literal["val", "test"]
    accuracy: float = Field(ge=0.0, le=1.0)
    precision_weighted: float = Field(ge=0.0, le=1.0)
    recall_weighted: float = Field(ge=0.0, le=1.0)
    f1_weighted: float = Field(ge=0.0, le=1.0)
    f1_macro: float = Field(ge=0.0, le=1.0)
    labels: list[str] = Field(default_factory=list)
    confusion_matrix: list[list[int]] = Field(default_factory=list)


class TrainingRunSummary(BaseModel):
    """Summary returned after training, comparing, and registering the ML classifier."""

    experiment_name: str
    dataset_path: str
    dataset_version: str
    total_examples: int = Field(ge=1)
    train_size: int = Field(ge=1)
    val_size: int = Field(ge=1)
    test_size: int = Field(ge=1)
    selected_model_type: MLModelType
    selected_run_id: str
    registered_model_name: str
    registered_model_version: str
    val_combined_f1: float = Field(ge=0.0, le=1.0)
    test_category_f1: float = Field(ge=0.0, le=1.0)
    test_severity_f1: float = Field(ge=0.0, le=1.0)
    metrics: list[TargetEvaluationMetrics] = Field(default_factory=list)
