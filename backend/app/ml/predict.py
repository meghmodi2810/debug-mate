"""Versioned inference helper loading the selected MLflow finding classifier."""

import threading
from typing import Any, cast

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.ml.features import build_feature_dataframe
from app.ml.model_registry import ModelNotRegisteredError, load_registered_classifier
from app.schemas.analysis import FindingCategory, SeverityLevel
from app.schemas.ml import FindingFeatureInput, FindingMLPrediction

logger = get_logger(__name__)
_CACHE_LOCK = threading.Lock()
_CACHED_PREDICTOR: tuple[str, str, str, Any] | None = None


def clear_predictor_cache() -> None:
    """Clear the cached MLflow model (useful in tests or after model upgrades)."""
    global _CACHED_PREDICTOR
    with _CACHE_LOCK:
        _CACHED_PREDICTOR = None


class FindingClassifierPredictor:
    """Loads an explicitly selected MLflow model version for supporting predictions."""

    def __init__(
        self,
        *,
        model_name: str | None = None,
        model_version: str | None = None,
        tracking_uri: str | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.model_name = model_name or self.settings.mlflow_model_name
        self.model_version = str(model_version or self.settings.mlflow_model_version)
        self.tracking_uri = tracking_uri or self.settings.mlflow_tracking_uri

    def _get_loaded_model(self) -> Any:
        global _CACHED_PREDICTOR
        cache_key = (self.tracking_uri, self.model_name, self.model_version)
        with _CACHE_LOCK:
            if _CACHED_PREDICTOR is not None and _CACHED_PREDICTOR[:3] == cache_key:
                return _CACHED_PREDICTOR[3]

            loaded, resolved_name, resolved_ver = load_registered_classifier(
                model_name=self.model_name,
                model_version=self.model_version,
                tracking_uri=self.tracking_uri,
                settings=self.settings,
            )
            _CACHED_PREDICTOR = (self.tracking_uri, resolved_name, resolved_ver, loaded)
            return loaded

    def predict_batch(
        self,
        items: list[FindingFeatureInput],
    ) -> list[FindingMLPrediction]:
        """Predict category and severity for a batch of finding feature records."""
        if not items:
            return []

        model = self._get_loaded_model()
        features_df = build_feature_dataframe([item.model_dump() for item in items])
        raw_preds = model.predict(features_df)

        predictions: list[FindingMLPrediction] = []
        for row in raw_preds:
            predictions.append(
                FindingMLPrediction(
                    predicted_category=cast(FindingCategory, row["predicted_category"]),
                    category_confidence=float(row["category_confidence"]),
                    category_probabilities={
                        str(k): float(v) for k, v in row["category_probabilities"].items()
                    },
                    predicted_severity=cast(SeverityLevel, row["predicted_severity"]),
                    severity_confidence=float(row["severity_confidence"]),
                    severity_probabilities={
                        str(k): float(v) for k, v in row["severity_probabilities"].items()
                    },
                    model_name=self.model_name,
                    model_version=self.model_version,
                )
            )
        return predictions


def predict_findings_safe(
    items: list[FindingFeatureInput],
    *,
    settings: Settings | None = None,
) -> list[FindingMLPrediction | None]:
    """Run versioned ML predictions, returning None items if no model version is registered."""
    if not items:
        return []
    try:
        predictor = FindingClassifierPredictor(settings=settings)
        return list(predictor.predict_batch(items))
    except ModelNotRegisteredError as exc:
        logger.info("ml_classifier_not_registered", reason=str(exc))
        return [None] * len(items)
    except Exception as exc:
        logger.warning("ml_classifier_prediction_failed", error=str(exc))
        return [None] * len(items)
