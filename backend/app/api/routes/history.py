"""Persisted analysis retrieval, history dashboard, and PDF export endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.analysis.report_generator import generate_pdf_report
from app.database.models import AnalysisRecord
from app.database.session import get_db
from app.schemas.persistence import AnalysisDetailResponse, HistoryResponse
from app.services.persistence_service import (
    get_analysis_detail,
    list_history_and_dashboard,
)

router = APIRouter(tags=["History & Reports"])


@router.get(
    "/history",
    response_model=HistoryResponse,
    summary="Retrieve previous analyses and dashboard summary metrics",
)
async def get_history(
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
    search: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> HistoryResponse:
    """Return dashboard KPI totals, chart series, and persisted analysis history."""
    return list_history_and_dashboard(db, limit=limit, search=search, status=status)


@router.get(
    "/analysis/{analysis_id}",
    response_model=AnalysisDetailResponse,
    summary="Retrieve persisted analysis results by ID",
)
async def get_analysis_by_id(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> AnalysisDetailResponse:
    """Fetch a single persisted analysis with detailed findings and citations."""
    detail = get_analysis_detail(db, analysis_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    return detail


@router.delete(
    "/analysis/{analysis_id}",
    summary="Delete a persisted analysis record by ID",
)
async def delete_analysis_by_id(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, bool]:
    """Delete an analysis and its cascade-linked findings and report."""
    record = db.get(AnalysisRecord, analysis_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")
    db.delete(record)
    db.commit()
    return {"deleted": True}


@router.get(
    "/reports/{analysis_id}",
    summary="Download a formatted PDF review report",
)
async def download_pdf_report(
    analysis_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Generate and return a downloadable PDF report for a persisted analysis."""
    detail = get_analysis_detail(db, analysis_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Analysis '{analysis_id}' not found.")

    pdf_bytes = generate_pdf_report(detail)
    filename = f"debug-mate-report-{analysis_id[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
