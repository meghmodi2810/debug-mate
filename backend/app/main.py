"""FastAPI application entry point for Debug Mate."""

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes.analyze import router as analyze_router
from app.api.routes.auth import router as auth_router
from app.api.routes.health import router as health_router
from app.api.routes.history import router as history_router
from app.api.routes.settings import router as settings_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.redis_client import get_redis_store
from app.database.session import init_database

logger = get_logger(__name__)
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def _warmup_runtime_models() -> None:
    """Pre-load RAG embeddings, Chroma knowledge base, and MLflow classifier in background."""
    try:
        from app.ml.predict import FindingClassifierPredictor
        from app.rag.retrieval import DocumentationRetriever

        DocumentationRetriever().ensure_populated()
        try:
            FindingClassifierPredictor()._get_loaded_model()
        except Exception:
            pass
        logger.info("runtime_models_warmed_up")
    except Exception as exc:
        logger.warning("runtime_model_warmup_skipped", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize application state, database tables, and background model warmup."""
    settings = get_settings()
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.app_env == "production",
    )
    _, db_backend = init_database(settings=settings)
    redis_backend = await get_redis_store().init(settings)
    app.state.started_at = time.monotonic()
    app.state.total_requests = 0
    app.state.total_analyses = 0

    warmup_task: asyncio.Task[None] | None = None
    if os.getenv("PYTEST_CURRENT_TEST") is None:
        warmup_task = asyncio.create_task(asyncio.to_thread(_warmup_runtime_models))

    logger.info(
        "application_started",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        database_backend=db_backend,
        redis_backend=redis_backend,
    )
    yield
    await get_redis_store().close()
    if warmup_task is not None and not warmup_task.done():
        warmup_task.cancel()
    logger.info("application_shutdown", app_name=settings.app_name)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Multi-Agent AI Developer Assistant for code review, "
            "bug detection, security auditing, and optimization."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def count_requests(request: Request, call_next):
        if hasattr(request.app.state, "total_requests"):
            request.app.state.total_requests += 1
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.endswith(".html"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        elif path.startswith(("/css/", "/js/")):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", path=str(request.url.path), error=str(exc))
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(analyze_router, prefix="/api/v1")
    app.include_router(history_router, prefix="/api/v1")
    app.include_router(settings_router, prefix="/api/v1")

    if FRONTEND_DIR.exists():
        spa_index = FRONTEND_DIR / "index.html"

        async def _serve_spa() -> FileResponse:
            return FileResponse(
                spa_index,
                headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
            )

        for route_path in (
            "/",
            "/index.html",
            "/dashboard.html",
            "/analyze.html",
            "/results.html",
            "/history.html",
            "/settings.html",
        ):
            app.add_api_route(
                route_path,
                _serve_spa,
                methods=["GET"],
                include_in_schema=False,
            )

        app.mount(
            "/",
            StaticFiles(directory=str(FRONTEND_DIR), html=True),
            name="frontend",
        )

    return app


app = create_app()
