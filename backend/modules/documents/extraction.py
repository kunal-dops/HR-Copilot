"""Text extraction from PDF / DOC / DOCX / TXT uploads.

Returns a list of (page_number, page_text) tuples so downstream chunking can
preserve page attribution for citations. Plain-text documents are returned as a
single 'page 1'.
"""

from __future__ import annotations

import io
import re
from typing import Iterable

from backend.modules.documents.constants import DocumentMime


class UnsupportedDocumentTypeError(ValueError):
    pass


class TextExtractionError(RuntimeError):
    pass


# Lines like "--- PAGE 1 ---" are extraction artifacts (e.g. produced by the
# helper that flattened the source PDFs to .txt). They carry no policy content
# and otherwise leak into answers and citation labels, so we drop them.
_PAGE_MARKER_RE = re.compile(r"^\s*-{2,}\s*page\s+\d+\s*-{2,}\s*$", re.IGNORECASE)


def _clean_text(text: str) -> str:
    """Normalise line endings and strip page-marker artifacts and stray gaps."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n") if not _PAGE_MARKER_RE.match(line)]
    cleaned = "\n".join(lines)
    # Collapse three or more consecutive newlines down to a single blank line.
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def extract_pages(content: bytes, mime: str) -> list[tuple[int, str]]:
    pages = _extract_raw(content, mime)
    return [(number, _clean_text(text)) for number, text in pages]


def _extract_raw(content: bytes, mime: str) -> list[tuple[int, str]]:
    if mime == DocumentMime.TXT.value:
        return _extract_txt(content)
    if mime == DocumentMime.PDF.value:
        return _extract_pdf(content)
    if mime == DocumentMime.DOCX.value:
        return _extract_docx(content)
    if mime == DocumentMime.DOC.value:
        return _extract_doc(content)
    raise UnsupportedDocumentTypeError(f"Unsupported MIME type: {mime}")


def _extract_txt(content: bytes) -> list[tuple[int, str]]:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        text = content.decode("utf-8", errors="replace")
    return [(1, text)]


def _extract_pdf(content: bytes) -> list[tuple[int, str]]:
    try:
        import pdfplumber
    except ImportError as exc:
        raise TextExtractionError(
            "pdfplumber is required to extract PDF text. Install with `pip install pdfplumber`."
        ) from exc

    pages: list[tuple[int, str]] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                pages.append((idx, text))
    except Exception as exc:
        raise TextExtractionError(f"PDF parsing failed: {exc}") from exc
    if not any(text.strip() for _, text in pages):
        raise TextExtractionError("PDF contained no extractable text (image-only PDF?)")
    return pages


def _extract_docx(content: bytes) -> list[tuple[int, str]]:
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:
        raise TextExtractionError(
            "python-docx is required to extract DOCX text. Install with `pip install python-docx`."
        ) from exc

    try:
        document = DocxDocument(io.BytesIO(content))
    except Exception as exc:
        raise TextExtractionError(f"DOCX parsing failed: {exc}") from exc

    paragraphs: Iterable[str] = (p.text for p in document.paragraphs)
    text = "\n".join(p for p in paragraphs if p)
    if not text.strip():
        raise TextExtractionError("DOCX contained no extractable text")
    return [(1, text)]


def _extract_doc(content: bytes) -> list[tuple[int, str]]:
    # Legacy .doc requires antiword / textract / docx2txt + LibreOffice; out of scope.
    raise TextExtractionError(
        "Legacy .doc format is not supported in this build. Re-save as .docx and try again."
    )
