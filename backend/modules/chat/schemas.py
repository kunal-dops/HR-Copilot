from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CitationModel(BaseModel):
    document: str
    page: int | None = None
    section: str | None = None
    score: float = 0.0


class ChatQuery(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=36)
    client_id: str | None = Field(default=None, max_length=36)
    regenerate: bool = False


class ChatResponse(BaseModel):
    answer: str
    confidence: float
    sources: list[CitationModel]
    fallback: bool
    session_id: str


class ChatMessageModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    content: str
    sources: list[CitationModel] = Field(default_factory=list)
    confidence: float | None = None
    created_at: datetime


class ChatSessionSummary(BaseModel):
    session_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int
    preview: str | None = None


class ChatSessionListResponse(BaseModel):
    items: list[ChatSessionSummary]


class ChatSessionDetail(BaseModel):
    session_id: str
    title: str
    created_at: datetime
    messages: list[ChatMessageModel]


class RenameSessionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class MessageResponse(BaseModel):
    message: str


# --- Admin monitoring ---


class ChatLogModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str | None
    query: str
    response: str
    sources: list[CitationModel] = Field(default_factory=list)
    created_at: datetime


class ChatLogListResponse(BaseModel):
    items: list[ChatLogModel]
    total: int
    limit: int
    offset: int
