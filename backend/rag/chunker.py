"""Section-aware text chunker.

Policy documents are organised into headed sections ("8. Casual Leave (CL)").
Naive fixed-window splitting cuts across those sections, orphaning headings and
blurring each chunk's topic — which is exactly why "CL" used to retrieve the
wrong section. This chunker instead:

* splits the document on its section headings,
* keeps each section together (one chunk) when it fits,
* prefixes the heading onto every chunk so the section name is always inside the
  embedding window and the BM25 tokens,
* tags each chunk with its detected leave *category*.

Oversized sections fall back to recursive paragraph/sentence splitting (still
heading-prefixed), and the splitter is guaranteed to terminate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.rag.categories import GENERAL, classify_category, clean_heading, is_heading

DEFAULT_CHUNK_SIZE = 1200
DEFAULT_OVERLAP = 150
# Keep a whole section in a single chunk up to this size (preserves entitlement
# tables / clause lists intact instead of splitting them).
MAX_SECTION_CHARS = 1600
# A contents/index entry has an (almost) empty body; ignore those.
_MIN_SECTION_BODY = 40
SEPARATORS: tuple[str, ...] = ("\n\n", "\n", ". ", " ", "")

# A heading candidate must contain a real multi-letter word; this rejects
# separator/number-only lines.
_WORD_RE = re.compile(r"[A-Za-z]{3,}")
# ...and must not be a page-marker artifact such as "--- PAGE 1 ---".
_PAGE_MARKER_RE = re.compile(r"^-{2,}\s*page\s+\d+\s*-{2,}$", re.IGNORECASE)


@dataclass(slots=True)
class Chunk:
    text: str
    page_number: int | None
    section: str | None
    category: str = GENERAL


def chunk_pages(
    pages: list[tuple[int, str]],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    out: list[Chunk] = []
    for page_number, text in pages:
        if not text or not text.strip():
            continue
        for heading, body in _split_into_sections(text):
            category = classify_category(heading, body)
            prefix = f"{heading}\n" if heading else ""
            full = f"{prefix}{body}".strip()
            if len(full) <= max(chunk_size, MAX_SECTION_CHARS):
                pieces = [full]
            else:
                # Large section: split the body, re-attaching the heading to each
                # piece so every sub-chunk still knows its section/category.
                pieces = [f"{prefix}{piece}".strip() for piece in _recursive_split(body, chunk_size, overlap)]
            for piece in pieces:
                if piece.strip():
                    out.append(
                        Chunk(
                            text=piece.strip(),
                            page_number=page_number,
                            section=heading,
                            category=category,
                        )
                    )
    return out


def _split_into_sections(text: str) -> list[tuple[str | None, str]]:
    """Slice page text into (heading, body) sections on heading lines.

    The text before the first heading becomes a (None, preamble) section.
    Contents/index entries (heading with an empty body) are dropped.
    """
    heading: str | None = None
    body_lines: list[str] = []
    raw: list[tuple[str | None, str]] = []
    for line in text.split("\n"):
        if is_heading(line):
            raw.append((heading, "\n".join(body_lines).strip()))
            heading = clean_heading(line)
            body_lines = []
        else:
            body_lines.append(line)
    raw.append((heading, "\n".join(body_lines).strip()))

    sections: list[tuple[str | None, str]] = []
    for head, body in raw:
        if head is None:
            if body:
                sections.append((None, body))
            continue
        if len(body) < _MIN_SECTION_BODY:
            continue  # table-of-contents / index entry
        sections.append((head, body))
    return sections


def _detect_section(text: str) -> str | None:
    """Best-effort: first uppercase-heavy line of the page (heuristic only)."""

    for line in text.splitlines():
        stripped = line.strip()
        if not (3 <= len(stripped) <= 80):
            continue
        if _PAGE_MARKER_RE.match(stripped) or not _WORD_RE.search(stripped):
            continue
        letters = [c for c in stripped if c.isalpha()]
        if letters and sum(c.isupper() for c in letters) / len(letters) >= 0.6:
            return stripped
    return None


def _recursive_split(
    text: str,
    chunk_size: int,
    overlap: int,
    separators: tuple[str, ...] = SEPARATORS,
) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    # Pick the first separator present in the text. Each recursion advances to
    # the *remaining* separators, so an oversized piece can never be retried
    # with the same separator — this guarantees termination.
    for index, separator in enumerate(separators):
        if separator == "":
            break
        if separator in text:
            remaining = separators[index + 1 :] or ("",)
            pieces = _merge(text.split(separator), separator, chunk_size, overlap)
            refined: list[str] = []
            for piece in pieces:
                if len(piece) <= chunk_size:
                    refined.append(piece)
                else:
                    refined.extend(_recursive_split(piece, chunk_size, overlap, remaining))
            return refined
    # No usable separator left: hard window split with overlap.
    return _hard_split(text, chunk_size, overlap)


def _merge(parts: list[str], separator: str, chunk_size: int, overlap: int) -> list[str]:
    merged: list[str] = []
    current = ""
    for part in parts:
        candidate = current + (separator if current else "") + part
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        if current:
            merged.append(current)
            tail = current[-overlap:] if overlap else ""
            current = tail + (separator if tail else "") + part if tail else part
        else:
            current = part
    if current:
        merged.append(current)
    return merged


def _hard_split(text: str, chunk_size: int, overlap: int) -> list[str]:
    out: list[str] = []
    step = max(chunk_size - overlap, 1)
    for start in range(0, len(text), step):
        out.append(text[start : start + chunk_size])
        if start + chunk_size >= len(text):
            break
    return out
