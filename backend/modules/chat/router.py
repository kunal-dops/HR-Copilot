from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user_optional
from backend.auth.models import User
from backend.core.database import get_db
from backend.modules.audit.service import AuditService, audit_event
from backend.modules.chat.schemas import (
    ChatMessageModel,
    ChatQuery,
    ChatResponse,
    ChatSessionDetail,
    ChatSessionListResponse,
    ChatSessionSummary,
    CitationModel,
    MessageResponse,
    RenameSessionRequest,
)
from backend.modules.chat.service import ChatHistoryService
from backend.rag.retrieval import retrieve_for_query
from backend.services.llm import LLMAnswer, get_llm_provider

logger = structlog.get_logger(__name__)
limiter = Limiter(key_func=get_remote_address)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/query", response_model=ChatResponse)
@limiter.limit("30/minute")
async def query_copilot(
    request: Request,
    payload: ChatQuery,
    db: Session = Depends(get_db),
    actor: User | None = Depends(get_current_user_optional),
) -> ChatResponse:
    question = payload.message.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty message")

    bundle = retrieve_for_query(db, question, top_k=5)
    contexts = [
        {"text": c.text, "metadata": c.metadata, "score": c.score} for c in bundle.chunks
    ]
    provider = get_llm_provider()
    try:
        answer: LLMAnswer = await provider.generate(
            question, contexts, summary=bundle.intent.is_summary
        )
    except Exception as exc:
        logger.exception("llm_generation_failed", error=str(exc))
        raise HTTPException(status_code=500, detail="Knowledge assistant temporarily unavailable")

    # Persist the conversation (public, no login required).
    history = ChatHistoryService(db)
    session = history.get_or_create_session(
        payload.session_id, payload.client_id, first_question=question
    )
    history.record_exchange(session, question, answer, regenerate=payload.regenerate)

    audit_event(
        AuditService(db, request),
        actor=actor,
        action="CHAT_QUERY",
        target=f"session:{session.session_id}",
        details={
            "question_length": len(question),
            "contexts_used": len(contexts),
            "confidence": answer.confidence,
            "fallback": answer.fallback,
        },
    )
    return ChatResponse(
        answer=answer.answer,
        confidence=answer.confidence,
        sources=[CitationModel(**s.as_dict()) for s in answer.sources],
        fallback=answer.fallback,
        session_id=session.session_id,
    )


@router.get("/sessions", response_model=ChatSessionListResponse)
def list_sessions(
    client_id: str,
    db: Session = Depends(get_db),
) -> ChatSessionListResponse:
    history = ChatHistoryService(db)
    items = history.list_sessions(client_id)
    return ChatSessionListResponse(
        items=[ChatSessionSummary(**item) for item in items]
    )


@router.get("/sessions/{session_id}", response_model=ChatSessionDetail)
def get_session(
    session_id: str,
    db: Session = Depends(get_db),
) -> ChatSessionDetail:
    history = ChatHistoryService(db)
    session = history.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = history.get_messages(session_id)
    return ChatSessionDetail(
        session_id=session.session_id,
        title=session.title,
        created_at=session.created_at,
        messages=[ChatMessageModel.model_validate(m) for m in messages],
    )


@router.patch("/sessions/{session_id}", response_model=ChatSessionSummary)
def rename_session(
    session_id: str,
    payload: RenameSessionRequest,
    db: Session = Depends(get_db),
) -> ChatSessionSummary:
    history = ChatHistoryService(db)
    session = history.rename_session(session_id, payload.title)
    if session is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ChatSessionSummary(
        session_id=session.session_id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        message_count=len(history.get_messages(session_id)),
        preview=None,
    )


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
def delete_session(
    session_id: str,
    db: Session = Depends(get_db),
) -> MessageResponse:
    history = ChatHistoryService(db)
    if not history.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return MessageResponse(message="deleted")
