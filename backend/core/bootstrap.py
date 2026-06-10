"""Idempotent bootstrap for roles, permissions and the seed admin user."""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.constants import ROLE_PERMISSIONS, PermissionCode, RoleCode
from backend.auth.models import Permission, Role, User
from backend.auth.security import hash_password
from backend.core.config import settings
from backend.core.database import SessionLocal

logger = structlog.get_logger(__name__)


def seed_roles_and_permissions(db: Session) -> None:
    permission_by_code = {
        permission.code: permission
        for permission in db.scalars(select(Permission))
    }
    for code in PermissionCode:
        if code.value not in permission_by_code:
            permission = Permission(code=code.value, description=code.value)
            db.add(permission)
            db.flush()
            permission_by_code[code.value] = permission

    role_by_code = {role.code: role for role in db.scalars(select(Role))}
    for role_code, granted in ROLE_PERMISSIONS.items():
        role = role_by_code.get(role_code.value)
        if role is None:
            role = Role(code=role_code.value, name=role_code.value)
            db.add(role)
            db.flush()
            role_by_code[role_code.value] = role
        wanted = {permission_by_code[p.value] for p in granted}
        existing = set(role.permissions)
        if wanted != existing:
            role.permissions = list(wanted)
    db.commit()


def seed_admin_user(db: Session) -> None:
    email = settings.SEED_ADMIN_EMAIL.lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is not None:
        return
    admin_role = db.scalar(select(Role).where(Role.code == RoleCode.ADMIN.value))
    if admin_role is None:
        raise RuntimeError("Admin role not seeded — call seed_roles_and_permissions first")
    user = User(
        email=email,
        full_name="Portal Administrator",
        password_hash=hash_password(settings.SEED_ADMIN_PASSWORD),
        is_active=True,
        is_superuser=True,
        must_change_password=settings.ENVIRONMENT in {"local", "test"} is False,
        password_changed_at=datetime.now(UTC),
        roles=[admin_role],
    )
    db.add(user)
    db.commit()
    logger.info("seed_admin_created", email=email)


def bootstrap_on_startup() -> None:
    if settings.ENVIRONMENT == "test":
        return  # tests seed manually
    db = SessionLocal()
    try:
        seed_roles_and_permissions(db)
        seed_admin_user(db)
    finally:
        db.close()
