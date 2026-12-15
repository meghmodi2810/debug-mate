"""Sentence-Transformers embedding model wrapper for RAG ingestion and retrieval."""

from functools import lru_cache

from langchain_huggingface import HuggingFaceEmbeddings

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@lru_cache(maxsize=2)
def get_embeddings_model(model_name: str | None = None) -> HuggingFaceEmbeddings:
    """Return a cached HuggingFace Sentence-Transformer embeddings instance."""
    settings = get_settings()
    resolved_model = model_name or settings.embedding_model_name
    logger.info("loading_embedding_model", model_name=resolved_model)
    return HuggingFaceEmbeddings(
        model_name=resolved_model,
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": True},
    )
