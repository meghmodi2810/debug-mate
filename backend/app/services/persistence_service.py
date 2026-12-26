"""Database persistence and dashboard aggregation helpers for Debug Mate."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy.orm import Session

from app.database.models import (
    AnalysisRecord,
    AnalysisReportRecord,
    ConversationMessageRecord,
    FindingRecord,
)
from app.schemas.agents import FinalReviewReport
from app.schemas.analysis import AnalysisResponse, FindingCategory, SeverityLevel
from app.schemas.ml import FindingFeatureInput
from app.schemas.persistence import (
    AnalysisDetailResponse,
    ConversationMessageItem,
    DashboardSummary,
    HistoryItem,
    HistoryResponse,
    PersistedFindingItem,
)


def _derive_title(explicit_title: str | None, fallback_name: str, submission_type: str) -> str:
    candidate = (explicit_title or "").strip()
    if candidate:
        return candidate[:255]
    clean_name = fallback_name.strip() or "Code Review"
    if submission_type == "repository" and "/" in clean_name:
        return clean_name[:255]
    return clean_name[:255]


def _seed_initial_messages(
    db: Session,
    *,
    analysis_id: str,
    title: str,
    submission_type: str,
    input_preview: str,
    summary_text: str,
    created_at: datetime,
    completed_at: datetime,
) -> None:
    user_label = {
        "repository": f"Review GitHub repository: {title}",
        "zip": f"Review uploaded ZIP archive: {title}",
        "file": f"Review uploaded file(s): {title}",
        "code": f"Review pasted Python code ({title})",
    }.get(submission_type, f"Review {title}")
    if input_preview.strip():
        user_content = f"{user_label}\n\n{input_preview.strip()}"
    else:
        user_content = user_label

    db.add(
        ConversationMessageRecord(
            id=str(uuid.uuid4()),
            analysis_id=analysis_id,
            role="user",
            message_kind="submission",
            content=user_content,
            created_at=created_at,
        )
    )
    db.add(
        ConversationMessageRecord(
            id=str(uuid.uuid4()),
            analysis_id=analysis_id,
            role="assistant",
            message_kind="report",
            content=summary_text,
            created_at=completed_at,
        )
    )


def _record_to_history_item(row: AnalysisRecord) -> HistoryItem:
    return HistoryItem(
        analysis_id=row.id,
        filename=row.filename,
        title=(row.title or row.filename),
        submission_type=(row.submission_type or "code"),
        programming_language=row.programming_language,
        analysis_status=row.analysis_status,
        overall_score=round(float(row.overall_score), 1),
        summary=row.summary,
        used_ai=row.used_ai,
        total_findings=row.total_findings,
        high_critical_count=row.critical_count + row.high_count,
        severity_counts={
            "critical": row.critical_count,
            "high": row.high_count,
            "medium": row.medium_count,
            "low": row.low_count,
        },
        category_counts={
            "bug": row.bug_count,
            "security": row.security_count,
            "performance": row.performance_count,
            "maintainability": row.maintainability_count,
        },
        duration_ms=round(float(row.duration_ms), 2),
        created_at=row.created_at,
    )


def save_static_analysis_to_db(
    db: Session,
    response: AnalysisResponse,
    *,
    ml_predictions_by_key: dict[str, Any] | None = None,
    title: str | None = None,
    submission_type: str = "code",
    input_preview: str = "",
    user_id: str | None = None,
) -> None:
    """Persist a quick static AnalysisResponse (single or multi-file) to the database."""
    now = datetime.now(UTC)
    filenames = ", ".join(f.filename for f in response.files)
    display_name = filenames if len(filenames) <= 240 else f"{response.files[0].filename} (+)"
    resolved_title = _derive_title(title, display_name, submission_type)

    summary_text = (
        f"Quick static check completed across {len(response.files)} file(s). "
        f"Found {response.total_findings} issue(s) with an overall score of "
        f"{response.overall_score}/100."
    )

    record = AnalysisRecord(
        id=response.analysis_id,
        user_id=user_id,
        filename=display_name,
        title=resolved_title,
        submission_type=submission_type,
        input_preview=input_preview[:2000],
        programming_language=response.language,
        analysis_status=response.status,
        overall_score=response.overall_score,
        summary=summary_text,
        used_ai=False,
        total_findings=response.total_findings,
        critical_count=response.severity_counts.get("critical", 0),
        high_count=response.severity_counts.get("high", 0),
        medium_count=response.severity_counts.get("medium", 0),
        low_count=response.severity_counts.get("low", 0),
        bug_count=response.category_counts.get("bug", 0),
        security_count=response.category_counts.get("security", 0),
        performance_count=response.category_counts.get("performance", 0),
        maintainability_count=response.category_counts.get("maintainability", 0),
        duration_ms=response.duration_ms,
        created_at=response.created_at,
        completed_at=now,
    )
    db.add(record)

    ml_map = ml_predictions_by_key or {}
    for file_res in response.files:
        for finding in file_res.findings:
            ml_pred = ml_map.get(finding.id)
            db.add(
                FindingRecord(
                    id=f"{response.analysis_id[:8]}-{finding.id}-{uuid.uuid4().hex[:6]}",
                    analysis_id=response.analysis_id,
                    agent_type=finding.tool,
                    finding_category=finding.category,
                    severity=finding.severity,
                    file_path=finding.file_path,
                    line_number=finding.line_number,
                    title=finding.title[:250],
                    description=finding.description,
                    recommendation=finding.recommendation,
                    confidence=finding.confidence,
                    confirmed_by_tool=finding.confirmed_by_tool,
                    tool_reference=f"{finding.tool}:{finding.rule_id}",
                    citation_urls_json="[]",
                    ml_category=ml_pred.predicted_category if ml_pred else None,
                    ml_severity=ml_pred.predicted_severity if ml_pred else None,
                    ml_confidence=ml_pred.category_confidence if ml_pred else None,
                )
            )

    report_payload = {
        "mode": "quick",
        "citations": [],
        "files": [f.model_dump(mode="json") for f in response.files],
    }
    db.add(
        AnalysisReportRecord(
            analysis_id=response.analysis_id,
            report_content=json.dumps(report_payload),
        )
    )
    _seed_initial_messages(
        db,
        analysis_id=response.analysis_id,
        title=resolved_title,
        submission_type=submission_type,
        input_preview=input_preview,
        summary_text=summary_text,
        created_at=response.created_at,
        completed_at=now,
    )
    db.commit()


def save_ai_report_to_db(
    db: Session,
    report: FinalReviewReport,
    *,
    duration_ms: float,
    created_at: datetime | None = None,
    title: str | None = None,
    submission_type: str = "code",
    input_preview: str = "",
    user_id: str | None = None,
) -> None:
    """Persist a full 5-agent LangGraph FinalReviewReport to the database."""
    now = datetime.now(UTC)
    sev = report.severity_counts
    cat = report.category_counts
    resolved_title = _derive_title(title, report.filename, submission_type)
    created_ts = created_at or now

    record = AnalysisRecord(
        id=report.analysis_id,
        user_id=user_id,
        filename=report.filename[:255],
        title=resolved_title,
        submission_type=submission_type,
        input_preview=input_preview[:2000],
        programming_language=report.programming_language,
        analysis_status=report.execution_status,
        overall_score=report.overall_score,
        summary=report.summary,
        used_ai=True,
        total_findings=len(report.findings),
        critical_count=sev.get("critical", 0),
        high_count=sev.get("high", 0),
        medium_count=sev.get("medium", 0),
        low_count=sev.get("low", 0),
        bug_count=cat.get("bug", 0),
        security_count=cat.get("security", 0),
        performance_count=cat.get("performance", 0),
        maintainability_count=cat.get("maintainability", 0),
        duration_ms=duration_ms,
        created_at=created_at or now,
        completed_at=now,
    )
    db.add(record)

    for finding in report.findings:
        ml_pred = finding.ml_prediction
        db.add(
            FindingRecord(
                id=f"{report.analysis_id[:8]}-{finding.finding_id}-{uuid.uuid4().hex[:6]}",
                analysis_id=report.analysis_id,
                agent_type=finding.agent_type,
                finding_category=finding.category,
                severity=finding.severity,
                file_path=finding.file_path,
                line_number=finding.line_number,
                title=finding.title[:250],
                description=finding.description,
                recommendation=finding.recommendation,
                confidence=finding.confidence,
                confirmed_by_tool=finding.confirmed_by_tool,
                tool_reference=finding.tool_reference,
                citation_urls_json=json.dumps(finding.citation_urls),
                ml_category=ml_pred.predicted_category if ml_pred else None,
                ml_severity=ml_pred.predicted_severity if ml_pred else None,
                ml_confidence=ml_pred.category_confidence if ml_pred else None,
            )
        )

    report_payload = {
        "mode": "ai",
        "citations": report.citations,
        "code_analysis": (
            report.code_analysis.model_dump(mode="json") if report.code_analysis else None
        ),
        "verification_results": (
            report.verification_results.model_dump(mode="json")
            if report.verification_results
            else None
        ),
    }
    db.add(
        AnalysisReportRecord(
            analysis_id=report.analysis_id,
            report_content=json.dumps(report_payload),
        )
    )
    _seed_initial_messages(
        db,
        analysis_id=report.analysis_id,
        title=resolved_title,
        submission_type=submission_type,
        input_preview=input_preview,
        summary_text=report.summary,
        created_at=created_ts,
        completed_at=now,
    )
    db.commit()


def get_analysis_detail(db: Session, analysis_id: str) -> AnalysisDetailResponse | None:
    """Fetch full persisted analysis details and findings by analysis_id."""
    record = db.get(AnalysisRecord, analysis_id)
    if record is None:
        return None

    extra: dict[str, Any] = {}
    if record.report is not None and record.report.report_content:
        try:
            extra = json.loads(record.report.report_content)
        except json.JSONDecodeError:
            extra = {}

    finding_rows = (
        db.query(FindingRecord)
        .filter(FindingRecord.analysis_id == analysis_id)
        .order_by(FindingRecord.line_number.asc())
        .all()
    )
    findings: list[PersistedFindingItem] = []
    for row in finding_rows:
        try:
            urls = json.loads(row.citation_urls_json or "[]")
        except json.JSONDecodeError:
            urls = []
        findings.append(
            PersistedFindingItem(
                id=row.id,
                agent_type=row.agent_type,
                finding_category=cast(FindingCategory, row.finding_category),
                severity=cast(SeverityLevel, row.severity),
                file_path=row.file_path,
                line_number=row.line_number,
                title=row.title,
                description=row.description,
                recommendation=row.recommendation,
                confidence=row.confidence,
                confirmed_by_tool=row.confirmed_by_tool,
                tool_reference=row.tool_reference,
                citation_urls=[str(u) for u in urls],
                ml_category=row.ml_category,
                ml_severity=row.ml_severity,
                ml_confidence=row.ml_confidence,
            )
        )

    message_rows = (
        db.query(ConversationMessageRecord)
        .filter(ConversationMessageRecord.analysis_id == analysis_id)
        .order_by(ConversationMessageRecord.created_at.asc())
        .all()
    )
    messages = [
        ConversationMessageItem(
            id=m.id,
            role="user" if m.role == "user" else "assistant",
            message_kind=m.message_kind,
            content=m.content,
            created_at=m.created_at,
        )
        for m in message_rows
    ]

    return AnalysisDetailResponse(
        analysis_id=record.id,
        filename=record.filename,
        title=(record.title or record.filename),
        submission_type=(record.submission_type or "code"),
        input_preview=(record.input_preview or ""),
        programming_language=record.programming_language,
        analysis_status=record.analysis_status,
        overall_score=round(float(record.overall_score), 1),
        summary=record.summary,
        used_ai=record.used_ai,
        total_findings=record.total_findings,
        severity_counts={
            "critical": record.critical_count,
            "high": record.high_count,
            "medium": record.medium_count,
            "low": record.low_count,
        },
        category_counts={
            "bug": record.bug_count,
            "security": record.security_count,
            "performance": record.performance_count,
            "maintainability": record.maintainability_count,
        },
        duration_ms=round(float(record.duration_ms), 2),
        created_at=record.created_at,
        completed_at=record.completed_at,
        findings=findings,
        citations=[str(c) for c in extra.get("citations", [])],
        code_analysis=extra.get("code_analysis"),
        verification_results=extra.get("verification_results"),
        messages=messages,
    )


def rename_analysis_conversation(
    db: Session,
    analysis_id: str,
    title: str,
) -> AnalysisDetailResponse | None:
    """Update the human-friendly conversation title for an existing analysis."""
    record = db.get(AnalysisRecord, analysis_id)
    if record is None:
        return None
    cleaned = title.strip()[:255]
    if cleaned:
        record.title = cleaned
        db.commit()
    return get_analysis_detail(db, analysis_id)


def append_conversation_turn(
    db: Session,
    *,
    analysis_id: str,
    user_content: str,
    assistant_content: str,
) -> tuple[ConversationMessageItem, ConversationMessageItem] | None:
    """Persist a user follow-up question and the assistant's grounded reply."""
    record = db.get(AnalysisRecord, analysis_id)
    if record is None:
        return None
    now_user = datetime.now(UTC)
    now_assistant = datetime.now(UTC)
    user_row = ConversationMessageRecord(
        id=str(uuid.uuid4()),
        analysis_id=analysis_id,
        role="user",
        message_kind="chat",
        content=user_content,
        created_at=now_user,
    )
    assistant_row = ConversationMessageRecord(
        id=str(uuid.uuid4()),
        analysis_id=analysis_id,
        role="assistant",
        message_kind="chat",
        content=assistant_content,
        created_at=now_assistant,
    )
    db.add(user_row)
    db.add(assistant_row)
    db.commit()
    return (
        ConversationMessageItem(
            id=user_row.id,
            role="user",
            message_kind="chat",
            content=user_row.content,
            created_at=user_row.created_at,
        ),
        ConversationMessageItem(
            id=assistant_row.id,
            role="assistant",
            message_kind="chat",
            content=assistant_row.content,
            created_at=assistant_row.created_at,
        ),
    )


def list_history_and_dashboard(
    db: Session,
    *,
    limit: int = 50,
    search: str | None = None,
    status: str | None = None,
    user_id: str | None = None,
) -> HistoryResponse:
    """Return dashboard KPI totals, chart series, and user-scoped analysis history."""
    query = db.query(AnalysisRecord)
    if user_id is not None:
        query = query.filter(AnalysisRecord.user_id == user_id)
    else:
        query = query.filter(AnalysisRecord.user_id.is_(None))
    all_rows = query.order_by(AnalysisRecord.created_at.desc()).all()

    total_analyses = len(all_rows)
    ai_scans_count = sum(1 for r in all_rows if r.used_ai)
    quick_scans_count = total_analyses - ai_scans_count
    avg_duration_ms = (
        round(sum(float(r.duration_ms) for r in all_rows) / total_analyses, 1)
        if total_analyses
        else 0.0
    )
    avg_score = (
        round(sum(float(r.overall_score) for r in all_rows) / total_analyses, 1)
        if total_analyses
        else 0.0
    )
    sev_totals: dict[SeverityLevel, int] = {
        "critical": sum(r.critical_count for r in all_rows),
        "high": sum(r.high_count for r in all_rows),
        "medium": sum(r.medium_count for r in all_rows),
        "low": sum(r.low_count for r in all_rows),
    }
    cat_totals: dict[FindingCategory, int] = {
        "bug": sum(r.bug_count for r in all_rows),
        "security": sum(r.security_count for r in all_rows),
        "performance": sum(r.performance_count for r in all_rows),
        "maintainability": sum(r.maintainability_count for r in all_rows),
    }

    recent_for_trend = list(reversed(all_rows[:12]))
    score_trend = [
        {
            "label": r.filename[:18],
            "score": round(float(r.overall_score), 1),
            "findings": r.total_findings,
        }
        for r in recent_for_trend
    ]

    dashboard = DashboardSummary(
        total_analyses=total_analyses,
        ai_scans_count=ai_scans_count,
        quick_scans_count=quick_scans_count,
        avg_duration_ms=avg_duration_ms,
        average_score=avg_score,
        total_findings=sum(r.total_findings for r in all_rows),
        bugs_identified=cat_totals["bug"],
        security_findings=cat_totals["security"],
        high_severity_findings=sev_totals["critical"] + sev_totals["high"],
        severity_totals=sev_totals,
        category_totals=cat_totals,
        score_trend=score_trend,
    )

    filtered = all_rows
    if search and search.strip():
        needle = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if needle in r.filename.lower() or needle in (r.title or "").lower()
        ]
    if status and status.strip():
        target_status = status.strip().lower()
        filtered = [r for r in filtered if r.analysis_status.lower() == target_status]

    items = [_record_to_history_item(r) for r in filtered[: max(1, min(limit, 200))]]
    return HistoryResponse(dashboard=dashboard, items=items)


def build_feature_inputs_for_response(response: AnalysisResponse) -> dict[str, FindingFeatureInput]:
    """Build ML feature inputs keyed by NormalizedFinding.id for quick static scans."""
    out: dict[str, FindingFeatureInput] = {}
    for file_res in response.files:
        for finding in file_res.findings:
            out[finding.id] = FindingFeatureInput(
                tool=finding.tool,
                rule_id=finding.rule_id,
                title=finding.title,
                description=finding.description,
                code_snippet=finding.code_snippet or "",
                confirmed_by_tool=finding.confirmed_by_tool,
            )
    return out


def build_ephemeral_analysis_detail(
    response: AnalysisResponse,
    *,
    ml_predictions_by_key: dict[str, Any] | None = None,
    title: str | None = None,
    submission_type: str = "code",
    input_preview: str = "",
) -> AnalysisDetailResponse:
    """Build an in-memory AnalysisDetailResponse for unauthenticated Guest sessions."""
    now = datetime.now(UTC)
    filenames = ", ".join(f.filename for f in response.files)
    display_name = filenames if len(filenames) <= 240 else f"{response.files[0].filename} (+)"
    resolved_title = _derive_title(title, display_name, submission_type)
    summary_text = (
        f"Guest quick static check completed across {len(response.files)} file(s). "
        f"Found {response.total_findings} issue(s) with an overall score of "
        f"{response.overall_score}/100. (Guest review — not saved to database.)"
    )
    ml_map = ml_predictions_by_key or {}
    findings: list[PersistedFindingItem] = []
    for file_res in response.files:
        for f in file_res.findings:
            ml_pred = ml_map.get(f.id)
            findings.append(
                PersistedFindingItem(
                    id=f.id,
                    agent_type=f.tool,
                    finding_category=f.category,
                    severity=f.severity,
                    file_path=f.file_path,
                    line_number=f.line_number,
                    title=f.title[:250],
                    description=f.description,
                    recommendation=f.recommendation,
                    confidence=f.confidence,
                    confirmed_by_tool=f.confirmed_by_tool,
                    tool_reference=f"{f.tool}:{f.rule_id}",
                    citation_urls=[],
                    ml_category=ml_pred.predicted_category if ml_pred else None,
                    ml_severity=ml_pred.predicted_severity if ml_pred else None,
                    ml_confidence=ml_pred.category_confidence if ml_pred else None,
                )
            )
    return AnalysisDetailResponse(
        analysis_id=response.analysis_id,
        filename=display_name,
        title=resolved_title,
        submission_type=submission_type,
        input_preview=input_preview[:2000],
        programming_language=response.language,
        analysis_status=response.status,
        overall_score=round(float(response.overall_score), 1),
        summary=summary_text,
        used_ai=False,
        total_findings=response.total_findings,
        severity_counts=response.severity_counts,
        category_counts=response.category_counts,
        duration_ms=round(float(response.duration_ms), 2),
        created_at=response.created_at,
        completed_at=now,
        findings=findings,
        citations=[],
        messages=[],
    )
