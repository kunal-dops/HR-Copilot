"""Cookie helpers for session auth.

Two cookies are issued:
  - access token (short-lived, HttpOnly)
  - refresh token (longer-lived, HttpOnly, restricted path)
And one client-readable CSRF token (NOT HttpOnly) so the SPA can echo it back
in an `X-CSRF-Token` header for state-changing requests (double-submit pattern).
"""

from __future__ import annotations

from datetime import datetime

from fastapi import Response

from backend.core.config import settings

ACCESS_COOKIE = "hr_access"
REFRESH_COOKIE = "hr_refresh"
CSRF_COOKIE = "hr_csrf"


def _common_kwargs() -> dict:
    in_prod = settings.ENVIRONMENT in {"staging", "production"}
    return {
        "httponly": True,
        "secure": in_prod,
        "samesite": "lax",
    }


def set_session_cookies(
    response: Response,
    *,
    access_token: str,
    access_expires_at: datetime,
    refresh_token: str,
    refresh_expires_at: datetime,
    csrf_token: str,
) -> None:
    now = datetime.now(access_expires_at.tzinfo)
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        max_age=int((access_expires_at - now).total_seconds()),
        path="/",
        **_common_kwargs(),
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=int((refresh_expires_at - now).total_seconds()),
        path=f"{settings.API_V1_STR}/auth",
        **_common_kwargs(),
    )
    in_prod = settings.ENVIRONMENT in {"staging", "production"}
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=int((access_expires_at - now).total_seconds()),
        path="/",
        httponly=False,
        secure=in_prod,
        samesite="lax",
    )


def clear_session_cookies(response: Response) -> None:
    in_prod = settings.ENVIRONMENT in {"staging", "production"}
    common = {"secure": in_prod, "samesite": "lax"}
    response.delete_cookie(ACCESS_COOKIE, path="/", httponly=True, **common)
    response.delete_cookie(REFRESH_COOKIE, path=f"{settings.API_V1_STR}/auth", httponly=True, **common)
    response.delete_cookie(CSRF_COOKIE, path="/", httponly=False, **common)
