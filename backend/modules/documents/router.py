from __future__ import annotations

import urllib.parse
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth.constants import PermissionCode
from backend.auth.dependencies import require_permissions
from backend.auth.models import User
from backend.core.database import get_db
from backend.core.storage import LocalFileStorage, get_storage
from backend.modules.audit.service import AuditService, audit_event
from backend.modules.documents.constants import ALLOWED_MIMES, MAX_UPLOAD_BYTES
from backend.modules.documents.models import Document
from backend.modules.documents.schemas import DocumentListResponse, DocumentResponse
from backend.modules.documents.service import (
    DocumentNotFoundError,
    DocumentService,
    DocumentValidationError,
    DuplicateDocumentError,
)
from backend.rag.retrieval import invalidate_bm25
from backend.rag.vector_store import FAISSVectorStore, get_vector_store

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])


def get_document_service(
    db: Session = Depends(get_db),
    storage: LocalFileStorage = Depends(get_storage),
) -> DocumentService:
    return DocumentService(db, storage, get_vector_store())


AdminOnly = Annotated[User, Depends(require_permissions(PermissionCode.DOCUMENTS_MANAGE))]
AdminReader = Annotated[User, Depends(require_permissions(PermissionCode.DOCUMENTS_READ))]


@router.get("", response_model=DocumentListResponse)
def list_documents(
    _: AdminReader,
    service: DocumentService = Depends(get_document_service),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=200),
    mime: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
) -> DocumentListResponse:
    items, total = service.list_documents(
        limit=limit,
        offset=offset,
        search=search,
        mime=mime,
        status=status_filter,
    )
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=list[DocumentResponse],
    status_code=status.HTTP_201_CREATED,
)
async def upload_documents(
    actor: AdminOnly,
    files: list[UploadFile] = File(...),
    title: str | None = Form(default=None, max_length=255),
    service: DocumentService = Depends(get_document_service),
    db: Session = Depends(get_db),
) -> list[DocumentResponse]:
    if not files:
        raise HTTPException(status_code=400, detail="No files supplied")
    if len(files) > 10:
        raise HTTPException(status_code=400, detail="Upload at most 10 files at a time")

    audit = AuditService(db)
    results: list[Document] = []
    for upload in files:
        if upload.content_type not in ALLOWED_MIMES:
            raise HTTPException(
                status_code=415,
                detail=f"{upload.filename}: unsupported content-type {upload.content_type}",
            )
        content = await upload.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{upload.filename}: exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit",
            )
        try:
            document = service.ingest(
                uploader=actor,
                title=title or upload.filename or "Untitled",
                filename=upload.filename or "untitled",
                declared_mime=upload.content_type,
                content=content,
            )
        except DuplicateDocumentError as exc:
            raise HTTPException(
                status_code=409,
                detail={"message": str(exc), "existing_id": exc.existing_id},
            ) from exc
        except DocumentValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        results.append(document)
        audit_event(
            audit,
            actor=actor,
            action="DOCUMENT_UPLOAD",
            target=f"document:{document.id}",
            details={"filename": document.original_filename, "chunks": document.chunk_count},
        )

    invalidate_bm25()
    return [DocumentResponse.model_validate(doc) for doc in results]


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: str,
    _: AdminReader,
    service: DocumentService = Depends(get_document_service),
) -> DocumentResponse:
    try:
        return DocumentResponse.model_validate(service.get_document(document_id))
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc


@router.get("/{document_id}/download")
def download_document(
    document_id: str,
    _: AdminReader,
    service: DocumentService = Depends(get_document_service),
) -> Response:
    try:
        document = service.get_document(document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    content = service.read_bytes(document)
    quoted = urllib.parse.quote(document.original_filename)
    return Response(
        content=content,
        media_type=document.mime_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.post("/{document_id}/reprocess", response_model=DocumentResponse)
def reprocess_document(
    document_id: str,
    actor: AdminOnly,
    service: DocumentService = Depends(get_document_service),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    try:
        document = service.reprocess(document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    except DocumentValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_event(
        AuditService(db),
        actor=actor,
        action="DOCUMENT_REPROCESS",
        target=f"document:{document.id}",
        details={"chunks": document.chunk_count},
    )
    invalidate_bm25()
    return DocumentResponse.model_validate(document)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: str,
    actor: AdminOnly,
    service: DocumentService = Depends(get_document_service),
    db: Session = Depends(get_db),
) -> Response:
    try:
        service.delete(document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    audit_event(
        AuditService(db),
        actor=actor,
        action="DOCUMENT_DELETE",
        target=f"document:{document_id}",
        details={},
    )
    invalidate_bm25()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
