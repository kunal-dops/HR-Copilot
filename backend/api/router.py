from fastapi import APIRouter

from backend.api.health import router as health_router
from backend.auth.router import router as auth_router
from backend.modules.admin.router import router as admin_router
from backend.modules.chat.router import router as chat_router
from backend.modules.documents.router import router as documents_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(documents_router)
api_router.include_router(admin_router)
api_router.include_router(chat_router)
