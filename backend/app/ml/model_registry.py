"""MLflow experiment setup, model registration, and versioned model loading."""

from pathlib import Path
from typing import Any

import joblib
import mlflow
import mlflow.pyfunc
import pandas as pd
from mlflow.pyfunc import PyFuncModel, PythonModel, PythonModelContext
from mlflow.tracking import MlflowClient

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.ml.features import DualTargetFindingClassifier, build_feature_dataframe

logger = get_logger(__name__)


class ModelNotRegisteredError(RuntimeError):
    """Raised when a requested MLflow model name/version cannot be loaded."""


def normalize_tracking_uri(raw_uri: str) -> tuple[str, str | None]:
    """Convert local directory paths (e.g., './mlruns') into a SQLite URI + artifact root.

    MLflow 3.x deprecates raw filesystem tracking stores in favor of SQL backends such as
    SQLite, which also provides full Model Registry support locally.
    """
    cleaned = raw_uri.strip()
    if "://" in cleaned or cleaned.startswith("databricks"):
        return cleaned, None
    resolved = Path(cleaned).resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    db_path = (resolved / "mlflow.db").as_posix()
    artifact_root = (resolved / "artifacts").resolve()
    artifact_root.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path}", artifact_root.as_uri()


def configure_mlflow(
    *,
    tracking_uri: str | None = None,
    experiment_name: str | None = None,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Configure MLflow tracking URI and active experiment safely."""
    cfg = settings or get_settings()
    resolved_uri, artifact_root = normalize_tracking_uri(tracking_uri or cfg.mlflow_tracking_uri)
    resolved_exp = experiment_name or cfg.mlflow_experiment_name
    mlflow.set_tracking_uri(resolved_uri)

    client = MlflowClient(tracking_uri=resolved_uri)
    existing = client.get_experiment_by_name(resolved_exp)
    if existing is None:
        client.create_experiment(name=resolved_exp, artifact_location=artifact_root)
    mlflow.set_experiment(resolved_exp)
    return resolved_uri, resolved_exp


class FindingClassifierPyfunc(PythonModel):
    """MLflow PyFunc wrapper around DualTargetFindingClassifier."""

    def load_context(self, context: PythonModelContext) -> None:
        self.bundle: DualTargetFindingClassifier = joblib.load(context.artifacts["bundle"])

    def predict(  # type: ignore[override]
        self,
        context: Any,
        model_input: pd.DataFrame,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if {"combined_text", "tool", "confirmed_by_tool"}.issubset(model_input.columns):
            features_df = model_input[["combined_text", "tool", "confirmed_by_tool"]]
        else:
            records = model_input.to_dict(orient="records")
            features_df = build_feature_dataframe(
                [{str(k): v for k, v in row.items()} for row in records]
            )
        return self.bundle.predict_batch(features_df)


def register_pyfunc_model(
    *,
    artifact_path: str,
    bundle_file: Path,
    registered_model_name: str,
) -> str:
    """Log a PyFunc model artifact inside the active MLflow run and register a version."""
    model_info = mlflow.pyfunc.log_model(
        name=artifact_path,
        python_model=FindingClassifierPyfunc(),
        artifacts={"bundle": str(bundle_file)},
        registered_model_name=registered_model_name,
    )

    registered_version = getattr(model_info, "registered_model_version", None)
    if registered_version is not None:
        return str(registered_version)

    client = MlflowClient()
    versions = client.search_model_versions(f"name='{registered_model_name}'")
    if not versions:
        raise ModelNotRegisteredError(
            f"Failed to resolve registered version for '{registered_model_name}'."
        )
    latest = max(versions, key=lambda mv: int(mv.version))
    return str(latest.version)


def load_registered_classifier(
    *,
    model_name: str | None = None,
    model_version: str | None = None,
    tracking_uri: str | None = None,
    settings: Settings | None = None,
) -> tuple[PyFuncModel, str, str]:
    """Load an explicitly configured MLflow registered model version."""
    cfg = settings or get_settings()
    resolved_uri, _ = normalize_tracking_uri(tracking_uri or cfg.mlflow_tracking_uri)
    mlflow.set_tracking_uri(resolved_uri)

    target_name = model_name or cfg.mlflow_model_name
    target_version = str(model_version or cfg.mlflow_model_version)

    client = MlflowClient(tracking_uri=resolved_uri)
    try:
        mv = client.get_model_version(name=target_name, version=target_version)
    except Exception as exc:
        raise ModelNotRegisteredError(
            f"MLflow model '{target_name}' version '{target_version}' is not registered "
            f"at tracking URI '{resolved_uri}'."
        ) from exc

    model_uri = f"models:/{target_name}/{mv.version}"
    loaded = mlflow.pyfunc.load_model(model_uri)
    logger.info(
        "mlflow_model_loaded",
        model_name=target_name,
        model_version=str(mv.version),
    )
    return loaded, target_name, str(mv.version)
