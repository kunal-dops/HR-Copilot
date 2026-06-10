from enum import StrEnum


class DocumentMime(StrEnum):
    PDF = "application/pdf"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    DOC = "application/msword"
    TXT = "text/plain"


EXTENSION_FOR_MIME: dict[str, str] = {
    DocumentMime.PDF.value: "pdf",
    DocumentMime.DOCX.value: "docx",
    DocumentMime.DOC.value: "doc",
    DocumentMime.TXT.value: "txt",
}


class DocumentStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"


MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024  # 25 MB
ALLOWED_MIMES: frozenset[str] = frozenset(EXTENSION_FOR_MIME)
