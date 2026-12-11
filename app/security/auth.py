"""M8 Authentication & Authorization (Bearer/API-Key + RBAC Roles)."""
from enum import Enum
import secrets
from typing import Callable, Optional
from fastapi import Header, HTTPException, status
from pydantic import BaseModel

from app.config import AppSettings


class Role(str, Enum):
    """Authorization roles for API access control."""

    READER = "reader"
    ADMIN = "admin"


class AuthContext(BaseModel):
    """Resolved authentication and authorization context for a request."""

    authenticated: bool
    role: Role
    subject: str


def _extract_token(
    authorization: Optional[str],
    x_api_key: Optional[str],
) -> Optional[str]:
    if authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    if x_api_key:
        return x_api_key.strip()
    return None


def authenticate_token(
    token: Optional[str],
    settings: Optional[AppSettings] = None,
) -> AuthContext:
    """Validate a token against configured admin/readonly tokens."""
    cfg = settings or AppSettings.from_env()
    admin_token = cfg.api_auth_token
    readonly_token = cfg.api_readonly_token

    # Open local dev mode when no tokens are configured
    if not admin_token and not readonly_token:
        return AuthContext(authenticated=False, role=Role.ADMIN, subject="local-dev")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if admin_token and secrets.compare_digest(token, admin_token):
        return AuthContext(authenticated=True, role=Role.ADMIN, subject="admin-token")

    if readonly_token and secrets.compare_digest(token, readonly_token):
        return AuthContext(
            authenticated=True, role=Role.READER, subject="readonly-token"
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_auth(required_role: Role = Role.READER) -> Callable[..., AuthContext]:
    """FastAPI dependency enforcing authentication and minimum role."""

    async def _dependency(
        authorization: Optional[str] = Header(default=None),
        x_api_key: Optional[str] = Header(default=None),
    ) -> AuthContext:
        token = _extract_token(authorization, x_api_key)
        ctx = authenticate_token(token)
        if required_role == Role.ADMIN and ctx.role != Role.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin role required for this operation",
            )
        return ctx

    return _dependency
