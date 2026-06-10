from __future__ import annotations

from typing import Any

import structlog
from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth.models import User
from backend.modules.audit.models import AuditLog

logger = structlog.get_logger(__name__)


class AuditService:
    def __init__(self, db: Session, request: Request | None = None):
        self.db = db
        self.request = request

    def record(
        self,
        *,
        action: str,
        actor: User | None,
        target: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        ip = None
        ua = None
        request_id = None
        if self.request is not None:
            ip = (self.request.client.host if self.request.client else None) or self.request.headers.get(
                "x-forwarded-for", ""
            ).split(",")[0].strip() or None
            ua = self.request.headers.get("user-agent")
            request_id = self.request.headers.get("x-request-id")
        entry = AuditLog(
            actor_id=actor.id if actor is not None else None,
            action=action,
            target=target,
            ip_address=ip,
            user_agent=ua[:255] if ua else None,
            request_id=request_id,
            details=details or {},
        )
        self.db.add(entry)
        self.db.flush()
        logger.info("audit", action=action, actor_id=getattr(actor, "id", None), target=target)
        return entry

    def list(
        self,
        *,
        limit: int,
        offset: int,
        action: str | None,
        actor_id: str | None,
    ) -> tuple[list[AuditLog], int]:
        stmt = select(AuditLog)
        count_stmt = select(func.count(AuditLog.id))
        if action:
            stmt = stmt.where(AuditLog.action == action)
            count_stmt = count_stmt.where(AuditLog.action == action)
        if actor_id:
            stmt = stmt.where(AuditLog.actor_id == actor_id)
            count_stmt = count_stmt.where(AuditLog.actor_id == actor_id)
        stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
        items = list(self.db.scalars(stmt).unique())
        total = int(self.db.scalar(count_stmt) or 0)
        return items, total


def audit_event(
    service: AuditService,
    *,
    actor: User | None,
    action: str,
    target: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = service.record(action=action, actor=actor, target=target, details=details)
    service.db.commit()
    return entry
