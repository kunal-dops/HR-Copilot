"""Hybrid retrieval over the documents domain.

Combines dense FAISS scores with BM25 sparse scores via Reciprocal Rank Fusion.
The BM25 corpus is cached per-process and invalidated whenever the documents
table changes (signalled via `invalidate_bm25`).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any

from rank_bm25 import BM25Okapi
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.modules.documents.models import Document, DocumentChunk
from backend.rag.categories import ENTITLEMENT_CATEGORIES, GENERAL, classify_category
from backend.rag.intent import Intent, classify_intent
from backend.rag.vector_store import SearchResult, get_vector_store


RRF_K = 60
# How many candidates to pull before reranking / category selection.
CANDIDATE_POOL = 24


@dataclass(slots=True)
class RetrievedChunk:
    embedding_ref: int | None
    text: str
    metadata: dict[str, Any]
    score: float


# ------------------------------- BM25 cache -----------------------------------


_bm25_lock = threading.Lock()
_bm25_state: dict[str, Any] | None = None


def invalidate_bm25() -> None:
    global _bm25_state
    with _bm25_lock:
        _bm25_state = None


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _build_bm25(db: Session) -> dict[str, Any]:
    rows = list(
        db.execute(
            select(
                DocumentChunk.embedding_ref,
                DocumentChunk.content,
                DocumentChunk.page_number,
                DocumentChunk.section,
                DocumentChunk.ordinal,
                Document.id,
                Document.title,
            ).join(Document, Document.id == DocumentChunk.document_id)
        ).all()
    )
    if not rows:
        return {"bm25": None, "rows": []}
    tokens = [_tokenize(row.content) for row in rows]
    return {"bm25": BM25Okapi(tokens), "rows": rows}


def _get_bm25(db: Session) -> dict[str, Any]:
    global _bm25_state
    with _bm25_lock:
        if _bm25_state is None:
            _bm25_state = _build_bm25(db)
        return _bm25_state


# ------------------------------- hybrid retrieve ------------------------------


def hybrid_retrieve(db: Session, query: str, top_k: int = 5) -> list[RetrievedChunk]:
    dense: list[SearchResult] = get_vector_store().search(query, top_k=top_k * 3)
    bm25_state = _get_bm25(db)

    scores: dict[int, float] = {}
    payload: dict[int, RetrievedChunk] = {}

    for rank, result in enumerate(dense):
        key = result.embedding_ref
        scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank + 1)
        payload[key] = RetrievedChunk(
            embedding_ref=key,
            text=result.text,
            metadata=_with_category(result.metadata, result.text),
            score=result.score,
        )

    bm25 = bm25_state.get("bm25")
    rows = bm25_state.get("rows") or []
    if bm25 is not None and rows:
        query_tokens = _tokenize(query)
        sparse_scores = bm25.get_scores(query_tokens)
        ranked = sorted(
            range(len(rows)),
            key=lambda idx: float(sparse_scores[idx]),
            reverse=True,
        )[: top_k * 3]
        for rank, idx in enumerate(ranked):
            sparse_score = float(sparse_scores[idx])
            if sparse_score <= 0:
                continue
            row = rows[idx]
            key = row.embedding_ref if row.embedding_ref is not None else -(idx + 1)
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank + 1)
            payload.setdefault(
                key,
                RetrievedChunk(
                    embedding_ref=row.embedding_ref,
                    text=row.content,
                    metadata={
                        "document_id": row.id,
                        "document_title": row.title,
                        "page_number": row.page_number,
                        "section": row.section,
                        "category": classify_category(row.section, row.content),
                        "ordinal": row.ordinal,
                    },
                    score=sparse_score,
                ),
            )

    if not scores:
        return []
    ordered = sorted(scores.keys(), key=lambda k: scores[k], reverse=True)[:top_k]
    out: list[RetrievedChunk] = []
    for key in ordered:
        chunk = payload[key]
        chunk.score = scores[key]
        out.append(chunk)
    return out


# ------------------------- intent-aware retrieval -----------------------------


@dataclass(slots=True)
class RetrievalBundle:
    chunks: list[RetrievedChunk]
    intent: Intent


def _with_category(metadata: dict[str, Any] | None, text: str) -> dict[str, Any]:
    """Guarantee a 'category' key (older index entries may predate it)."""
    md = dict(metadata or {})
    if not md.get("category"):
        md["category"] = classify_category(md.get("section"), text)
    return md


def _chunk_category(chunk: RetrievedChunk) -> str:
    return (chunk.metadata or {}).get("category") or GENERAL


def _rerank(
    candidates: list[RetrievedChunk],
    query: str,
    target_categories: list[str],
) -> list[RetrievedChunk]:
    """Re-order candidates so the context actually answers the question.

    Combines the fused retrieval score with (a) a category-match boost and
    (b) lexical coverage of the *original* query terms — not just the presence
    of the word "leave".
    """
    query_terms = {t for t in _tokenize(query) if len(t) > 2}
    targets = set(target_categories)
    ranked: list[tuple[float, RetrievedChunk]] = []
    for chunk in candidates:
        base = chunk.score
        category = _chunk_category(chunk)
        boost = 0.0
        if category in targets:
            boost += 1.0
        chunk_terms = set(_tokenize(chunk.text))
        if query_terms:
            coverage = len(query_terms & chunk_terms) / len(query_terms)
            boost += 0.5 * coverage
        # Prefer the chunk that actually states the entitlement (e.g. "12 days").
        if _ENTITLEMENT_RE.search(chunk.text):
            boost += 0.4
        # Tiny tiebreak: the first chunk of a section usually holds the headline.
        ordinal = (chunk.metadata or {}).get("ordinal") or 0
        boost -= 0.001 * float(ordinal)
        ranked.append((base + boost, chunk))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [chunk for _, chunk in ranked]


# Matches "12 days", "30 days", "6 months", "26 weeks" — a stated entitlement.
_ENTITLEMENT_RE = re.compile(r"\b\d{1,3}\s*(?:days?|months?|weeks?)\b", re.IGNORECASE)


def _one_chunk_per_category(
    candidates: list[RetrievedChunk],
    categories: list[str],
    limit: int,
) -> list[RetrievedChunk]:
    """For a summary intent: pick the single best chunk for each leave category.

    This guarantees the consolidated answer spans *all* leave types instead of
    returning several chunks about one type.
    """
    by_category: dict[str, RetrievedChunk] = {}
    for chunk in candidates:  # candidates are already reranked (best first)
        category = _chunk_category(chunk)
        if category in categories and category not in by_category:
            by_category[category] = chunk
    selected = [by_category[c] for c in categories if c in by_category]
    return selected[:limit]


def retrieve_for_query(db: Session, query: str, top_k: int = 5) -> RetrievalBundle:
    """Intent-aware retrieval. The single entry point used by the chat endpoint.

    Flow:  classify intent -> expand query -> hybrid candidate pool ->
    rerank (+category boost) -> category coverage for summary intents.
    """
    intent = classify_intent(query)
    search_query = intent.expanded_query or query
    candidates = hybrid_retrieve(db, search_query, top_k=CANDIDATE_POOL)
    if not candidates:
        return RetrievalBundle(chunks=[], intent=intent)

    reranked = _rerank(candidates, query, intent.categories)

    if intent.is_summary:
        chunks = _one_chunk_per_category(reranked, ENTITLEMENT_CATEGORIES, limit=8)
        # Fall back to the plain top results if nothing matched a category.
        if not chunks:
            chunks = reranked[:top_k]
    elif intent.name == "category":
        in_category = [c for c in reranked if _chunk_category(c) in set(intent.categories)]
        chunks = (in_category or reranked)[:top_k]
    else:
        chunks = reranked[:top_k]

    return RetrievalBundle(chunks=chunks, intent=intent)
