"""Pydantic schemas for RAG document ingestion and grounded citation retrieval."""

from pydantic import BaseModel, Field


class DocumentMetadata(BaseModel):
    """Source attribution metadata stored alongside every embedded documentation chunk."""

    doc_id: str
    source: str
    title: str
    section: str
    url: str
    topic: str = "general"


class RetrievedPassage(BaseModel):
    """A single documentation chunk retrieved from the vector store with grounded citation."""

    content: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    metadata: DocumentMetadata
    citation: str


class IngestionSummary(BaseModel):
    """Result summary returned after ingesting documentation into the vector store."""

    documents_loaded: int = Field(ge=0)
    chunks_created: int = Field(ge=0)
    vector_store_backend: str
    collection_name: str
    persist_dir: str


class RAGSearchResponse(BaseModel):
    """Structured retrieval result for debugging and agent context injection."""

    query: str
    passages: list[RetrievedPassage] = Field(default_factory=list)
    formatted_context: str = ""
