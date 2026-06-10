from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.modules.chat.models import ChatLog, ChatMessage, ChatSession
from backend.services.llm import LLMAnswer


def _title_from_question(question: str) -> str:
    cleaned = " ".join(question.split())
    return (cleaned[:57] + "…") if len(cleaned) > 60 else (cleaned or "New chat")


class ChatHistoryService:
    """Persistence for public, unauthenticated chat conversations.

    Conversations are addressed by an unguessable ``session_id`` and grouped
    per browser by ``client_id`` — no login required.
    """

    def __init__(self, db: Session):
        self.db = db

    def get_session(self, session_id: str) -> ChatSession | None:
        return self.db.scalar(select(ChatSession).where(ChatSession.session_id == session_id))

    def get_or_create_session(
        self,
        session_id: str | None,
        client_id: str | None,
        *,
        first_question: str | None = None,
    ) -> ChatSession:
        if session_id:
            existing = self.get_session(session_id)
            if existing is not None:
                return existing
        session = ChatSession(
            session_id=session_id or str(uuid4()),
            client_id=client_id,
            title=_title_from_question(first_question or "New chat"),
        )
        self.db.add(session)
        self.db.flush()
        return session

    def record_exchange(
        self,
        session: ChatSession,
        question: str,
        answer: LLMAnswer,
        *,
        regenerate: bool = False,
    ) -> None:
        source_dicts = [s.as_dict() for s in answer.sources]

        if regenerate:
            last_assistant = self.db.scalar(
                select(ChatMessage)
                .where(ChatMessage.session_id == session.session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.created_at.desc())
            )
            if last_assistant is not None:
                last_assistant.content = answer.answer
                last_assistant.sources = source_dicts
                last_assistant.confidence = answer.confidence
            else:
                self.db.add(self._assistant_message(session, answer, source_dicts))
        else:
            self.db.add(
                ChatMessage(
                    session_id=session.session_id,
                    role="user",
                    content=question,
                    sources=[],
                )
            )
            self.db.add(self._assistant_message(session, answer, source_dicts))

        # Append-only monitoring log (one row per Q&A, including regenerations).
        self.db.add(
            ChatLog(
                session_id=session.session_id,
                query=question,
                response=answer.answer,
                sources=source_dicts,
            )
        )
        # Touch the session so the sidebar can order by recency.
        session.updated_at = datetime.now(UTC)
        self.db.commit()

    @staticmethod
    def _assistant_message(session: ChatSession, answer: LLMAnswer, source_dicts: list) -> ChatMessage:
        return ChatMessage(
            session_id=session.session_id,
            role="assistant",
            content=answer.answer,
            sources=source_dicts,
            confidence=answer.confidence,
        )

    def list_sessions(self, client_id: str, limit: int = 100) -> list[dict]:
        sessions = list(
            self.db.scalars(
                select(ChatSession)
                .where(ChatSession.client_id == client_id)
                .order_by(ChatSession.updated_at.desc())
                .limit(limit)
            )
        )
        out: list[dict] = []
        for s in sessions:
            count = int(
                self.db.scalar(
                    select(func.count(ChatMessage.id)).where(ChatMessage.session_id == s.session_id)
                )
                or 0
            )
            last = self.db.scalar(
                select(ChatMessage.content)
                .where(ChatMessage.session_id == s.session_id, ChatMessage.role == "user")
                .order_by(ChatMessage.created_at.desc())
            )
            out.append(
                {
                    "session_id": s.session_id,
                    "title": s.title,
                    "created_at": s.created_at,
                    "updated_at": s.updated_at,
                    "message_count": count,
                    "preview": (last[:120] if last else None),
                }
            )
        return out

    def get_messages(self, session_id: str) -> list[ChatMessage]:
        return list(
            self.db.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at)
            )
        )

    def rename_session(self, session_id: str, title: str) -> ChatSession | None:
        session = self.get_session(session_id)
        if session is None:
            return None
        session.title = title.strip()[:255] or "New chat"
        self.db.commit()
        return session

    def delete_session(self, session_id: str) -> bool:
        session = self.get_session(session_id)
        if session is None:
            return False
        self.db.delete(session)
        self.db.commit()
        return True

    # --- Admin monitoring ---

    def list_logs(
        self,
        *,
        limit: int,
        offset: int,
        search: str | None = None,
        session_id: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> tuple[list[ChatLog], int]:
        stmt = select(ChatLog)
        count_stmt = select(func.count(ChatLog.id))
        conditions = []
        if search:
            like = f"%{search.lower()}%"
            conditions.append(
                func.lower(ChatLog.query).like(like) | func.lower(ChatLog.response).like(like)
            )
        if session_id:
            conditions.append(ChatLog.session_id == session_id)
        if date_from is not None:
            conditions.append(ChatLog.created_at >= date_from)
        if date_to is not None:
            conditions.append(ChatLog.created_at <= date_to)
        for cond in conditions:
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        stmt = stmt.order_by(ChatLog.created_at.desc()).limit(limit).offset(offset)
        items = list(self.db.scalars(stmt))
        total = int(self.db.scalar(count_stmt) or 0)
        return items, total
