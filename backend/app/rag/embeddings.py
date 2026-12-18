"""Sentence-Transformers embedding model wrapper with fast local-cache loading."""

import threading
from functools import lru_cache

from langchain_huggingface import HuggingFaceEmbeddings

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)
_EMBED_LOAD_LOCK = threading.Lock()


@lru_cache(maxsize=2)
def get_embeddings_model(model_name: str | None = None) -> HuggingFaceEmbeddings:
    """Return a cached HuggingFace Sentence-Transformer embeddings instance.

    Tries ``local_files_only=True`` first so already-cached models load in <1s without
    blocking on HuggingFace Hub network round-trips; falls back to downloading if uncached.
    """
    settings = get_settings()
    resolved_model = model_name or settings.embedding_model_name
    with _EMBED_LOAD_LOCK:
        logger.info("loading_embedding_model", model_name=resolved_model)
        try:
            return HuggingFaceEmbeddings(
                model_name=resolved_model,
                model_kwargs={"device": "cpu", "local_files_only": True},
                encode_kwargs={"normalize_embeddings": True},
            )
        except Exception:
            logger.info("embedding_model_not_cached_downloading", model_name=resolved_model)
            return HuggingFaceEmbeddings(
                model_name=resolved_model,
                model_kwargs={"device": "cpu"},
                encode_kwargs={"normalize_embeddings": True},
            )
