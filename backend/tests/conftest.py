"""Global pytest fixtures ensuring isolated temporary databases and artifact directories."""

from pathlib import Path

import pytest
from app.core.config import get_settings
from app.core.redis_client import get_redis_store
from app.database.session import reset_database_state


@pytest.fixture(autouse=True)
def _isolate_test_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Force every test onto an isolated tmp_path SQLite DB & memory Redis."""
    db_file = (tmp_path / "pytest_isolated.db").resolve().as_posix()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma_test"))
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"file:///{(tmp_path / 'mlruns_test').as_posix()}")

    get_settings.cache_clear()
    reset_database_state()
    get_redis_store().reset_sync()
    yield
    get_redis_store().reset_sync()
    reset_database_state()
    get_settings.cache_clear()
