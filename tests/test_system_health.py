import httpx
import respx
from fastapi.testclient import TestClient

from app.api.credentials import get_credential_repository
from app.main import create_app
from app.schemas.credentials import CredentialResolved


class EmptyCredentials:
    async def resolve(self, service: str):
        return None


class RancherOnlyCredentials:
    async def resolve(self, service: str):
        if service != "rancher":
            return None
        return CredentialResolved(
            service="rancher",
            base_url="https://rancher.internal.test",
            config={"username": "admin"},
            secrets={"password": "secret"},
        )


@respx.mock
def test_system_health_reports_external_dependencies() -> None:
    respx.get("http://kubeforge.test/health").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    respx.get("https://gitlab.internal.test/api/v4/user").mock(
        return_value=httpx.Response(200, json={"id": 7, "username": "deployhub"})
    )
    respx.get("https://argocd.internal.test/api/v1/session/userinfo").mock(
        return_value=httpx.Response(200, json={"sub": "deployhub"})
    )
    respx.get("https://harbor.internal.test/api/v2.0/systeminfo").mock(
        return_value=httpx.Response(200, json={"harbor_version": "2.11.0"})
    )
    respx.post("https://rancher.internal.test/v3-public/localProviders/local?action=login").mock(
        return_value=httpx.Response(200, json={"token": "rancher-token"})
    )
    app = create_app()
    app.state.settings.kubeforge_url = "http://kubeforge.test"
    app.state.settings.gitlab_url = "https://gitlab.internal.test"
    app.state.settings.gitlab_token = "token"
    app.state.settings.gitlab_group_id = 123
    app.state.settings.argocd_url = "https://argocd.internal.test"
    app.state.settings.argocd_token = "token"
    app.state.settings.harbor_url = "https://harbor.internal.test"
    app.state.settings.harbor_robot_user = "robot"
    app.state.settings.harbor_robot_token = "token"
    app.dependency_overrides[get_credential_repository] = lambda: RancherOnlyCredentials()
    client = TestClient(app)

    response = client.get("/api/system/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert [dependency["name"] for dependency in body["dependencies"]] == [
        "kubeforge",
        "gitlab",
        "argocd",
        "harbor",
        "rancher",
    ]


@respx.mock
def test_system_health_reports_missing_config_without_calling_service() -> None:
    respx.get("http://kubeforge.test/health").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    app = create_app()
    app.state.settings.kubeforge_url = "http://kubeforge.test"
    app.state.settings.gitlab_url = None
    app.state.settings.gitlab_token = None
    app.state.settings.gitlab_group_id = None
    app.state.settings.argocd_url = None
    app.state.settings.argocd_token = None
    app.state.settings.harbor_url = None
    app.state.settings.harbor_robot_user = None
    app.state.settings.harbor_robot_token = None
    app.dependency_overrides[get_credential_repository] = lambda: EmptyCredentials()
    client = TestClient(app)

    response = client.get("/api/system/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    gitlab = body["dependencies"][1]
    assert gitlab["status"] == "missing_config"
    assert gitlab["missing"] == ["GITLAB_URL", "GITLAB_TOKEN", "GITLAB_GROUP_ID"]


@respx.mock
def test_system_health_reports_kubeforge_fallback_in_development() -> None:
    respx.get("http://kubeforge.test/health").mock(side_effect=httpx.ConnectError("offline"))
    respx.get("https://gitlab.internal.test/api/v4/user").mock(
        return_value=httpx.Response(200, json={"id": 7, "username": "deployhub"})
    )
    respx.get("https://argocd.internal.test/api/v1/session/userinfo").mock(
        return_value=httpx.Response(200, json={"sub": "deployhub"})
    )
    respx.get("https://harbor.internal.test/api/v2.0/systeminfo").mock(
        return_value=httpx.Response(200, json={"harbor_version": "2.11.0"})
    )
    respx.post("https://rancher.internal.test/v3-public/localProviders/local?action=login").mock(
        return_value=httpx.Response(200, json={"token": "rancher-token"})
    )
    app = create_app()
    app.state.settings.env = "development"
    app.state.settings.kubeforge_url = "http://kubeforge.test"
    app.state.settings.gitlab_url = "https://gitlab.internal.test"
    app.state.settings.gitlab_token = "token"
    app.state.settings.gitlab_group_id = 123
    app.state.settings.argocd_url = "https://argocd.internal.test"
    app.state.settings.argocd_token = "token"
    app.state.settings.harbor_url = "https://harbor.internal.test"
    app.state.settings.harbor_robot_user = "robot"
    app.state.settings.harbor_robot_token = "token"
    app.dependency_overrides[get_credential_repository] = lambda: RancherOnlyCredentials()
    client = TestClient(app)

    response = client.get("/api/system/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["dependencies"][0]["name"] == "kubeforge"
    assert body["dependencies"][0]["status"] == "fallback"
    assert body["dependencies"][0]["details"] == {"mode": "gitlab-dev-fallback"}


@respx.mock
def test_system_health_treats_example_values_as_missing_config() -> None:
    respx.get("http://kubeforge.test/health").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    app = create_app()
    app.state.settings.kubeforge_url = "http://kubeforge.test"
    app.state.settings.gitlab_url = "https://gitlab.example.com"
    app.state.settings.gitlab_token = "glpat-placeholder"
    app.state.settings.gitlab_group_id = 0
    app.state.settings.argocd_url = "https://argocd.example.com"
    app.state.settings.argocd_token = "placeholder"
    app.state.settings.harbor_url = "https://harbor.example.com"
    app.state.settings.harbor_robot_user = "robot-deployhub-bot"
    app.state.settings.harbor_robot_token = "placeholder"
    app.dependency_overrides[get_credential_repository] = lambda: EmptyCredentials()
    client = TestClient(app)

    response = client.get("/api/system/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["dependencies"][1]["status"] == "missing_config"
    assert body["dependencies"][1]["missing"] == [
        "GITLAB_URL",
        "GITLAB_TOKEN",
        "GITLAB_GROUP_ID",
    ]
    assert body["dependencies"][2]["missing"] == ["ARGOCD_URL", "ARGOCD_TOKEN"]
    assert body["dependencies"][3]["missing"] == [
        "HARBOR_URL",
        "HARBOR_ROBOT_USER",
        "HARBOR_ROBOT_TOKEN",
    ]
