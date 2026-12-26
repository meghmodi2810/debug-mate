"""Application configuration loaded from environment variables and `.env`."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central typed configuration for Debug Mate."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Debug Mate"
    app_version: str = "0.1.0"
    app_env: Literal["development", "staging", "production"] = "development"
    debug: bool = True
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000"

    # Security & limits
    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 10080
    max_code_size_bytes: int = 524_288
    max_files_per_request: int = 20

    # LLM providers (never hardcode secrets)
    google_api_key: str = Field(default="")
    openai_api_key: str = Field(default="")
    groq_api_key: str = Field(default="")
    default_primary_llm: Literal["gemini", "openai", "groq"] = "gemini"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    openai_model: str = "gpt-4o"
    openai_fast_model: str = "gpt-4o-mini"
    groq_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-120b"
    llm_request_timeout_seconds: int = 45
    llm_max_retries: int = 2

    # LangSmith
    langsmith_tracing: bool = False
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_api_key: str = Field(default="")
    langsmith_project: str = "debug-mate"
    redact_source_in_traces: bool = True

    # Database & RAG
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/debug_mate"
    redis_url: str = Field(default="")
    redis_cache_ttl_seconds: int = 300
    redis_scan_cache_ttl_seconds: int = 3600
    redis_job_ttl_seconds: int = 3600
    rate_limit_requests_per_minute: int = 30
    vector_store_backend: Literal["chroma", "pgvector"] = "chroma"
    chroma_persist_dir: str = "./chroma_db"
    chroma_collection_name: str = "debug_mate_docs"
    knowledge_base_dir: str = "./data/knowledge_base"
    embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"

    # MLOps
    mlflow_tracking_uri: str = "./mlruns"
    mlflow_experiment_name: str = "debug-mate-finding-classifier"
    mlflow_model_name: str = "finding-classifier"
    mlflow_model_version: str = "1"

    # AWS Cloud Storage (Optional in local dev, enabled in production)
    aws_region: str = "ap-south-1"
    s3_bucket_name: str = Field(default="")

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
