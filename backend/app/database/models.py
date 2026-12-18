"""SQLAlchemy ORM models matching Debug Mate's PostgreSQL schema."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    """Registered platform user."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    projects: Mapped[list["Project"]] = relationship(back_populates="user")
    analyses: Mapped[list["AnalysisRecord"]] = relationship(back_populates="user")


class Project(Base):
    """Code project or repository linked to a user."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_name: Mapped[str] = mapped_column(String(160))
    repository_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped[User | None] = relationship(back_populates="projects")
    analyses: Mapped[list["AnalysisRecord"]] = relationship(back_populates="project")


class AnalysisRecord(Base):
    """Persisted code-review analysis summary and counts."""

    __tablename__ = "analyses"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    submission_type: Mapped[str] = mapped_column(String(32), default="code")
    input_preview: Mapped[str] = mapped_column(Text, default="")
    programming_language: Mapped[str] = mapped_column(String(40), default="python")
    analysis_status: Mapped[str] = mapped_column(String(40), index=True)
    overall_score: Mapped[float] = mapped_column(Float, default=100.0)
    summary: Mapped[str] = mapped_column(Text, default="")
    used_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    total_findings: Mapped[int] = mapped_column(Integer, default=0)
    critical_count: Mapped[int] = mapped_column(Integer, default=0)
    high_count: Mapped[int] = mapped_column(Integer, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, default=0)
    low_count: Mapped[int] = mapped_column(Integer, default=0)
    bug_count: Mapped[int] = mapped_column(Integer, default=0)
    security_count: Mapped[int] = mapped_column(Integer, default=0)
    performance_count: Mapped[int] = mapped_column(Integer, default=0)
    maintainability_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User | None] = relationship(back_populates="analyses")
    project: Mapped[Project | None] = relationship(back_populates="analyses")
    findings: Mapped[list["FindingRecord"]] = relationship(
        back_populates="analysis", cascade="all, delete-orphan"
    )
    report: Mapped["AnalysisReportRecord | None"] = relationship(
        back_populates="analysis", cascade="all, delete-orphan", uselist=False
    )
    messages: Mapped[list["ConversationMessageRecord"]] = relationship(
        back_populates="analysis",
        cascade="all, delete-orphan",
        order_by="ConversationMessageRecord.created_at",
    )


class FindingRecord(Base):
    """Individual normalized or AI-verified finding linked to an analysis."""

    __tablename__ = "findings"

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    analysis_id: Mapped[str] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), index=True
    )
    agent_type: Mapped[str] = mapped_column(String(40), index=True)
    finding_category: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(20), index=True)
    file_path: Mapped[str] = mapped_column(String(255))
    line_number: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    recommendation: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    confirmed_by_tool: Mapped[bool] = mapped_column(Boolean, default=False)
    tool_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    citation_urls_json: Mapped[str] = mapped_column(Text, default="[]")
    ml_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ml_severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ml_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    analysis: Mapped[AnalysisRecord] = relationship(back_populates="findings")


class AnalysisReportRecord(Base):
    """Serialized JSON report snapshot and optional exported file reference."""

    __tablename__ = "analysis_reports"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    analysis_id: Mapped[str] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), unique=True, index=True
    )
    report_content: Mapped[str] = mapped_column(Text)
    report_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    analysis: Mapped[AnalysisRecord] = relationship(back_populates="report")


class ConversationMessageRecord(Base):
    """Persisted ChatGPT-style conversation message tied to an analysis session."""

    __tablename__ = "conversation_messages"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    analysis_id: Mapped[str] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(24))  # user | assistant
    message_kind: Mapped[str] = mapped_column(String(32), default="chat")
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )

    analysis: Mapped[AnalysisRecord] = relationship(back_populates="messages")


class ModelConfiguration(Base):
    """Stored provider and model configuration preferences."""

    __tablename__ = "model_configurations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    provider: Mapped[str] = mapped_column(String(40), unique=True)
    model_name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
