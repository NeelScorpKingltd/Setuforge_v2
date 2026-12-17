"""Supabase Auth verification and backend role authorization."""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import Settings
from .repositories import SupabaseRepository


@dataclass(frozen=True)
class CurrentUser:
    """Authenticated identity and server-derived application role."""

    user_id: str
    email: str = ""
    role: str = "VIEWER"


bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> CurrentUser:
    """Verify a Supabase access token; never trust a browser-supplied role."""

    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    settings = Settings()
    repository = SupabaseRepository(settings)
    if repository.client is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Supabase Auth is not configured")

    try:
        response = repository.client.auth.get_user(credentials.credentials)
        user = response.user
    except Exception as exc:  # provider-specific exceptions vary by supabase-py version
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token") from exc

    metadata = getattr(user, "app_metadata", None) or {}
    role = str(metadata.get("role", "VIEWER")).upper()
    if role not in {"ANALYST", "APPROVER", "VIEWER"}:
        role = "VIEWER"
    return CurrentUser(user_id=str(user.id), email=getattr(user, "email", "") or "", role=role)


def require_roles(*allowed_roles: str):
    """Build a dependency that enforces a server-side role allowlist."""

    allowed = {role.upper() for role in allowed_roles}

    def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role for this action")
        return user

    return dependency
