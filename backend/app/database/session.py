"""SQLAlchemy engine, session lifecycle, and dev SQLite fallback when Postgres is absent."""

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.database.base import Base
from app.database.models import ModelConfiguration

logger = get_logger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_active_backend: str = "unknown"


def normalize_database_url(url: str) -> str:
    """Normalize Postgres/SQLite URLs so psycopg v3 is used even if cloud URI omits driver."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def _make_engine(url: str) -> Engine:
    normalized = normalize_database_url(url)
    if normalized.startswith("sqlite"):
        return create_engine(normalized, connect_args={"check_same_thread": False}, future=True)
    return create_engine(
        normalized,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
        future=True,
    )


def init_database(
    *,
    database_url: str | None = None,
    settings: Settings | None = None,
) -> tuple[Engine, str]:
    """Initialize SQLAlchemy engine, test connection, create tables, and seed defaults."""
    global _engine, _session_factory, _active_backend
    cfg = settings or get_settings()
    target_url = normalize_database_url(database_url or cfg.database_url)

    engine = _make_engine(target_url)
    backend_label = "postgresql" if target_url.startswith("postgresql") else "sqlite"

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        if cfg.app_env == "production" or target_url.startswith("sqlite"):
            raise
        fallback_path = Path("./debug_mate.db").resolve().as_posix()
        fallback_url = f"sqlite:///{fallback_path}"
        logger.warning(
            "postgres_unavailable_using_local_sqlite",
            reason=str(exc),
            fallback_db=fallback_path,
        )
        engine.dispose()
        engine = _make_engine(fallback_url)
        backend_label = "sqlite (local fallback)"

    Base.metadata.create_all(bind=engine)
    _ensure_analysis_columns(engine)
    _engine = engine
    _session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    _active_backend = backend_label

    with _session_factory() as db:
        _seed_model_configurations(db, cfg)

    logger.info("database_initialized", backend=backend_label)
    return engine, backend_label


def _ensure_analysis_columns(engine: Engine) -> None:
    """Safely add new conversation metadata columns to existing dev/prod tables."""
    inspector = inspect(engine)
    if "analyses" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("analyses")}
    additions = [
        ("title", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("submission_type", "VARCHAR(32) NOT NULL DEFAULT 'code'"),
        ("input_preview", "TEXT NOT NULL DEFAULT ''"),
    ]
    with engine.begin() as conn:
        for col_name, ddl in additions:
            if col_name not in existing:
                conn.execute(text(f"ALTER TABLE analyses ADD COLUMN {col_name} {ddl}"))


def _seed_model_configurations(db: Session, cfg: Settings) -> None:
    """Ensure default provider configuration rows exist."""
    defaults = [
        ("gemini", cfg.gemini_model, cfg.default_primary_llm == "gemini"),
        ("groq", cfg.groq_model, cfg.default_primary_llm == "groq"),
        ("openai", cfg.openai_model, cfg.default_primary_llm == "openai"),
    ]
    existing = {row.provider: row for row in db.query(ModelConfiguration).all()}
    changed = False
    for provider, model_name, is_active in defaults:
        if provider not in existing:
            db.add(
                ModelConfiguration(
                    provider=provider,
                    model_name=model_name,
                    is_active=is_active,
                )
            )
            changed = True
    if changed:
        db.commit()


def get_active_db_backend() -> str:
    """Return human-readable active database backend label."""
    return _active_backend


def get_session_factory() -> sessionmaker[Session]:
    """Return initialized session factory, initializing lazily if needed."""
    if _session_factory is None:
        init_database()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a scoped database session."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def reset_database_state() -> None:
    """Dispose current engine/session state (used in unit tests)."""
    global _engine, _session_factory, _active_backend
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _active_backend = "unknown"
