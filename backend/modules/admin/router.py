from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth.constants import PermissionCode
from backend.auth.dependencies import require_permissions
from backend.auth.models import User
from backend.core.database import get_db
from backend.modules.admin.schemas import (
    AdminUserListResponse,
    AdminUserResponse,
    DashboardStatsResponse,
)
from backend.modules.audit.models import AuditLog
from backend.modules.audit.schemas import AuditLogListResponse, AuditLogResponse
from backend.modules.audit.service import AuditService
from backend.modules.chat.schemas import ChatLogListResponse, ChatLogModel
from backend.modules.chat.service import ChatHistoryService
from backend.modules.documents.models import Document

router = APIRouter(prefix="/admin", tags=["admin"])


AdminReader = Annotated[User, Depends(require_permissions(PermissionCode.DOCUMENTS_READ))]
AuditReader = Annotated[User, Depends(require_permissions(PermissionCode.AUDIT_READ))]
UserReader = Annotated[User, Depends(require_permissions(PermissionCode.USERS_READ))]


@router.get("/dashboard/stats", response_model=DashboardStatsResponse)
def dashboard_stats(
    _: AdminReader,
    db: Session = Depends(get_db),
) -> DashboardStatsResponse:
    total_documents = int(db.scalar(select(func.count(Document.id))) or 0)
    active_documents = int(
        db.scalar(select(func.count(Document.id)).where(Document.status == "INDEXED")) or 0
    )
    total_chunks = int(db.scalar(select(func.coalesce(func.sum(Document.chunk_count), 0))) or 0)
    total_users = int(db.scalar(select(func.count(User.id))) or 0)
    total_uploads = int(
        db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "DOCUMENT_UPLOAD")) or 0
    )
    total_chat_queries = int(
        db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "CHAT_QUERY")) or 0
    )
    last_upload_at = db.scalar(select(func.max(Document.created_at)))
    last_chat_at = db.scalar(
        select(func.max(AuditLog.created_at)).where(AuditLog.action == "CHAT_QUERY")
    )
    return DashboardStatsResponse(
        total_documents=total_documents,
        total_uploads=total_uploads,
        active_documents=active_documents,
        total_chunks=total_chunks,
        total_chat_queries=total_chat_queries,
        total_users=total_users,
        last_upload_at=last_upload_at,
        last_chat_at=last_chat_at,
    )


@router.get("/users", response_model=AdminUserListResponse)
def list_users(
    _: UserReader,
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=200),
) -> AdminUserListResponse:
    stmt = select(User)
    count_stmt = select(func.count(User.id))
    if search:
        like = f"%{search.lower()}%"
        stmt = stmt.where(
            func.lower(User.email).like(like) | func.lower(User.full_name).like(like)
        )
        count_stmt = count_stmt.where(
            func.lower(User.email).like(like) | func.lower(User.full_name).like(like)
        )
    stmt = stmt.order_by(User.email).limit(limit).offset(offset)
    items = list(db.scalars(stmt).unique())
    total = int(db.scalar(count_stmt) or 0)
    return AdminUserListResponse(
        items=[
            AdminUserResponse(
                id=u.id,
                email=u.email,
                full_name=u.full_name,
                is_active=u.is_active,
                is_superuser=u.is_superuser,
                must_change_password=u.must_change_password,
                locked_until=u.locked_until,
                last_login_at=u.last_login_at,
                created_at=u.created_at,
                roles=[role.code for role in u.roles],
            )
            for u in items
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/audit-logs", response_model=AuditLogListResponse)
def list_audit_logs(
    _: AuditReader,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=80),
    actor_id: str | None = Query(default=None, max_length=36),
) -> AuditLogListResponse:
    audit = AuditService(db)
    items, total = audit.list(limit=limit, offset=offset, action=action, actor_id=actor_id)
    return AuditLogListResponse(
        items=[AuditLogResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


def _parse_date(value: str | None, *, end_of_day: bool = False) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return None
    if end_of_day and parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return parsed


@router.get("/chat-logs", response_model=ChatLogListResponse)
def list_chat_logs(
    _: AuditReader,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=200),
    session_id: str | None = Query(default=None, max_length=36),
    date_from: str | None = Query(default=None, max_length=32),
    date_to: str | None = Query(default=None, max_length=32),
) -> ChatLogListResponse:
    history = ChatHistoryService(db)
    items, total = history.list_logs(
        limit=limit,
        offset=offset,
        search=search,
        session_id=session_id,
        date_from=_parse_date(date_from),
        date_to=_parse_date(date_to, end_of_day=True),
    )
    return ChatLogListResponse(
        items=[ChatLogModel.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
