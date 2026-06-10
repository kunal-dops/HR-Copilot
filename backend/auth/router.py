from __future__ import annotations

import structlog
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from slowapi import Limiter
from slowapi.util import get_remote_address

from backend.auth.cookies import REFRESH_COOKIE, clear_session_cookies, set_session_cookies
from backend.auth.dependencies import get_auth_service, get_current_user, require_csrf
from backend.auth.models import User
from backend.auth.schemas import (
    ChangePasswordRequest,
    CurrentUserResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    ResetPasswordRequest,
    RoleResponse,
)
from backend.auth.service import (
    AccountLockedError,
    AuthenticationError,
    AuthService,
    PasswordPolicyError,
    build_login_response,
)
from backend.core.config import settings
from backend.modules.audit.service import AuditService, audit_event

logger = structlog.get_logger(__name__)
limiter = Limiter(key_func=get_remote_address)
router = APIRouter(prefix="/auth", tags=["authentication"])


def _current_user_view(user: User) -> CurrentUserResponse:
    permissions = sorted(
        {permission.code for role in user.roles for permission in role.permissions}
    )
    return CurrentUserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        must_change_password=user.must_change_password,
        roles=[RoleResponse.model_validate(role) for role in user.roles],
        permissions=permissions,
    )


@router.post("/login", response_model=LoginResponse)
@limiter.limit("10/minute")
def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
) -> LoginResponse:
    try:
        user, tokens, csrf = service.authenticate(str(payload.email), payload.password)
    except AccountLockedError as exc:
        from datetime import UTC, datetime as _dt

        retry_seconds = max(int((exc.until - _dt.now(UTC)).total_seconds()), 0)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account is temporarily locked. Try again later.",
            headers={"Retry-After": str(retry_seconds)},
        )
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    set_session_cookies(
        response,
        access_token=tokens.access_token,
        access_expires_at=tokens.access_expires_at,
        refresh_token=tokens.refresh_token,
        refresh_expires_at=tokens.refresh_expires_at,
        csrf_token=csrf,
    )
    audit_event(
        AuditService(service.db, request),
        actor=user,
        action="AUTH_LOGIN",
        target=user.email,
        details={"remember_me": payload.remember_me},
    )
    return build_login_response(user, csrf, tokens.access_expires_at)


@router.post("/refresh", response_model=LoginResponse)
def refresh(
    request: Request,
    response: Response,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    service: AuthService = Depends(get_auth_service),
) -> LoginResponse:
    if not refresh_cookie:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No session")
    try:
        user, tokens, csrf = service.refresh(refresh_cookie)
    except AuthenticationError:
        clear_session_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    set_session_cookies(
        response,
        access_token=tokens.access_token,
        access_expires_at=tokens.access_expires_at,
        refresh_token=tokens.refresh_token,
        refresh_expires_at=tokens.refresh_expires_at,
        csrf_token=csrf,
    )
    return build_login_response(user, csrf, tokens.access_expires_at)


@router.post("/logout", response_model=MessageResponse, dependencies=[Depends(require_csrf)])
def logout(
    response: Response,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    service: AuthService = Depends(get_auth_service),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    service.logout(refresh_cookie)
    clear_session_cookies(response)
    audit_event(
        AuditService(service.db),
        actor=current_user,
        action="AUTH_LOGOUT",
        target=current_user.email,
        details={},
    )
    return MessageResponse(message="logged out")


@router.get("/me", response_model=CurrentUserResponse)
def me(current_user: User = Depends(get_current_user)) -> CurrentUserResponse:
    return _current_user_view(current_user)


@router.post(
    "/change-password",
    response_model=MessageResponse,
    dependencies=[Depends(require_csrf)],
)
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    try:
        service.change_password(current_user, payload)
    except AuthenticationError:
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    clear_session_cookies(response)
    return MessageResponse(message="Password updated. Sign in again.")


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
@limiter.limit("5/minute")
def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    service: AuthService = Depends(get_auth_service),
) -> ForgotPasswordResponse:
    token = service.request_password_reset(str(payload.email))
    audit_event(
        AuditService(service.db, request),
        actor=None,
        action="AUTH_PASSWORD_RESET_REQUEST",
        target=str(payload.email),
        details={"granted": token is not None},
    )
    if token is None:
        # Always answer the same to avoid email enumeration.
        return ForgotPasswordResponse(sent=True, debug_token=None)
    debug = token if settings.ENVIRONMENT in {"local", "test"} else None
    return ForgotPasswordResponse(sent=True, debug_token=debug)


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit("10/minute")
def reset_password(
    request: Request,
    payload: ResetPasswordRequest,
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    try:
        user = service.consume_password_reset(payload.token, payload.new_password)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except AuthenticationError:
        raise HTTPException(status_code=400, detail="Invalid or expired token")
    audit_event(
        AuditService(service.db, request),
        actor=user,
        action="AUTH_PASSWORD_RESET",
        target=user.email,
        details={},
    )
    return MessageResponse(message="Password reset. Please sign in.")
