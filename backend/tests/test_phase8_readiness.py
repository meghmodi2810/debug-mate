"""Phase 8 readiness tests: DB isolation, cloud Postgres URI handling, migrations & Docker/CI."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from app.core.config import get_settings
from app.database.session import normalize_database_url
from sqlalchemy import create_engine, inspect

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_conftest_isolates_tests_to_temporary_database() -> None:
    """Tests must never read/write the workspace's debug_mate.db or cloud DB by default."""
    cfg = get_settings()
    assert cfg.database_url.startswith("sqlite:///")
    assert "pytest_isolated.db" in cfg.database_url


def test_normalize_database_url_converts_cloud_postgres_prefixes() -> None:
    assert (
        normalize_database_url("postgres://user:pass@ep-cloud.neon.tech:5432/neondb?sslmode=require")
        == "postgresql+psycopg://user:pass@ep-cloud.neon.tech:5432/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("postgresql://user:pass@db.supabase.co:5432/postgres")
        == "postgresql+psycopg://user:pass@db.supabase.co:5432/postgres"
    )
    assert (
        normalize_database_url("postgresql+psycopg://localhost:5432/debug_mate")
        == "postgresql+psycopg://localhost:5432/debug_mate"
    )


def test_alembic_migrations_apply_cleanly_from_empty_db(
    tmp_path: Path, monkeypatch
) -> None:
    """Applying Alembic 0001 + 0002 upgrades produces all tables and conversation columns."""
    mig_db = (tmp_path / "alembic_check.db").resolve().as_posix()
    mig_url = f"sqlite:///{mig_db}"
    monkeypatch.setenv("DATABASE_URL", mig_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(mig_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {
        "users",
        "projects",
        "analyses",
        "findings",
        "analysis_reports",
        "conversation_messages",
        "model_configurations",
    }.issubset(tables)

    analysis_cols = {col["name"] for col in inspector.get_columns("analyses")}
    assert {"title", "submission_type", "input_preview"}.issubset(analysis_cols)
    engine.dispose()


def test_docker_and_ci_artifacts_follow_security_standards() -> None:
    """Verify non-root Dockerfile, docker-compose, .dockerignore, and GitHub Actions workflow."""
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER appuser" in dockerfile
    assert "HEALTHCHECK" in dockerfile

    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in dockerignore
    assert "*.db" in dockerignore
    assert "credentials/" in dockerignore

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "credentials/" in gitignore
    assert "*accessKeys*.csv" in gitignore

    compose = (REPO_ROOT / "deployment" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "pg_isready" in compose
    assert "backend/Dockerfile" in compose

    ci_gh = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ruff check backend" in ci_gh
    assert "mypy backend/app" in ci_gh
