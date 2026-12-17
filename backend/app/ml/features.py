"""Shared feature formatting and dual-target classifier wrapper for Phase 6 ML."""

from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from app.schemas.ml import MLModelType


def build_feature_dataframe(records: list[dict[str, Any]]) -> pd.DataFrame:
    """Convert raw finding feature dicts into a normalized DataFrame for training/inference."""
    rows: list[dict[str, str]] = []
    for rec in records:
        tool = str(rec.get("tool") or "llm_review").strip().lower()
        rule_id = str(rec.get("rule_id") or "LLM-INFERRED").strip()
        title = str(rec.get("title") or "").strip()
        description = str(rec.get("description") or "").strip()
        snippet = str(rec.get("code_snippet") or "").strip()
        confirmed = "true" if bool(rec.get("confirmed_by_tool")) else "false"

        # Combine structured text fields (without leaking target labels).
        combined_text = f"{title} {description} {snippet} rule_{rule_id}".strip()
        rows.append(
            {
                "combined_text": combined_text,
                "tool": tool,
                "confirmed_by_tool": confirmed,
            }
        )
    return pd.DataFrame(rows, columns=["combined_text", "tool", "confirmed_by_tool"])


def _build_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            (
                "text_tfidf",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    max_features=3000,
                    sublinear_tf=True,
                    lowercase=True,
                ),
                "combined_text",
            ),
            (
                "categorical_meta",
                OneHotEncoder(handle_unknown="ignore"),
                ["tool", "confirmed_by_tool"],
            ),
        ],
        remainder="drop",
    )


def _build_estimator(model_type: MLModelType, *, c_value: float = 2.0) -> Any:
    if model_type == "logistic_regression":
        return LogisticRegression(
            C=c_value,
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )
    if model_type == "random_forest":
        return RandomForestClassifier(
            n_estimators=200,
            max_depth=24,
            min_samples_split=2,
            class_weight="balanced",
            random_state=42,
            n_jobs=-1,
        )
    raise ValueError(f"Unsupported ML model type: {model_type}")


class DualTargetFindingClassifier:
    """Pairs two scikit-learn pipelines (category + severity) into one versioned artifact."""

    def __init__(
        self,
        *,
        model_type: MLModelType = "logistic_regression",
        c_value: float = 2.0,
    ) -> None:
        self.model_type = model_type
        self.c_value = c_value
        self.category_pipeline = Pipeline(
            steps=[
                ("features", _build_preprocessor()),
                ("clf", _build_estimator(model_type, c_value=c_value)),
            ]
        )
        self.severity_pipeline = Pipeline(
            steps=[
                ("features", _build_preprocessor()),
                ("clf", _build_estimator(model_type, c_value=c_value)),
            ]
        )

    def fit(
        self,
        features_df: pd.DataFrame,
        y_category: pd.Series,
        y_severity: pd.Series,
    ) -> "DualTargetFindingClassifier":
        """Fit both category and severity pipelines on the training split."""
        self.category_pipeline.fit(features_df, y_category)
        self.severity_pipeline.fit(features_df, y_severity)
        return self

    def predict_batch(self, features_df: pd.DataFrame) -> list[dict[str, Any]]:
        """Predict category & severity with class probabilities for each input row."""
        cat_preds = self.category_pipeline.predict(features_df)
        cat_probs = self.category_pipeline.predict_proba(features_df)
        cat_classes = [str(c) for c in self.category_pipeline.classes_]

        sev_preds = self.severity_pipeline.predict(features_df)
        sev_probs = self.severity_pipeline.predict_proba(features_df)
        sev_classes = [str(s) for s in self.severity_pipeline.classes_]

        results: list[dict[str, Any]] = []
        for idx in range(len(features_df)):
            c_prob_map = {
                cls: round(float(prob), 4)
                for cls, prob in zip(cat_classes, cat_probs[idx], strict=True)
            }
            s_prob_map = {
                cls: round(float(prob), 4)
                for cls, prob in zip(sev_classes, sev_probs[idx], strict=True)
            }
            c_label = str(cat_preds[idx])
            s_label = str(sev_preds[idx])
            results.append(
                {
                    "predicted_category": c_label,
                    "category_confidence": round(float(np.max(cat_probs[idx])), 4),
                    "category_probabilities": c_prob_map,
                    "predicted_severity": s_label,
                    "severity_confidence": round(float(np.max(sev_probs[idx])), 4),
                    "severity_probabilities": s_prob_map,
                }
            )
        return results
