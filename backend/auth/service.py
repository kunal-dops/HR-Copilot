from __future__ import annotations

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth.constants import (
    LOCKOUT_THRESHOLD,
    LOCKOUT_WINDOW_SECONDS,
    PASSWORD_RESET_TTL_MINUTES,
    RoleCode,
)
from backend.auth.models import PasswordResetToken, RefreshToken, Role, User
from backend.auth.schemas import (
    ChangePasswordRequest,
    LoginResponse,
    SignupRequest,
)
from backend.auth.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_csrf_token,
    generate_reset_token,
    hash_password,
    hash_token_identifier,
    validate_password_strength,
    verify_password,
)

logger = structlog.get_logger(__name__)


class AuthenticationError(Exception):
    """Credentials, refresh token, or reset token could not be authenticated."""


class AccountLockedError(AuthenticationError):
    def __init__(self, until: datetime):
        super().__init__("Account is temporarily locked")
        self.until = until


class EmailAlreadyRegisteredError(Exception):
    pass


class RoleConfigurationError(Exception):
    pass


class PasswordPolicyError(ValueError):
    pass


class TokenPair:
    __slots__ = ("access_token", "access_expires_at", "refresh_token", "refresh_expires_at")

    def __init__(
        self,
        access_token: str,
        access_expires_at: datetime,
        refresh_token: str,
        refresh_expires_at: datetime,
    ):
        self.access_token = access_token
        self.access_expires_at = access_expires_at
        self.refresh_token = refresh_token
        self.refresh_expires_at = refresh_expires_at


class AuthService:
    def __init__(self, db: Session):
        self.db = db

    # ---------------- signup / login ----------------

    def signup(self, request: SignupRequest, role: RoleCode = RoleCode.EMPLOYEE) -> User:
        email = request.email.lower()
        if self.db.scalar(select(User).where(User.email == email)):
            raise EmailAlreadyRegisteredError
        target_role = self.db.scalar(select(Role).where(Role.code == role.value))
        if target_role is None:
            raise RoleConfigurationError(f"{role.value} role is not configured")
        try:
            password_hash = hash_password(request.password)
        except ValueError as exc:
            raise PasswordPolicyError(str(exc)) from exc

        user = User(
            email=email,
            full_name=request.full_name.strip(),
            password_hash=password_hash,
            password_changed_at=datetime.now(UTC),
            roles=[target_role],
        )
        self.db.add(user)
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise EmailAlreadyRegisteredError from exc
        self.db.refresh(user)
        return user

    def authenticate(self, email: str, password: str) -> tuple[User, TokenPair, str]:
        user = self.db.scalar(select(User).where(User.email == email.lower()))
        if user is None or not user.is_active:
            raise AuthenticationError
        now = datetime.now(UTC)
        if user.locked_until is not None and _as_utc(user.locked_until) > now:
            raise AccountLockedError(_as_utc(user.locked_until))
        if not verify_password(password, user.password_hash):
            self._register_failure(user, now)
            raise AuthenticationError
        self._register_success(user, now)
        token_pair = self._issue_token_pair(user)
        csrf = generate_csrf_token()
        self.db.commit()
        return user, token_pair, csrf

    def _register_failure(self, user: User, now: datetime) -> None:
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= LOCKOUT_THRESHOLD:
            user.locked_until = now + timedelta(seconds=LOCKOUT_WINDOW_SECONDS)
            user.failed_login_count = 0
            logger.warning("account_locked", user_id=user.id, until=user.locked_until.isoformat())
        self.db.commit()

    def _register_success(self, user: User, now: datetime) -> None:
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now

    # ---------------- session lifecycle ----------------

    def refresh(self, refresh_token: str) -> tuple[User, TokenPair, str]:
        try:
            payload = decode_token(refresh_token, "refresh")
        except ValueError as exc:
            raise AuthenticationError from exc

        token_hash = hash_token_identifier(str(payload["jti"]))
        stored = self.db.scalar(
            select(RefreshToken).where(RefreshToken.jti_hash == token_hash).with_for_update()
        )
        now = datetime.now(UTC)
        if (
            stored is None
            or stored.revoked_at is not None
            or _as_utc(stored.expires_at) <= now
        ):
            # Detect reuse: revoke the entire chain if we see a token we already marked revoked.
            if stored is not None and stored.revoked_at is not None:
                self._revoke_all(stored.user_id, reason="reuse_detected")
            raise AuthenticationError

        user = stored.user
        if not user.is_active or user.id != payload["sub"]:
            raise AuthenticationError

        new_pair = self._issue_token_pair(user)
        stored.revoked_at = now
        stored.replaced_by_jti_hash = hash_token_identifier(_extract_jti(new_pair.refresh_token))
        csrf = generate_csrf_token()
        self.db.commit()
        return user, new_pair, csrf

    def logout(self, refresh_token: str | None) -> None:
        if not refresh_token:
            return
        try:
            payload = decode_token(refresh_token, "refresh")
        except ValueError:
            return
        token_hash = hash_token_identifier(str(payload["jti"]))
        stored = self.db.scalar(select(RefreshToken).where(RefreshToken.jti_hash == token_hash))
        if stored is not None and stored.revoked_at is None:
            stored.revoked_at = datetime.now(UTC)
            self.db.commit()

    def _revoke_all(self, user_id: str, *, reason: str) -> None:
        now = datetime.now(UTC)
        for token in self.db.scalars(
            select(RefreshToken).where(
                RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
            )
        ):
            token.revoked_at = now
        logger.warning("refresh_chain_revoked", user_id=user_id, reason=reason)
        self.db.commit()

    # ---------------- passwords ----------------

    def change_password(self, user: User, request: ChangePasswordRequest) -> None:
        if not verify_password(request.current_password, user.password_hash):
            raise AuthenticationError
        try:
            user.password_hash = hash_password(request.new_password)
        except ValueError as exc:
            raise PasswordPolicyError(str(exc)) from exc
        user.password_changed_at = datetime.now(UTC)
        user.must_change_password = False
        self._revoke_all(user.id, reason="password_changed")

    def request_password_reset(self, email: str) -> str | None:
        user = self.db.scalar(select(User).where(User.email == email.lower()))
        if user is None or not user.is_active:
            return None
        raw, hashed = generate_reset_token()
        token = PasswordResetToken(
            user_id=user.id,
            token_hash=hashed,
            expires_at=datetime.now(UTC) + timedelta(minutes=PASSWORD_RESET_TTL_MINUTES),
        )
        self.db.add(token)
        self.db.commit()
        return raw

    def consume_password_reset(self, raw_token: str, new_password: str) -> User:
        hashed = hash_token_identifier(raw_token)
        token = self.db.scalar(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == hashed)
        )
        now = datetime.now(UTC)
        if (
            token is None
            or token.consumed_at is not None
            or _as_utc(token.expires_at) <= now
        ):
            raise AuthenticationError
        user = token.user
        try:
            validate_password_strength(new_password)
        except ValueError as exc:
            raise PasswordPolicyError(str(exc)) from exc
        user.password_hash = hash_password(new_password)
        user.password_changed_at = now
        user.must_change_password = False
        token.consumed_at = now
        self._revoke_all(user.id, reason="password_reset")
        self.db.commit()
        self.db.refresh(user)
        return user

    # ---------------- queries ----------------

    def list_users(self, *, limit: int = 50, offset: int = 0) -> list[User]:
        stmt = select(User).order_by(User.email).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).unique())

    # ---------------- internals ----------------

    def _issue_token_pair(self, user: User) -> TokenPair:
        roles = sorted(role.code for role in user.roles)
        permissions = sorted(
            {permission.code for role in user.roles for permission in role.permissions}
        )
        access, access_expires_at = create_access_token(user.id, roles, permissions)
        refresh, jti, refresh_expires_at = create_refresh_token(user.id)
        self.db.add(
            RefreshToken(
                user_id=user.id,
                jti_hash=hash_token_identifier(jti),
                expires_at=refresh_expires_at,
            )
        )
        return TokenPair(
            access_token=access,
            access_expires_at=access_expires_at,
            refresh_token=refresh,
            refresh_expires_at=refresh_expires_at,
        )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _extract_jti(refresh_token: str) -> str:
    return str(decode_token(refresh_token, "refresh")["jti"])


def build_login_response(user: User, csrf: str, expires_at: datetime) -> LoginResponse:
    from backend.auth.schemas import CurrentUserResponse, RoleResponse

    permissions = sorted(
        {permission.code for role in user.roles for permission in role.permissions}
    )
    return LoginResponse(
        user=CurrentUserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            is_active=user.is_active,
            is_superuser=user.is_superuser,
            must_change_password=user.must_change_password,
            roles=[RoleResponse.model_validate(role) for role in user.roles],
            permissions=permissions,
        ),
        access_token_expires_at=expires_at,
        csrf_token=csrf,
    )
