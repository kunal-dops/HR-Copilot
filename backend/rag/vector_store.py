from __future__ import annotations

import os
import pickle
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Protocol

import structlog

from backend.core.config import settings

logger = structlog.get_logger(__name__)

EMBEDDING_DIMENSION = 384  # all-MiniLM-L6-v2


@dataclass(slots=True)
class ChunkDTO:
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SearchResult:
    embedding_ref: int
    score: float
    text: str
    metadata: dict[str, Any]


class VectorStore(Protocol):
    def add(self, chunks: list[ChunkDTO]) -> list[int]: ...
    def search(self, query: str, top_k: int = 5) -> list[SearchResult]: ...
    def delete(self, embedding_refs: Iterable[int]) -> None: ...
    def reset(self) -> None: ...
    def size(self) -> int: ...


# ----------------------------- embedding model ---------------------------------


_model_lock = threading.Lock()
_model: Any | None = None


def _get_encoder() -> Any:
    """Load the sentence-transformer once per process."""

    global _model
    if _model is not None:
        return _model
    with _model_lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("loading_embedding_model")
            _model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    return _model


def encode_texts(texts: list[str]) -> list[list[float]]:
    model = _get_encoder()
    vectors = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True)
    return vectors.astype("float32")


# ----------------------------- FAISS store -------------------------------------


class FAISSVectorStore:
    """Process-singleton FAISS store with an integer ID map.

    Embedding refs are sequential int64s allocated by this store so we can
    reliably delete a chunk later without rebuilding the entire index.
    """

    def __init__(self, index_dir: str | Path | None = None) -> None:
        self.index_dir = Path(index_dir or settings.FAISS_INDEX_PATH)
        self.index_file = self.index_dir / "faiss.index"
        self.meta_file = self.index_dir / "chunks.pkl"
        self.next_id_file = self.index_dir / "next_id"
        self._lock = threading.Lock()
        self._index = None
        self._metadata: dict[int, dict[str, Any]] = {}
        self._next_id = 1
        self._load()

    # ----- persistence -----

    def _load(self) -> None:
        import faiss
        import numpy as np  # noqa: F401  (faiss/np tied)

        self.index_dir.mkdir(parents=True, exist_ok=True)
        if self.index_file.exists() and self.meta_file.exists():
            try:
                self._index = faiss.read_index(str(self.index_file))
                with self.meta_file.open("rb") as fh:
                    self._metadata = pickle.load(fh)
                if self.next_id_file.exists():
                    self._next_id = int(self.next_id_file.read_text().strip() or "1")
                else:
                    self._next_id = (max(self._metadata) + 1) if self._metadata else 1
                logger.info("vector_store_loaded", chunks=self._index.ntotal)
                return
            except Exception as exc:  # corrupt index → reset
                logger.warning("vector_store_load_failed", error=str(exc))
        self._init_empty()

    def _init_empty(self) -> None:
        import faiss

        base = faiss.IndexFlatIP(EMBEDDING_DIMENSION)
        self._index = faiss.IndexIDMap2(base)
        self._metadata = {}
        self._next_id = 1
        self._persist()

    def _persist(self) -> None:
        import faiss

        faiss.write_index(self._index, str(self.index_file))
        with self.meta_file.open("wb") as fh:
            pickle.dump(self._metadata, fh)
        self.next_id_file.write_text(str(self._next_id))

    # ----- public API -----

    def size(self) -> int:
        return int(self._index.ntotal) if self._index is not None else 0

    def add(self, chunks: list[ChunkDTO]) -> list[int]:
        if not chunks:
            return []
        import numpy as np

        vectors = encode_texts([c.text for c in chunks])
        with self._lock:
            ids = []
            for chunk in chunks:
                cid = self._next_id
                self._next_id += 1
                ids.append(cid)
                self._metadata[cid] = {"text": chunk.text, "metadata": chunk.metadata}
            self._index.add_with_ids(vectors, np.array(ids, dtype="int64"))
            self._persist()
        return ids

    def search(self, query: str, top_k: int = 5) -> list[SearchResult]:
        if self.size() == 0:
            return []
        import numpy as np

        vector = encode_texts([query])
        scores, ids = self._index.search(vector, min(top_k, self.size()))
        results: list[SearchResult] = []
        for score, cid in zip(scores[0], ids[0]):
            cid = int(cid)
            if cid == -1 or cid not in self._metadata:
                continue
            entry = self._metadata[cid]
            results.append(
                SearchResult(
                    embedding_ref=cid,
                    score=float(score),
                    text=entry["text"],
                    metadata=entry["metadata"],
                )
            )
        return results

    def delete(self, embedding_refs: Iterable[int]) -> None:
        ids = [int(i) for i in embedding_refs if i is not None]
        if not ids:
            return
        import numpy as np

        with self._lock:
            self._index.remove_ids(np.array(ids, dtype="int64"))
            for cid in ids:
                self._metadata.pop(cid, None)
            self._persist()

    def reset(self) -> None:
        with self._lock:
            self._init_empty()


# ----------------------------- singleton accessor ------------------------------


_store_lock = threading.Lock()
_store: FAISSVectorStore | None = None


def get_vector_store() -> FAISSVectorStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = FAISSVectorStore()
    return _store
