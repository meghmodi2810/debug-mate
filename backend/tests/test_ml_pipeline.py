"""Unit and integration tests for Phase 6 ML classifier, MLflow registry, and Supervisor."""

from pathlib import Path

import pandas as pd
import pytest
from app.agents.supervisor import ReviewSupervisorAgent
from app.core.config import Settings
from app.ml.dataset_builder import write_dataset_files
from app.ml.model_registry import ModelNotRegisteredError
from app.ml.predict import (
    FindingClassifierPredictor,
    clear_predictor_cache,
    predict_findings_safe,
)
from app.ml.train import train_and_register_finding_classifier
from app.schemas.agents import AgentFinding
from app.schemas.ml import FindingFeatureInput


def test_dataset_builder_creates_400_balanced_examples(tmp_path: Path) -> None:
    csv_path = write_dataset_files(tmp_path)
    assert csv_path.exists()
    assert (tmp_path / "README.md").exists()

    df = pd.read_csv(csv_path)
    assert len(df) == 400
    assert df["category"].value_counts().to_dict() == {
        "bug": 100,
        "security": 100,
        "performance": 100,
        "maintainability": 100,
    }
    assert df["severity"].value_counts().to_dict() == {
        "low": 100,
        "medium": 100,
        "high": 100,
        "critical": 100,
    }


def test_train_compare_register_and_load_versioned_classifier(tmp_path: Path) -> None:
    clear_predictor_cache()
    dataset_csv = write_dataset_files(tmp_path / "dataset")
    tracking_dir = str(tmp_path / "mlruns")

    summary = train_and_register_finding_classifier(
        dataset_path=dataset_csv,
        tracking_uri=tracking_dir,
        experiment_name="test-finding-classifier",
        registered_model_name="test-classifier-model",
    )

    assert summary.total_examples == 400
    assert summary.train_size == 280
    assert summary.val_size == 60
    assert summary.test_size == 60
    assert summary.selected_model_type in {"logistic_regression", "random_forest"}
    assert summary.registered_model_name == "test-classifier-model"
    assert summary.registered_model_version == "1"
    assert summary.val_combined_f1 >= 0.90
    assert summary.test_category_f1 >= 0.90
    assert summary.test_severity_f1 >= 0.90

    # Verify loading by explicit registered model version works.
    predictor = FindingClassifierPredictor(
        model_name="test-classifier-model",
        model_version="1",
        tracking_uri=tracking_dir,
    )
    preds = predictor.predict_batch(
        [
            FindingFeatureInput(
                tool="bandit",
                rule_id="B608",
                title="SQL injection via formatted query",
                description="User-supplied input interpolated into SQL f-string.",
                code_snippet='cursor.execute(f"SELECT * FROM users WHERE id = {uid}")',
                confirmed_by_tool=True,
            ),
            FindingFeatureInput(
                tool="radon",
                rule_id="CC-F",
                title="Extreme cyclomatic complexity in router",
                description="Function exceeds 30 branch paths making testing difficult.",
                code_snippet="def route_all(a, b, c, d):",
                confirmed_by_tool=True,
            ),
        ]
    )
    assert len(preds) == 2
    assert preds[0].predicted_category == "security"
    assert preds[0].predicted_severity == "critical"
    assert preds[0].model_version == "1"
    assert preds[1].predicted_category == "maintainability"

    # Unregistered version must raise ModelNotRegisteredError explicitly.
    missing_predictor = FindingClassifierPredictor(
        model_name="test-classifier-model",
        model_version="999",
        tracking_uri=tracking_dir,
    )
    with pytest.raises(ModelNotRegisteredError):
        missing_predictor.predict_batch(
            [
                FindingFeatureInput(
                    title="Missing version check",
                    description="Should fail cleanly.",
                )
            ]
        )
    clear_predictor_cache()


async def test_supervisor_integrates_versioned_ml_predictions(tmp_path: Path) -> None:
    clear_predictor_cache()
    dataset_csv = write_dataset_files(tmp_path / "dataset")
    tracking_dir = str(tmp_path / "mlruns")

    summary = train_and_register_finding_classifier(
        dataset_path=dataset_csv,
        tracking_uri=tracking_dir,
        experiment_name="test-supervisor-ml",
        registered_model_name="supervisor-classifier",
    )

    settings = Settings(
        _env_file=None,
        google_api_key="",
        groq_api_key="",
        openai_api_key="",
        mlflow_tracking_uri=tracking_dir,
        mlflow_model_name="supervisor-classifier",
        mlflow_model_version=summary.registered_model_version,
    )
    supervisor = ReviewSupervisorAgent(settings=settings)

    sec_finding = AgentFinding(
        finding_id="tool-sec-1",
        agent_type="security_agent",
        category="security",
        severity="critical",
        file_path="app.py",
        line_number=1,
        title="SQL injection via formatted query string",
        description="User input interpolated into SQL query with f-string.",
        recommendation="Use parameterized SQL bindings.",
        confirmed_by_tool=True,
        tool_reference="bandit:B608",
    )
    _, report, _ = await supervisor.review(
        analysis_id="sup-ml-1",
        filename="app.py",
        code='cursor.execute(f"SELECT * FROM users WHERE name = \'{name}\'")\n',
        code_structure=None,
        code_analysis=None,
        static_findings=[],
        bug_findings=[],
        security_findings=[sec_finding],
        optimization_findings=[],
        rag_citations=[],
        retry_count=0,
        max_retries=1,
        errors=[],
        use_llm=False,
    )

    assert len(report.findings) == 1
    ml_pred = report.findings[0].ml_prediction
    assert ml_pred is not None
    assert ml_pred.predicted_category == "security"
    assert ml_pred.model_name == "supervisor-classifier"
    assert ml_pred.model_version == "1"

    # Graceful None fallback when pointing to unregistered URI.
    unreg_settings = Settings(_env_file=None, mlflow_tracking_uri=str(tmp_path / "empty_mlruns"))
    clear_predictor_cache()
    fallback = predict_findings_safe(
        [FindingFeatureInput(title="Sample", description="No model here.")],
        settings=unreg_settings,
    )
    assert fallback == [None]
    clear_predictor_cache()
