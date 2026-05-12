import base64
from collections.abc import AsyncGenerator
from io import BytesIO
from zipfile import ZipFile

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.repositories.applications import ApplicationRepository
from app.schemas.app import (
    ApplicationCreate,
    ContinuousHealthcheckRequest,
    DeploymentValidations,
    DeployRequest,
    PromoteRequest,
    RollbackRequest,
    RollbackTestRequest,
)
from app.schemas.credentials import CredentialResolved
from app.services.gitlab_client import GitLabError, GitLabMergeConflictError
from app.services.kubeforge_client import KubeForgeError
from app.services.orchestrator import DeploymentError, DeploymentOrchestrator
from app.services.sealed_secrets import PlainSecretFoundError

SOURCE_PROJECT_ID = 41


class FakeKubeForge:
    def __init__(self, zip_files: dict[str, str] | None = None) -> None:
        self.generated_payload: dict | None = None
        self.generated_sessions: list[str] = []
        self.analyze_calls: list[dict[str, str]] = []
        self.zip_files = zip_files or {
            "Dockerfile": "FROM python:3.12",
            "k8s/deployment.yaml": "kind: Deployment",
        }

    async def analyze_git(self, git_url: str, branch: str = "main") -> dict:
        self.analyze_calls.append({"git_url": git_url, "branch": branch})
        return {"session_id": "session-refreshed"}

    async def generate(self, session_id: str, config: dict) -> dict:
        self.generated_sessions.append(session_id)
        self.generated_payload = {"session_id": session_id, **config}
        return {"ok": True}

    async def download_zip(self, session_id: str) -> bytes:
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            for path, content in self.zip_files.items():
                archive.writestr(path, content)
        return buffer.getvalue()


class ExpiredSessionKubeForge(FakeKubeForge):
    async def generate(self, session_id: str, config: dict) -> dict:
        self.generated_sessions.append(session_id)
        raise KubeForgeError("Sessão inválida ou expirada.")


class UnavailableKubeForge(FakeKubeForge):
    async def generate(self, session_id: str, config: dict) -> dict:
        self.generated_sessions.append(session_id)
        raise KubeForgeError("All connection attempts failed", unavailable=True)


class RefreshingKubeForge(FakeKubeForge):
    async def generate(self, session_id: str, config: dict) -> dict:
        if not self.generated_sessions:
            self.generated_sessions.append(session_id)
            raise KubeForgeError("Sessão inválida ou expirada.")
        return await super().generate(session_id, config)


class FakeGitLab:
    def __init__(self, source_project_id: int = SOURCE_PROJECT_ID) -> None:
        self.token = "token"
        self.source_project_id = source_project_id
        self.commits: list[dict] = []
        self.created_projects: list[dict] = []
        self.created_branches: list[dict] = []
        self.deleted_branches: list[dict] = []
        self.merged_branches: list[dict] = []
        self.group_projects: dict[str, dict] = {}
        self.project_variables: dict[int | str, dict[str, str]] = {}
        self.project_variable_options: dict[int | str, dict[str, dict]] = {}
        self.read_project_variables: dict[int | str, dict[str, str]] = {}
        self.read_group_variables: dict[int | str, dict[str, str]] = {}
        self.forbidden_group_variables: set[tuple[int | str, str]] = set()
        self.existing_files: dict[int | str, dict[str, dict]] = {
            source_project_id: {"dashboard_api.py": {"file_path": "dashboard_api.py"}}
        }
        self._next_project_id = 123
        self.pipeline_calls: list[int | str] = []
        self.pipeline_status_sequence: list[str] = ["success"]
        self.pipeline_jobs: list[dict] = []

    @property
    def committed_files(self) -> dict[str, bytes | str] | None:
        if not self.commits:
            return None
        merged: dict[str, bytes | str] = {}
        for commit in self.commits:
            merged.update(commit["files"])
        return merged

    @property
    def source_commit(self) -> dict | None:
        return self._commit_for(self.source_project_id)

    @property
    def gitops_commit(self) -> dict | None:
        for commit in self.commits:
            if commit["project_id"] != self.source_project_id:
                return commit
        return None

    def _commit_for(self, project_id: int | str) -> dict | None:
        for commit in self.commits:
            if commit["project_id"] == project_id:
                return commit
        return None

    async def find_project_by_path(self, path_with_namespace: str) -> dict | None:
        return {
            "id": self.source_project_id,
            "path_with_namespace": path_with_namespace,
            "default_branch": "main",
            "namespace": {"id": 77},
            "http_url_to_repo": f"https://gitlab.example.com/{path_with_namespace}.git",
            "visibility": "internal",
        }

    async def find_group_project(self, namespace_id: int, project_name: str) -> dict | None:
        return self.group_projects.get(project_name)

    async def update_project_visibility(self, project_id: int | str, visibility: str) -> dict:
        for project in self.group_projects.values():
            if project.get("id") == project_id:
                project["visibility"] = visibility
                return project
        return {"id": project_id, "visibility": visibility}

    async def get_repository_file(
        self, project_id: int | str, file_path: str, ref: str
    ) -> dict | None:
        return self.existing_files.get(project_id, {}).get(file_path)

    async def list_repository_tree(
        self,
        project_id: int | str,
        path: str = "",
        ref: str = "main",
        recursive: bool = True,
        per_page: int = 100,
    ) -> list[dict]:
        return [
            {"path": file_path, "type": "blob"}
            for file_path in self.existing_files.get(project_id, {})
        ]

    async def upsert_project_variable(
        self,
        project_id: int | str,
        key: str,
        value: str,
        masked: bool = False,
        protected: bool = False,
        variable_type: str = "env_var",
    ) -> dict:
        self.project_variables.setdefault(project_id, {})[key] = value
        self.project_variable_options.setdefault(project_id, {})[key] = {
            "masked": masked,
            "protected": protected,
            "variable_type": variable_type,
        }
        return {"key": key, "value": value, "masked": masked, "protected": protected}

    async def get_project_variable(self, project_id: int | str, key: str) -> dict | None:
        value = self.read_project_variables.get(project_id, {}).get(key)
        if value is None:
            return None
        return {"key": key, "value": value, "masked": True, "protected": False}

    async def get_group_variable(self, group_id: int | str, key: str) -> dict | None:
        if (group_id, key) in self.forbidden_group_variables:
            raise GitLabError("403 Forbidden")
        value = self.read_group_variables.get(group_id, {}).get(key)
        if value is None:
            return None
        return {"key": key, "value": value, "masked": True, "protected": False}

    async def create_project(
        self,
        name: str,
        namespace_id: int,
        visibility: str = "internal",
    ) -> dict:
        pid = self._next_project_id
        self._next_project_id += 1
        project = {
            "id": pid,
            "http_url_to_repo": f"https://gitlab.example.com/deployhub/{name}.git",
            "name": name,
            "path": name,
            "namespace_id": namespace_id,
            "visibility": visibility,
        }
        self.created_projects.append(project)
        return project

    async def unprotect_branch(self, project_id: int | str, branch: str) -> dict:
        return {"project_id": project_id, "branch": branch, "status": "unprotected"}

    async def create_branch(
        self,
        project_id: int | str,
        branch: str,
        ref: str = "main",
    ) -> dict:
        self.created_branches.append({"project_id": project_id, "branch": branch, "ref": ref})
        return {"name": branch, "ref": ref}

    async def delete_branch(self, project_id: int | str, branch: str) -> dict:
        self.deleted_branches.append({"project_id": project_id, "branch": branch})
        return {"project_id": project_id, "branch": branch, "status": "deleted"}

    async def merge_branch(
        self,
        project_id: int | str,
        source_branch: str,
        target_branch: str = "main",
        title: str | None = None,
        remove_source_branch: bool = True,
    ) -> dict:
        self.merged_branches.append(
            {
                "project_id": project_id,
                "source_branch": source_branch,
                "target_branch": target_branch,
                "title": title,
                "remove_source_branch": remove_source_branch,
            }
        )
        return {"merge": {"sha": "merge-sha"}}

    async def commit_files(
        self,
        project_id: int | str,
        branch: str,
        commit_message: str,
        files: dict[str, bytes | str],
        action: str = "create",
        actions_per_file: dict[str, str] | None = None,
    ) -> dict:
        self.commits.append(
            {
                "project_id": project_id,
                "branch": branch,
                "commit_message": commit_message,
                "files": dict(files),
                "action": action,
                "actions_per_file": dict(actions_per_file or {}),
            }
        )
        return {"id": "commit-sha", "short_id": "abc12345"}

    async def list_pipelines(self, project_id: int | str, per_page: int = 5) -> list[dict]:
        self.pipeline_calls.append(project_id)
        if not self.pipeline_status_sequence:
            return []
        if len(self.pipeline_status_sequence) == 1:
            current_status = self.pipeline_status_sequence[0]
        else:
            current_status = self.pipeline_status_sequence.pop(0)
        return [{"id": 1, "sha": "commit-sha", "status": current_status}]

    async def list_pipeline_jobs(
        self,
        project_id: int | str,
        pipeline_id: int | str,
    ) -> list[dict]:
        return self.pipeline_jobs


class FlaskPortGitLab(FakeGitLab):
    def __init__(self) -> None:
        super().__init__()
        source = (
            "import os\n"
            "from flask import Flask\n"
            "app = Flask(__name__)\n"
            "@app.get('/api/health')\n"
            "def health(): return {'ok': True}\n"
            "port = int(os.environ.get('DASHBOARD_PORT', 5001))\n"
            "app.run(host='0.0.0.0', port=port)\n"
        )
        self.existing_files[SOURCE_PROJECT_ID]["dashboard_api.py"] = {
            "file_path": "dashboard_api.py",
            "content": base64.b64encode(source.encode("utf-8")).decode("utf-8"),
        }


class PromotionGitLab(FakeGitLab):
    @property
    def project_id(self) -> int | str | None:
        for commit in reversed(self.commits):
            if commit["action"] == "update":
                return commit["project_id"]
        return None

    @property
    def action(self) -> str | None:
        for commit in reversed(self.commits):
            if commit["action"] == "update":
                return commit["action"]
        return None


class FailingGitLab(PromotionGitLab):
    async def commit_files(
        self,
        project_id: int | str,
        branch: str,
        commit_message: str,
        files: dict[str, bytes | str],
        action: str = "create",
        actions_per_file: dict[str, str] | None = None,
    ) -> dict:
        if action == "update":
            raise RuntimeError("GitLab commit failed")
        return await super().commit_files(
            project_id, branch, commit_message, files, action, actions_per_file
        )


class ExpiredTokenGitLab(FakeGitLab):
    async def health(self) -> dict:
        raise GitLabError("401 Unauthorized")


class ConflictingGitOpsGitLab(FakeGitLab):
    async def merge_branch(
        self,
        project_id: int | str,
        source_branch: str,
        target_branch: str = "main",
        title: str | None = None,
        remove_source_branch: bool = True,
    ) -> dict:
        raise GitLabMergeConflictError("Branch cannot be merged")


class FakeArgoCD:
    def __init__(self) -> None:
        self.created_applications: list[dict] = []
        self.synced_applications: list[dict] = []
        self.repositories: list[dict] = []

    async def upsert_repository(self, *args: object, **kwargs: object) -> dict:
        self.repositories.append({"args": args, "kwargs": kwargs})
        return {"ok": True}

    async def create_application(self, **kwargs: object) -> dict:
        self.created_applications.append(kwargs)
        return {"metadata": {"name": kwargs["name"]}}

    async def upsert_application(self, **kwargs: object) -> dict:
        self.created_applications.append(kwargs)
        return {"metadata": {"name": kwargs["name"]}}

    async def sync(self, name: str, prune: bool = True) -> dict:
        self.synced_applications.append({"name": name, "prune": prune})
        return {"status": "ok"}

    async def get_status(self, name: str) -> dict:
        return {"sync_status": "Synced", "health_status": "Healthy", "images": []}


class UnhealthyArgoCD(FakeArgoCD):
    async def get_status(self, name: str) -> dict:
        return {"sync_status": "Synced", "health_status": "Degraded", "images": []}


class FakeRancher:
    def __init__(self, existing_secret_keys: set[str] | None = None) -> None:
        self.namespaces: list[str] = []
        self.secret_values: dict[tuple[str, str], dict[str, str]] = {}
        self.dockerconfig_secrets: dict[tuple[str, str], dict[str, str]] = {}
        self.existing_secret_keys = existing_secret_keys or set()
        self.runtime_snapshots: list[dict] = []
        self.runtime_report: dict = {
            "pods": [
                {
                    "name": "billing-api-7d9",
                    "phase": "Running",
                    "ready": True,
                    "restart_count": 0,
                    "logs": "",
                }
            ],
            "services": [
                {
                    "name": "billing-api",
                    "type": "ClusterIP",
                    "cluster_ip": "10.43.10.20",
                    "ports": [{"port": 80, "targetPort": 8000}],
                    "selector": {"app": "billing-api"},
                }
            ],
            "events": [],
        }

    async def ensure_namespace(self, namespace: str) -> dict:
        self.namespaces.append(namespace)
        return {"namespace": namespace, "status": "created"}

    async def secret_keys(self, namespace: str, name: str) -> set[str]:
        return set(self.secret_values.get((namespace, name), {})) | self.existing_secret_keys

    async def find_secret_values(
        self,
        keys: set[str],
        *,
        preferred_secret_names: set[str] | None = None,
    ) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for values in self.secret_values.values():
            for key in keys:
                if key in values and values[key]:
                    resolved[key] = values[key]
            if keys <= set(resolved):
                break
        return resolved

    async def upsert_secret_data(
        self,
        namespace: str,
        name: str,
        values: dict[str, str],
    ) -> dict:
        self.secret_values.setdefault((namespace, name), {}).update(values)
        return {"namespace": namespace, "secret": name, "status": "updated"}

    async def upsert_dockerconfig_secret(
        self,
        namespace: str,
        name: str,
        registry: str,
        username: str,
        password: str,
    ) -> dict:
        self.dockerconfig_secrets[(namespace, name)] = {
            "registry": registry,
            "username": username,
            "password": password,
        }
        return {"namespace": namespace, "secret": name, "status": "updated"}

    async def runtime_snapshot(
        self,
        namespace: str,
        app_name: str,
        tail_lines: int = 160,
    ) -> dict:
        self.runtime_snapshots.append(
            {"namespace": namespace, "app_name": app_name, "tail_lines": tail_lines}
        )
        return self.runtime_report


class FakeSecretSealer:
    async def seal(self, manifest: bytes) -> bytes:
        return b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"


class FakeManifestValidator:
    def __init__(self, ok: bool = True, logs: list[str] | None = None) -> None:
        self.ok = ok
        self.logs = logs or ["kubectl dry-run ok"]
        self.validated_files: list[dict[str, bytes]] = []

    def validate_files(self, files: dict[str, bytes]) -> object:
        self.validated_files.append(dict(files))

        class Result:
            def __init__(self, ok: bool, logs: list[str]) -> None:
                self.ok = ok
                self.logs = logs

        return Result(self.ok, self.logs)


@pytest.fixture
async def repository() -> AsyncGenerator[ApplicationRepository, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with session_factory() as session:
        yield ApplicationRepository(session)
    await engine.dispose()


def _build_orchestrator(
    repository: ApplicationRepository,
    *,
    kubeforge: FakeKubeForge | None = None,
    gitlab: FakeGitLab | None = None,
    argocd: FakeArgoCD | None = None,
    harbor_image_pull_secret_name: str | None = None,
    secret_sealer: FakeSecretSealer | None | bool = True,
    rancher: FakeRancher | None = None,
    ingress_domain: str | None = None,
    runtime_credentials: dict[str, CredentialResolved] | None = None,
    manifest_validator: FakeManifestValidator | None = None,
) -> DeploymentOrchestrator:
    resolved_secret_sealer = (
        FakeSecretSealer()
        if secret_sealer is True
        else None
        if secret_sealer is False
        else secret_sealer
    )
    return DeploymentOrchestrator(
        applications=repository,
        kubeforge=kubeforge or FakeKubeForge(),  # type: ignore[arg-type]
        gitlab=gitlab or FakeGitLab(),  # type: ignore[arg-type]
        argocd=argocd or FakeArgoCD(),  # type: ignore[arg-type]
        gitlab_group_id=42,
        harbor_project="deployhub",
        harbor_url="https://harbor.example.com",
        ingress_domain=ingress_domain,
        harbor_image_pull_secret_name=harbor_image_pull_secret_name,
        harbor_user="robot$ci",
        harbor_token="harbor-secret",
        secret_sealer=resolved_secret_sealer,
        rancher=rancher,  # type: ignore[arg-type]
        runtime_credentials=runtime_credentials,
        pipeline_wait_timeout_s=2,
        pipeline_poll_interval_s=0.0,
        manifest_validator=manifest_validator or FakeManifestValidator(),  # type: ignore[arg-type]
    )


async def _create_app(repository: ApplicationRepository) -> object:
    return await repository.create(
        ApplicationCreate(
            name="billing-api",
            sid="billing",
            source_git_url="https://gitlab.example.com/team/billing-api.git",
            detected_port=8000,
            framework="flask",
            kubeforge_session_id="session-123",
        )
    )


@pytest.mark.asyncio
async def test_deploy_to_dev_runs_pipeline(repository: ApplicationRepository) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge()
    gitlab = FakeGitLab()
    argocd = FakeArgoCD()
    orchestrator = _build_orchestrator(
        repository, kubeforge=kubeforge, gitlab=gitlab, argocd=argocd
    )

    result = await orchestrator.deploy_to_dev(app, DeployRequest(replicas=2))

    assert result.app.status == "materialized"
    assert result.app.source_gitlab_project_id == str(SOURCE_PROJECT_ID)
    assert result.gitops_repo_url == "https://gitlab.example.com/deployhub/billing-api-gitops.git"
    assert result.argocd_app_name == "billing-dev"
    assert kubeforge.generated_payload is not None
    assert kubeforge.generated_payload["image"] == "harbor.example.com/deployhub/billing-api:dev"

    assert gitlab.source_commit is not None
    assert gitlab.source_commit["project_id"] == SOURCE_PROJECT_ID
    assert gitlab.source_commit["branch"] == "main"
    assert ".gitlab-ci.yml" in gitlab.source_commit["files"]
    assert "Dockerfile" in gitlab.source_commit["files"]
    assert ".dockerignore" in gitlab.source_commit["files"]
    dockerfile = gitlab.source_commit["files"]["Dockerfile"]
    assert b'gunicorn' in dockerfile
    assert b"COPY requirements.txt" not in dockerfile
    assert b"if [ -f requirements.txt ]" in dockerfile
    assert b"pip install --no-cache-dir flask" in dockerfile
    assert b'"--worker-class", "gthread"' in dockerfile
    assert b'"--threads", "8"' in dockerfile
    assert b'"--timeout", "120"' in dockerfile
    assert b'"_deployhub_run:app"' in dockerfile
    assert "_deployhub_run.py" in gitlab.source_commit["files"]
    wrapper = gitlab.source_commit["files"]["_deployhub_run.py"]
    assert b"flask.Flask.run = _noop_run" in wrapper
    assert b"import dashboard_api as _user_module" in wrapper
    dockerignore = gitlab.source_commit["files"][".dockerignore"]
    assert b"*.html" not in dockerignore
    assert b"assets" not in dockerignore
    assert b"\ndist\n" not in dockerignore
    assert b"\nbuild\n" not in dockerignore
    assert b"node_modules" in dockerignore
    assert b".env" in dockerignore
    assert "k8s/deployment.yaml" not in gitlab.source_commit["files"]
    assert gitlab.source_commit["actions_per_file"][".gitlab-ci.yml"] == "create"

    assert gitlab.gitops_commit is not None
    assert gitlab.gitops_commit["branch"].startswith("deployhub/billing-api/deploy-")
    assert gitlab.created_branches[-1]["ref"] == "main"
    assert gitlab.merged_branches[-1]["source_branch"] == gitlab.gitops_commit["branch"]
    assert gitlab.merged_branches[-1]["target_branch"] == "main"
    assert gitlab.deleted_branches[-1]["branch"] == gitlab.gitops_commit["branch"]
    assert "k8s/deployment.yaml" in gitlab.gitops_commit["files"]
    assert b"revisionHistoryLimit: 1" in gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert "k8s/ingress.yaml" in gitlab.gitops_commit["files"]
    assert "overlays/dev/kustomization.yaml" in gitlab.gitops_commit["files"]
    assert "overlays/hom/kustomization.yaml" in gitlab.gitops_commit["files"]
    assert "overlays/prd/kustomization.yaml" in gitlab.gitops_commit["files"]
    assert b'newTag: "abc12345"' in gitlab.gitops_commit["files"][
        "overlays/dev/kustomization.yaml"
    ]
    assert b'newTag: "abc12345"' in gitlab.gitops_commit["files"][
        "overlays/hom/kustomization.yaml"
    ]
    assert b'newTag: "abc12345"' in gitlab.gitops_commit["files"][
        "overlays/prd/kustomization.yaml"
    ]
    assert ".gitlab-ci.yml" not in gitlab.gitops_commit["files"]
    assert "Dockerfile" not in gitlab.gitops_commit["files"]
    assert b"host: billing.example.com" in gitlab.gitops_commit["files"][
        "k8s/ingress.yaml"
    ]

    assert gitlab.project_variables[SOURCE_PROJECT_ID] == {
        "HARBOR_HOST": "harbor.example.com",
        "IMAGE_REPOSITORY": "harbor.example.com/deployhub/billing-api",
        "HARBOR_USER": "robot$ci",
        "HARBOR_TOKEN": "harbor-secret",
    }

    assert [a["path"] for a in argocd.created_applications] == [
        "overlays/dev",
        "overlays/hom",
        "overlays/prd",
    ]
    assert [a["auto_sync"] for a in argocd.created_applications] == [True, True, True]
    assert argocd.synced_applications == [
        {"name": "billing-dev", "prune": True},
        {"name": "billing-hom", "prune": True},
        {"name": "billing-prd", "prune": True},
    ]
    assert argocd.repositories == [
        {
            "args": ("https://gitlab.example.com/deployhub/billing-api-gitops.git",),
            "kwargs": {
                "username": "oauth2",
                "password": "token",
                "insecure": True,
            },
        }
    ]


@pytest.mark.asyncio
async def test_deploy_to_dev_blocks_when_gitlab_token_is_invalid(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = ExpiredTokenGitLab()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    with pytest.raises(DeploymentError, match="gitlab token is invalid or expired"):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.commits == []
    events = await repository.list_events(app.id)
    failed_events = [
        event
        for event in events
        if event.event_type == "credential_validation" and event.status == "failed"
    ]
    assert len(failed_events) == 1
    assert "PUT /api/credentials/gitlab" in (failed_events[0].error_message or "")


@pytest.mark.asyncio
async def test_deploy_to_dev_uses_dev_fallback_artifacts_when_kubeforge_is_down(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="billing-api",
            sid="billing",
            source_git_url="https://gitlab.example.com/team/billing-api.git",
            detected_port=8000,
            kubeforge_session_id="dev-fallback-abc123",
        )
    )
    kubeforge = UnavailableKubeForge()
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    result = await orchestrator.deploy_to_dev(app, DeployRequest(replicas=2))

    assert result.app.status == "materialized"
    assert kubeforge.generated_sessions == ["dev-fallback-abc123"]
    assert gitlab.gitops_commit is not None
    assert "k8s/deployment.yaml" in gitlab.gitops_commit["files"]
    assert b"name: billing-api" in gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"replicas: 2" in gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert "k8s/service.yaml" in gitlab.gitops_commit["files"]


@pytest.mark.asyncio
async def test_deploy_to_dev_updates_manifest_image_to_published_tag(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "Dockerfile": "FROM python:3.12",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
metadata:
  name: billing-api
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/billing-api:dev
""",
            "k8s/chart/values.yaml": """image:
  repository: harbor.example.com/deployhub/billing-api
  tag: dev
""",
        }
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    values = gitlab.gitops_commit["files"]["k8s/chart/values.yaml"]
    assert b"harbor.example.com/deployhub/billing-api:abc12345" in deployment
    assert b"tag: abc12345" in values
    events = await repository.list_events(app.id)
    assert any(
        event.event_type == "image_reference_update" and event.image_tag == "abc12345"
        for event in events
    )


@pytest.mark.asyncio
async def test_deploy_to_dev_redetects_unknown_framework(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="billing-api",
            sid="billing",
            source_git_url="https://gitlab.example.com/team/billing-api.git",
            detected_port=8000,
            framework="unknown",
            kubeforge_session_id="dev-fallback-abc123",
        )
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=UnavailableKubeForge(),
        gitlab=gitlab,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(validations={"check_events": False}),
    )

    assert gitlab.source_commit is not None
    dockerfile = gitlab.source_commit["files"]["Dockerfile"]
    assert b'gunicorn' in dockerfile
    assert b'"_deployhub_run:app"' in dockerfile
    assert "_deployhub_run.py" in gitlab.source_commit["files"]


@pytest.mark.asyncio
async def test_deploy_to_dev_replaces_fastapi_dockerfile_without_requirements_copy(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="sdrs",
            sid="k0000",
            source_git_url="https://gitlab.example.com/team/sdrs.git",
            detected_port=8000,
            framework="fastapi",
            kubeforge_session_id="session-123",
        )
    )
    kubeforge = FakeKubeForge(
        {
            "Dockerfile": """FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "app.py"]
""",
            "k8s/deployment.yaml": "kind: Deployment",
        }
    )
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID] = {
        "main.py": {
            "file_path": "main.py",
            "content": base64.b64encode(b"from fastapi import FastAPI\napp = FastAPI()").decode(
                "utf-8"
            ),
        }
    }
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(validations={"check_events": False}),
    )

    assert gitlab.source_commit is not None
    dockerfile = gitlab.source_commit["files"]["Dockerfile"]
    assert b"COPY requirements.txt" not in dockerfile
    assert b"if [ -f requirements.txt ]" in dockerfile
    assert b'pip install --no-cache-dir fastapi "uvicorn[standard]"' in dockerfile
    assert b'CMD ["uvicorn", "main:app"' in dockerfile


@pytest.mark.asyncio
async def test_deploy_to_dev_detects_nested_fastapi_entrypoint(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="sdrs",
            sid="k0000",
            source_git_url="https://gitlab.example.com/team/sdrs.git",
            detected_port=8000,
            framework="fastapi",
            kubeforge_session_id="session-123",
        )
    )
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID] = {
        "backend/main.py": {
            "file_path": "backend/main.py",
            "content": base64.b64encode(
                b'from fastapi import FastAPI\nfrom .config import get_settings\n'
                b'app = FastAPI()\nAPI_PREFIX = get_settings().api_prefix\n'
                b'@app.get(API_PREFIX + "/health")\ndef health(): return {}'
            ).decode("utf-8"),
        },
        "backend/config.py": {
            "file_path": "backend/config.py",
            "content": base64.b64encode(
                b'from pydantic_settings import BaseSettings\n'
                b'class Settings(BaseSettings):\n    api_prefix: str = "/api/v1"\n'
                b"def get_settings(): return Settings()"
            ).decode("utf-8"),
        },
        "pyproject.toml": {"file_path": "pyproject.toml"},
    }
    kubeforge = FakeKubeForge(
        {
            "Dockerfile": "FROM python:3.12",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: sdrs
          image: harbor.example.com/deployhub/sdrs:dev
          readinessProbe:
            httpGet:
              path: /health
              port: 8000
          livenessProbe:
            httpGet:
              path: /health
              port: 8000
""",
        }
    )
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(validations={"check_events": False}),
    )

    dockerfile = gitlab.source_commit["files"]["Dockerfile"]
    assert b"pip install --no-cache-dir ." in dockerfile
    assert b'CMD ["uvicorn", "backend.main:app"' in dockerfile
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"path: /api/v1/health" in deployment


@pytest.mark.asyncio
async def test_deploy_to_dev_uses_existing_nested_dockerfile(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="sdrs",
            sid="k0000",
            source_git_url="https://gitlab.example.com/team/sdrs.git",
            detected_port=5000,
            framework="fastapi",
            kubeforge_session_id="session-123",
        )
    )
    kubeforge = FakeKubeForge(
        {
            "Dockerfile": "FROM python:3.12\nCMD [\"uvicorn\", \"main:app\"]",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: sdrs
          image: harbor.example.com/deployhub/sdrs:dev
""",
        }
    )
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID] = {
        "Dockerfile": {
            "file_path": "Dockerfile",
            "content": base64.b64encode(b"FROM python:3.12\nEXPOSE 5000").decode("utf-8"),
        },
        "sdrs-manager/backend/Dockerfile": {
            "file_path": "sdrs-manager/backend/Dockerfile",
            "content": base64.b64encode(
                b"FROM python:3.12-slim\nCOPY requirements.txt .\nEXPOSE 8010\n"
                b'CMD ["uvicorn", "main:app", "--port", "8010"]'
            ).decode("utf-8"),
        },
        "sdrs-manager/backend/requirements.txt": {"file_path": "requirements.txt"},
    }
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    result = await orchestrator.deploy_to_dev(
        app,
        DeployRequest(validations={"check_events": False}),
    )

    assert result.app.detected_port == 8010
    assert kubeforge.generated_payload is not None
    assert kubeforge.generated_payload["port"] == 8010
    assert gitlab.source_commit is not None
    assert "Dockerfile" not in gitlab.source_commit["files"]
    ci = gitlab.source_commit["files"][".gitlab-ci.yml"]
    assert b'DOCKER_CONTEXT: "sdrs-manager/backend"' in ci
    assert b'DOCKERFILE_PATH: "sdrs-manager/backend/Dockerfile"' in ci


@pytest.mark.asyncio
async def test_deploy_to_dev_injects_source_env_refs_as_runtime_secret(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="billing-api",
            sid="billing",
            source_git_url="https://gitlab.example.com/team/billing-api.git",
            detected_port=8000,
            kubeforge_session_id="dev-fallback-abc123",
        )
    )
    config = '{"password": "$ENV:OCEANSTOR_PASS"}'
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID]["config.json"] = {
        "file_path": "config.json",
        "content": base64.b64encode(config.encode("utf-8")).decode("utf-8"),
    }
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=UnavailableKubeForge(),
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            secrets={"OCEANSTOR_PASS": "secret-value"},
            validations=DeploymentValidations(check_events=False),
        ),
    )

    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"name: OCEANSTOR_PASS" in deployment
    assert b"secretKeyRef" in deployment
    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }
    assert rancher.secret_values[("billing-hom", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }
    assert rancher.secret_values[("billing-prd", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_prefers_flask_runtime_port_from_source(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge()
    gitlab = FlaskPortGitLab()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    result = await orchestrator.deploy_to_dev(app, DeployRequest(port=5000))

    assert result.app.detected_port == 5001
    assert kubeforge.generated_payload is not None
    assert kubeforge.generated_payload["port"] == 5001
    assert gitlab.source_commit is not None
    dockerfile = gitlab.source_commit["files"]["Dockerfile"]
    assert b"EXPOSE 5001" in dockerfile


@pytest.mark.asyncio
async def test_deploy_to_dev_uses_update_action_for_existing_files(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID] = {
        "Dockerfile": {"file_path": "Dockerfile", "size": 10}
    }
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.source_commit is not None
    assert "Dockerfile" not in gitlab.source_commit["files"]
    assert gitlab.source_commit["actions_per_file"][".gitlab-ci.yml"] == "create"
    ci = gitlab.source_commit["files"][".gitlab-ci.yml"]
    assert b'DOCKER_CONTEXT: "."' in ci
    assert b'DOCKERFILE_PATH: "Dockerfile"' in ci


@pytest.mark.asyncio
async def test_generated_dockerignore_keeps_frontend_assets_in_build_context(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.source_commit is not None
    dockerignore = gitlab.source_commit["files"][".dockerignore"].decode("utf-8")
    assert "*" not in dockerignore.splitlines()
    assert "templates" not in dockerignore
    assert "static" not in dockerignore
    assert "assets" not in dockerignore
    assert "\ndist\n" not in dockerignore
    assert "\nbuild\n" not in dockerignore
    assert "node_modules" in dockerignore


@pytest.mark.asyncio
async def test_deploy_to_dev_injects_configured_harbor_image_pull_secret(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "Dockerfile": "FROM python:3.12",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/billing-api:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        harbor_image_pull_secret_name="harbor-pull-secret",
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(validations={"check_events": False}),
    )

    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"imagePullSecrets:" in deployment
    assert b"name: harbor-pull-secret" in deployment
    assert rancher.dockerconfig_secrets[
        ("billing-dev", "harbor-pull-secret")
    ]["registry"] == "harbor.example.com"
    assert ("billing-hom", "harbor-pull-secret") in rancher.dockerconfig_secrets
    assert ("billing-prd", "harbor-pull-secret") in rancher.dockerconfig_secrets


@pytest.mark.asyncio
async def test_deploy_to_dev_fails_when_sensitive_env_refs_are_missing(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=FakeRancher(),
    )

    with pytest.raises(DeploymentError, match="OCEANSTOR_PASS"):
        await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))
    assert gitlab.commits == []
    assert gitlab.project_variables == {}


@pytest.mark.asyncio
async def test_deploy_to_dev_injects_provided_env_refs(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"server": "$ENV:OCEANSTOR_HOST"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(env={"OCEANSTOR_HOST": "192.168.204.10"}),
    )

    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"name: OCEANSTOR_HOST" in deployment
    assert b"value: 192.168.204.10" in deployment


@pytest.mark.asyncio
async def test_deploy_to_dev_rejects_sensitive_plaintext_env(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(repository)

    with pytest.raises(DeploymentError, match="OCEANSTOR_PASS"):
        await orchestrator.deploy_to_dev(
            app,
            DeployRequest(env={"OCEANSTOR_PASS": "secret-value"}),
        )


@pytest.mark.asyncio
async def test_deploy_to_dev_allows_sensitive_plaintext_env_when_explicit(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge, gitlab=gitlab)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            env={"OCEANSTOR_PASS": "secret-value"},
            allow_plaintext_gitops_secrets=True,
            validations={"check_events": False},
        ),
    )

    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"name: OCEANSTOR_PASS" in deployment
    assert b"value: secret-value" in deployment


@pytest.mark.asyncio
async def test_deploy_to_dev_writes_runtime_secrets_through_rancher(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            secrets={"OCEANSTOR_PASS": "secret-value"},
            validations={"check_events": False},
        ),
    )

    assert rancher.namespaces == ["billing-dev", "billing-hom", "billing-prd"]
    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }
    assert rancher.secret_values[("billing-hom", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }
    assert rancher.secret_values[("billing-prd", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "secret-value"
    }
    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"secret-value" not in deployment
    assert b"secretKeyRef:" in deployment
    assert b"name: billing-runtime-secret" in deployment
    assert b"key: OCEANSTOR_PASS" in deployment


@pytest.mark.asyncio
async def test_deploy_to_dev_exports_any_runtime_secret_to_source_ci_variables(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    kubeforge = FakeKubeForge(
        {
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/teste-api:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            secrets={"VCENTER_PASS": "vcenter-secret-value"},
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "vcenter-secret-value"
    }
    assert gitlab.project_variables[SOURCE_PROJECT_ID]["VCENTER_PASS"] == "vcenter-secret-value"
    assert gitlab.project_variable_options[SOURCE_PROJECT_ID]["VCENTER_PASS"]["masked"] is True


@pytest.mark.asyncio
async def test_deploy_to_dev_autofills_runtime_secret_from_gitlab_ci_variable(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    kubeforge = FakeKubeForge(
        {
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/teste-api:dev
""",
        }
    )
    gitlab = FakeGitLab()
    gitlab.read_project_variables[SOURCE_PROJECT_ID] = {
        "VCENTER_PASS": "existing-vcenter-secret"
    }
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "existing-vcenter-secret"
    }
    assert gitlab.project_variables[SOURCE_PROJECT_ID]["VCENTER_PASS"] == (
        "existing-vcenter-secret"
    )
    assert gitlab.project_variable_options[SOURCE_PROJECT_ID]["VCENTER_PASS"]["masked"] is True


@pytest.mark.asyncio
async def test_deploy_to_dev_autofills_runtime_secret_from_gitlab_group_variable(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    gitlab = FakeGitLab()
    gitlab.read_group_variables[77] = {"VCENTER_PASS": "group-vcenter-secret"}
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab, rancher=rancher)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "group-vcenter-secret"
    }
    assert gitlab.project_variables[SOURCE_PROJECT_ID]["VCENTER_PASS"] == (
        "group-vcenter-secret"
    )


@pytest.mark.asyncio
async def test_deploy_to_dev_autofills_runtime_secret_from_source_compose_file(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID]["docker-compose.yml"] = {
        "file_path": "docker-compose.yml",
        "content": base64.b64encode(
            b"services:\n  app:\n    environment:\n      VCENTER_PASS: source-secret-value\n"
        ).decode("utf-8"),
    }
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab, rancher=rancher)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "source-secret-value"
    }
    assert gitlab.project_variables[SOURCE_PROJECT_ID]["VCENTER_PASS"] == "source-secret-value"


@pytest.mark.asyncio
async def test_deploy_to_dev_autofills_vcenter_runtime_from_deployhub_credential(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    kubeforge = FakeKubeForge(
        {
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/teste-api:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
        runtime_credentials={
            "vcenter": CredentialResolved(
                service="vcenter",
                base_url="https://vcenter.local:9443",
                config={"username": "administrator", "verify_ssl": False},
                secrets={"password": "vcenter-secret-value"},
            )
        },
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            env={"VCENTER_HOST": "", "VCENTER_USER": "", "VCENTER_PORT": ""},
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "vcenter-secret-value"
    }
    assert gitlab.project_variables[SOURCE_PROJECT_ID]["VCENTER_PASS"] == (
        "vcenter-secret-value"
    )
    assert gitlab.project_variable_options[SOURCE_PROJECT_ID]["VCENTER_PASS"]["masked"] is True
    assert kubeforge.generated_payload["env"]["VCENTER_HOST"] == "vcenter.local"
    assert kubeforge.generated_payload["env"]["VCENTER_USER"] == "administrator"
    assert kubeforge.generated_payload["env"]["VCENTER_PORT"] == "9443"


@pytest.mark.asyncio
async def test_deploy_to_dev_commits_sealed_runtime_secret_from_deployhub_credential(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=gitlab,
        rancher=rancher,
        secret_sealer=FakeSecretSealer(),
        runtime_credentials={
            "vcenter": CredentialResolved(
                service="vcenter",
                base_url="https://vcenter.local:9443",
                config={"username": "administrator", "verify_ssl": False},
                secrets={"password": "vcenter-secret-value"},
            )
        },
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": "vcenter-secret-value"
    }
    assert gitlab.gitops_commit is not None
    assert gitlab.gitops_commit["files"]["k8s/runtime-secret.yaml"] == (
        b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"
    )
    assert b"runtime-secret.yaml" in gitlab.gitops_commit["files"]["k8s/kustomization.yaml"]


@pytest.mark.asyncio
async def test_set_source_ci_variables_does_not_mask_non_sensitive_runtime_values(
    repository: ApplicationRepository,
) -> None:
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    await orchestrator._set_source_ci_variables(
        SOURCE_PROJECT_ID,
        "harbor.example.com/deployhub/teste-api",
        runtime_secret_values={
            "VCENTER_HOST": "vcenter.local",
            "VCENTER_PORT": "9443",
            "VCENTER_PASS": "vcenter-secret-value",
        },
    )

    options = gitlab.project_variable_options[SOURCE_PROJECT_ID]
    assert options["VCENTER_HOST"]["masked"] is False
    assert options["VCENTER_PORT"]["masked"] is False
    assert options["VCENTER_PASS"]["masked"] is True


@pytest.mark.asyncio
async def test_deploy_to_dev_allows_unresolved_runtime_credential_with_empty_secret(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(repository, rancher=rancher)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": ""
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_reports_forbidden_group_variable_lookup(
    repository: ApplicationRepository,
) -> None:
    app = await repository.create(
        ApplicationCreate(
            name="teste-api",
            sid="teste",
            source_git_url="https://gitlab.example.com/team/teste-api.git",
            kubeforge_session_id="session-123",
            detected_port=8000,
        )
    )
    gitlab = FakeGitLab()
    gitlab.forbidden_group_variables.add((77, "VCENTER_PASS"))
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab, rancher=rancher)

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            required_secrets=["VCENTER_PASS"],
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("teste-dev", "teste-runtime-secret")] == {
        "VCENTER_PASS": ""
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_allows_existing_runtime_secret_key(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          env:
            - name: OCEANSTOR_PASS
              valueFrom:
                secretKeyRef:
                  name: billing-runtime-secret
                  key: OCEANSTOR_PASS
""",
        }
    )
    rancher = FakeRancher()
    rancher.secret_values[("billing-dev", "billing-runtime-secret")] = {
        "OCEANSTOR_PASS": "existing-real-secret"
    }
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert rancher.namespaces == ["billing-dev", "billing-hom", "billing-prd"]
    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "existing-real-secret"
    }
    assert rancher.secret_values[("billing-hom", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "existing-real-secret"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_overwrites_placeholder_with_empty_unresolved_secret(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          env:
            - name: OCEANSTOR_PASS
              valueFrom:
                secretKeyRef:
                  name: billing-runtime-secret
                  key: OCEANSTOR_PASS
""",
        }
    )
    rancher = FakeRancher()
    rancher.secret_values[("billing-dev", "billing-runtime-secret")] = {
        "OCEANSTOR_PASS": "deployhub-generated-oceanstor-pass"
    }
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": ""
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_overwrites_placeholder_runtime_secret_when_value_is_provided(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          env:
            - name: OCEANSTOR_PASS
              valueFrom:
                secretKeyRef:
                  name: billing-runtime-secret
                  key: OCEANSTOR_PASS
""",
        }
    )
    rancher = FakeRancher()
    rancher.secret_values[("billing-dev", "billing-runtime-secret")] = {
        "OCEANSTOR_PASS": "deployhub-generated-oceanstor-pass"
    }
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            secrets={"OCEANSTOR_PASS": "real-secret-value"},
            validations={"check_events": False},
        ),
    )

    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "real-secret-value"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_reuses_cluster_runtime_secret_value(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    rancher = FakeRancher()
    rancher.secret_values[("old-dev", "old-runtime-secret")] = {
        "OCEANSTOR_PASS": "known-good-secret"
    }
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "known-good-secret"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_reads_runtime_secret_from_gitlab_env(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": '{"password": "$ENV:OCEANSTOR_PASS"}',
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    gitlab.existing_files[SOURCE_PROJECT_ID][".env"] = {
        "file_path": ".env",
        "content": base64.b64encode(b"OCEANSTOR_PASS=from-gitlab\n").decode("utf-8"),
    }
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "OCEANSTOR_PASS": "from-gitlab"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_migrates_literal_json_password_to_runtime_secret(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": """{
  "storages": {
    "s1570": {"user": "dashboard", "pass": "real-storage-pass"},
    "s1571": {"user": "dashboard", "pass": "real-storage-pass"}
  }
}""",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    rancher = FakeRancher()
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.source_commit is not None
    source_config = gitlab.source_commit["files"]["config.json"]
    assert b"real-storage-pass" not in source_config
    assert b"$ENV:BILLING_PASSWORD" in source_config
    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"name: BILLING_PASSWORD" in deployment
    assert b"secretKeyRef:" in deployment
    assert rancher.secret_values[("billing-dev", "billing-runtime-secret")] == {
        "BILLING_PASSWORD": "real-storage-pass"
    }


@pytest.mark.asyncio
async def test_deploy_to_dev_blocks_ambiguous_literal_json_passwords_before_ci(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": """{
  "storages": {
    "s1570": {"user": "dashboard", "pass": "first-pass"},
    "s1571": {"user": "dashboard", "pass": "second-pass"}
  }
}""",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    with pytest.raises(DeploymentError, match="BILLING_PASSWORD"):
        await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.commits == []
    assert gitlab.project_variables == {}
    assert rancher.secret_values == {}


@pytest.mark.asyncio
async def test_deploy_to_dev_rewrites_ambiguous_json_passwords_when_runtime_secret_exists(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = FakeKubeForge(
        {
            "config.json": """{
  "storages": {
    "s1570": {"user": "dashboard", "pass": "wrong-pass"},
    "s1571": {"user": "dashboard", "pass": "backup-pass"}
  }
}""",
            "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
""",
        }
    )
    gitlab = FakeGitLab()
    rancher = FakeRancher()
    rancher.secret_values[("billing-dev", "billing-runtime-secret")] = {
        "BILLING_PASSWORD": "known-good-secret"
    }
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=kubeforge,
        gitlab=gitlab,
        rancher=rancher,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.source_commit is not None
    source_config = gitlab.source_commit["files"]["config.json"]
    assert b"wrong-pass" not in source_config
    assert b"backup-pass" not in source_config
    assert source_config.count(b"$ENV:BILLING_PASSWORD") == 2
    assert gitlab.gitops_commit is not None
    deployment = gitlab.gitops_commit["files"]["k8s/deployment.yaml"]
    assert b"name: BILLING_PASSWORD" in deployment
    assert b"secretKeyRef:" in deployment


@pytest.mark.asyncio
async def test_deploy_to_dev_uses_default_ingress_when_requested_host_is_outside_domain(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=gitlab,
        ingress_domain="10.1.7.48.sslip.io",
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            ingress_host="teste.com.br",
            validations={"check_events": False},
        ),
    )

    assert gitlab.gitops_commit is not None
    assert b"host: billing.10.1.7.48.sslip.io" in gitlab.gitops_commit["files"][
        "k8s/ingress.yaml"
    ]


def test_http_body_validation_rejects_generic_forbidden_text() -> None:
    errors = DeploymentOrchestrator._http_body_validation_errors(
        '{"model":"Unknown","items":[]}',
        min_body_bytes=20,
        response_contains=["items"],
        response_not_contains=['"model":"Unknown"'],
    )

    assert errors == ['response contains forbidden text: "model":"Unknown"']


def test_http_body_validation_accepts_generic_rules() -> None:
    errors = DeploymentOrchestrator._http_body_validation_errors(
        '{"status":"ok","items":[1]}',
        min_body_bytes=10,
        response_contains=['"status":"ok"'],
        response_not_contains=["Unknown"],
    )

    assert errors == []


@pytest.mark.asyncio
async def test_deploy_to_dev_reuses_existing_gitops_project(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.group_projects["billing-api-gitops"] = {
        "id": 777,
        "http_url_to_repo": "https://gitlab.example.com/deployhub/billing-api-gitops.git",
        "name": "billing-api-gitops",
        "path": "billing-api-gitops",
    }
    gitlab.existing_files[777] = {
        "k8s/deployment.yaml": {"file_path": "k8s/deployment.yaml"},
        "overlays/dev/kustomization.yaml": {"file_path": "overlays/dev/kustomization.yaml"},
    }
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.created_projects == []
    assert gitlab.gitops_commit is not None
    assert gitlab.gitops_commit["project_id"] == 777
    assert gitlab.gitops_commit["actions_per_file"]["k8s/deployment.yaml"] == "update"
    assert gitlab.gitops_commit["actions_per_file"]["overlays/dev/kustomization.yaml"] == "update"
    assert gitlab.gitops_commit["actions_per_file"]["overlays/hom/kustomization.yaml"] == "create"


@pytest.mark.asyncio
async def test_deploy_to_dev_reports_gitops_merge_conflict(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = ConflictingGitOpsGitLab()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    with pytest.raises(DeploymentError, match="Conflito ao atualizar o GitOps"):
        await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.gitops_commit is not None
    assert gitlab.created_branches[-1]["branch"] == gitlab.gitops_commit["branch"]
    assert gitlab.deleted_branches[-1]["branch"] == gitlab.gitops_commit["branch"]
    failed_app = await repository.get_by_id(app.id)
    assert failed_app is not None
    assert failed_app.status == "failed"


@pytest.mark.asyncio
async def test_deploy_to_dev_validates_gitops_manifests_before_commit(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    validator = FakeManifestValidator()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=gitlab,
        manifest_validator=validator,
    )

    await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert validator.validated_files
    assert "k8s/deployment.yaml" in validator.validated_files[0]
    assert gitlab.gitops_commit is not None
    events = await repository.list_events(app.id)
    assert any(
        event.event_type == "manifest_validation" and event.status == "success"
        for event in events
    )


@pytest.mark.asyncio
async def test_deploy_to_dev_blocks_gitops_commit_when_manifest_validation_fails(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    validator = FakeManifestValidator(
        ok=False,
        logs=["error: unable to recognize kind Deployment in version apps/v9"],
    )
    orchestrator = _build_orchestrator(
        repository,
        gitlab=gitlab,
        manifest_validator=validator,
    )

    with pytest.raises(DeploymentError, match="Manifest validation failed before GitOps commit"):
        await orchestrator.deploy_to_dev(app, DeployRequest(validations={"check_events": False}))

    assert gitlab.gitops_commit is None
    events = await repository.list_events(app.id)
    failed_events = [
        event
        for event in events
        if event.event_type == "manifest_validation" and event.status == "failed"
    ]
    assert len(failed_events) == 1
    assert "apps/v9" in (failed_events[0].error_message or "")


@pytest.mark.asyncio
async def test_deploy_to_dev_refreshes_expired_kubeforge_session(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    kubeforge = RefreshingKubeForge()
    orchestrator = _build_orchestrator(repository, kubeforge=kubeforge)

    result = await orchestrator.deploy_to_dev(app, DeployRequest())

    assert result.app.status == "materialized"
    assert kubeforge.generated_sessions == ["session-123", "session-refreshed"]
    assert kubeforge.analyze_calls == [
        {
            "git_url": "https://gitlab.example.com/team/billing-api.git",
            "branch": "main",
        }
    ]
    current_app = await repository.get_by_id(app.id)
    assert current_app is not None
    assert current_app.kubeforge_session_id == "session-refreshed"


@pytest.mark.asyncio
async def test_deploy_to_dev_converts_kubeforge_error_to_deployment_error(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(repository, kubeforge=ExpiredSessionKubeForge())

    with pytest.raises(DeploymentError, match="Sessão inválida"):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    failed_app = await repository.get_by_id(app.id)
    assert failed_app is not None
    assert failed_app.status == "failed"
    events = await repository.list_events(app.id)
    failed_event = next(event for event in events if event.status == "failed")
    assert "Sessão inválida" in (failed_event.error_message or "")


@pytest.mark.asyncio
async def test_failed_redeploy_preserves_materialized_status(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(repository)
    materialized = await orchestrator.deploy_to_dev(app, DeployRequest())
    retry_orchestrator = _build_orchestrator(
        repository,
        kubeforge=ExpiredSessionKubeForge(),
    )

    with pytest.raises(DeploymentError, match="Sessão inválida"):
        await retry_orchestrator.deploy_to_dev(materialized.app, DeployRequest())

    current_app = await repository.get_by_id(app.id)
    assert current_app is not None
    assert current_app.status == "materialized"
    events = await repository.list_events(app.id)
    assert any(e.event_type == "materialize" and e.status == "success" for e in events)
    assert any(e.event_type == "deploy" and e.status == "failed" for e in events)


@pytest.mark.asyncio
async def test_promote_updates_target_overlay_and_event(repository: ApplicationRepository) -> None:
    app = await _create_app(repository)
    gitlab = PromotionGitLab()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())
    gitops_project_id = gitlab.created_projects[0]["id"]

    result = await orchestrator.promote(
        deployed.app,
        "hom",
        request=PromoteRequest(source_environment="dev"),
    )

    assert result.environment == "hom"
    assert result.image_tag == "abc12345"
    assert result.git_commit_sha == "commit-sha"
    assert gitlab.project_id == str(gitops_project_id)
    assert gitlab.action == "update"
    overlay_commit = gitlab.commits[-1]
    overlay = overlay_commit["files"]["overlays/hom/kustomization.yaml"]
    assert "namespace: billing-hom" in overlay
    assert 'newTag: "abc12345"' in overlay

    events = await repository.list_events(app.id)
    promotion_events = [event for event in events if event.event_type == "promote"]
    assert len(promotion_events) == 1
    assert promotion_events[0].environment == "hom"
    assert promotion_events[0].image_tag == "abc12345"


@pytest.mark.asyncio
async def test_promote_records_failed_event_when_gitlab_update_fails(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(repository, gitlab=FailingGitLab())
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())

    with pytest.raises(RuntimeError, match="GitLab commit failed"):
        await orchestrator.promote(deployed.app, "hom", PromoteRequest(source_environment="dev"))

    events = await repository.list_events(app.id)
    failed_promotions = [
        event
        for event in events
        if event.event_type == "promote" and event.status == "failed"
    ]
    assert len(failed_promotions) == 1
    assert failed_promotions[0].environment == "hom"
    assert failed_promotions[0].error_message == "GitLab commit failed"


@pytest.mark.asyncio
async def test_rollback_updates_environment_overlay_and_event(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = PromotionGitLab()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())
    gitops_project_id = gitlab.created_projects[0]["id"]

    result = await orchestrator.rollback(
        deployed.app,
        "dev",
        RollbackRequest(image_tag="v1"),
    )

    assert result.environment == "dev"
    assert result.image_tag == "v1"
    assert result.git_commit_sha == "commit-sha"
    assert gitlab.project_id == str(gitops_project_id)
    assert gitlab.action == "update"
    overlay = gitlab.commits[-1]["files"]["overlays/dev/kustomization.yaml"]
    assert "namespace: billing-dev" in overlay
    assert 'newTag: "v1"' in overlay

    environment = await repository.get_environment(app.id, "dev")
    assert environment is not None
    assert environment.current_image_tag == "v1"
    events = await repository.list_events(app.id)
    rollback_events = [event for event in events if event.event_type == "rollback"]
    assert len(rollback_events) == 1
    assert rollback_events[0].image_tag == "v1"


@pytest.mark.asyncio
async def test_rollback_records_failed_event_when_gitlab_update_fails(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(repository, gitlab=FailingGitLab())
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())

    with pytest.raises(RuntimeError, match="GitLab commit failed"):
        await orchestrator.rollback(deployed.app, "dev", RollbackRequest(image_tag="v1"))

    events = await repository.list_events(app.id)
    failed_rollbacks = [
        event
        for event in events
        if event.event_type == "rollback" and event.status == "failed"
    ]
    assert len(failed_rollbacks) == 1
    assert failed_rollbacks[0].environment == "dev"
    assert failed_rollbacks[0].image_tag == "v1"
    assert failed_rollbacks[0].error_message == "GitLab commit failed"


@pytest.mark.asyncio
async def test_rollback_test_applies_previous_image_verifies_and_restores(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = PromotionGitLab()
    argocd = FakeArgoCD()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=gitlab,
        argocd=argocd,
        rancher=rancher,
    )
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())
    await orchestrator.promote(deployed.app, "hom", PromoteRequest(source_environment="dev"))

    result = await orchestrator.test_rollback(
        deployed.app,
        "hom",
        RollbackTestRequest(image_tag="v1"),
    )

    assert result.environment == "hom"
    assert result.tested_image_tag == "v1"
    assert result.restored_image_tag == "abc12345"
    assert result.status == "success"
    assert result.git_commit_sha == "commit-sha"
    assert result.verification["runtime"]["ok"] is True
    assert argocd.synced_applications[-2:] == [
        {"name": "billing-hom", "prune": True},
        {"name": "billing-hom", "prune": True},
    ]
    assert rancher.runtime_snapshots[-1] == {
        "namespace": "billing-hom",
        "app_name": "billing-api",
        "tail_lines": 120,
    }

    test_commit = gitlab.commits[-2]
    restore_commit = gitlab.commits[-1]
    assert 'newTag: "v1"' in test_commit["files"]["overlays/hom/kustomization.yaml"]
    assert 'newTag: "abc12345"' in restore_commit["files"]["overlays/hom/kustomization.yaml"]

    events = await repository.list_events(app.id)
    assert any(
        event.event_type == "rollback_test"
        and event.status == "success"
        and event.image_tag == "v1"
        for event in events
    )
    assert any(
        event.event_type == "rollback_test_restore"
        and event.status == "success"
        and event.image_tag == "abc12345"
        for event in events
    )


@pytest.mark.asyncio
async def test_rollback_test_records_failed_event_when_argocd_is_unhealthy(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(
        repository,
        gitlab=PromotionGitLab(),
        argocd=UnhealthyArgoCD(),
    )
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())

    with pytest.raises(DeploymentError, match="ArgoCD rollback verification failed"):
        await orchestrator.test_rollback(
            deployed.app,
            "dev",
            RollbackTestRequest(image_tag="v1", restore_after_test=False),
        )

    events = await repository.list_events(app.id)
    failed_events = [
        event
        for event in events
        if event.event_type == "rollback_test" and event.status == "failed"
    ]
    assert len(failed_events) == 1
    assert failed_events[0].environment == "dev"
    assert failed_events[0].image_tag == "v1"


@pytest.mark.asyncio
async def test_continuous_healthcheck_syncs_argocd_and_checks_runtime(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    argocd = FakeArgoCD()
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=PromotionGitLab(),
        argocd=argocd,
        rancher=rancher,
    )
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())
    await orchestrator.promote(deployed.app, "hom", PromoteRequest(source_environment="dev"))

    result = await orchestrator.continuous_healthcheck(
        deployed.app,
        "hom",
        ContinuousHealthcheckRequest(iterations=2, interval_seconds=0),
    )

    assert result.environment == "hom"
    assert result.status == "healthy"
    assert result.simulated is False
    assert len(result.checks) == 2
    assert result.failures == []
    assert argocd.synced_applications[-2:] == [
        {"name": "billing-hom", "prune": True},
        {"name": "billing-hom", "prune": True},
    ]
    assert rancher.runtime_snapshots[-1] == {
        "namespace": "billing-hom",
        "app_name": "billing-api",
        "tail_lines": 120,
    }
    assert result.checks[-1]["runtime"]["services"][0]["name"] == "billing-api"
    events = await repository.list_events(app.id)
    assert any(
        event.event_type == "continuous_healthcheck" and event.status == "success"
        for event in events
    )


@pytest.mark.asyncio
async def test_continuous_healthcheck_records_alert_when_runtime_is_degraded(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    rancher = FakeRancher()
    orchestrator = _build_orchestrator(
        repository,
        gitlab=PromotionGitLab(),
        rancher=rancher,
    )
    deployed = await orchestrator.deploy_to_dev(app, DeployRequest())
    rancher.runtime_report = {
        "pods": [
            {
                "name": "billing-api-7d9",
                "phase": "Running",
                "ready": False,
                "restart_count": 5,
                "state_reason": "CrashLoopBackOff",
                "logs": "connection refused",
            }
        ],
        "services": [],
        "events": [{"reason": "BackOff", "message": "container keeps restarting"}],
    }

    result = await orchestrator.continuous_healthcheck(
        deployed.app,
        "dev",
        ContinuousHealthcheckRequest(trigger_sync=False),
    )

    assert result.status == "degraded"
    assert any("CrashLoopBackOff" in failure for failure in result.failures)
    assert "No Kubernetes Service found for application." in result.failures
    events = await repository.list_events(app.id)
    failed_events = [
        event
        for event in events
        if event.event_type == "continuous_healthcheck" and event.status == "failed"
    ]
    assert len(failed_events) == 1
    assert "CrashLoopBackOff" in (failed_events[0].error_message or "")


@pytest.mark.asyncio
async def test_deploy_to_dev_marks_app_failed_when_secret_is_plain(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=FakeKubeForge(
            {"k8s/secret.yaml": "apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"}
        ),
        secret_sealer=False,
    )

    with pytest.raises(PlainSecretFoundError):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    failed_app = await repository.get_by_id(app.id)
    assert failed_app is not None
    assert failed_app.status == "failed"


@pytest.mark.asyncio
async def test_deploy_to_dev_seals_plain_secret_even_when_plaintext_mode_is_explicit(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=FakeKubeForge(
            {
                "k8s/secret.yaml": (
                    "apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"
                    "stringData:\n  OCEANSTOR_PASS: secret-value\n"
                )
            }
        ),
        gitlab=gitlab,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            allow_plaintext_gitops_secrets=True,
            validations={"check_events": False},
        ),
    )

    assert gitlab.gitops_commit is not None
    assert gitlab.gitops_commit["files"]["k8s/secret.yaml"] == (
        b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"
    )


@pytest.mark.asyncio
async def test_deploy_to_dev_blocks_sensitive_configmap_values(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=FakeKubeForge(
            {
                "k8s/configmap.yaml": (
                    "apiVersion: v1\n"
                    "kind: ConfigMap\n"
                    "metadata:\n"
                    "  name: app-config\n"
                    "data:\n"
                    "  OCEANSTOR_PASS: \"\"\n"
                ),
                "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          envFrom:
            - configMapRef:
                name: app-config
""",
            }
        ),
    )

    with pytest.raises(DeploymentError, match="OCEANSTOR_PASS"):
        await orchestrator.deploy_to_dev(app, DeployRequest())


@pytest.mark.asyncio
async def test_deploy_to_dev_allows_sensitive_configmap_when_explicit(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=FakeKubeForge(
            {
                "k8s/configmap.yaml": (
                    "apiVersion: v1\n"
                    "kind: ConfigMap\n"
                    "metadata:\n"
                    "  name: app-config\n"
                    "data:\n"
                    "  OCEANSTOR_PASS: secret-value\n"
                ),
                "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: app
          image: harbor.example.com/deployhub/app:dev
          envFrom:
            - configMapRef:
                name: app-config
""",
            }
        ),
        gitlab=gitlab,
    )

    await orchestrator.deploy_to_dev(
        app,
        DeployRequest(
            allow_plaintext_gitops_secrets=True,
            validations={"check_events": False},
        ),
    )

    assert gitlab.gitops_commit is not None
    assert b"OCEANSTOR_PASS: secret-value" in gitlab.gitops_commit["files"][
        "k8s/configmap.yaml"
    ]


@pytest.mark.asyncio
async def test_deploy_to_dev_seals_plain_secret_when_sealer_exists(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    orchestrator = _build_orchestrator(
        repository,
        kubeforge=FakeKubeForge(
            {"k8s/secret.yaml": "apiVersion: v1\nkind: Secret\nmetadata:\n  name: app\n"}
        ),
        gitlab=gitlab,
        secret_sealer=FakeSecretSealer(),
    )

    await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.gitops_commit is not None
    assert gitlab.gitops_commit["files"]["k8s/secret.yaml"] == (
        b"apiVersion: bitnami.com/v1alpha1\nkind: SealedSecret\n"
    )



@pytest.mark.asyncio
async def test_deploy_waits_for_pipeline_to_succeed_before_creating_argocd_apps(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.pipeline_status_sequence = ["pending", "running", "running", "success"]
    argocd = FakeArgoCD()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab, argocd=argocd)

    await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.gitops_commit is not None
    assert len(argocd.created_applications) == 3
    assert len(gitlab.pipeline_calls) >= 4
    events = await repository.list_events(app.id)
    image_build_statuses = [e.status for e in events if e.event_type == "image_build"]
    assert "started" in image_build_statuses
    assert "success" in image_build_statuses


@pytest.mark.asyncio
async def test_deploy_fails_when_source_pipeline_fails(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.pipeline_status_sequence = ["running", "failed"]
    argocd = FakeArgoCD()
    orchestrator = _build_orchestrator(repository, gitlab=gitlab, argocd=argocd)

    with pytest.raises(DeploymentError, match="pipeline failed"):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.gitops_commit is None
    assert argocd.created_applications == []
    failed_app = await repository.get_by_id(app.id)
    assert failed_app is not None
    assert failed_app.status == "failed"


@pytest.mark.asyncio
async def test_deploy_fails_when_pipeline_wait_times_out(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.pipeline_status_sequence = ["pending"]
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    with pytest.raises(DeploymentError, match="did not complete within"):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    assert gitlab.gitops_commit is None


@pytest.mark.asyncio
async def test_deploy_fails_fast_when_pipeline_has_no_runner(
    repository: ApplicationRepository,
) -> None:
    app = await _create_app(repository)
    gitlab = FakeGitLab()
    gitlab.pipeline_status_sequence = ["pending"]
    gitlab.pipeline_jobs = [{"id": 1, "name": "build", "status": "pending", "runner": None}]
    orchestrator = _build_orchestrator(repository, gitlab=gitlab)

    with pytest.raises(DeploymentError, match="pending without runner"):
        await orchestrator.deploy_to_dev(app, DeployRequest())

    failed_app = await repository.get_by_id(app.id)
    assert failed_app is not None
    assert failed_app.status == "failed"
