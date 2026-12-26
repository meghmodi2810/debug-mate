"""Persisted analysis retrieval, history dashboard, and PDF export endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.analysis.report_generator import generate_pdf_report
from app.core.config import get_settings
from app.core.redis_client import get_redis_store
from app.database.models import AnalysisRecord, User
from app.database.session import get_db
from app.llm.providers import ProviderError, ProviderNotConfiguredError
from app.schemas.persistence import (
    AnalysisDetailResponse,
    AnalysisRenameRequest,
    DashboardSummary,
    FollowUpChatRequest,
    FollowUpChatResponse,
    HistoryResponse,
)
from app.services.auth_service import (
    get_optional_current_user,
    is_guest_browser_request,
    resolve_scoped_settings,
)
from app.services.followup_service import answer_followup_question
from app.services.persistence_service import (
    append_conversation_turn,
    get_analysis_detail,
    list_history_and_dashboard,
    rename_analysis_conversation,
)
from app.services.s3_service import archive_pdf_report_to_s3, fetch_archived_pdf_from_s3

router = APIRouter(tags=["History & Reports"])


def _empty_history_response() -> HistoryResponse:
    return HistoryResponse(
        dashboard=DashboardSummary(
            total_analyses=0,
            ai_scans_count=0,
            quick_scans_count=0,
            avg_duration_ms=0.0,
            average_score=0.0,
            total_findings=0,
            bugs_identified=0,
            security_findings=0,
            high_severity_findings=0,
            severity_totals={"critical": 0, "high": 0, "medium": 0, "low": 0},
            category_totals={"bug": 0, "security": 0, "performance": 0, "maintainability": 0},
            score_trend=[],
        ),
        items=[],
    )


def _get_authorized_record(
    db: Session, analysis_id: str, current_user: User | None
) -> AnalysisRecord:
    record = db.get(AnalysisRecord, analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    if record.user_id is not None and (current_user is None or record.user_id != current_user.id):
        raise HTTPException(
            status_code=403,
            detail="Sign in to access this saved review.",
        )
    return record


@router.get(
    "/history",
    response_model=HistoryResponse,
    summary="Retrieve previous analyses and dashboard summary metrics",
)
async def get_history(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
    limit: int = Query(default=50, ge=1, le=200),
    search: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> HistoryResponse:
    """Return user-scoped dashboard KPI totals and persisted analysis history."""
    if is_guest_browser_request(request, current_user):
        return _empty_history_response()

    user_id = current_user.id if current_user is not None else None
    cache_key = f"dm:cache:history:{user_id or 'anon'}"
    is_default = limit == 50 and not search and not status
    store = get_redis_store()
    if is_default:
        cached = await store.get_json(cache_key)
        if isinstance(cached, dict):
            return HistoryResponse.model_validate(cached)

    result = list_history_and_dashboard(
        db,
        limit=limit,
        search=search,
        status=status,
        user_id=user_id,
    )
    if is_default:
        cfg = get_settings()
        await store.set_json(
            cache_key,
            result.model_dump(mode="json"),
            ttl_seconds=cfg.redis_cache_ttl_seconds,
        )
    return result


@router.get(
    "/analysis/{analysis_id}",
    response_model=AnalysisDetailResponse,
    summary="Retrieve persisted analysis results by ID",
)
async def get_analysis_by_id(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> AnalysisDetailResponse:
    """Fetch a single persisted analysis with detailed findings and citations."""
    record = _get_authorized_record(db, analysis_id, current_user)
    store = get_redis_store()
    cache_key = f"dm:cache:analysis:{analysis_id}"
    cached = await store.get_json(cache_key)
    if isinstance(cached, dict) and (record.user_id is None or current_user is not None):
        return AnalysisDetailResponse.model_validate(cached)

    detail = get_analysis_detail(db, analysis_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    cfg = get_settings()
    await store.set_json(
        cache_key,
        detail.model_dump(mode="json"),
        ttl_seconds=cfg.redis_cache_ttl_seconds,
    )
    return detail


@router.delete(
    "/analysis/{analysis_id}",
    summary="Delete a persisted analysis record by ID",
)
async def delete_analysis_by_id(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> dict[str, bool]:
    """Delete an analysis and its cascade-linked findings and report."""
    record = _get_authorized_record(db, analysis_id, current_user)
    owner_key = f"dm:cache:history:{record.user_id or 'anon'}"
    db.delete(record)
    db.commit()
    await get_redis_store().delete_keys(
        "dm:cache:history",
        owner_key,
        f"dm:cache:analysis:{analysis_id}",
    )
    return {"deleted": True}


@router.post(
    "/reports/export",
    summary="Render a stateless PDF report for unsaved guest sessions",
)
async def export_ephemeral_pdf_report(detail: AnalysisDetailResponse) -> Response:
    """Generate a downloadable PDF directly from an in-session report without persisting."""
    pdf_bytes = generate_pdf_report(detail)
    filename = f"debug-mate-report-{detail.analysis_id[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/reports/{analysis_id}",
    summary="Download a formatted PDF review report",
)
async def download_pdf_report(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> Response:
    """Generate and return a downloadable PDF report for a persisted analysis."""
    record = _get_authorized_record(db, analysis_id, current_user)
    detail = get_analysis_detail(db, analysis_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")

    pdf_bytes: bytes | None = None
    if record.report is not None and record.report.report_file_path:
        pdf_bytes = await fetch_archived_pdf_from_s3(record.report.report_file_path)

    if pdf_bytes is None:
        pdf_bytes = generate_pdf_report(detail)
        s3_uri = await archive_pdf_report_to_s3(analysis_id, pdf_bytes)
        if s3_uri and record.report is not None:
            record.report.report_file_path = s3_uri
            db.commit()

    filename = f"debug-mate-report-{analysis_id[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.patch(
    "/analysis/{analysis_id}",
    response_model=AnalysisDetailResponse,
    summary="Rename a persisted analysis conversation",
)
async def rename_analysis_by_id(
    analysis_id: str,
    payload: AnalysisRenameRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> AnalysisDetailResponse:
    """Update the display title of a stored code review conversation."""
    record = _get_authorized_record(db, analysis_id, current_user)
    updated = rename_analysis_conversation(db, analysis_id, payload.title)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    await get_redis_store().delete_keys(
        "dm:cache:history",
        f"dm:cache:history:{record.user_id or 'anon'}",
        f"dm:cache:analysis:{analysis_id}",
    )
    return updated


@router.post(
    "/analysis/{analysis_id}/chat",
    response_model=FollowUpChatResponse,
    summary="Ask a contextual follow-up question about a completed analysis",
)
async def followup_analysis_chat(
    analysis_id: str,
    payload: FollowUpChatRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> FollowUpChatResponse:
    """Answer a follow-up question grounded in the stored analysis report without re-scanning."""
    _get_authorized_record(db, analysis_id, current_user)
    detail = get_analysis_detail(db, analysis_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")

    effective_settings, _ = await resolve_scoped_settings(request, current_user, get_settings())
    try:
        llm_reply = await answer_followup_question(
            detail,
            payload.question,
            settings_override=effective_settings,
        )
    except ProviderNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "No LLM provider API key is configured. Add your API key in Settings "
                "or configure GOOGLE_API_KEY / GROQ_API_KEY / OPENAI_API_KEY on the server."
            ),
        ) from exc
    except ProviderError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"AI provider is temporarily unavailable: {exc}",
        ) from exc

    saved = append_conversation_turn(
        db,
        analysis_id=analysis_id,
        user_content=payload.question.strip(),
        assistant_content=llm_reply.content,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    await get_redis_store().delete_keys(f"dm:cache:analysis:{analysis_id}")
    user_msg, assistant_msg = saved
    return FollowUpChatResponse(
        analysis_id=analysis_id,
        user_message=user_msg,
        assistant_message=assistant_msg,
        provider=llm_reply.metadata.provider,
        model=llm_reply.metadata.model_name,
        used_fallback=llm_reply.metadata.fallback_used,
    )
