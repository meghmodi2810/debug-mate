"""Integration tests for Phase 3 RAG document ingestion, embeddings, and grounded retrieval."""

from pathlib import Path

from app.rag.ingestion import ingest_knowledge_base, load_knowledge_documents, split_documents
from app.rag.retrieval import DocumentationRetriever

KB_DIR = Path(__file__).resolve().parents[2] / "data" / "knowledge_base"


def test_load_and_split_knowledge_base_preserves_metadata() -> None:
    docs = load_knowledge_documents(KB_DIR)
    assert len(docs) >= 12

    for doc in docs:
        assert doc.metadata["source"]
        assert doc.metadata["title"]
        assert doc.metadata["section"]
        assert doc.metadata["url"].startswith("https://")
        assert doc.metadata["topic"] in {"python_docs", "owasp", "best_practices"}

    chunks = split_documents(docs, chunk_size=500, chunk_overlap=80)
    assert len(chunks) >= len(docs)
    assert all("chunk_id" in chunk.metadata for chunk in chunks)


def test_rag_ingestion_and_grounded_retrieval_pipeline(tmp_path: Path) -> None:
    persist_dir = str(tmp_path / "chroma_test")
    collection = "test_debug_mate_docs"

    summary_first = ingest_knowledge_base(
        knowledge_dir=KB_DIR,
        persist_dir=persist_dir,
        collection_name=collection,
    )
    assert summary_first.documents_loaded >= 12
    assert summary_first.chunks_created >= 12

    # Re-ingesting the same documents should be idempotent (same chunk count in Chroma).
    summary_second = ingest_knowledge_base(
        knowledge_dir=KB_DIR,
        persist_dir=persist_dir,
        collection_name=collection,
    )
    assert summary_second.chunks_created == summary_first.chunks_created

    retriever = DocumentationRetriever(
        persist_dir=persist_dir,
        collection_name=collection,
        knowledge_dir=KB_DIR,
    )
    assert retriever._vector_store._collection.count() == summary_first.chunks_created

    # Security query -> should retrieve OWASP SQL injection guidance with official URL.
    sql_results = retriever.search(
        "SQL injection sqlite f-string parameterized query",
        top_k=3,
        topic="owasp",
    )
    assert len(sql_results.passages) >= 1
    top_sql = sql_results.passages[0]
    assert "SQL Injection" in top_sql.metadata.section
    assert "cheatsheetseries.owasp.org" in top_sql.metadata.url
    assert top_sql.metadata.url in top_sql.citation
    assert "[Doc 1]" in sql_results.formatted_context

    # Python bug query -> should retrieve mutable default argument guidance.
    bug_passages = retriever.retrieve(
        "mutable default argument list shared across function calls",
        top_k=3,
        topic="python_docs",
    )
    assert len(bug_passages) >= 1
    assert any("Mutable Default" in p.metadata.section for p in bug_passages)
    assert all(p.metadata.url.startswith("https://docs.python.org") for p in bug_passages)
