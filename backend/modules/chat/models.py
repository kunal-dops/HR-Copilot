from __future__ import annotations

from typing import Any

from sqlalchemy import ForeignKey, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ChatSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One conversation thread.

    ``session_id`` is the public, unguessable capability token the browser
    uses to address a conversation (no login required). ``client_id`` is the
    per-browser owner token (kept in localStorage) so the sidebar can list a
    visitor's own conversations without authentication.
    """

    __tablename__ = "chat_sessions"

    session_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    client_id: Mapped[str | None] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="New chat")

    messages: Mapped[list[ChatMessage]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChatMessage.created_at",
    )


class ChatMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single turn (user or assistant) inside a conversation."""

    __tablename__ = "chat_messages"

    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("chat_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[float | None] = mapped_column()

    session: Mapped[ChatSession] = relationship(back_populates="messages")


class ChatLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only record of every question/answer pair for admin monitoring."""

    __tablename__ = "chat_logs"

    session_id: Mapped[str | None] = mapped_column(String(36), index=True)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    response: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)


Index("ix_chat_messages_session_created", ChatMessage.session_id, ChatMessage.created_at)
