from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.auth import CurrentUser, get_current_user, require_admin


def make_request(auth_enabled: bool = False, admin_roles: set[str] | None = None):
    settings = SimpleNamespace(
        auth_enabled=auth_enabled,
        auth_admin_roles=admin_roles or {"admin"},
    )
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))


def test_get_current_user_returns_system_when_auth_disabled() -> None:
    user = get_current_user(make_request(auth_enabled=False))

    assert user == CurrentUser(username="system", role="admin")


def test_get_current_user_requires_user_when_auth_enabled() -> None:
    with pytest.raises(HTTPException) as exc:
        get_current_user(make_request(auth_enabled=True), role_header="developer")

    assert exc.value.status_code == 401
    assert exc.value.detail == "Missing X-DeployHub-User header."


def test_get_current_user_reads_headers_when_auth_enabled() -> None:
    user = get_current_user(
        make_request(auth_enabled=True),
        user_header="mauri",
        role_header="developer",
    )

    assert user == CurrentUser(username="mauri", role="developer")


def test_require_admin_rejects_non_admin() -> None:
    with pytest.raises(HTTPException) as exc:
        require_admin(CurrentUser(username="mauri", role="developer"), {"admin"})

    assert exc.value.status_code == 403
    assert exc.value.detail == "Admin role is required for this operation."


def test_require_admin_accepts_custom_admin_role() -> None:
    require_admin(CurrentUser(username="ops", role="platform-admin"), {"platform-admin"})
