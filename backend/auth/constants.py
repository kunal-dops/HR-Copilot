from enum import StrEnum


class RoleCode(StrEnum):
    ADMIN = "Admin"
    EMPLOYEE = "Employee"


class PermissionCode(StrEnum):
    PROFILE_READ_SELF = "profile:read:self"
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_MANAGE = "documents:manage"
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"
    AUDIT_READ = "audit:read"
    CHAT_QUERY = "chat:query"


ROLE_PERMISSIONS: dict[RoleCode, frozenset[PermissionCode]] = {
    RoleCode.EMPLOYEE: frozenset({PermissionCode.PROFILE_READ_SELF, PermissionCode.CHAT_QUERY}),
    RoleCode.ADMIN: frozenset(PermissionCode),
}


ROLE_DESCRIPTIONS: dict[RoleCode, str] = {
    RoleCode.EMPLOYEE: "Standard employee — chat access only.",
    RoleCode.ADMIN: "Knowledge-portal administrator — full document and user management.",
}


# Auth tuning constants ---------------------------------------------------------

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_BYTES = 72
LOCKOUT_THRESHOLD = 5
LOCKOUT_WINDOW_SECONDS = 15 * 60
PASSWORD_RESET_TTL_MINUTES = 30
