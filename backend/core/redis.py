from redis.asyncio import Redis

from backend.core.config import Settings


def create_redis_client(settings: Settings) -> Redis:
    return Redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)
