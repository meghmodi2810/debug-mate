"""Safe non-secret settings inspection, custom API key upload, and runtime preferences."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.redis_client import get_redis_store
from app.database.models import ModelConfiguration, User
from app.database.session import get_active_db_backend, get_db
from app.schemas.persistence import SettingsResponse, SettingsUpdateRequest
from app.services.auth_service import (
    build_provider_health_with_sources,
    get_optional_current_user,
    resolve_key_scope_id,
    resolve_scoped_settings,
    save_custom_api_keys,
)

router = APIRouter(prefix="/settings", tags=["Settings"])


async def _build_settings_response(
    request: Request,
    current_user: User | None,
    base_cfg: Settings,
) -> SettingsResponse:
    effective_cfg, sources = await resolve_scoped_settings(request, current_user, base_cfg)
    return SettingsResponse(
        app_name=effective_cfg.app_name,
        app_version=effective_cfg.app_version,
        environment=effective_cfg.app_env,
        default_primary_llm=effective_cfg.default_primary_llm,
        providers=build_provider_health_with_sources(effective_cfg, sources),
        database_backend=get_active_db_backend(),
        redis_backend=get_redis_store().backend_label,
        mlflow_model_name=effective_cfg.mlflow_model_name,
        mlflow_model_version=effective_cfg.mlflow_model_version,
        langsmith_tracing=effective_cfg.langsmith_tracing,
        redact_source_in_traces=effective_cfg.redact_source_in_traces,
    )


@router.get("", response_model=SettingsResponse, summary="Get non-secret application settings")
async def get_app_settings(
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> SettingsResponse:
    """Return provider readiness, key source, and privacy controls (keys never exposed)."""
    return await _build_settings_response(request, current_user, get_settings())


@router.patch("", response_model=SettingsResponse, summary="Update runtime preferences & keys")
async def update_app_settings(
    payload: SettingsUpdateRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> SettingsResponse:
    """Update runtime primary provider, tracing preferences, and user-supplied encrypted keys."""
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

    if payload.api_keys:
        scope_id = resolve_key_scope_id(request, current_user, response=response)
        if scope_id is not None:
            await save_custom_api_keys(scope_id, payload.api_keys, cfg)

    return await _build_settings_response(request, current_user, cfg)
