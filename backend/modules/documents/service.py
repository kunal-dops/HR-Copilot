from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import PurePosixPath

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth.models import User
from backend.core.storage import LocalFileStorage, hash_bytes
from backend.modules.documents.constants import (
    ALLOWED_MIMES,
    EXTENSION_FOR_MIME,
    MAX_UPLOAD_BYTES,
    DocumentStatus,
)
from backend.modules.documents.extraction import (
    TextExtractionError,
    extract_pages,
)
from backend.modules.documents.models import Document, DocumentChunk
from backend.rag.chunker import chunk_pages
from backend.rag.vector_store import ChunkDTO, VectorStore

logger = structlog.get_logger(__name__)


_FILENAME_RE = re.compile(r"^[A-Za-z0-9 _.()\-]{1,200}$")


class DocumentValidationError(ValueError):
    pass


class DuplicateDocumentError(DocumentValidationError):
    def __init__(self, existing_id: str):
        super().__init__("This file has already been uploaded.")
        self.existing_id = existing_id


class DocumentNotFoundError(LookupError):
    pass


class DocumentService:
    def __init__(self, db: Session, storage: LocalFileStorage, vector_store: VectorStore):
        self.db = db
        self.storage = storage
        self.vector_store = vector_store

    # ---------- queries ----------

    def list_documents(
        self,
        *,
        limit: int,
        offset: int,
        search: str | None,
        mime: str | None,
        status: str | None,
    ) -> tuple[list[Document], int]:
        stmt = select(Document)
        count_stmt = select(func.count(Document.id))
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.where(func.lower(Document.title).like(like))
            count_stmt = count_stmt.where(func.lower(Document.title).like(like))
        if mime:
            stmt = stmt.where(Document.mime_type == mime)
            count_stmt = count_stmt.where(Document.mime_type == mime)
        if status:
            stmt = stmt.where(Document.status == status)
            count_stmt = count_stmt.where(Document.status == status)
        stmt = stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
        items = list(self.db.scalars(stmt).unique())
        total = int(self.db.scalar(count_stmt) or 0)
        return items, total

    def get_document(self, document_id: str) -> Document:
        document = self.db.get(Document, document_id)
        if document is None:
            raise DocumentNotFoundError(document_id)
        return document

    def read_bytes(self, document: Document) -> bytes:
        return self.storage.read(document.storage_key)

    def dashboard_stats(self) -> dict[str, object]:
        total = int(self.db.scalar(select(func.count(Document.id))) or 0)
        indexed = int(
            self.db.scalar(
                select(func.count(Document.id)).where(Document.status == DocumentStatus.INDEXED.value)
            )
            or 0
        )
        chunks = int(self.db.scalar(select(func.coalesce(func.sum(Document.chunk_count), 0))) or 0)
        last_upload = self.db.scalar(select(func.max(Document.created_at)))
        return {
            "total_documents": total,
            "active_documents": indexed,
            "total_chunks": chunks,
            "last_upload_at": last_upload,
        }

    # ---------- ingest ----------

    def ingest(
        self,
        *,
        uploader: User,
        title: str,
        filename: str,
        declared_mime: str,
        content: bytes,
    ) -> Document:
        self._validate_upload(filename, declared_mime, content)

        sniffed_mime = _sniff_mime(content, declared_mime)
        if sniffed_mime not in ALLOWED_MIMES:
            raise DocumentValidationError(
                f"File content does not match an allowed type (detected: {sniffed_mime})."
            )
        if sniffed_mime != declared_mime:
            # Trust the sniffed type — clients sometimes lie about content-type.
            logger.warning(
                "mime_mismatch", declared=declared_mime, sniffed=sniffed_mime, filename=filename
            )

        digest = hash_bytes(content)
        existing = self.db.scalar(select(Document).where(Document.sha256 == digest))
        if existing is not None:
            raise DuplicateDocumentError(existing.id)

        self.storage.write(digest, content)
        document = Document(
            title=title.strip() or PurePosixPath(filename).stem,
            original_filename=filename,
            mime_type=sniffed_mime,
            extension=EXTENSION_FOR_MIME[sniffed_mime],
            size_bytes=len(content),
            sha256=digest,
            storage_key=digest,
            status=DocumentStatus.PROCESSING.value,
            uploader_id=uploader.id,
        )
        self.db.add(document)
        self.db.flush()

        try:
            chunks_added = self._index_document(document, content, sniffed_mime)
        except Exception as exc:
            document.status = DocumentStatus.FAILED.value
            document.failure_reason = str(exc)[:1000]
            self.db.commit()
            logger.error("ingest_failed", document_id=document.id, error=str(exc))
            raise

        document.status = DocumentStatus.INDEXED.value
        document.chunk_count = chunks_added
        document.indexed_at = datetime.now(UTC)
        document.failure_reason = None
        self.db.commit()
        self.db.refresh(document)
        return document

    def reprocess(self, document_id: str) -> Document:
        document = self.get_document(document_id)
        content = self.storage.read(document.storage_key)
        # Drop existing chunks + vector embeddings.
        existing_refs = [
            row[0]
            for row in self.db.execute(
                select(DocumentChunk.embedding_ref).where(DocumentChunk.document_id == document.id)
            ).all()
            if row[0] is not None
        ]
        self.db.query(DocumentChunk).filter(DocumentChunk.document_id == document.id).delete()
        self.db.flush()
        if existing_refs:
            self.vector_store.delete(existing_refs)

        document.status = DocumentStatus.PROCESSING.value
        document.chunk_count = 0
        document.failure_reason = None
        try:
            chunks_added = self._index_document(document, content, document.mime_type)
        except Exception as exc:
            document.status = DocumentStatus.FAILED.value
            document.failure_reason = str(exc)[:1000]
            self.db.commit()
            raise

        document.status = DocumentStatus.INDEXED.value
        document.chunk_count = chunks_added
        document.indexed_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(document)
        return document

    def delete(self, document_id: str) -> None:
        document = self.get_document(document_id)
        refs = [
            row[0]
            for row in self.db.execute(
                select(DocumentChunk.embedding_ref).where(DocumentChunk.document_id == document.id)
            ).all()
            if row[0] is not None
        ]
        if refs:
            self.vector_store.delete(refs)
        self.db.delete(document)
        self.db.commit()
        # Only delete the binary if no other document references it.
        if not self.db.scalar(select(func.count(Document.id)).where(Document.sha256 == document.sha256)):
            self.storage.delete(document.storage_key)

    # ---------- internals ----------

    def _validate_upload(self, filename: str, declared_mime: str, content: bytes) -> None:
        if len(content) == 0:
            raise DocumentValidationError("Empty file.")
        if len(content) > MAX_UPLOAD_BYTES:
            raise DocumentValidationError(
                f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."
            )
        if declared_mime not in ALLOWED_MIMES:
            raise DocumentValidationError(f"Unsupported MIME type: {declared_mime}")
        # Strip any path components and check the base name.
        base = PurePosixPath(filename.replace("\\", "/")).name
        if not base or base != filename.replace("\\", "/").split("/")[-1]:
            raise DocumentValidationError("Filename contains path components.")
        if not _FILENAME_RE.fullmatch(base):
            raise DocumentValidationError(
                "Filename may only contain letters, digits, spaces, and . _ - ( ) (max 200 chars)."
            )

    def _index_document(self, document: Document, content: bytes, mime: str) -> int:
        try:
            pages = extract_pages(content, mime)
        except TextExtractionError as exc:
            raise DocumentValidationError(str(exc)) from exc

        chunks = chunk_pages(pages)
        if not chunks:
            raise DocumentValidationError("Document yielded no usable text after parsing.")

        records: list[DocumentChunk] = []
        for ordinal, chunk in enumerate(chunks):
            record = DocumentChunk(
                document_id=document.id,
                ordinal=ordinal,
                page_number=chunk.page_number,
                section=chunk.section,
                content=chunk.text,
            )
            self.db.add(record)
            records.append(record)
        self.db.flush()

        # The chunk carries its detected leave `category`; persist it in the
        # vector-store metadata (schema-free) so retrieval can filter/boost by it.
        dtos = [
            ChunkDTO(
                text=record.content,
                metadata={
                    "document_id": document.id,
                    "document_title": document.title,
                    "page_number": record.page_number,
                    "section": record.section,
                    "category": chunk.category,
                    "ordinal": record.ordinal,
                },
            )
            for record, chunk in zip(records, chunks, strict=True)
        ]
        embedding_refs = self.vector_store.add(dtos)
        for record, ref in zip(records, embedding_refs, strict=True):
            record.embedding_ref = ref
        self.db.flush()
        return len(records)


def _sniff_mime(content: bytes, declared: str) -> str:
    """Lightweight magic-byte sniff that covers PDF / DOCX / DOC / TXT without libmagic."""

    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"PK\x03\x04"):
        # DOCX (and other OOXML) are ZIP containers; declared MIME differentiates.
        if declared == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            return declared
        # Best-effort: peek at the content list looking for the docx marker.
        if b"word/document.xml" in content[:8192]:
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return declared
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return "application/msword"
    # Fall back: declared TXT if content is mostly printable.
    try:
        sample = content[:4096].decode("utf-8")
    except UnicodeDecodeError:
        return declared
    printable = sum(1 for c in sample if c.isprintable() or c in "\r\n\t")
    if printable / max(len(sample), 1) >= 0.9:
        return "text/plain"
    return declared
