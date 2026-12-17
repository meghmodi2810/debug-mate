"""Training, model comparison, and MLflow experiment tracking for Phase 6 ML."""

import json
import tempfile
from pathlib import Path

import joblib
import mlflow
import pandas as pd
from sklearn.model_selection import train_test_split

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.ml.dataset_builder import (
    DATASET_FILENAME,
    DATASET_VERSION,
    DEFAULT_DATASET_DIR,
    write_dataset_files,
)
from app.ml.evaluate import evaluate_classifier
from app.ml.features import DualTargetFindingClassifier, build_feature_dataframe
from app.ml.model_registry import configure_mlflow, register_pyfunc_model
from app.schemas.ml import MLModelType, TargetEvaluationMetrics, TrainingRunSummary

logger = get_logger(__name__)


def load_or_create_dataset(dataset_path: Path | None = None) -> Path:
    """Return path to findings_dataset.csv, generating the 400-row dataset if missing."""
    resolved = dataset_path or (DEFAULT_DATASET_DIR / DATASET_FILENAME)
    if not resolved.exists():
        resolved = write_dataset_files(resolved.parent)
    return resolved


def train_and_register_finding_classifier(
    *,
    dataset_path: Path | None = None,
    tracking_uri: str | None = None,
    experiment_name: str | None = None,
    registered_model_name: str | None = None,
    settings: Settings | None = None,
) -> TrainingRunSummary:
    """Train Logistic Regression & Random Forest models, compare on val, and register winner."""
    cfg = settings or get_settings()
    csv_path = load_or_create_dataset(dataset_path)
    df = pd.read_csv(csv_path)

    records = [
        {
            "tool": row["tool"],
            "rule_id": row["rule_id"],
            "title": row["title"],
            "description": row["description"],
            "code_snippet": row.get("code_snippet", ""),
            "confirmed_by_tool": str(row["confirmed_by_tool"]).lower() == "true",
        }
        for _, row in df.iterrows()
    ]
    features_df = build_feature_dataframe(records)
    y_category = df["category"].astype(str)
    y_severity = df["severity"].astype(str)
    stratify_key = y_category + "__" + y_severity

    # Stratified 70% train / 15% validation / 15% test split.
    idx_all = df.index.to_numpy()
    idx_train, idx_temp = train_test_split(
        idx_all,
        test_size=0.30,
        random_state=42,
        stratify=stratify_key,
    )
    idx_val, idx_test = train_test_split(
        idx_temp,
        test_size=0.50,
        random_state=42,
        stratify=stratify_key.iloc[idx_temp],
    )

    x_train, x_val, x_test = (
        features_df.iloc[idx_train],
        features_df.iloc[idx_val],
        features_df.iloc[idx_test],
    )
    yc_train, yc_val, yc_test = (
        y_category.iloc[idx_train],
        y_category.iloc[idx_val],
        y_category.iloc[idx_test],
    )
    ys_train, ys_val, ys_test = (
        y_severity.iloc[idx_train],
        y_severity.iloc[idx_val],
        y_severity.iloc[idx_test],
    )

    _, resolved_exp = configure_mlflow(
        tracking_uri=tracking_uri,
        experiment_name=experiment_name,
        settings=cfg,
    )
    target_model_name = registered_model_name or cfg.mlflow_model_name

    candidates: list[MLModelType] = ["logistic_regression", "random_forest"]
    all_metrics: list[TargetEvaluationMetrics] = []
    trained_bundles: dict[MLModelType, tuple[DualTargetFindingClassifier, float, str]] = {}

    for model_type in candidates:
        c_val = 2.0
        classifier = DualTargetFindingClassifier(model_type=model_type, c_value=c_val)
        classifier.fit(x_train, yc_train, ys_train)

        val_cat_m, val_sev_m = evaluate_classifier(
            classifier, x_val, yc_val, ys_val, split="val"
        )
        combined_val_f1 = round((val_cat_m.f1_weighted + val_sev_m.f1_weighted) / 2.0, 4)
        all_metrics.extend([val_cat_m, val_sev_m])

        with mlflow.start_run(run_name=f"candidate-{model_type}") as run:
            mlflow.log_params(
                {
                    "model_type": model_type,
                    "dataset_version": DATASET_VERSION,
                    "total_examples": len(df),
                    "train_size": len(x_train),
                    "val_size": len(x_val),
                    "test_size": len(x_test),
                    "tfidf_max_features": 3000,
                    "tfidf_ngram_range": "(1, 2)",
                    "c_value": c_val if model_type == "logistic_regression" else "n/a",
                    "n_estimators": 200 if model_type == "random_forest" else "n/a",
                }
            )
            mlflow.log_metrics(
                {
                    "val_category_accuracy": val_cat_m.accuracy,
                    "val_category_precision": val_cat_m.precision_weighted,
                    "val_category_recall": val_cat_m.recall_weighted,
                    "val_category_f1": val_cat_m.f1_weighted,
                    "val_severity_accuracy": val_sev_m.accuracy,
                    "val_severity_precision": val_sev_m.precision_weighted,
                    "val_severity_recall": val_sev_m.recall_weighted,
                    "val_severity_f1": val_sev_m.f1_weighted,
                    "val_combined_f1": combined_val_f1,
                }
            )
            trained_bundles[model_type] = (classifier, combined_val_f1, run.info.run_id)

    # Select best model on validation combined F1 (tie-breaker: logistic_regression baseline).
    best_type: MLModelType = max(
        candidates,
        key=lambda m: (trained_bundles[m][1], 1 if m == "logistic_regression" else 0),
    )
    best_classifier, best_val_f1, _ = trained_bundles[best_type]

    test_cat_m, test_sev_m = evaluate_classifier(
        best_classifier, x_test, yc_test, ys_test, split="test"
    )
    all_metrics.extend([test_cat_m, test_sev_m])

    # Log final test evaluation, artifacts, and register versioned model in MLflow.
    with tempfile.TemporaryDirectory(prefix="debugmate_ml_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        bundle_file = tmp_path / "finding_classifier_bundle.joblib"
        joblib.dump(best_classifier, bundle_file)

        eval_artifact = tmp_path / "evaluation_report.json"
        eval_artifact.write_text(
            json.dumps(
                {
                    "dataset_version": DATASET_VERSION,
                    "selected_model_type": best_type,
                    "val_combined_f1": best_val_f1,
                    "test_category": test_cat_m.model_dump(),
                    "test_severity": test_sev_m.model_dump(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        with mlflow.start_run(run_name=f"selected-{best_type}") as selected_run:
            mlflow.log_params(
                {
                    "selected_model_type": best_type,
                    "dataset_version": DATASET_VERSION,
                    "selection_criterion": "val_combined_f1",
                }
            )
            mlflow.log_metrics(
                {
                    "val_combined_f1": best_val_f1,
                    "test_category_accuracy": test_cat_m.accuracy,
                    "test_category_f1": test_cat_m.f1_weighted,
                    "test_severity_accuracy": test_sev_m.accuracy,
                    "test_severity_f1": test_sev_m.f1_weighted,
                }
            )
            mlflow.log_artifact(str(eval_artifact), artifact_path="evaluation")
            readme_file = csv_path.parent / "README.md"
            if readme_file.exists():
                mlflow.log_artifact(str(readme_file), artifact_path="dataset_card")

            registered_version = register_pyfunc_model(
                artifact_path="finding_classifier",
                bundle_file=bundle_file,
                registered_model_name=target_model_name,
            )
            selected_run_id = selected_run.info.run_id

    logger.info(
        "ml_training_and_registration_completed",
        selected_model_type=best_type,
        registered_model_name=target_model_name,
        registered_model_version=registered_version,
        val_combined_f1=best_val_f1,
        test_category_f1=test_cat_m.f1_weighted,
        test_severity_f1=test_sev_m.f1_weighted,
    )

    return TrainingRunSummary(
        experiment_name=resolved_exp,
        dataset_path=str(csv_path),
        dataset_version=DATASET_VERSION,
        total_examples=len(df),
        train_size=len(x_train),
        val_size=len(x_val),
        test_size=len(x_test),
        selected_model_type=best_type,
        selected_run_id=selected_run_id,
        registered_model_name=target_model_name,
        registered_model_version=registered_version,
        val_combined_f1=best_val_f1,
        test_category_f1=test_cat_m.f1_weighted,
        test_severity_f1=test_sev_m.f1_weighted,
        metrics=all_metrics,
    )


if __name__ == "__main__":
    summary = train_and_register_finding_classifier()
    print(summary.model_dump_json(indent=2))
