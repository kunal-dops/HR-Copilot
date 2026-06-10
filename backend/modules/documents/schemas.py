from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UploaderSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    full_name: str


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    original_filename: str
    mime_type: str
    extension: str
    size_bytes: int
    status: str
    chunk_count: int
    failure_reason: str | None
    indexed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    uploader: UploaderSummary


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class DocumentChunkPreview(BaseModel):
    ordinal: int
    page_number: int | None
    section: str | None
    excerpt: str
