"""Grounded documentation retrieval pipeline for Debug Mate agents."""

import threading
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.rag.ingestion import get_vector_store, ingest_knowledge_base
from app.schemas.rag import DocumentMetadata, RAGSearchResponse, RetrievedPassage

logger = get_logger(__name__)
_POPULATE_LOCK = threading.Lock()


def format_citation(meta: DocumentMetadata) -> str:
    """Format a deterministic, verifiable citation string from stored metadata."""
    return f"[{meta.title} — {meta.section}]({meta.url}) (Source: {meta.source})"


def format_rag_context(passages: list[RetrievedPassage]) -> str:
    """Render retrieved documentation passages into prompt-ready grounded context."""
    if not passages:
        return "No relevant documentation passages retrieved."

    blocks: list[str] = []
    for idx, passage in enumerate(passages, start=1):
        snippet = passage.content.strip()
        if len(snippet) > 450:
            snippet = snippet[:447].rstrip() + "..."
        blocks.append(
            f"[Doc {idx}] {passage.citation}\n"
            f"Relevance: {passage.relevance_score:.2f}\n"
            f"{snippet}"
        )
    return "\n\n---\n\n".join(blocks)


class DocumentationRetriever:
    """Retrieves grounded Python and OWASP documentation passages from ChromaDB."""

    def __init__(
        self,
        *,
        persist_dir: str | None = None,
        collection_name: str | None = None,
        knowledge_dir: Path | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.persist_dir = persist_dir or self.settings.chroma_persist_dir
        self.collection_name = collection_name or self.settings.chroma_collection_name
        self.knowledge_dir = knowledge_dir or Path(self.settings.knowledge_base_dir)
        self._vector_store = get_vector_store(
            persist_dir=self.persist_dir,
            collection_name=self.collection_name,
            settings=self.settings,
        )

    def ensure_populated(self) -> int:
        """Ingest the curated knowledge base automatically if the vector store is empty."""
        with _POPULATE_LOCK:
            count = self._vector_store._collection.count()
            if count == 0 and self.knowledge_dir.exists():
                summary = ingest_knowledge_base(
                    knowledge_dir=self.knowledge_dir,
                    persist_dir=self.persist_dir,
                    collection_name=self.collection_name,
                    settings=self.settings,
                )
                return summary.chunks_created
            return count

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 4,
        topic: str | None = None,
    ) -> list[RetrievedPassage]:
        """Search the vector store and return passages with verifiable citation metadata."""
        if not query or not query.strip():
            return []

        self.ensure_populated()
        filter_dict: dict[str, Any] | None = {"topic": topic} if topic else None
        raw_results = self._vector_store.similarity_search_with_relevance_scores(
            query.strip(),
            k=max(1, top_k),
            filter=filter_dict,
        )

        passages: list[RetrievedPassage] = []
        for doc, raw_score in raw_results:
            score = round(max(0.0, min(1.0, float(raw_score))), 4)
            raw_meta = doc.metadata or {}
            meta = DocumentMetadata(
                doc_id=str(raw_meta.get("doc_id") or "unknown"),
                source=str(raw_meta.get("source") or "Debug Mate Knowledge Base"),
                title=str(raw_meta.get("title") or "Documentation"),
                section=str(raw_meta.get("section") or "General"),
                url=str(raw_meta.get("url") or ""),
                topic=str(raw_meta.get("topic") or "general"),
            )
            passages.append(
                RetrievedPassage(
                    content=doc.page_content,
                    relevance_score=score,
                    metadata=meta,
                    citation=format_citation(meta),
                )
            )

        logger.info(
            "rag_retrieval_completed",
            query_preview=query.strip()[:80],
            topic=topic,
            results_count=len(passages),
        )
        return passages

    def search(
        self,
        query: str,
        *,
        top_k: int = 4,
        topic: str | None = None,
    ) -> RAGSearchResponse:
        """Retrieve passages and also return formatted prompt context."""
        passages = self.retrieve(query, top_k=top_k, topic=topic)
        return RAGSearchResponse(
            query=query,
            passages=passages,
            formatted_context=format_rag_context(passages),
        )
