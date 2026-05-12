from collections.abc import AsyncGenerator, Generator

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base, get_session
from app.main import create_app


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app()
    app.state.settings.auth_enabled = False

    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def create_schema() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def drop_schema() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()

    import anyio

    anyio.run(create_schema)
    app.dependency_overrides[get_session] = override_get_session

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    anyio.run(drop_schema)


def test_upsert_and_list_gitlab_credential_hides_secret(client: TestClient) -> None:
    response = client.put(
        "/api/credentials/gitlab",
        json={
            "service": "gitlab",
            "base_url": "https://gitlab.internal.test",
            "token": "glpat-real",
            "group_id": 123,
        },
    )
    list_response = client.get("/api/credentials")

    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "gitlab"
    assert body["config"] == {"group_id": 123, "verify_ssl": True}
    assert body["has_secrets"] is True
    assert "glpat-real" not in response.text
    assert list_response.status_code == 200
    assert list_response.json()[0]["service"] == "gitlab"


def test_upsert_rejects_service_mismatch(client: TestClient) -> None:
    response = client.put(
        "/api/credentials/gitlab",
        json={
            "service": "argocd",
            "base_url": "https://argocd.internal.test",
            "token": "argocd-token",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Credential service in path and body must match."


def test_delete_credential(client: TestClient) -> None:
    client.put(
        "/api/credentials/argocd",
        json={
            "service": "argocd",
            "base_url": "https://argocd.internal.test",
            "token": "argocd-token",
        },
    )

    delete_response = client.delete("/api/credentials/argocd")
    list_response = client.get("/api/credentials")

    assert delete_response.status_code == 204
    assert list_response.json() == []


def test_upsert_argocd_with_username_password(client: TestClient) -> None:
    response = client.put(
        "/api/credentials/argocd",
        json={
            "service": "argocd",
            "base_url": "https://argocd.internal.test",
            "username": "admin",
            "password": "argocd-password-value",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "argocd"
    assert body["has_secrets"] is True
    assert "argocd-password-value" not in response.text


def test_upsert_harbor_with_username_password(client: TestClient) -> None:
    response = client.put(
        "/api/credentials/harbor",
        json={
            "service": "harbor",
            "base_url": "https://harbor.internal.test",
            "username": "admin",
            "password": "harbor-password-value",
            "project": "deployhub",
        },
    )

    assert response.status_code == 200
    assert response.json()["config"] == {
        "project": "deployhub",
        "username": "admin",
        "verify_ssl": True,
    }
    assert "harbor-password-value" not in response.text


@respx.mock
def test_verify_gitlab_credential_reports_valid_token(client: TestClient) -> None:
    client.put(
        "/api/credentials/gitlab",
        json={
            "service": "gitlab",
            "base_url": "https://gitlab.internal.test",
            "token": "glpat-real",
            "group_id": 123,
        },
    )
    respx.get("https://gitlab.internal.test/api/v4/user").mock(
        return_value=httpx.Response(200, json={"username": "deployhub", "id": 7})
    )

    response = client.get("/api/credentials/gitlab/verify")

    assert response.status_code == 200
    assert response.json() == {
        "service": "gitlab",
        "status": "ok",
        "source": "api",
        "message": "gitlab credential is valid.",
        "details": {"username": "deployhub", "id": 7},
    }


@respx.mock
def test_verify_argocd_credential_reports_invalid_token_without_leaking_secret(
    client: TestClient,
) -> None:
    client.put(
        "/api/credentials/argocd",
        json={
            "service": "argocd",
            "base_url": "https://argocd.internal.test",
            "token": "expired-argocd-token",
        },
    )
    respx.get("https://argocd.internal.test/api/v1/session/userinfo").mock(
        return_value=httpx.Response(401, text="expired")
    )

    response = client.get("/api/credentials/argocd/verify")

    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "argocd"
    assert body["status"] == "invalid"
    assert "PUT /api/credentials/argocd" in body["message"]
    assert "expired-argocd-token" not in response.text


def test_upsert_rancher_credential(client: TestClient) -> None:
    response = client.put(
        "/api/credentials/rancher",
        json={
            "service": "rancher",
            "base_url": "https://rancher.internal.test",
            "username": "admin",
            "password": "rancher-password-value",
        },
    )

    assert response.status_code == 200
    assert response.json()["config"] == {"username": "admin", "verify_ssl": True}
    assert "rancher-password-value" not in response.text


def test_update_gitlab_groups_preserves_secret(client: TestClient) -> None:
    create = client.put(
        "/api/credentials/gitlab",
        json={
            "service": "gitlab",
            "base_url": "https://gitlab.internal.test",
            "token": "glpat-real-token",
            "group_id": 48,
            "verify_ssl": False,
        },
    )
    assert create.status_code == 200

    response = client.put(
        "/api/credentials/gitlab/groups",
        json={
            "primary_group_id": 77,
            "groups": [
                {"group_id": 48, "name": "deployhub-atual"},
                {"group_id": 77, "name": "deployhub-novo", "description": "grupo principal"},
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["primary_group_id"] == 77
    assert [group["group_id"] for group in body["groups"]] == [77, 48]

    credentials = client.get("/api/credentials").json()
    gitlab = next(credential for credential in credentials if credential["service"] == "gitlab")
    assert gitlab["config"]["group_id"] == 77
    assert gitlab["config"]["groups"] == [{"group_id": 48, "name": "deployhub-atual"}]
    assert gitlab["has_secrets"] is True
    assert "glpat-real-token" not in str(gitlab)


@respx.mock
def test_discovered_gitlab_groups_returns_unconfigured_groups(client: TestClient) -> None:
    client.put(
        "/api/credentials/gitlab",
        json={
            "service": "gitlab",
            "base_url": "https://gitlab.internal.test",
            "token": "glpat-real-token",
            "group_id": 48,
            "verify_ssl": False,
        },
    )
    respx.get("https://gitlab.internal.test/api/v4/groups").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 48, "name": "deployhub-atual", "full_path": "deployhub-atual"},
                {
                    "id": 77,
                    "name": "deployhub-novo",
                    "full_path": "deployhub-novo",
                    "web_url": "https://gitlab.internal.test/groups/deployhub-novo",
                },
            ],
            headers={"x-next-page": ""},
        )
    )

    response = client.get("/api/credentials/gitlab/discovered-groups")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["group_id"] == 77
    assert body["items"][0]["name"] == "deployhub-novo"
