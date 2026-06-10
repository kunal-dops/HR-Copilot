"""RAG retrieval-quality tests.

Proves the fix for the reported bug: specific leave queries ("CL", "VL") retrieve
the correct section, and aggregate queries ("total leaves", "leaves in a year")
return a consolidated summary spanning every leave category — not one arbitrary
chunk that merely contains the word "leave".

The unit tests are fast and need no index. The integration test ingests the real
``docs/leave_policy.txt`` into a throwaway store and exercises the full pipeline.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.base import Base
from backend.core.bootstrap import seed_roles_and_permissions
from backend.rag.categories import classify_category
from backend.rag.intent import classify_intent
from backend.services.llm import MockLLMProvider, _consolidated_summary, _extract_entitlement

_POLICY = Path(__file__).resolve().parents[2] / "docs" / "leave_policy.txt"


# --------------------------------------------------------------------------- #
# Unit: intent classification
# --------------------------------------------------------------------------- #


def test_intent_specific_categories():
    assert classify_intent("CL").categories == ["Casual Leave"]
    assert classify_intent("VL").categories == ["Vacation Leave"]
    assert classify_intent("What is CL?").categories == ["Casual Leave"]
    assert classify_intent("summer leave").categories == ["Vacation Leave"]
    assert classify_intent("medical leave").categories == ["Medical Leave"]


@pytest.mark.parametrize(
    "query",
    ["Total leaves", "Leaves in a year", "annual leave entitlement",
     "How many leaves do I get?", "leave balance", "available leaves"],
)
def test_intent_summary_detection(query):
    intent = classify_intent(query)
    assert intent.is_summary, f"{query!r} should be a summary intent"
    assert "Casual Leave" in intent.categories
    assert "Vacation Leave" in intent.categories


def test_intent_non_leave_is_general():
    assert classify_intent("what is the laptop policy?").name == "general"


# --------------------------------------------------------------------------- #
# Unit: category classification + entitlement extraction
# --------------------------------------------------------------------------- #


def test_category_from_heading():
    assert classify_category("8. Casual Leave (CL)", "") == "Casual Leave"
    assert classify_category("Vacation Holidays/ CEL", "VL summer 30 days") == "Vacation Leave"
    assert classify_category("Definitions", "EL and ML and VL mentioned here") == "General"


def test_extract_entitlement():
    assert _extract_entitlement("Employees will get 12 days Casual Leave") == "12 days"
    assert "summer" in _extract_entitlement("summer 30 days winter 15 days")
    assert "winter" in _extract_entitlement("summer 30 days winter 15 days")
    assert _extract_entitlement("granted at the discretion of management") == "as per policy"


def test_consolidated_summary_spans_categories():
    contexts = [
        {"text": "Casual Leave (CL) Employees will get 12 days CL.", "metadata": {"category": "Casual Leave"}},
        {"text": "Vacation Leave summer 30 days winter 15 days.", "metadata": {"category": "Vacation Leave"}},
        {"text": "Medical Leave entitlement will be 20 days per annum.", "metadata": {"category": "Medical Leave"}},
    ]
    direct, details = _consolidated_summary(contexts)
    joined = " ".join(details)
    assert "Casual Leave — 12 days" in joined
    assert "Medical Leave — 20 days" in joined
    assert any("summer" in d for d in details)


# --------------------------------------------------------------------------- #
# Integration: full pipeline over the real policy document
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def indexed_db():
    from backend.auth.models import User
    from backend.core.storage import LocalFileStorage
    from backend.modules.documents.service import DocumentService
    from backend.rag.retrieval import invalidate_bm25
    from backend.rag.vector_store import get_vector_store

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    seed_roles_and_permissions(db)
    uploader = User(email="rag@test.local", full_name="RAG Tester", password_hash="x", is_active=True)
    db.add(uploader)
    db.flush()

    store = get_vector_store()
    store.reset()
    import tempfile

    storage = LocalFileStorage(tempfile.mkdtemp(prefix="rag_docs_"))
    service = DocumentService(db, storage, store)
    service.ingest(
        uploader=uploader,
        title="leave_policy.txt",
        filename="leave_policy.txt",
        declared_mime="text/plain",
        content=_POLICY.read_bytes(),
    )
    invalidate_bm25()
    yield db
    store.reset()
    invalidate_bm25()
    db.close()


def _top_category(db, query):
    from backend.rag.retrieval import retrieve_for_query

    bundle = retrieve_for_query(db, query)
    assert bundle.chunks, f"no chunks for {query!r}"
    return (bundle.chunks[0].metadata or {}).get("category"), bundle


def test_cl_retrieves_casual_leave(indexed_db):
    category, _ = _top_category(indexed_db, "CL")
    assert category == "Casual Leave"


def test_vl_retrieves_vacation_leave(indexed_db):
    category, _ = _top_category(indexed_db, "VL")
    assert category == "Vacation Leave"


@pytest.mark.parametrize("query", ["Total leaves", "Leaves in a year", "How many leaves do I get?"])
def test_summary_spans_all_leave_categories(indexed_db, query):
    from backend.rag.retrieval import retrieve_for_query

    bundle = retrieve_for_query(indexed_db, query)
    assert bundle.intent.is_summary
    categories = {(c.metadata or {}).get("category") for c in bundle.chunks}
    # The consolidated context must cover several distinct leave types.
    assert {"Casual Leave", "Vacation Leave"} <= categories
    assert len([c for c in categories if c not in (None, "General", "Holidays")]) >= 4


def test_summary_answer_is_consolidated(indexed_db):
    from backend.rag.retrieval import retrieve_for_query

    bundle = retrieve_for_query(indexed_db, "Total leaves")
    contexts = [{"text": c.text, "metadata": c.metadata, "score": c.score} for c in bundle.chunks]
    answer = asyncio.run(MockLLMProvider().generate("Total leaves", contexts, summary=True))
    text = answer.answer
    assert "Casual Leave" in text and "Vacation Leave" in text
    assert "12 days" in text  # Casual Leave entitlement
    # Not a raw dump: it is the consolidated overview line.
    assert "entitled to the following leave categories" in text


def test_cl_answer_is_about_casual_leave(indexed_db):
    from backend.rag.retrieval import retrieve_for_query

    bundle = retrieve_for_query(indexed_db, "CL")
    contexts = [{"text": c.text, "metadata": c.metadata, "score": c.score} for c in bundle.chunks]
    answer = asyncio.run(MockLLMProvider().generate("CL", contexts, summary=False))
    assert "12 days" in answer.answer or "Casual Leave" in answer.answer
