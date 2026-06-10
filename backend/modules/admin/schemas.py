from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DashboardStatsResponse(BaseModel):
    total_documents: int
    total_uploads: int
    active_documents: int
    total_chunks: int
    total_chat_queries: int
    total_users: int
    last_upload_at: datetime | None
    last_chat_at: datetime | None


class AdminUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool
    is_superuser: bool
    must_change_password: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    roles: list[str]


class AdminUserListResponse(BaseModel):
    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int
