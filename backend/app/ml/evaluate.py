"""Evaluation metrics and confusion-matrix helpers for the Phase 6 ML classifier."""

from typing import Literal

import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

from app.ml.features import DualTargetFindingClassifier
from app.schemas.ml import MLModelType, TargetEvaluationMetrics

CATEGORY_LABELS = ["bug", "security", "performance", "maintainability"]
SEVERITY_LABELS = ["low", "medium", "high", "critical"]


def evaluate_target(
    y_true: list[str],
    y_pred: list[str],
    *,
    model_type: MLModelType,
    target: Literal["category", "severity"],
    split: Literal["val", "test"],
    labels: list[str],
) -> TargetEvaluationMetrics:
    """Compute accuracy, precision, recall, F1, and confusion matrix for one target."""
    acc = round(float(accuracy_score(y_true, y_pred)), 4)
    prec = round(
        float(precision_score(y_true, y_pred, labels=labels, average="weighted", zero_division=0)),
        4,
    )
    rec = round(
        float(recall_score(y_true, y_pred, labels=labels, average="weighted", zero_division=0)),
        4,
    )
    f1_w = round(
        float(f1_score(y_true, y_pred, labels=labels, average="weighted", zero_division=0)),
        4,
    )
    f1_m = round(
        float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)),
        4,
    )
    cm = confusion_matrix(y_true, y_pred, labels=labels).tolist()

    return TargetEvaluationMetrics(
        model_type=model_type,
        target=target,
        split=split,
        accuracy=acc,
        precision_weighted=prec,
        recall_weighted=rec,
        f1_weighted=f1_w,
        f1_macro=f1_m,
        labels=labels,
        confusion_matrix=cm,
    )


def evaluate_classifier(
    classifier: DualTargetFindingClassifier,
    features_df: pd.DataFrame,
    y_category: pd.Series,
    y_severity: pd.Series,
    *,
    split: Literal["val", "test"],
) -> tuple[TargetEvaluationMetrics, TargetEvaluationMetrics]:
    """Evaluate both category and severity predictions on a validation or test split."""
    preds = classifier.predict_batch(features_df)
    pred_cat = [row["predicted_category"] for row in preds]
    pred_sev = [row["predicted_severity"] for row in preds]

    cat_metrics = evaluate_target(
        [str(v) for v in y_category.tolist()],
        pred_cat,
        model_type=classifier.model_type,
        target="category",
        split=split,
        labels=CATEGORY_LABELS,
    )
    sev_metrics = evaluate_target(
        [str(v) for v in y_severity.tolist()],
        pred_sev,
        model_type=classifier.model_type,
        target="severity",
        split=split,
        labels=SEVERITY_LABELS,
    )
    return cat_metrics, sev_metrics
