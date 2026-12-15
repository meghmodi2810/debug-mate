"""Documentation loader, chunker, and ChromaDB vector-store ingestion pipeline."""

import hashlib
import re
from pathlib import Path

from bs4 import BeautifulSoup
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.rag.embeddings import get_embeddings_model
from app.schemas.rag import IngestionSummary

logger = get_logger(__name__)

SUPPORTED_DOC_EXTENSIONS = {".md", ".txt", ".html", ".htm", ".pdf"}
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    """Extract simple key: value YAML frontmatter from Markdown text."""
    match = FRONTMATTER_RE.match(raw_text.replace("\r\n", "\n"))
    if not match:
        return {}, raw_text

    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip().lower()] = value.strip()
    return meta, match.group(2)


def _parse_markdown_sections(file_path: Path, raw_text: str) -> list[Document]:
    """Split a curated Markdown file by `## Section` headers preserving metadata & URL."""
    meta, body = _parse_frontmatter(raw_text)
    base_title = meta.get("title") or file_path.stem.replace("_", " ").title()
    base_source = meta.get("source") or "Debug Mate Knowledge Base"
    base_url = meta.get("url") or f"file://{file_path.name}"
    topic = meta.get("topic") or "general"

    sections = re.split(r"(?m)^##\s+", body.strip())
    documents: list[Document] = []

    for idx, block in enumerate(sections):
        cleaned = block.strip()
        if not cleaned:
            continue

        lines = cleaned.splitlines()
        section_name = (
            lines[0].strip()
            if idx > 0 or not body.lstrip().startswith("##")
            else "Overview"
        )
        if body.lstrip().startswith("##") and idx == 0:
            section_name = lines[0].strip()
        content_lines = lines[1:] if len(lines) > 1 else lines

        section_url = base_url
        filtered_lines: list[str] = []
        for line in content_lines:
            if line.strip().startswith("URL:"):
                candidate = line.split("URL:", 1)[1].strip()
                if candidate:
                    section_url = candidate
            else:
                filtered_lines.append(line)

        section_text = "\n".join(filtered_lines).strip()
        if not section_text:
            continue

        doc_id = hashlib.sha1(
            f"{file_path.name}:{section_name}:{section_url}".encode()
        ).hexdigest()[:12]

        documents.append(
            Document(
                page_content=f"{base_title} - {section_name}\n\n{section_text}",
                metadata={
                    "doc_id": doc_id,
                    "source": base_source,
                    "title": base_title,
                    "section": section_name,
                    "url": section_url,
                    "topic": topic,
                },
            )
        )

    return documents


def _load_single_file(file_path: Path) -> list[Document]:
    """Load one supported documentation file (.md, .txt, .html, .pdf) into Documents."""
    ext = file_path.suffix.lower()
    if ext == ".md":
        return _parse_markdown_sections(file_path, file_path.read_text(encoding="utf-8"))

    if ext in {".html", ".htm"}:
        soup = BeautifulSoup(file_path.read_text(encoding="utf-8"), "html.parser")
        title = (soup.title.string or file_path.stem).strip() if soup.title else file_path.stem
        text = soup.get_text(separator="\n", strip=True)
        doc_id = hashlib.sha1(file_path.name.encode()).hexdigest()[:12]
        return [
            Document(
                page_content=text,
                metadata={
                    "doc_id": doc_id,
                    "source": title,
                    "title": title,
                    "section": "Document",
                    "url": f"file://{file_path.name}",
                    "topic": "general",
                },
            )
        ]

    if ext == ".pdf":
        reader = PdfReader(str(file_path))
        docs: list[Document] = []
        for page_idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            doc_id = hashlib.sha1(f"{file_path.name}:p{page_idx}".encode()).hexdigest()[:12]
            docs.append(
                Document(
                    page_content=text,
                    metadata={
                        "doc_id": doc_id,
                        "source": file_path.stem,
                        "title": file_path.stem,
                        "section": f"Page {page_idx}",
                        "url": f"file://{file_path.name}#page={page_idx}",
                        "topic": "general",
                    },
                )
            )
        return docs

    text = file_path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    doc_id = hashlib.sha1(file_path.name.encode("utf-8")).hexdigest()[:12]
    return [
        Document(
            page_content=text,
            metadata={
                "doc_id": doc_id,
                "source": file_path.stem,
                "title": file_path.stem,
                "section": "Full Text",
                "url": f"file://{file_path.name}",
                "topic": "general",
            },
        )
    ]


def load_knowledge_documents(knowledge_dir: Path) -> list[Document]:
    """Load all supported documentation files from a knowledge base directory."""
    if not knowledge_dir.exists():
        raise FileNotFoundError(f"Knowledge base directory not found: {knowledge_dir}")

    docs: list[Document] = []
    for path in sorted(knowledge_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_DOC_EXTENSIONS:
            docs.extend(_load_single_file(path))
    return docs


def split_documents(
    documents: list[Document],
    *,
    chunk_size: int = 700,
    chunk_overlap: int = 100,
) -> list[Document]:
    """Split loaded documentation into overlapping chunks with deterministic chunk IDs."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    chunks = splitter.split_documents(documents)
    for idx, chunk in enumerate(chunks):
        doc_id = str(chunk.metadata.get("doc_id") or "doc")
        digest = hashlib.sha1(
            f"{doc_id}:{idx}:{chunk.page_content[:120]}".encode()
        ).hexdigest()[:16]
        chunk.metadata["chunk_id"] = digest
    return chunks


def get_vector_store(
    *,
    persist_dir: str | None = None,
    collection_name: str | None = None,
    settings: Settings | None = None,
) -> Chroma:
    """Return a persisted Chroma vector store instance backed by Sentence-Transformers."""
    cfg = settings or get_settings()
    resolved_dir = persist_dir or cfg.chroma_persist_dir
    resolved_collection = collection_name or cfg.chroma_collection_name
    Path(resolved_dir).mkdir(parents=True, exist_ok=True)

    return Chroma(
        collection_name=resolved_collection,
        embedding_function=get_embeddings_model(cfg.embedding_model_name),
        persist_directory=resolved_dir,
        collection_metadata={"hnsw:space": "cosine"},
    )


def ingest_knowledge_base(
    *,
    knowledge_dir: Path | None = None,
    persist_dir: str | None = None,
    collection_name: str | None = None,
    settings: Settings | None = None,
) -> IngestionSummary:
    """Ingest documentation into ChromaDB idempotently and return ingestion metrics."""
    cfg = settings or get_settings()
    resolved_kb_dir = knowledge_dir or Path(cfg.knowledge_base_dir)
    resolved_dir = persist_dir or cfg.chroma_persist_dir
    resolved_collection = collection_name or cfg.chroma_collection_name

    documents = load_knowledge_documents(resolved_kb_dir)
    chunks = split_documents(documents)
    vector_store = get_vector_store(
        persist_dir=resolved_dir,
        collection_name=resolved_collection,
        settings=cfg,
    )

    if chunks:
        chunk_ids = [str(chunk.metadata["chunk_id"]) for chunk in chunks]
        vector_store.add_documents(documents=chunks, ids=chunk_ids)

    logger.info(
        "rag_ingestion_completed",
        documents_loaded=len(documents),
        chunks_created=len(chunks),
        collection=resolved_collection,
        persist_dir=resolved_dir,
    )

    return IngestionSummary(
        documents_loaded=len(documents),
        chunks_created=len(chunks),
        vector_store_backend=cfg.vector_store_backend,
        collection_name=resolved_collection,
        persist_dir=resolved_dir,
    )
