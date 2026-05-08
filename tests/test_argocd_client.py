import json

import httpx
import pytest
import respx

from app.services.argocd_client import ArgoCDClient, ArgoCDError


@pytest.mark.asyncio
@respx.mock
async def test_create_application_posts_argocd_payload() -> None:
    route = respx.post("https://argocd.example.com/api/v1/applications").mock(
        return_value=httpx.Response(200, json={"metadata": {"name": "billing-dev"}})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    result = await client.create_application(
        name="billing-dev",
        repo_url="https://gitlab.example.com/deployhub/billing.git",
        path="overlays/dev",
        namespace="billing-dev",
        auto_sync=True,
    )

    body = json.loads(route.calls.last.request.content)
    assert result["metadata"]["name"] == "billing-dev"
    assert route.calls.last.request.headers["Authorization"] == "Bearer token"
    assert body["spec"]["source"]["path"] == "overlays/dev"
    assert body["spec"]["syncPolicy"]["automated"]["selfHeal"] is True
    assert body["spec"]["syncPolicy"]["automated"]["prune"] is True
    assert "PrunePropagationPolicy=foreground" in body["spec"]["syncPolicy"]["syncOptions"]


@pytest.mark.asyncio
@respx.mock
async def test_upsert_application_posts_argocd_payload_with_upsert_param() -> None:
    route = respx.post("https://argocd.example.com/api/v1/applications").mock(
        return_value=httpx.Response(200, json={"metadata": {"name": "billing-dev"}})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    result = await client.upsert_application(
        name="billing-dev",
        repo_url="https://gitlab.example.com/deployhub/billing.git",
        path="overlays/dev",
        namespace="billing-dev",
        auto_sync=True,
    )

    body = json.loads(route.calls.last.request.content)
    assert result["metadata"]["name"] == "billing-dev"
    assert route.calls.last.request.url.params["upsert"] == "true"
    assert body["spec"]["syncPolicy"]["automated"] == {"prune": True, "selfHeal": True}


@pytest.mark.asyncio
@respx.mock
async def test_create_application_error_includes_response_body() -> None:
    respx.post("https://argocd.example.com/api/v1/applications").mock(
        return_value=httpx.Response(400, text='{"error":"repo is not permitted"}')
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    with pytest.raises(ArgoCDError, match="repo is not permitted"):
        await client.create_application(
            name="billing-dev",
            repo_url="https://gitlab.example.com/deployhub/billing.git",
            path="overlays/dev",
            namespace="billing-dev",
        )


@pytest.mark.asyncio
@respx.mock
async def test_upsert_repository_posts_git_credentials() -> None:
    route = respx.post("https://argocd.example.com/api/v1/repositories").mock(
        return_value=httpx.Response(200, json={"repo": "https://gitlab.example.com/app.git"})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    await client.upsert_repository(
        "https://gitlab.example.com/app.git",
        username="oauth2",
        password="glpat-secret",
        insecure=True,
    )

    body = json.loads(route.calls.last.request.content)
    assert body["repo"] == "https://gitlab.example.com/app.git"
    assert body["username"] == "oauth2"
    assert body["password"] == "glpat-secret"
    assert body["insecure"] is True


@pytest.mark.asyncio
@respx.mock
async def test_upsert_repository_treats_existing_repo_as_ok() -> None:
    respx.post("https://argocd.example.com/api/v1/repositories").mock(
        return_value=httpx.Response(409, json={"message": "repository already exists"})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    result = await client.upsert_repository("https://gitlab.example.com/app.git")

    assert result == {"repo": "https://gitlab.example.com/app.git", "status": "exists"}


@pytest.mark.asyncio
@respx.mock
async def test_get_status_returns_compact_status() -> None:
    respx.get("https://argocd.example.com/api/v1/applications/billing-dev").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": {
                    "sync": {"status": "Synced"},
                    "health": {"status": "Healthy"},
                    "summary": {"images": ["harbor/billing:v1"]},
                }
            },
        )
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    status = await client.get_status("billing-dev")

    assert status == {
        "sync_status": "Synced",
        "health_status": "Healthy",
        "images": ["harbor/billing:v1"],
    }


@pytest.mark.asyncio
@respx.mock
async def test_sync_requests_prune_by_default() -> None:
    route = respx.post("https://argocd.example.com/api/v1/applications/billing-dev/sync").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    await client.sync("billing-dev")

    body = json.loads(route.calls.last.request.content)
    assert body["prune"] is True


@pytest.mark.asyncio
@respx.mock
async def test_health_calls_argocd_userinfo_endpoint() -> None:
    route = respx.get("https://argocd.example.com/api/v1/session/userinfo").mock(
        return_value=httpx.Response(200, json={"iss": "argocd", "sub": "deployhub"})
    )
    client = ArgoCDClient("https://argocd.example.com", "token")

    result = await client.health()

    assert result == {"iss": "argocd", "sub": "deployhub"}
    assert route.calls.last.request.headers["Authorization"] == "Bearer token"


@pytest.mark.asyncio
@respx.mock
async def test_password_client_health_logs_in() -> None:
    route = respx.post("https://argocd.example.com/api/v1/session").mock(
        return_value=httpx.Response(200, json={"token": "jwt-token"})
    )
    client = ArgoCDClient.with_password("https://argocd.example.com", "admin", "secret")

    result = await client.health()

    assert result == {"authenticated": True}
    assert route.calls.last.request.content == b'{"username":"admin","password":"secret"}'
