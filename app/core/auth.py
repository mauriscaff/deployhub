from dataclasses import dataclass
from typing import Annotated

from fastapi import Header, HTTPException, Request, status


@dataclass(frozen=True)
class CurrentUser:
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def get_current_user(
    request: Request,
    user_header: Annotated[str | None, Header(alias="X-DeployHub-User")] = None,
    role_header: Annotated[str | None, Header(alias="X-DeployHub-Role")] = None,
) -> CurrentUser:
    settings = request.app.state.settings
    if not settings.auth_enabled:
        return CurrentUser(username=user_header or "system", role=role_header or "admin")

    if not user_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-DeployHub-User header.",
        )
    if not role_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-DeployHub-Role header.",
        )
    return CurrentUser(username=user_header, role=role_header)


def require_admin(user: CurrentUser, admin_roles: set[str]) -> None:
    if user.role not in admin_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role is required for this operation.",
        )
