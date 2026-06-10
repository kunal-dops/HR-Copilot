from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from backend.auth.constants import PASSWORD_MAX_BYTES, PASSWORD_MIN_LENGTH


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_BYTES)
    remember_me: bool = False


class SignupRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_BYTES)

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, password: str) -> str:
        if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
            raise ValueError(f"Password must not exceed {PASSWORD_MAX_BYTES} UTF-8 bytes")
        return password


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_BYTES)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_BYTES)


class RoleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    name: str


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool
    is_superuser: bool
    must_change_password: bool
    roles: list[RoleResponse]
    permissions: list[str]


class LoginResponse(BaseModel):
    user: CurrentUserResponse
    access_token_expires_at: datetime
    csrf_token: str


class ForgotPasswordResponse(BaseModel):
    sent: bool = True
    # In non-production we return the raw token so the UI can simulate the flow.
    debug_token: str | None = None


class MessageResponse(BaseModel):
    message: str
