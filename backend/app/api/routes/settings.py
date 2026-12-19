"""Safe non-secret settings inspection and runtime preference endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis_client import get_redis_store
from app.database.models import ModelConfiguration
from app.database.session import get_active_db_backend, get_db
from app.llm.providers import list_provider_health
from app.schemas.persistence import SettingsResponse, SettingsUpdateRequest

router = APIRouter(prefix="/settings", tags=["Settings"])


def _build_settings_response() -> SettingsResponse:
    cfg = get_settings()
    return SettingsResponse(
        app_name=cfg.app_name,
        app_version=cfg.app_version,
        environment=cfg.app_env,
        default_primary_llm=cfg.default_primary_llm,
        providers=list_provider_health(cfg),
        database_backend=get_active_db_backend(),
        redis_backend=get_redis_store().backend_label,
        mlflow_model_name=cfg.mlflow_model_name,
        mlflow_model_version=cfg.mlflow_model_version,
        langsmith_tracing=cfg.langsmith_tracing,
        redact_source_in_traces=cfg.redact_source_in_traces,
    )


@router.get("", response_model=SettingsResponse, summary="Get non-secret application settings")
async def get_app_settings() -> SettingsResponse:
    """Return provider readiness, model settings, and privacy controls (keys never exposed)."""
    return _build_settings_response()


@router.patch("", response_model=SettingsResponse, summary="Update runtime preferences")
async def update_app_settings(
    payload: SettingsUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> SettingsResponse:
    """Update runtime primary provider and tracing/privacy preferences."""
    cfg = get_settings()
    if payload.default_primary_llm is not None:
        cfg.default_primary_llm = payload.default_primary_llm
        rows = db.query(ModelConfiguration).all()
        for row in rows:
            row.is_active = row.provider == payload.default_primary_llm
        db.commit()
    if payload.langsmith_tracing is not None:
        cfg.langsmith_tracing = payload.langsmith_tracing
    if payload.redact_source_in_traces is not None:
        cfg.redact_source_in_traces = payload.redact_source_in_traces

    return _build_settings_response()
