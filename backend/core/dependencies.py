from fastapi import Request
from redis.asyncio import Redis

from backend.core.config import Settings, get_settings
from backend.core.database import get_db


def settings_dependency() -> Settings:
    return get_settings()


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


__all__ = ["get_db", "get_redis", "settings_dependency"]
