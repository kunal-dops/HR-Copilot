"""Regression tests for the chunker and extraction text cleanup.

Covers the page-marker artifacts that used to leak into citations and the
infinite-recursion bug in the recursive splitter.
"""

from __future__ import annotations

from backend.modules.documents.extraction import _clean_text, extract_pages
from backend.rag.chunker import DEFAULT_CHUNK_SIZE, _detect_section, chunk_pages
from backend.services.llm import _strip_clause_marker, compose_answer


def test_recursive_split_terminates_and_respects_size():
    # Long text whose only separators are sparse newlines used to recurse forever.
    paragraph = ("word " * 400).strip()
    text = "\n".join(paragraph for _ in range(6))
    chunks = chunk_pages([(1, text)])
    assert chunks, "expected at least one chunk"
    assert all(len(c.text) <= DEFAULT_CHUNK_SIZE for c in chunks)


def test_clean_text_strips_page_markers_and_crlf():
    raw = "--- PAGE 1 ---\r\nLeave Policy\r\n \r\n\r\n\r\nBody text"
    cleaned = _clean_text(raw)
    assert "--- PAGE" not in cleaned
    assert "\r" not in cleaned
    assert "\n\n\n" not in cleaned
    assert cleaned.startswith("Leave Policy")


def test_extract_pages_txt_drops_page_marker():
    content = b"--- PAGE 1 ---\nCASUAL LEAVE\nEmployees get 12 days.\n"
    pages = extract_pages(content, "text/plain")
    assert pages and "--- PAGE" not in pages[0][1]


def test_detect_section_ignores_page_markers():
    assert _detect_section("--- PAGE 1 ---\nlower body text") is None
    assert _detect_section("CASUAL LEAVE\nlower body text") == "CASUAL LEAVE"


def test_strip_clause_marker_removes_numbering():
    assert _strip_clause_marker("8. Casual Leave (CL)") == "Casual Leave (CL)"
    assert _strip_clause_marker("a. CL is provided to help.") == "CL is provided to help."
    assert _strip_clause_marker("(iv) Prefix and suffix rules") == "Prefix and suffix rules"
    assert _strip_clause_marker("• earn one CL per month") == "earn one CL per month"
    assert _strip_clause_marker("Casual Leave is 12 days") == "Casual Leave is 12 days"


def test_compose_answer_builds_clean_bullets_without_clause_numbers():
    out = compose_answer(
        "You get 12 Casual Leave days per year.",
        ["a. earn one CL per month", "8. half-day or full-day allowed", "earn one CL per month"],
    )
    assert out.startswith("You get 12 Casual Leave days per year.")
    assert "Key details:" in out
    assert "• earn one CL per month" in out
    assert "• half-day or full-day allowed" in out
    # Clause markers stripped and duplicate point removed.
    assert "a." not in out and "8." not in out
    assert out.count("earn one CL per month") == 1


def test_compose_answer_falls_back_when_empty():
    from backend.services.llm import REFUSAL_NO_CONTEXT

    assert compose_answer("", []) == REFUSAL_NO_CONTEXT
