from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Environment-backed application configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="HR_",
        case_sensitive=False,
        extra="ignore",
    )

    PROJECT_NAME: str = "HR Policy Knowledge Portal"
    ENVIRONMENT: Literal["local", "test", "staging", "production"] = "local"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"

    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    )

    SECRET_KEY: str = "change-me-in-non-local-environments"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    DATABASE_URL: str = f"sqlite:///{_PROJECT_ROOT / 'hr_portal.db'}"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str | None = None
    CELERY_RESULT_BACKEND: str | None = None

    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True

    LLM_PROVIDER: str = "mock"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    OLLAMA_API_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3"

    FAISS_INDEX_PATH: str = str(_PROJECT_ROOT / "var" / "faiss")
    DOCUMENTS_STORAGE_PATH: str = str(_PROJECT_ROOT / "var" / "documents")

    SEED_ADMIN_EMAIL: str = "admin@example.com"
    SEED_ADMIN_PASSWORD: str = "ChangeMe!1234"

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.ENVIRONMENT in {"staging", "production"}:
            if self.SECRET_KEY == "change-me-in-non-local-environments":
                raise ValueError(
                    "SECRET_KEY must be configured outside local/test environments"
                )
            if self.SEED_ADMIN_PASSWORD == "ChangeMe!1234":
                raise ValueError(
                    "SEED_ADMIN_PASSWORD must be customised before staging/production"
                )
        return self

    @property
    def celery_broker(self) -> str:
        return self.CELERY_BROKER_URL or self.REDIS_URL

    @property
    def celery_backend(self) -> str:
        return self.CELERY_RESULT_BACKEND or self.REDIS_URL


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
