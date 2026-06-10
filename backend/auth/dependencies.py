from __future__ import annotations

from collections.abc import Callable

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.cookies import ACCESS_COOKIE, CSRF_COOKIE
from backend.auth.models import User
from backend.auth.security import decode_token
from backend.auth.service import AuthService
from backend.core.database import get_db


def get_auth_service(db: Session = Depends(get_db)) -> AuthService:
    return AuthService(db)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Cookie"},
    )


def get_current_user_optional(
    db: Session = Depends(get_db),
    access_cookie: str | None = Cookie(default=None, alias=ACCESS_COOKIE),
) -> User | None:
    if not access_cookie:
        return None
    try:
        payload = decode_token(access_cookie, "access")
    except ValueError:
        return None
    user = db.scalar(select(User).where(User.id == payload["sub"]))
    if user is None or not user.is_active:
        return None
    return user


def get_current_user(
    user: User | None = Depends(get_current_user_optional),
) -> User:
    if user is None:
        raise _unauthorized()
    return user


def require_csrf(
    request: Request,
    csrf_cookie: str | None = Cookie(default=None, alias=CSRF_COOKIE),
) -> None:
    """Double-submit CSRF check for state-changing requests."""

    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return
    header_value = request.headers.get("x-csrf-token")
    if not csrf_cookie or not header_value or header_value != csrf_cookie:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token missing or invalid")


def require_permissions(*required: str) -> Callable[[User], User]:
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.is_superuser:
            return current_user
        granted = {
            permission.code
            for role in current_user.roles
            for permission in role.permissions
        }
        if not set(required).issubset(granted):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return dependency


def require_roles(*allowed: str) -> Callable[[User], User]:
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.is_superuser:
            return current_user
        assigned = {role.code for role in current_user.roles}
        if not assigned.intersection(allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role permissions",
            )
        return current_user

    return dependency
