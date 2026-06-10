from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from backend.api.router import api_router
from backend.core.bootstrap import bootstrap_on_startup
from backend.core.config import settings
from backend.core.logging import configure_logging
from backend.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from backend.core.redis import create_redis_client


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.redis = create_redis_client(settings)
    structlog.get_logger("application").info("application_started", env=settings.ENVIRONMENT)
    try:
        bootstrap_on_startup()
    except Exception as exc:
        structlog.get_logger("application").error("bootstrap_failed", error=str(exc))
        if settings.ENVIRONMENT in {"staging", "production"}:
            raise
    yield
    await app.state.redis.aclose()
    structlog.get_logger("application").info("application_stopped")


def create_application() -> FastAPI:
    configure_logging(settings)
    limiter = Limiter(key_func=get_remote_address)

    application = FastAPI(
        title=settings.PROJECT_NAME,
        version="1.0.0",
        debug=settings.DEBUG,
        lifespan=lifespan,
        docs_url="/docs" if settings.ENVIRONMENT != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.ENVIRONMENT != "production" else None,
    )
    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["authorization", "content-type", "x-csrf-token", "x-request-id"],
    )
    application.include_router(api_router, prefix=settings.API_V1_STR)

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        structlog.get_logger("error").exception(
            "unhandled_exception", path=request.url.path
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
    if frontend_dir.is_dir():
        _register_frontend(application, frontend_dir)

    return application


def _register_frontend(application: FastAPI, frontend_dir: Path) -> None:
    """Wire up the two independent frontends.

    Public pages (``/`` and ``/chat``) require no authentication; the admin
    panel lives entirely under ``/admin``. Static assets (CSS/JS) are served
    from ``/static``; every page route below returns an HTML shell that pulls
    those assets in. The admin catch-all serves a single-page app, so deep
    links such as ``/admin/documents`` survive a hard refresh.
    """

    application.mount(
        "/static", StaticFiles(directory=str(frontend_dir)), name="static"
    )

    def page(*parts: str) -> FileResponse:
        return FileResponse(str(frontend_dir.joinpath(*parts)))

    # --- Public (no auth) ---
    @application.get("/", include_in_schema=False)
    def home_page() -> FileResponse:
        return page("index.html")

    @application.get("/chat", include_in_schema=False)
    def public_chat_page() -> FileResponse:
        return page("chat.html")

    # --- Admin (auth enforced client-side + by the admin APIs) ---
    @application.get("/admin", include_in_schema=False)
    def admin_root() -> RedirectResponse:
        return RedirectResponse(url="/admin/dashboard")

    @application.get("/admin/login", include_in_schema=False)
    def admin_login_page() -> FileResponse:
        return page("admin", "login.html")

    # Declared after /admin/login so the explicit route wins; serves the admin
    # SPA shell for /admin/dashboard, /admin/documents, /admin/upload, etc.
    @application.get("/admin/{sub_path:path}", include_in_schema=False)
    def admin_spa(sub_path: str) -> FileResponse:
        return page("admin", "dashboard.html")


app = create_application()
