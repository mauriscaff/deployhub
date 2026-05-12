from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.apps import (
    get_argocd_client,
    get_deployment_orchestrator,
    get_gitlab_client,
    get_harbor_client,
    get_rancher_client,
)
from app.db.base import Base, get_session
from app.main import create_app
from app.schemas.app import DeployRequest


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


def test_create_and_list_applications(client: TestClient) -> None:
    payload = {
        "name": "billing-api",
        "sid": "billing",
        "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        "source_branch": "main",
        "language": "python",
        "framework": "fastapi",
        "detected_port": 8000,
        "image_repository": "harbor.example.com/deployhub/billing-api",
        "kubeforge_session_id": "session-123",
        "created_by": "mauri",
    }

    create_response = client.post("/api/apps", json=payload)
    list_response = client.get("/api/apps")

    assert create_response.status_code == 201
    body = create_response.json()
    assert body["name"] == "billing-api"
    assert body["status"] == "pending_review"
    assert body["detected_port"] == 8000
    assert list_response.status_code == 200
    assert [app["name"] for app in list_response.json()] == ["billing-api"]
    assert body["created_by"] == "mauri"


def test_list_cluster_pods_endpoint(client: TestClient) -> None:
    class FakeRancher:
        async def cluster_pods(self):
            return {
                "cluster": {"id": "local", "name": "dev"},
                "pods": [
                    {
                        "id": "local:kube-system:coredns-abc",
                        "cluster_id": "local",
                        "cluster_name": "dev",
                        "namespace": "kube-system",
                        "name": "coredns-abc",
                        "workload": "coredns",
                        "app_name": "coredns",
                        "phase": "Running",
                        "ready": True,
                        "restart_count": 0,
                        "image": "registry.k8s.io/coredns/coredns:v1.11.1",
                        "node_name": "worker-1",
                        "created_at": "2026-05-06T12:00:00Z",
                        "labels": {"k8s-app": "kube-dns"},
                    },
                    {
                        "id": "local:apps:billing-abc",
                        "cluster_id": "local",
                        "cluster_name": "dev",
                        "namespace": "apps",
                        "name": "billing-abc",
                        "workload": "billing",
                        "app_name": "billing",
                        "phase": "Running",
                        "ready": False,
                        "restart_count": 3,
                        "image": "harbor.example.com/deployhub/billing:dev",
                        "node_name": "worker-2",
                        "created_at": "2026-05-06T12:00:00Z",
                        "labels": {"app": "billing"},
                    },
                ],
            }

    client.app.dependency_overrides[get_rancher_client] = lambda: FakeRancher()

    response = client.get("/api/apps/cluster-pods?q=billing")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "billing-abc"
    assert body["items"][0]["namespace"] == "apps"
    assert body["items"][0]["ready"] is False


def test_get_application_by_id(client: TestClient) -> None:
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}")

    assert response.status_code == 200
    assert response.json()["id"] == app_id
    assert response.json()["name"] == "billing-api"


def test_get_application_by_id_returns_not_found(client: TestClient) -> None:
    response = client.get("/api/apps/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert response.json()["detail"] == "Application not found."


def test_database_migration_plan_endpoint(client: TestClient) -> None:
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "deploy_contract": {
                "port": 8000,
                "database_migration": {
                    "enabled": True,
                    "engine": "postgresql",
                    "mode": "dump_restore",
                    "downtime_allowed": True,
                    "source": {
                        "location": "vm",
                        "host": "db-old.internal",
                        "database": "billing",
                    },
                    "target": {
                        "location": "kubernetes",
                        "host": "billing-postgres",
                        "database": "billing",
                    },
                },
            },
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/database-migration-plan")

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["engine"] == "postgresql"
    assert body["mode"] == "dump_restore"
    assert any("pg_dump" in command for command in body["commands"])
    assert any("Credencial da origem" in warning for warning in body["warnings"])


def test_list_applications_supports_search_and_filters(client: TestClient) -> None:
    client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "created_by": "mauri",
        },
    )
    client.post(
        "/api/apps",
        json={
            "name": "inventory-api",
            "sid": "inventory",
            "source_git_url": "https://gitlab.example.com/team/inventory-api.git",
            "created_by": "ana",
        },
    )

    search_response = client.get("/api/apps?q=billing")
    creator_response = client.get("/api/apps?created_by=ana")
    status_response = client.get("/api/apps?status=pending_review&sid=inventory")

    assert [app["name"] for app in search_response.json()] == ["billing-api"]
    assert [app["name"] for app in creator_response.json()] == ["inventory-api"]
    assert [app["name"] for app in status_response.json()] == ["inventory-api"]


def test_list_applications_supports_pagination(client: TestClient) -> None:
    for name in ("alpha-api", "beta-api", "gamma-api"):
        client.post(
            "/api/apps",
            json={
                "name": name,
                "sid": name.replace("-api", ""),
                "source_git_url": f"https://gitlab.example.com/team/{name}.git",
            },
        )

    response = client.get("/api/apps?page=1&page_size=2")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 2
    assert len(body["items"]) == 2


def test_applications_summary_counts_statuses(client: TestClient) -> None:
    first_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    client.post(
        "/api/apps",
        json={
            "name": "inventory-api",
            "sid": "inventory",
            "source_git_url": "https://gitlab.example.com/team/inventory-api.git",
        },
    )

    async def mark_failed() -> None:
        async for session in client.app.dependency_overrides[get_session]():
            from app.repositories.applications import ApplicationRepository

            repository = ApplicationRepository(session)
            app = await repository.get_by_id(UUID(first_response.json()["id"]))
            await repository.mark_failed(app, "boom")

    import anyio

    anyio.run(mark_failed)

    response = client.get("/api/apps/summary")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["pending_review"] == 1
    assert body["failed"] == 1
    assert body["by_status"] == {"failed": 1, "pending_review": 1}


def test_create_application_requires_user_header_when_auth_enabled(client: TestClient) -> None:
    client.app.state.settings.auth_enabled = True

    response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing X-DeployHub-User header."


def test_create_application_uses_authenticated_user(client: TestClient) -> None:
    client.app.state.settings.auth_enabled = True

    response = client.post(
        "/api/apps",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )

    assert response.status_code == 201
    assert response.json()["created_by"] == "mauri"


def test_create_application_rejects_duplicate_name(client: TestClient) -> None:
    payload = {
        "name": "billing-api",
        "sid": "billing",
        "source_git_url": "https://gitlab.example.com/team/billing-api.git",
    }

    first_response = client.post("/api/apps", json=payload)
    second_response = client.post("/api/apps", json=payload)

    assert first_response.status_code == 201
    assert second_response.status_code == 409
    assert second_response.json()["detail"] == "Application 'billing-api' already exists."


def test_update_application_changes_only_sent_fields(client: TestClient) -> None:
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "source_branch": "main",
            "language": "python",
        },
    )
    app_id = create_response.json()["id"]

    update_response = client.patch(
        f"/api/apps/{app_id}",
        json={
            "source_branch": "release",
            "detected_port": 8080,
            "kubeforge_session_id": "session-updated",
        },
    )

    assert update_response.status_code == 200
    body = update_response.json()
    assert body["name"] == "billing-api"
    assert body["sid"] == "billing"
    assert body["source_branch"] == "release"
    assert body["language"] == "python"
    assert body["detected_port"] == 8080
    assert body["kubeforge_session_id"] == "session-updated"


def test_update_application_returns_not_found(client: TestClient) -> None:
    response = client.patch(
        "/api/apps/00000000-0000-0000-0000-000000000000",
        json={"source_branch": "release"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Application not found."


def test_deploy_application_endpoint(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.services.orchestrator import DeploymentResult

            app.status = "materialized"
            app.gitops_repo_url = "https://gitlab.example.com/deployhub/billing-api.git"
            app.image_repository = "harbor.example.com/deployhub/billing-api"
            return DeploymentResult(
                app=app,
                gitops_repo_url=app.gitops_repo_url,
                argocd_app_name="billing-dev",
                namespace=request.namespace or "billing-dev",
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    deploy_response = client.post(f"/api/apps/{app_id}/deploy", json={"replicas": 2})

    assert deploy_response.status_code == 200
    body = deploy_response.json()
    assert body["app"]["status"] == "materialized"
    assert body["argocd_app_name"] == "billing-dev"


def test_deploy_application_rejects_active_deploy(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            raise AssertionError("active deploy lock should reject before orchestration")

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    async def mark_deploying() -> None:
        async for session in client.app.dependency_overrides[get_session]():
            from app.repositories.applications import ApplicationRepository

            repository = ApplicationRepository(session)
            app = await repository.get_by_id(UUID(app_id))
            await repository.mark_deploying(app)

    import anyio

    anyio.run(mark_deploying)

    response = client.post(f"/api/apps/{app_id}/deploy", json={})

    assert response.status_code == 409
    assert response.json()["detail"] == "Application deployment is already in progress."


def test_deploy_application_recovers_stale_deploy_lock(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.services.orchestrator import DeploymentResult

            assert app.status == "failed"
            app.status = "materialized"
            app.gitops_repo_url = "https://gitlab.example.com/deployhub/billing-api.git"
            app.image_repository = "harbor.example.com/deployhub/billing-api"
            return DeploymentResult(
                app=app,
                gitops_repo_url=app.gitops_repo_url,
                argocd_app_name="billing-dev",
                namespace="billing-dev",
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    async def mark_stale_deploying() -> None:
        async for session in client.app.dependency_overrides[get_session]():
            from app.repositories.applications import ApplicationRepository

            repository = ApplicationRepository(session)
            app = await repository.get_by_id(UUID(app_id))
            app.status = "deploying"
            app.updated_at = datetime.now(UTC) - timedelta(hours=2)
            session.add(app)
            await session.commit()

    import anyio

    anyio.run(mark_stale_deploying)

    response = client.post(f"/api/apps/{app_id}/deploy", json={})
    events_response = client.get(f"/api/apps/{app_id}/events")

    assert response.status_code == 200
    assert response.json()["app"]["status"] == "materialized"
    events = events_response.json()
    assert events[0]["status"] == "failed"
    assert "Deployment lock expired" in events[0]["error_message"]


def test_deployment_preflight_reports_missing_config_and_app_blockers(
    client: TestClient,
) -> None:
    client.app.state.settings.gitlab_url = None
    client.app.state.settings.gitlab_token = None
    client.app.state.settings.gitlab_group_id = None
    client.app.state.settings.argocd_url = None
    client.app.state.settings.argocd_token = None
    client.app.state.settings.harbor_url = None
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/preflight")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    assert body["missing_config"] == [
        "GITLAB_URL",
        "GITLAB_TOKEN",
        "GITLAB_GROUP_ID",
        "ARGOCD_URL",
        "HARBOR_URL",
        "ARGOCD_TOKEN",
    ]
    assert body["blockers"] == ["Application has no KubeForge session id."]
    assert "Application has no detected port" in body["warnings"][0]


def test_deployment_preflight_reports_ready_when_backend_config_is_complete(
    client: TestClient,
) -> None:
    client.app.state.settings.gitlab_url = "https://gitlab.internal.test"
    client.app.state.settings.gitlab_token = "token"
    client.app.state.settings.gitlab_group_id = 123
    client.app.state.settings.argocd_url = "https://argocd.internal.test"
    client.app.state.settings.argocd_token = "token"
    client.app.state.settings.harbor_url = "https://harbor.internal.test"
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "detected_port": 8000,
            "image_repository": "harbor.example.com/deployhub/billing-api",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/preflight")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True, body
    assert body["missing_config"] == []
    assert body["blockers"] == []
    assert body["warnings"] == []


def test_deployment_preflight_allows_required_secrets_in_plaintext_gitops_lab_mode(
    client: TestClient,
) -> None:
    client.app.state.settings.gitlab_url = "https://gitlab.internal.test"
    client.app.state.settings.gitlab_token = "token"
    client.app.state.settings.gitlab_group_id = 123
    client.app.state.settings.argocd_url = "https://argocd.internal.test"
    client.app.state.settings.argocd_token = "token"
    client.app.state.settings.harbor_url = "https://harbor.internal.test"
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "detected_port": 8000,
            "image_repository": "harbor.example.com/deployhub/billing-api",
            "kubeforge_session_id": "session-123",
            "deploy_contract": {
                "port": 8000,
                "required_secrets": ["OCEANSTOR_PASS"],
                "allow_plaintext_gitops_secrets": True,
                "env": {"OCEANSTOR_PASS": "lab-secret"},
            },
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/preflight")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True, body
    assert body["blockers"] == []
    assert body["env"]["status"] == (
        "plaintext deploy env lab mode is enabled; plain Kubernetes Secret "
        "manifests are still blocked and must be sealed with kubeseal"
    )


def test_deployment_preflight_reports_missing_runtime_secrets_as_actionable_warning(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeRancher:
        async def secret_keys(self, namespace: str, name: str) -> set[str]:
            assert namespace == "teste-dev"
            assert name == "teste-runtime-secret"
            return set()

    client.app.state.settings.gitlab_url = "https://gitlab.internal.test"
    client.app.state.settings.gitlab_token = "token"
    client.app.state.settings.gitlab_group_id = 123
    client.app.state.settings.argocd_url = "https://argocd.internal.test"
    client.app.state.settings.argocd_token = "token"
    client.app.state.settings.harbor_url = "https://harbor.internal.test"
    async def fake_optional_rancher_client(*args, **kwargs):
        return FakeRancher()

    monkeypatch.setattr("app.api.apps._optional_rancher_client", fake_optional_rancher_client)
    create_response = client.post(
        "/api/apps",
        json={
            "name": "teste-api",
            "sid": "teste",
            "source_git_url": "https://gitlab.example.com/team/teste-api.git",
            "detected_port": 8000,
            "image_repository": "harbor.example.com/deployhub/teste-api",
            "kubeforge_session_id": "session-123",
            "deploy_contract": {
                "port": 8000,
                "required_secrets": ["VCENTER_PASS"],
            },
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/preflight")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True, body
    assert body["blockers"] == []
    assert body["warnings"] == [
        "Missing runtime Secret values for teste-runtime-secret: VCENTER_PASS."
    ]


def test_deploy_contract_plaintext_lab_mode_overrides_false_payload(
    client: TestClient,
) -> None:
    captured_payload = None

    class FakeOrchestrator:
        async def deploy_to_dev(self, app, payload: DeployRequest):
            nonlocal captured_payload
            captured_payload = payload
            app.status = "materialized"
            app.gitops_repo_url = "https://gitlab.example.com/deployhub/billing-api.git"
            app.image_repository = "harbor.example.com/deployhub/billing-api"
            return DeploymentResult(
                app=app,
                gitops_repo_url=app.gitops_repo_url,
                argocd_app_name="billing-dev",
                namespace="billing-dev",
            )

    from app.services.orchestrator import DeploymentResult

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
            "deploy_contract": {
                "port": 8000,
                "required_secrets": [],
                "allow_plaintext_gitops_secrets": True,
            },
        },
    )
    app_id = create_response.json()["id"]

    response = client.post(
        f"/api/apps/{app_id}/deploy",
        json={"allow_plaintext_gitops_secrets": False},
    )

    assert response.status_code == 200
    assert captured_payload is not None
    assert captured_payload.allow_plaintext_gitops_secrets is True


def test_deployment_preflight_treats_placeholder_settings_as_missing(
    client: TestClient,
) -> None:
    client.app.state.settings.gitlab_url = "https://gitlab.example.com"
    client.app.state.settings.gitlab_token = "glpat-placeholder"
    client.app.state.settings.gitlab_group_id = 0
    client.app.state.settings.argocd_url = "https://argocd.example.com"
    client.app.state.settings.argocd_token = "placeholder"
    client.app.state.settings.harbor_url = "https://harbor.example.com"
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "detected_port": 8000,
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    response = client.get(f"/api/apps/{app_id}/preflight")

    assert response.status_code == 200
    assert response.json()["missing_config"] == [
        "GITLAB_URL",
        "GITLAB_TOKEN",
        "GITLAB_GROUP_ID",
        "ARGOCD_URL",
        "HARBOR_URL",
        "ARGOCD_TOKEN",
    ]


def test_delete_application_removes_local_record(client: TestClient) -> None:
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    app_id = create_response.json()["id"]

    delete_response = client.delete(f"/api/apps/{app_id}")
    list_response = client.get("/api/apps")

    assert delete_response.status_code == 204
    assert list_response.json() == []


def test_delete_application_preserves_gitlab_by_default(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"argocd": [], "harbor": [], "rancher": [], "gitlab": []}

    class FakeArgoCD:
        async def delete_application(self, name: str, cascade: bool = True) -> dict:
            calls["argocd"].append((name, cascade))
            return {"status": "deleted"}

    class FakeHarbor:
        async def delete_repository(self, project: str, repository: str) -> dict:
            calls["harbor"].append((project, repository))
            return {"status": "deleted"}

    class FakeRancher:
        async def delete_namespace(self, namespace: str) -> dict:
            calls["rancher"].append(namespace)
            return {"status": "deleted"}

    class FakeGitLab:
        async def delete_project(self, project_id: str) -> dict:
            calls["gitlab"].append(project_id)
            return {"status": "deleted"}

    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    app_id = create_response.json()["id"]

    import anyio

    async def mark_deployed() -> None:
        from app.repositories.applications import ApplicationRepository

        async for session in client.app.dependency_overrides[get_session]():
            repository = ApplicationRepository(session)
            app = await repository.get_by_id(UUID(app_id))
            await repository.mark_deployed(
                app,
                gitops_repo_url="https://gitlab.example.com/deployhub/billing-api.git",
                gitlab_project_id="123",
                image_repository="harbor.example.com/deployhub/billing-api",
                environments=[
                    {
                        "name": "dev",
                        "namespace": "billing-dev",
                        "argocd_app_name": "billing-dev",
                        "auto_sync": True,
                    }
                ],
                ingress_host="billing.example.com",
                git_commit_sha="commit-sha",
            )
            break

    anyio.run(mark_deployed)
    async def fake_argocd(*args, **kwargs):
        return FakeArgoCD()

    async def fake_harbor(*args, **kwargs):
        return FakeHarbor()

    async def fake_rancher(*args, **kwargs):
        return FakeRancher()

    async def fake_gitlab(*args, **kwargs):
        return FakeGitLab()

    monkeypatch.setattr("app.api.apps.get_argocd_client", fake_argocd)
    monkeypatch.setattr("app.api.apps.get_harbor_client", fake_harbor)
    monkeypatch.setattr("app.api.apps.get_rancher_client", fake_rancher)
    monkeypatch.setattr("app.api.apps.get_gitlab_client", fake_gitlab)

    delete_response = client.delete(f"/api/apps/{app_id}?verbose=true")

    assert delete_response.status_code == 200
    assert calls["argocd"] == [("billing-dev", True)]
    assert calls["rancher"] == ["billing-dev"]
    assert calls["harbor"] == [("deployhub", "billing-api")]
    assert calls["gitlab"] == []
    assert "[gitlab] preservando" in "\n".join(delete_response.json()["logs"])


def test_delete_application_falls_back_to_rancher_when_argocd_delete_is_forbidden(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.argocd_client import ArgoCDError

    calls = {"argocd": [], "argocd_crd": [], "rancher": [], "harbor": [], "gitlab": []}

    class FakeArgoCD:
        async def delete_application(self, name: str, cascade: bool = True) -> dict:
            calls["argocd"].append((name, cascade))
            raise ArgoCDError(
                '403 Forbidden: {"error":"permission denied","code":7,'
                '"message":"permission denied"}'
            )

    class FakeRancher:
        async def delete_argocd_application(self, name: str) -> dict:
            calls["argocd_crd"].append(name)
            return {"status": "deleted"}

        async def delete_namespace(self, namespace: str) -> dict:
            calls["rancher"].append(namespace)
            return {"status": "missing"}

    class FakeHarbor:
        async def delete_repository(self, project: str, repository: str) -> dict:
            calls["harbor"].append((project, repository))
            return {"status": "missing"}

    class FakeGitLab:
        async def delete_project(self, project_id: str) -> dict:
            calls["gitlab"].append(project_id)
            return {"status": "deleted"}

    create_response = client.post(
        "/api/apps",
        json={
            "name": "newao",
            "sid": "newao",
            "source_git_url": "https://gitlab.example.com/team/newao.git",
        },
    )
    app_id = create_response.json()["id"]

    import anyio

    async def mark_deployed() -> None:
        from app.repositories.applications import ApplicationRepository

        async for session in client.app.dependency_overrides[get_session]():
            repository = ApplicationRepository(session)
            app = await repository.get_by_id(UUID(app_id))
            await repository.mark_deployed(
                app,
                gitops_repo_url="https://gitlab.example.com/deployhub/newao.git",
                gitlab_project_id="123",
                image_repository="harbor.example.com/deployhub/newao",
                environments=[
                    {
                        "name": "dev",
                        "namespace": "newao-dev",
                        "argocd_app_name": "newao-dev",
                        "auto_sync": True,
                    }
                ],
                ingress_host="newao.example.com",
                git_commit_sha="commit-sha",
            )
            break

    anyio.run(mark_deployed)

    async def fake_argocd(*args, **kwargs):
        return FakeArgoCD()

    async def fake_rancher(*args, **kwargs):
        return FakeRancher()

    async def fake_harbor(*args, **kwargs):
        return FakeHarbor()

    async def fake_gitlab(*args, **kwargs):
        return FakeGitLab()

    monkeypatch.setattr("app.api.apps.get_argocd_client", fake_argocd)
    monkeypatch.setattr("app.api.apps.get_rancher_client", fake_rancher)
    monkeypatch.setattr("app.api.apps.get_harbor_client", fake_harbor)
    monkeypatch.setattr("app.api.apps.get_gitlab_client", fake_gitlab)

    delete_response = client.delete(f"/api/apps/{app_id}?verbose=true&strict=true")

    assert delete_response.status_code == 200
    assert calls["argocd"] == [("newao-dev", True)]
    assert calls["argocd_crd"] == ["newao-dev"]
    assert calls["rancher"] == ["newao-dev"]
    assert calls["harbor"] == [("deployhub", "newao")]
    assert calls["gitlab"] == []
    assert client.get(f"/api/apps/{app_id}").status_code == 404
    logs = "\n".join(delete_response.json()["logs"])
    assert "tentando remover CRD via Rancher" in logs
    assert "[rancher/argocd] newao-dev: deleted" in logs


def test_delete_application_requires_admin_when_auth_enabled(client: TestClient) -> None:
    client.app.state.settings.auth_enabled = True
    create_response = client.post(
        "/api/apps",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "admin"},
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
        },
    )
    app_id = create_response.json()["id"]

    delete_response = client.delete(
        f"/api/apps/{app_id}",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
    )

    assert delete_response.status_code == 403
    assert delete_response.json()["detail"] == "Admin role is required for this operation."


def test_promote_application_endpoint(client: TestClient) -> None:
    class FakeOrchestrator:
        async def promote(self, app, target_environment: str, request):
            from app.services.orchestrator import PromotionResult

            app.status = "deployed"
            return PromotionResult(
                app=app,
                environment=target_environment,
                image_tag=request.image_tag or "dev",
                git_commit_sha="promote-sha",
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    promote_response = client.post(
        f"/api/apps/{app_id}/promote/hom",
        json={"source_environment": "dev"},
    )

    assert promote_response.status_code == 200
    body = promote_response.json()
    assert body["environment"] == "hom"
    assert body["image_tag"] == "dev"
    assert body["git_commit_sha"] == "promote-sha"


def test_promote_prd_requires_admin_when_auth_enabled(client: TestClient) -> None:
    class FakeOrchestrator:
        async def promote(self, app, target_environment: str, request):
            raise AssertionError("orchestrator should not be called")

    client.app.state.settings.auth_enabled = True
    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    promote_response = client.post(
        f"/api/apps/{app_id}/promote/prd",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
        json={"source_environment": "hom"},
    )

    assert promote_response.status_code == 403
    assert promote_response.json()["detail"] == "Admin role is required for this operation."


def test_promote_prd_allows_admin_when_auth_enabled(client: TestClient) -> None:
    class FakeOrchestrator:
        async def promote(self, app, target_environment: str, request):
            from app.services.orchestrator import PromotionResult

            return PromotionResult(
                app=app,
                environment=target_environment,
                image_tag=request.image_tag or "hom",
                git_commit_sha="promote-sha",
            )

    client.app.state.settings.auth_enabled = True
    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        headers={"X-DeployHub-User": "admin-user", "X-DeployHub-Role": "admin"},
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    promote_response = client.post(
        f"/api/apps/{app_id}/promote/prd",
        headers={"X-DeployHub-User": "admin-user", "X-DeployHub-Role": "admin"},
        json={"source_environment": "hom"},
    )

    assert promote_response.status_code == 200
    assert promote_response.json()["environment"] == "prd"


def test_list_application_versions_endpoint(client: TestClient) -> None:
    class FakeHarbor:
        async def list_tags(self, project: str, repository: str) -> list[dict]:
            assert project == "deployhub"
            assert repository == "billing-api"
            return [
                {"tag": "v2", "pushed_at": "2026-04-29T10:00:00Z", "digest": "sha256:new"},
                {"tag": "v1", "pushed_at": "2026-04-28T10:00:00Z", "digest": "sha256:old"},
            ]

    client.app.dependency_overrides[get_harbor_client] = lambda: FakeHarbor()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "image_repository": "harbor.example.com/deployhub/billing-api",
        },
    )
    app_id = create_response.json()["id"]

    versions_response = client.get(f"/api/apps/{app_id}/versions")

    assert versions_response.status_code == 200
    assert versions_response.json() == [
        {"tag": "v2", "pushed_at": "2026-04-29T10:00:00Z", "digest": "sha256:new"},
        {"tag": "v1", "pushed_at": "2026-04-28T10:00:00Z", "digest": "sha256:old"},
    ]


def test_rollback_application_endpoint(client: TestClient) -> None:
    class FakeOrchestrator:
        async def rollback(self, app, environment_name: str, request):
            from app.services.orchestrator import RollbackResult

            app.status = "deployed"
            return RollbackResult(
                app=app,
                environment=environment_name,
                image_tag=request.image_tag,
                git_commit_sha="rollback-sha",
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    rollback_response = client.post(
        f"/api/apps/{app_id}/rollback/dev",
        json={"image_tag": "v1"},
    )

    assert rollback_response.status_code == 200
    body = rollback_response.json()
    assert body["environment"] == "dev"
    assert body["image_tag"] == "v1"
    assert body["git_commit_sha"] == "rollback-sha"


def test_rollback_test_application_endpoint(client: TestClient) -> None:
    class FakeOrchestrator:
        async def test_rollback(self, app, environment_name: str, request):
            from app.services.orchestrator import RollbackTestResult

            app.status = "deployed"
            return RollbackTestResult(
                app=app,
                environment=environment_name,
                tested_image_tag=request.image_tag,
                restored_image_tag="v2",
                status="success",
                git_commit_sha="rollback-test-sha",
                verification={"argocd": {"sync_status": "Synced"}},
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    response = client.post(
        f"/api/apps/{app_id}/rollback-test/hom",
        json={"image_tag": "v1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["environment"] == "hom"
    assert body["tested_image_tag"] == "v1"
    assert body["restored_image_tag"] == "v2"
    assert body["status"] == "success"
    assert body["git_commit_sha"] == "rollback-test-sha"
    assert body["verification"] == {"argocd": {"sync_status": "Synced"}}


def test_continuous_healthcheck_application_endpoint(client: TestClient) -> None:
    class FakeOrchestrator:
        async def continuous_healthcheck(self, app, environment_name: str, request):
            from app.services.orchestrator import ContinuousHealthcheckResult

            app.status = "deployed"
            return ContinuousHealthcheckResult(
                app=app,
                environment=environment_name,
                status="healthy",
                simulated=False,
                checks=[{"argocd": {"sync_status": "Synced"}, "runtime": {"services": []}}],
                failures=[],
            )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    response = client.post(
        f"/api/apps/{app_id}/healthcheck/hom",
        json={"iterations": 1, "trigger_sync": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["environment"] == "hom"
    assert body["status"] == "healthy"
    assert body["simulated"] is False
    assert body["failures"] == []
    assert body["checks"][0]["argocd"]["sync_status"] == "Synced"


def test_rollback_prd_requires_admin_when_auth_enabled(client: TestClient) -> None:
    class FakeOrchestrator:
        async def rollback(self, app, environment_name: str, request):
            raise AssertionError("orchestrator should not be called")

    client.app.state.settings.auth_enabled = True
    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    rollback_response = client.post(
        f"/api/apps/{app_id}/rollback/prd",
        headers={"X-DeployHub-User": "mauri", "X-DeployHub-Role": "developer"},
        json={"image_tag": "v1"},
    )

    assert rollback_response.status_code == 403
    assert rollback_response.json()["detail"] == "Admin role is required for this operation."


def test_get_application_status_endpoint(client: TestClient) -> None:
    class FakeArgoCD:
        async def get_status(self, name: str) -> dict:
            return {
                "sync_status": "Synced" if name == "billing-dev" else "OutOfSync",
                "health_status": "Healthy" if name == "billing-dev" else "Missing",
                "images": [f"harbor.example.com/deployhub/billing-api:{name.split('-')[-1]}"],
            }

    class FakeHarbor:
        async def list_tags(self, project: str, repository: str) -> list[dict]:
            return [{"tag": "dev", "pushed_at": "2026-04-29T23:00:00Z", "digest": "sha256:x"}]

    class FakeGitLab:
        async def list_pipelines(self, project_id: str, per_page: int = 5) -> list[dict]:
            return [{"id": 1, "status": "success"}]

    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.repositories.applications import ApplicationRepository
            from app.services.orchestrator import DeploymentResult

            async for session in client.app.dependency_overrides[get_session]():
                app_for_session = await ApplicationRepository(session).get_by_id(app.id)
                deployed = await ApplicationRepository(session).mark_deployed(
                    app_for_session,
                    gitops_repo_url="https://gitlab.example.com/deployhub/billing-api.git",
                    gitlab_project_id="123",
                    image_repository="harbor.example.com/deployhub/billing-api",
                    environments=[
                        {
                            "name": "dev",
                            "namespace": "billing-dev",
                            "argocd_app_name": "billing-dev",
                            "auto_sync": True,
                        },
                        {
                            "name": "hom",
                            "namespace": "billing-hom",
                            "argocd_app_name": "billing-hom",
                            "auto_sync": True,
                        },
                        {
                            "name": "prd",
                            "namespace": "billing-prd",
                            "argocd_app_name": "billing-prd",
                            "auto_sync": True,
                        },
                    ],
                    ingress_host="billing-dev.example.com",
                    git_commit_sha="commit-sha",
                )
                return DeploymentResult(
                    app=deployed,
                    gitops_repo_url=deployed.gitops_repo_url,
                    argocd_app_name="billing-dev",
                    namespace="billing-dev",
                )

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    client.app.dependency_overrides[get_argocd_client] = lambda: FakeArgoCD()
    client.app.dependency_overrides[get_harbor_client] = lambda: FakeHarbor()
    client.app.dependency_overrides[get_gitlab_client] = lambda: FakeGitLab()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]
    deploy_response = client.post(f"/api/apps/{app_id}/deploy", json={})
    assert deploy_response.status_code == 200

    status_response = client.get(f"/api/apps/{app_id}/status")

    assert status_response.status_code == 200
    body = status_response.json()
    assert body["app_name"] == "billing-api"
    assert body["delivery_phase"] == "deployed"
    assert body["image_published"] is True
    assert body["image_tags"][0]["tag"] == "dev"
    assert body["environments"] == [
        {
            "name": "dev",
            "namespace": "billing-dev",
            "current_image_tag": "dev",
            "argocd_app_name": "billing-dev",
            "sync_status": "Synced",
            "health_status": "Healthy",
            "images": ["harbor.example.com/deployhub/billing-api:dev"],
            "ingress_host": "billing-dev.example.com",
        },
        {
            "name": "hom",
            "namespace": "billing-hom",
            "current_image_tag": None,
            "argocd_app_name": "billing-hom",
            "sync_status": "OutOfSync",
            "health_status": "Missing",
            "images": ["harbor.example.com/deployhub/billing-api:hom"],
            "ingress_host": None,
        },
        {
            "name": "prd",
            "namespace": "billing-prd",
            "current_image_tag": None,
            "argocd_app_name": "billing-prd",
            "sync_status": "OutOfSync",
            "health_status": "Missing",
            "images": ["harbor.example.com/deployhub/billing-api:prd"],
            "ingress_host": None,
        },
    ]


def test_list_application_events_after_failed_deploy(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.repositories.applications import ApplicationRepository
            from app.services.orchestrator import DeploymentError

            async for session in client.app.dependency_overrides[get_session]():
                app_for_session = await ApplicationRepository(session).get_by_id(app.id)
                await ApplicationRepository(session).mark_failed(
                    app_for_session,
                    "Refusing to commit plain Kubernetes Secret.",
                )
                raise DeploymentError("Refusing to commit plain Kubernetes Secret.")

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]

    deploy_response = client.post(f"/api/apps/{app_id}/deploy", json={})
    events_response = client.get(f"/api/apps/{app_id}/events")

    assert deploy_response.status_code == 400
    assert events_response.status_code == 200
    events = events_response.json()
    assert events[0]["status"] == "failed"
    assert events[0]["event_type"] == "deploy"
    assert events[0]["error_message"] == "Refusing to commit plain Kubernetes Secret."


def test_list_application_events_supports_filters_and_pagination(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.repositories.applications import ApplicationRepository
            from app.services.orchestrator import DeploymentError

            async for session in client.app.dependency_overrides[get_session]():
                app_for_session = await ApplicationRepository(session).get_by_id(app.id)
                await ApplicationRepository(session).mark_failed(
                    app_for_session,
                    "KubeForge failed",
                )
                raise DeploymentError("KubeForge failed")

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]
    client.post(f"/api/apps/{app_id}/deploy", json={})

    response = client.get(
        f"/api/apps/{app_id}/events?page=1&page_size=1&event_type=deploy&status=failed"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["page"] == 1
    assert body["page_size"] == 1
    assert body["items"][0]["event_type"] == "deploy"
    assert body["items"][0]["status"] == "failed"


def test_list_global_events_supports_filters_and_pagination(client: TestClient) -> None:
    class FakeOrchestrator:
        async def deploy_to_dev(self, app, request: DeployRequest):
            from app.repositories.applications import ApplicationRepository
            from app.services.orchestrator import DeploymentError

            async for session in client.app.dependency_overrides[get_session]():
                app_for_session = await ApplicationRepository(session).get_by_id(app.id)
                await ApplicationRepository(session).mark_failed(
                    app_for_session,
                    "KubeForge failed",
                )
                raise DeploymentError("KubeForge failed")

    client.app.dependency_overrides[get_deployment_orchestrator] = lambda: FakeOrchestrator()
    create_response = client.post(
        "/api/apps",
        json={
            "name": "billing-api",
            "sid": "billing",
            "source_git_url": "https://gitlab.example.com/team/billing-api.git",
            "kubeforge_session_id": "session-123",
        },
    )
    app_id = create_response.json()["id"]
    client.post(f"/api/apps/{app_id}/deploy", json={})

    response = client.get(f"/api/events?app_id={app_id}&event_type=deploy&status=failed")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["app_id"] == app_id
    assert body["items"][0]["status"] == "failed"
