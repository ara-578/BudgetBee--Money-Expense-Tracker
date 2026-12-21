from __future__ import annotations

import os
from functools import lru_cache
import hashlib
from pathlib import Path
import re
from typing import Any

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

import chromadb
from chromadb.config import Settings as ChromaSettings
import joblib
import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize


BASE_DIR = Path(__file__).resolve().parents[2]
KNOWLEDGE_DIR = BASE_DIR / "knowledge_base"
CHROMA_DIR = Path(
    os.getenv("CHROMA_PATH")
    or str(BASE_DIR / "chroma_db" / "chroma_store")
).expanduser()
LEGACY_INDEX_PATH = BASE_DIR / "chroma_db" / "cashly_tfidf_index.joblib"
LOCAL_ST_MODEL_DIR = BASE_DIR / "local_models" / "all-MiniLM-L6-v2"
COLLECTION_NAME = "cashly_finance_knowledge"
CHUNK_WORDS = 120
CHUNK_OVERLAP = 20
DEFAULT_SIMILARITY_THRESHOLD = 0.22


def _clean_document(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip() or fallback
    return fallback


def _chunks_for_document(text: str) -> list[str]:
    words = _clean_document(text).split()
    if not words:
        return []
    chunks = []
    start = 0
    while start < len(words):
        end = min(start + CHUNK_WORDS, len(words))
        chunks.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start = end - CHUNK_OVERLAP
    return chunks


def load_documents(knowledge_dir: Path = KNOWLEDGE_DIR) -> list[dict[str, str]]:
    if not knowledge_dir.exists():
        return []
    documents = []
    for path in sorted(knowledge_dir.rglob("*")):
        if path.is_file() and path.suffix.casefold() in {".txt", ".md"}:
            text = _clean_document(path.read_text(encoding="utf-8"))
            if text:
                documents.append({
                    "source": path.name,
                    "title": _extract_title(text, path.stem.replace("_", " ").title()),
                    "text": text,
                })
    return documents


def _prepare_chunks(knowledge_dir: Path = KNOWLEDGE_DIR) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for document in load_documents(knowledge_dir):
        for chunk_index, text in enumerate(_chunks_for_document(document["text"])):
            digest = hashlib.sha256(text.casefold().encode("utf-8")).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            chunks.append({
                "id": f"{document['source']}::chunk_{chunk_index}",
                "source": document["source"],
                "title": document["title"],
                "chunk_index": chunk_index,
                "text": text,
            })
    return chunks


@lru_cache(maxsize=1)
def _load_local_sentence_transformer():
    """Load SentenceTransformer strictly from local_models/ (never over network)."""
    if not LOCAL_ST_MODEL_DIR.is_dir():
        return None
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(str(LOCAL_ST_MODEL_DIR), local_files_only=True)
    except Exception:
        return None


class _LocalDenseEmbedder:
    """Deterministic offline dense semantic embedder (TF-IDF + SVD, L2-normalized)."""

    def __init__(self, texts: list[str] | None = None):
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            strip_accents="unicode",
            ngram_range=(1, 2),
            sublinear_tf=True,
        )
        self.svd: TruncatedSVD | None = None
        if texts:
            self.fit(texts)

    def fit(self, texts: list[str]) -> None:
        tfidf_matrix = self.vectorizer.fit_transform(texts)
        max_components = min(128, tfidf_matrix.shape[0] - 1, tfidf_matrix.shape[1] - 1)
        if max_components >= 2:
            self.svd = TruncatedSVD(n_components=max_components, random_state=42)
            self.svd.fit(tfidf_matrix)
        else:
            self.svd = None

    def encode(self, texts: list[str]) -> list[list[float]]:
        tfidf_matrix = self.vectorizer.transform(texts)
        if self.svd is not None:
            dense = self.svd.transform(tfidf_matrix)
        else:
            dense = tfidf_matrix.toarray()
        dense = normalize(np.asarray(dense, dtype=np.float32), norm="l2")
        return dense.tolist()

    def has_vocabulary_overlap(self, query: str) -> bool:
        return self.vectorizer.transform([query]).nnz > 0


def _embedder_path(chroma_dir: Path) -> Path:
    return chroma_dir / "local_dense_embedder.joblib"


def _meta_path(chroma_dir: Path) -> Path:
    return chroma_dir / "rag_meta.json"


def _get_chroma_collection(chroma_dir: Path = CHROMA_DIR):
    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(
        path=str(chroma_dir),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    return client, client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def build_index(
    knowledge_dir: Path = KNOWLEDGE_DIR,
    chroma_dir: Path = CHROMA_DIR,
    persist: bool = True,
) -> int:
    chunks = _prepare_chunks(knowledge_dir)
    if not persist:
        return len(chunks)

    client, collection = _get_chroma_collection(chroma_dir)
    existing = collection.get()
    existing_ids = set(existing.get("ids") or [])

    if not chunks:
        if existing_ids:
            collection.delete(ids=list(existing_ids))
        return 0

    texts = [chunk["text"] for chunk in chunks]
    st_model = _load_local_sentence_transformer()
    if st_model is not None:
        embeddings = st_model.encode(texts, normalize_embeddings=True).tolist()
        embedding_type = "sentence_transformer_chromadb"
    else:
        embedder = _LocalDenseEmbedder(texts)
        embeddings = embedder.encode(texts)
        joblib.dump(embedder, _embedder_path(chroma_dir))
        embedding_type = "chromadb_local_dense"

    new_ids = [chunk["id"] for chunk in chunks]
    stale_ids = list(existing_ids - set(new_ids))
    if stale_ids:
        collection.delete(ids=stale_ids)

    collection.upsert(
        ids=new_ids,
        documents=texts,
        embeddings=embeddings,
        metadatas=[
            {
                "source": chunk["source"],
                "title": chunk["title"],
                "chunk_index": chunk["chunk_index"],
                "embedding_type": embedding_type,
            }
            for chunk in chunks
        ],
    )
    return len(chunks)


def _ensure_index(
    knowledge_dir: Path = KNOWLEDGE_DIR,
    chroma_dir: Path = CHROMA_DIR,
):
    _, collection = _get_chroma_collection(chroma_dir)
    if collection.count() == 0:
        build_index(knowledge_dir=knowledge_dir, chroma_dir=chroma_dir, persist=True)
        _, collection = _get_chroma_collection(chroma_dir)
    return collection


def retrieve(
    query: str,
    top_k: int = 3,
    knowledge_dir: Path = KNOWLEDGE_DIR,
    chroma_dir: Path = CHROMA_DIR,
    min_similarity: float = DEFAULT_SIMILARITY_THRESHOLD,
    **kwargs,
) -> dict[str, Any]:
    # Support legacy index_path kwarg gracefully by mapping sibling chroma_store if needed
    if "index_path" in kwargs and kwargs["index_path"] is not None:
        chroma_dir = Path(kwargs["index_path"]).parent / "chroma_store"

    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return {
            "context": "",
            "sources": [],
            "matches": [],
            "message": "Please enter a question to search the finance knowledge base.",
            "embedding_type": "chromadb_local",
        }

    collection = _ensure_index(knowledge_dir=knowledge_dir, chroma_dir=chroma_dir)
    total_docs = collection.count()
    if total_docs == 0:
        return {
            "context": "",
            "sources": [],
            "matches": [],
            "message": "The local knowledge base contains no readable documents.",
            "embedding_type": "chromadb_local",
        }

    st_model = _load_local_sentence_transformer()
    embedder_file = _embedder_path(chroma_dir)
    sample_meta = (collection.peek(limit=1).get("metadatas") or [{}])[0] or {}
    indexed_type = sample_meta.get("embedding_type", "")

    if st_model is not None and indexed_type == "sentence_transformer_chromadb":
        query_embedding = st_model.encode([cleaned_query], normalize_embeddings=True).tolist()
        embedding_type = "sentence_transformer_chromadb"
    else:
        if not embedder_file.is_file():
            build_index(knowledge_dir=knowledge_dir, chroma_dir=chroma_dir, persist=True)
        embedder: _LocalDenseEmbedder = joblib.load(embedder_file)
        if not embedder.has_vocabulary_overlap(cleaned_query):
            return {
                "context": "",
                "sources": [],
                "matches": [],
                "message": "No relevant local document matched this question.",
                "embedding_type": "chromadb_local_dense",
            }
        query_embedding = embedder.encode([cleaned_query])
        embedding_type = "chromadb_local_dense"

    allowed_sources = kwargs.get("allowed_sources")
    if allowed_sources:
        allowed_sources = [str(source) for source in allowed_sources]
        query_kwargs: dict[str, Any] = {
            "query_embeddings": query_embedding,
            "n_results": min(max(1, top_k * 3), total_docs),
            "include": ["documents", "metadatas", "distances"],
        }
        try:
            query_kwargs["where"] = {"source": {"$in": allowed_sources}}
        except (TypeError, ValueError):
            pass
        results = collection.query(**query_kwargs)
    else:
        n_results = min(max(1, top_k), total_docs)
        results = collection.query(
            query_embeddings=query_embedding,
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )

    docs = (results.get("documents") or [[]])[0]
    metas = (results.get("metadatas") or [[]])[0]
    distances = (results.get("distances") or [[]])[0]

    matches: list[dict[str, Any]] = []
    for doc, meta, distance in zip(docs, metas, distances):
        similarity = max(0.0, 1.0 - float(distance))
        source = (meta or {}).get("source", "unknown")
        if allowed_sources and source not in allowed_sources:
            continue
        if similarity >= min_similarity:
            matches.append({
                "source": source,
                "title": (meta or {}).get("title", ""),
                "text": doc,
                "score": round(similarity, 4),
            })
        if len(matches) >= max(1, top_k):
            break

    sources = list(dict.fromkeys(match["source"] for match in matches))
    return {
        "context": "\n\n".join(match["text"] for match in matches),
        "sources": sources,
        "matches": matches,
        "message": "" if matches else "No relevant local document matched this question.",
        "embedding_type": embedding_type,
    }
