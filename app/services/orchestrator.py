import asyncio
import base64
import json
import re
import time
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urlparse
from uuid import uuid4
from zipfile import ZipFile

import httpx

from app.db.models import Application
from app.repositories.applications import ApplicationRepository
from app.schemas.app import (
    ContinuousHealthcheckRequest,
    DeployRequest,
    PromoteRequest,
    RollbackRequest,
    RollbackTestRequest,
)
from app.schemas.credentials import CredentialResolved
from app.services.app_detection import detect_app_type
from app.services.argocd_client import ArgoCDClient, ArgoCDError
from app.services.artifacts import (
    allow_kubernetes_network_policy_egress,
    allow_kubernetes_network_policy_ingress,
    ensure_kustomization_resource,
    extract_zip_files,
    find_environment_variable_refs,
    json_password_values,
    kubernetes_secret_env_ref_names,
    kubernetes_workload_env_names,
    move_json_password_values_to_env_refs,
    move_sensitive_configmap_keys_to_secret_refs,
    normalize_kubernetes_deployment_runtime,
    normalize_kubernetes_http_probe_paths,
    set_kubernetes_deployment_node_hostname,
    set_kubernetes_deployment_revision_history_limit,
    set_kubernetes_env_vars,
    set_kubernetes_image_pull_secret,
    set_kubernetes_runtime_secret_manifest,
    set_kubernetes_secret_env_refs,
)
from app.services.circuit_breaker import evaluate_runtime_circuit
from app.services.deploy_policy import (
    detect_egress_targets,
    is_sensitive_key,
    plaintext_secret_env_names,
    scan_plaintext_secrets,
    scan_sensitive_configmap_values,
)
from app.services.deploy_profiles import apply_deploy_profile
from app.services.gitlab_client import GitLabClient, GitLabError, GitLabMergeConflictError
from app.services.harbor_client import HarborClient
from app.services.image_references import update_image_references
from app.services.kubeforge_client import KubeForgeClient, KubeForgeError
from app.services.kustomize_overlays import build_environment_overlays, build_ingress
from app.services.manifest_validator import ManifestValidator
from app.services.observability import get_logger, log_event, metrics
from app.services.progressive_delivery import apply_progressive_strategy
from app.services.rancher_client import RancherClient, RancherError
from app.services.sealed_secrets import SecretSealer, seal_or_reject_kubernetes_secrets


class DeploymentError(RuntimeError):
    pass


logger = get_logger(__name__)


@dataclass(frozen=True)
class DeploymentResult:
    app: Application
    gitops_repo_url: str
    argocd_app_name: str
    namespace: str


@dataclass(frozen=True)
class SourceDockerBuild:
    dockerfile_path: str
    context_dir: str
    exposed_port: int | None = None


@dataclass(frozen=True)
class PromotionResult:
    app: Application
    environment: str
    image_tag: str
    git_commit_sha: str | None


@dataclass(frozen=True)
class RollbackResult:
    app: Application
    environment: str
    image_tag: str
    git_commit_sha: str | None


@dataclass(frozen=True)
class RollbackTestResult:
    app: Application
    environment: str
    tested_image_tag: str
    restored_image_tag: str | None
    status: str
    git_commit_sha: str | None
    verification: dict


@dataclass(frozen=True)
class ContinuousHealthcheckResult:
    app: Application
    environment: str
    status: str
    simulated: bool
    checks: list[dict]
    failures: list[str]


class DeploymentOrchestrator:
    def __init__(
        self,
        applications: ApplicationRepository,
        kubeforge: KubeForgeClient,
        gitlab: GitLabClient,
        argocd: ArgoCDClient,
        gitlab_group_id: int,
        harbor_project: str,
        harbor_url: str,
        ingress_domain: str | None = None,
        ingress_node_hostname: str | None = None,
        harbor_image_pull_secret_name: str | None = None,
        network_policy_egress_cidrs: tuple[str, ...] = (),
        network_policy_egress_tcp_ports: tuple[int, ...] = (),
        harbor_user: str | None = None,
        harbor_token: str | None = None,
        harbor_verify_ssl: bool = True,
        secret_sealer: SecretSealer | None = None,
        rancher: RancherClient | None = None,
        runtime_credentials: dict[str, CredentialResolved] | None = None,
        harbor_validate_image_exists: bool = False,
        pipeline_wait_timeout_s: int = 600,
        pipeline_poll_interval_s: float = 5.0,
        manifest_validator: ManifestValidator | None = None,
    ) -> None:
        self.applications = applications
        self.kubeforge = kubeforge
        self.gitlab = gitlab
        self.argocd = argocd
        self.gitlab_group_id = gitlab_group_id
        self.harbor_project = harbor_project
        self.harbor_url = harbor_url.rstrip("/")
        self.ingress_domain = ingress_domain.strip(".") if ingress_domain else None
        self.ingress_node_hostname = ingress_node_hostname
        self.harbor_image_pull_secret_name = harbor_image_pull_secret_name
        self.network_policy_egress_cidrs = network_policy_egress_cidrs
        self.network_policy_egress_tcp_ports = network_policy_egress_tcp_ports
        self.harbor_user = harbor_user
        self.harbor_token = harbor_token
        self.harbor_verify_ssl = harbor_verify_ssl
        self.secret_sealer = secret_sealer
        self.rancher = rancher
        self.runtime_credentials = runtime_credentials or {}
        self.runtime_secret_lookup_errors: list[str] = []
        self.harbor_validate_image_exists = harbor_validate_image_exists
        self.pipeline_wait_timeout_s = pipeline_wait_timeout_s
        self.pipeline_poll_interval_s = pipeline_poll_interval_s
        self.manifest_validator = manifest_validator or ManifestValidator()

    async def deploy_to_dev(self, app: Application, request: DeployRequest) -> DeploymentResult:
        self._validate_deploy_request(request)
        if not app.kubeforge_session_id:
            raise DeploymentError("Application does not have a KubeForge session id.")
        await self._validate_external_tokens_before_deploy(app)

        deploy_started_at = metrics.deploy_started()
        previous_status = app.status
        namespace = request.namespace or f"{app.sid}-dev"
        runtime_secret_name = self._runtime_secret_name(app.sid)
        image_repository = app.image_repository or self._default_image_repository(app.name)
        argocd_app_name = f"{app.sid}-dev"
        environments = self._environment_plan(app.sid, request.namespace)
        source_branch = app.source_branch or "main"
        effective_port = request.port or app.detected_port
        ingress_host = self._resolve_ingress_host(app.sid, request.ingress_host)

        app = await self.applications.mark_deploying(app)
        log_event(
            logger,
            20,
            "Deploy started",
            app_id=app.id,
            app=app.name,
            sid=app.sid,
            namespace=namespace,
            source_branch=source_branch,
        )
        await self.applications.record_event(
            app,
            environment_name="dev",
            event_type="deploy_start",
            status="started",
            error_message="Deploy iniciado pelo DeployHub.",
        )
        try:
            source_project = await self._resolve_source_project(app)
            source_project_id = source_project["id"]
            await self.applications.set_source_gitlab_project_id(app, str(source_project_id))
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="source_resolved",
                status="success",
                error_message=f"Projeto GitLab origem resolvido: {source_project_id}.",
            )
            detection = await detect_app_type(self.gitlab, source_project_id, source_branch)
            detected_framework = (
                app.framework
                if app.framework and app.framework != "unknown"
                else detection.framework
            )
            source_docker_build = await self._detect_source_docker_build(
                source_project_id,
                source_branch,
            )
            deploy_profile = request.deploy_profile or detection.suggested_profile
            source_required_secret_keys = await self._source_environment_variable_refs(
                source_project_id,
                source_branch,
            )
            credential_env_values = self._runtime_env_values_from_credentials(
                source_required_secret_keys | set(request.env) | set(request.required_secrets)
            )
            effective_env = self._merge_runtime_env(credential_env_values, request.env)
            flask_entrypoint: str | None = None
            if detected_framework == "flask":
                flask_entrypoint = await self._detect_python_entrypoint(
                    source_project_id,
                    source_branch,
                )
                detected_runtime_port = await self._detect_flask_runtime_port(
                    source_project_id,
                    source_branch,
                    flask_entrypoint,
                )
                if detected_runtime_port:
                    effective_port = detected_runtime_port
                    if app.detected_port != detected_runtime_port:
                        app = await self.applications.set_detected_port(app, detected_runtime_port)
            fastapi_entrypoint: str | None = None
            if detected_framework == "fastapi":
                fastapi_entrypoint = await self._detect_fastapi_entrypoint(
                    source_project_id,
                    source_branch,
                )
            if source_docker_build and source_docker_build.exposed_port:
                effective_port = source_docker_build.exposed_port
                if app.detected_port != source_docker_build.exposed_port:
                    app = await self.applications.set_detected_port(
                        app,
                        source_docker_build.exposed_port,
                    )

            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="kubeforge",
                status="started",
                error_message="Gerando artefatos Kubernetes com KubeForge.",
            )
            zip_bytes = await self._generate_kubeforge_artifacts(
                app,
                source_branch,
                {
                    "app_name": app.name,
                    "image": f"{image_repository}:dev",
                    "namespace": namespace,
                    "port": effective_port,
                    "replicas": request.replicas,
                    "env": effective_env,
                },
            )
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="kubeforge",
                status="success",
                error_message="Artefatos Kubernetes gerados e baixados.",
            )
            files = extract_zip_files(zip_bytes)
            egress_targets = detect_egress_targets(files)
            artifact_env_refs = find_environment_variable_refs(files)
            implicit_env_defaults = {
                name: self._default_runtime_env_value(name, effective_port)
                for name in artifact_env_refs
                if name not in effective_env
                and name not in request.secrets
                and name not in request.required_secrets
                and not is_sensitive_key(name)
            }
            self._validate_plaintext_env(
                effective_env,
                allow_plaintext_gitops_secrets=request.allow_plaintext_gitops_secrets,
            )
            files = normalize_kubernetes_deployment_runtime(files)
            if not request.allow_plaintext_gitops_secrets:
                files = move_sensitive_configmap_keys_to_secret_refs(
                    files,
                    runtime_secret_name,
                )
                files = set_kubernetes_secret_env_refs(
                    files,
                    {
                        name
                        for name in find_environment_variable_refs(files)
                        if is_sensitive_key(name)
                    },
                    runtime_secret_name,
                )
                files = set_kubernetes_secret_env_refs(
                    files,
                    set(request.secrets) | set(request.required_secrets),
                    runtime_secret_name,
                )
            files = set_kubernetes_env_vars(files, implicit_env_defaults)
            files = apply_deploy_profile(files, deploy_profile)
            files = apply_progressive_strategy(
                files,
                request.deploy_strategy,
                app.name,
                canary_steps=request.canary.steps,
                pause_between_steps=request.canary.pause_between_steps,
            )
            files = set_kubernetes_env_vars(files, effective_env)
            files = set_kubernetes_deployment_node_hostname(
                files,
                self.ingress_node_hostname,
            )
            files = set_kubernetes_image_pull_secret(
                files,
                self.harbor_image_pull_secret_name,
            )
            files = allow_kubernetes_network_policy_egress(
                files,
                self.network_policy_egress_cidrs,
                self.network_policy_egress_tcp_ports,
            )
            files = allow_kubernetes_network_policy_ingress(files)
            files = set_kubernetes_deployment_revision_history_limit(files, limit=1)
            if detected_framework == "flask":
                files = normalize_kubernetes_http_probe_paths(
                    files,
                    await self._detect_flask_health_path(
                        source_project_id,
                        source_branch,
                        flask_entrypoint,
                    ),
                )
            if detected_framework == "fastapi":
                files = normalize_kubernetes_http_probe_paths(
                    files,
                    await self._detect_fastapi_health_path(
                        source_project_id,
                        source_branch,
                        fastapi_entrypoint or "main:app",
                    ),
                )
            files = await seal_or_reject_kubernetes_secrets(files, self.secret_sealer)
            self._validate_environment_refs(
                files,
                set(effective_env) | set(request.secrets) | set(request.required_secrets),
            )

            source_files, gitops_files = self._partition_artifacts(files)
            migrated_source_secret_values: dict[str, str] = {}
            pending_json_password_migration = False
            json_password_env_name = self._json_password_env_name(app.sid)
            if not request.allow_plaintext_gitops_secrets:
                source_json_password_values = json_password_values(source_files)
                source_files, migrated_source_secret_values = (
                    move_json_password_values_to_env_refs(
                        source_files,
                        env_name=json_password_env_name,
                    )
                )
                pending_json_password_migration = bool(
                    source_json_password_values and not migrated_source_secret_values
                )
            source_secret_refs = source_required_secret_keys | find_environment_variable_refs(
                source_files
            )
            if pending_json_password_migration:
                source_secret_refs.add(json_password_env_name)
            if source_secret_refs and not request.allow_plaintext_gitops_secrets:
                gitops_files = set_kubernetes_secret_env_refs(
                    gitops_files,
                    {name for name in source_secret_refs if is_sensitive_key(name)},
                    runtime_secret_name,
                )
            required_runtime_secret_keys = kubernetes_secret_env_ref_names(
                gitops_files,
                runtime_secret_name,
            )
            required_runtime_secret_keys.update(request.required_secrets)
            if not request.allow_plaintext_gitops_secrets:
                self._validate_gitops_secret_scan(gitops_files)
                self._validate_sensitive_configmaps(gitops_files)
            if ingress_host:
                gitops_files["k8s/ingress.yaml"] = build_ingress(
                    app.name,
                    ingress_host,
                    service_name=app.name,
                ).encode("utf-8")
                gitops_files = ensure_kustomization_resource(
                    gitops_files,
                    "k8s/kustomization.yaml",
                    "ingress.yaml",
                )
            if source_docker_build:
                source_files.pop("Dockerfile", None)
            elif "Dockerfile" in source_files and detected_framework == "flask":
                resolved_entrypoint = flask_entrypoint or "app.py"
                source_files["Dockerfile"] = self._flask_dockerfile(
                    effective_port or 5000,
                ).encode("utf-8")
                source_files["_deployhub_run.py"] = self._flask_run_wrapper(
                    resolved_entrypoint,
                ).encode("utf-8")
            elif "Dockerfile" in source_files and detected_framework == "fastapi":
                source_files["Dockerfile"] = self._fastapi_dockerfile(
                    effective_port or 8000,
                    fastapi_entrypoint or "main:app",
                ).encode("utf-8")
            source_files[".gitlab-ci.yml"] = self._gitlab_ci(
                context_dir=source_docker_build.context_dir if source_docker_build else ".",
                dockerfile_path=(
                    source_docker_build.dockerfile_path if source_docker_build else "Dockerfile"
                ),
            ).encode("utf-8")
            source_files[".dockerignore"] = self._dockerignore().encode("utf-8")

            source_runtime_secret_values = await self._runtime_secret_values_from_source(
                source_project_id,
                source_branch,
                required_runtime_secret_keys - set(request.secrets),
            )
            self.runtime_secret_lookup_errors = []
            gitlab_ci_secret_values = await self._runtime_secret_values_from_gitlab_ci(
                source_project_id,
                source_project,
                (
                    required_runtime_secret_keys
                    - set(request.secrets)
                    - set(source_runtime_secret_values)
                ),
            )
            source_runtime_secret_values = {
                **migrated_source_secret_values,
                **self._runtime_secret_values_from_credentials(
                    required_runtime_secret_keys - set(request.secrets)
                ),
                **source_runtime_secret_values,
                **gitlab_ci_secret_values,
            }
            runtime_secret_values = await self._ensure_runtime_secret(
                namespace,
                runtime_secret_name,
                request.secrets,
                required_runtime_secret_keys,
                fallback_values=source_runtime_secret_values,
                allow_unresolved_keys=set(request.required_secrets),
            )
            await self._ensure_environment_runtime_secrets(
                environments,
                runtime_secret_name,
                runtime_secret_values,
                primary_namespace=namespace,
            )
            await self._ensure_environment_image_pull_secrets(environments)
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="runtime_secret",
                status="success",
                error_message=(
                    f"Secret {runtime_secret_name} preparado em "
                    f"{len(environments)} namespace(s) com "
                    f"{len(runtime_secret_values)} chave(s)."
                ),
            )
            if pending_json_password_migration:
                source_files, _ = move_json_password_values_to_env_refs(
                    source_files,
                    env_name=json_password_env_name,
                    allow_ambiguous=True,
                )
            if runtime_secret_values:
                gitops_files = set_kubernetes_runtime_secret_manifest(
                    gitops_files,
                    runtime_secret_name,
                    runtime_secret_values,
                )
                gitops_files = await seal_or_reject_kubernetes_secrets(
                    gitops_files,
                    self.secret_sealer,
                )

            await self._set_source_ci_variables(
                source_project_id,
                image_repository,
                runtime_secret_values=runtime_secret_values,
            )

            source_actions = await self._actions_for_files(
                source_project_id, source_branch, source_files
            )
            source_commit = await self.gitlab.commit_files(
                source_project_id,
                source_branch,
                f"DeployHub: bootstrap CI for {app.name}",
                source_files,
                actions_per_file=source_actions,
            )
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="source_commit",
                status="success",
                error_message="CI da aplicação atualizado no GitLab.",
                git_commit_sha=source_commit.get("id"),
            )

            await self._wait_for_source_pipeline(
                app, source_project_id, str(source_commit.get("id"))
            )
            dev_image_tag = self._commit_image_tag(source_commit)
            await self._ensure_harbor_image_tag_available(app, image_repository, dev_image_tag)
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="image_publish",
                status="success",
                image_tag=dev_image_tag,
                error_message=f"Imagem publicada: {image_repository}:{dev_image_tag}.",
                git_commit_sha=source_commit.get("id"),
            )
            gitops_files.update(
                build_environment_overlays(
                    image_repository,
                    environments,
                    image_tags={
                        str(environment["name"]): dev_image_tag
                        for environment in environments
                    },
                )
            )
            image_update = update_image_references(gitops_files, image_repository, dev_image_tag)
            gitops_files = image_update.files
            if image_update.changed_paths:
                await self.applications.record_event(
                    app,
                    environment_name="dev",
                    event_type="image_reference_update",
                    status="success",
                    image_tag=dev_image_tag,
                    error_message=(
                        "Referências de imagem atualizadas no GitOps: "
                        f"{', '.join(image_update.changed_paths)}."
                    ),
                    git_commit_sha=source_commit.get("id"),
                )
            gitops_files = await seal_or_reject_kubernetes_secrets(
                gitops_files,
                self.secret_sealer,
            )
            await self._validate_gitops_manifests(app, gitops_files)

            gitops_project = await self._get_or_create_gitops_project(app.name)
            gitops_repo_url = gitops_project["http_url_to_repo"]
            await self.gitlab.unprotect_branch(gitops_project["id"], "main")
            gitops_actions = await self._actions_for_files(
                gitops_project["id"], "main", gitops_files
            )
            await self._commit_gitops_files_safely(
                gitops_project["id"],
                app.name,
                "deploy",
                "Initial GitOps artifacts",
                gitops_files,
                actions_per_file=gitops_actions,
            )
            metrics.phase("gitops_commit", "success")
            log_event(
                logger,
                20,
                "GitOps manifests committed",
                app=app.name,
                project_id=gitops_project["id"],
                files=len(gitops_files),
            )
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="gitops_commit",
                status="success",
                error_message=f"GitOps atualizado no projeto {gitops_project['id']}.",
            )

            await self.argocd.upsert_repository(
                gitops_repo_url,
                username="oauth2",
                password=self.gitlab.token,
                insecure=True,
            )

            for environment in environments:
                environment_argocd_app_name = str(environment["argocd_app_name"])
                log_event(
                    logger,
                    20,
                    "ArgoCD manifest application requested",
                    app=environment_argocd_app_name,
                    path=f"overlays/{environment['name']}",
                    namespace=environment["namespace"],
                )
                await self.argocd.upsert_application(
                    name=environment_argocd_app_name,
                    repo_url=gitops_repo_url,
                    path=f"overlays/{environment['name']}",
                    namespace=str(environment["namespace"]),
                    auto_sync=bool(environment["auto_sync"]),
                )
                try:
                    await self._sync_argocd_application(environment_argocd_app_name)
                    status_snapshot = await self._argocd_status_snapshot(
                        environment_argocd_app_name
                    )
                    metrics.phase("argocd_sync", "success")
                    await self.applications.record_event(
                        app,
                        environment_name=str(environment["name"]),
                        event_type="argocd_sync",
                        status="success",
                        error_message=(
                            f"ArgoCD sincronizou {environment_argocd_app_name}. "
                            f"sync={status_snapshot.get('sync_status')} "
                            f"health={status_snapshot.get('health_status')}."
                        ),
                    )
                except ArgoCDError as exc:
                    metrics.phase("argocd_sync", "warning")
                    metrics.alert(
                        "argocd",
                        "ArgoCD sync failed",
                        app=environment_argocd_app_name,
                        error=str(exc),
                    )
                    log_event(
                        logger,
                        40,
                        "ALERT ArgoCD sync failed",
                        app=environment_argocd_app_name,
                        error=exc,
                    )
                    await self.applications.record_event(
                        app,
                        environment_name=str(environment["name"]),
                        event_type="argocd_sync",
                        status="warning",
                        error_message=(
                            f"ArgoCD não sincronizou {environment_argocd_app_name}: {exc}"
                        ),
                    )
                    pass
            try:
                if request.validations.http or request.smoke_tests:
                    await self._run_post_deploy_validations(ingress_host, request)
                if request.validations.check_events:
                    await self._run_runtime_circuit_breaker(namespace, app.name, request)
            except DeploymentError:
                if request.on_failure == "rollback":
                    await self._rollback_dev_if_possible(app, argocd_app_name)
                raise
            materialized_app = await self.applications.mark_materialized(
                app,
                gitops_repo_url=gitops_repo_url,
                gitlab_project_id=str(gitops_project["id"]),
                source_gitlab_project_id=str(source_project_id),
                image_repository=image_repository,
                environments=environments,
                ingress_host=ingress_host,
                git_commit_sha=source_commit.get("id"),
                dev_image_tag=dev_image_tag,
            )
            if egress_targets and not self.network_policy_egress_cidrs:
                await self.applications.record_event(
                    materialized_app,
                    environment_name="dev",
                    event_type="preflight",
                    status="warning",
                    error_message=(
                        "External egress targets detected without configured "
                        f"NetworkPolicy allow list: {', '.join(egress_targets[:10])}"
                    ),
                    git_commit_sha=source_commit.get("id"),
                )
            metrics.deploy_finished(deploy_started_at, success=True)
            log_event(
                logger,
                20,
                "Deploy completed",
                app=app.name,
                namespace=namespace,
                gitops_repo=gitops_repo_url,
                image_tag=dev_image_tag,
            )
            return DeploymentResult(
                app=materialized_app,
                gitops_repo_url=gitops_repo_url,
                argocd_app_name=argocd_app_name,
                namespace=namespace,
            )
        except (GitLabError, KubeForgeError, ArgoCDError) as exc:
            metrics.deploy_finished(deploy_started_at, success=False, error=str(exc))
            metrics.alert("deploy", "Deploy failed", app=app.name, error=str(exc))
            log_event(logger, 40, "ALERT Deploy failed", app=app.name, error=exc)
            failed_status = (
                previous_status
                if previous_status in {"materialized", "image_published", "deployed"}
                else "failed"
            )
            await self.applications.mark_failed(app, str(exc), status=failed_status)
            raise DeploymentError(str(exc)) from exc
        except Exception as exc:
            metrics.deploy_finished(deploy_started_at, success=False, error=str(exc))
            metrics.alert("deploy", "Deploy failed", app=app.name, error=str(exc))
            log_event(logger, 40, "ALERT Deploy failed", app=app.name, error=exc)
            failed_status = (
                previous_status
                if previous_status in {"materialized", "image_published", "deployed"}
                else "failed"
            )
            await self.applications.mark_failed(app, str(exc), status=failed_status)
            raise

    async def promote(
        self,
        app: Application,
        target_environment: str,
        request: PromoteRequest,
    ) -> PromotionResult:
        image_tag = request.image_tag
        try:
            if target_environment not in {"hom", "prd"}:
                raise DeploymentError("Promotion target must be 'hom' or 'prd'.")
            if target_environment == "prd" and request.source_environment != "hom":
                raise DeploymentError("PRD promotions must use HOM as the source environment.")
            if not app.gitlab_project_id:
                raise DeploymentError("Application does not have a GitLab project id.")
            if not app.image_repository:
                raise DeploymentError("Application does not have an image repository.")

            source_environment = await self.applications.get_environment(
                app.id,
                request.source_environment,
            )
            target = await self.applications.get_environment(app.id, target_environment)
            if source_environment is None:
                raise DeploymentError(
                    f"Source environment '{request.source_environment}' does not exist."
                )
            if target is None:
                raise DeploymentError(f"Target environment '{target_environment}' does not exist.")

            image_tag = request.image_tag or source_environment.current_image_tag
            if not image_tag:
                raise DeploymentError(
                    f"Source environment '{request.source_environment}' does not have an image tag."
                )

            overlay_path = f"overlays/{target_environment}/kustomization.yaml"
            overlay_content = self._promotion_overlay(
                app.image_repository,
                target.namespace,
                image_tag,
            )
            commit = await self._commit_gitops_files_safely(
                app.gitlab_project_id,
                app.name,
                f"promote-{target_environment}",
                f"Promote {app.name} to {target_environment.upper()}",
                {overlay_path: overlay_content},
                action="update",
            )
            promoted_app = await self.applications.mark_promoted(
                app,
                environment_name=target_environment,
                image_tag=image_tag,
                git_commit_sha=commit.get("id"),
                triggered_by=request.triggered_by,
            )
            return PromotionResult(
                app=promoted_app,
                environment=target_environment,
                image_tag=image_tag,
                git_commit_sha=commit.get("id"),
            )
        except Exception as exc:
            if target_environment in {"hom", "prd"}:
                await self.applications.record_event(
                    app,
                    environment_name=target_environment,
                    event_type="promote",
                    status="failed",
                    image_tag=image_tag,
                    error_message=str(exc),
                    triggered_by=request.triggered_by,
                )
            raise

    async def rollback(
        self,
        app: Application,
        environment_name: str,
        request: RollbackRequest,
    ) -> RollbackResult:
        try:
            if environment_name not in {"dev", "hom", "prd"}:
                raise DeploymentError("Rollback environment must be 'dev', 'hom', or 'prd'.")
            if not app.gitlab_project_id:
                raise DeploymentError("Application does not have a GitLab project id.")
            if not app.image_repository:
                raise DeploymentError("Application does not have an image repository.")

            environment = await self.applications.get_environment(app.id, environment_name)
            if environment is None:
                raise DeploymentError(f"Environment '{environment_name}' does not exist.")

            overlay_path = f"overlays/{environment_name}/kustomization.yaml"
            overlay_content = self._promotion_overlay(
                app.image_repository,
                environment.namespace,
                request.image_tag,
            )
            commit = await self._commit_gitops_files_safely(
                app.gitlab_project_id,
                app.name,
                f"rollback-{environment_name}",
                f"Rollback {app.name} {environment_name.upper()} to {request.image_tag}",
                {overlay_path: overlay_content},
                action="update",
            )
            rolled_back_app = await self.applications.mark_rolled_back(
                app,
                environment_name=environment_name,
                image_tag=request.image_tag,
                git_commit_sha=commit.get("id"),
                triggered_by=request.triggered_by,
            )
            return RollbackResult(
                app=rolled_back_app,
                environment=environment_name,
                image_tag=request.image_tag,
                git_commit_sha=commit.get("id"),
            )
        except Exception as exc:
            if environment_name in {"dev", "hom", "prd"}:
                await self.applications.record_event(
                    app,
                    environment_name=environment_name,
                    event_type="rollback",
                    status="failed",
                    image_tag=request.image_tag,
                    error_message=str(exc),
                    triggered_by=request.triggered_by,
                )
            raise

    async def test_rollback(
        self,
        app: Application,
        environment_name: str,
        request: RollbackTestRequest,
    ) -> RollbackTestResult:
        tested_tag = request.image_tag
        current_tag: str | None = None
        git_commit_sha: str | None = None
        try:
            if environment_name not in {"dev", "hom"}:
                raise DeploymentError("Rollback test can target only 'dev' or staging 'hom'.")
            if not app.gitlab_project_id:
                raise DeploymentError("Application does not have a GitLab project id.")
            if not app.image_repository:
                raise DeploymentError("Application does not have an image repository.")

            environment = await self.applications.get_environment(app.id, environment_name)
            if environment is None:
                raise DeploymentError(f"Environment '{environment_name}' does not exist.")
            current_tag = environment.current_image_tag
            if not current_tag:
                raise DeploymentError(
                    f"Environment '{environment_name}' does not have a current image tag."
                )

            tested_tag = tested_tag or await self._previous_image_tag(app, current_tag)
            if tested_tag == current_tag:
                raise DeploymentError("Rollback test image tag must differ from current tag.")
            await self._ensure_harbor_image_tag_available(app, app.image_repository, tested_tag)

            await self.applications.record_event(
                app,
                environment_name=environment_name,
                event_type="rollback_test",
                status="started",
                image_tag=tested_tag,
                triggered_by=request.triggered_by,
            )
            commit = await self._apply_environment_image_overlay(
                app,
                environment_name,
                environment.namespace,
                tested_tag,
                f"Test rollback {app.name} {environment_name.upper()} to {tested_tag}",
            )
            git_commit_sha = commit.get("id")
            argocd_app_name = environment.argocd_app_name or f"{app.sid}-{environment_name}"
            await self._sync_argocd_application(argocd_app_name)
            verification = await self._verify_rollback_runtime(
                app,
                environment_name,
                environment.namespace,
                argocd_app_name,
            )
            await self.applications.record_event(
                app,
                environment_name=environment_name,
                event_type="rollback_test",
                status="success",
                image_tag=tested_tag,
                git_commit_sha=git_commit_sha,
                triggered_by=request.triggered_by,
            )
            metrics.phase("rollback_test", "success")
            log_event(
                logger,
                20,
                "Rollback test succeeded",
                app=app.name,
                environment=environment_name,
                image_tag=tested_tag,
            )
            return RollbackTestResult(
                app=app,
                environment=environment_name,
                tested_image_tag=tested_tag,
                restored_image_tag=current_tag if request.restore_after_test else None,
                status="success",
                git_commit_sha=git_commit_sha,
                verification=verification,
            )
        except Exception as exc:
            if environment_name in {"dev", "hom"}:
                await self.applications.record_event(
                    app,
                    environment_name=environment_name,
                    event_type="rollback_test",
                    status="failed",
                    image_tag=tested_tag,
                    error_message=str(exc),
                    git_commit_sha=git_commit_sha,
                    triggered_by=request.triggered_by,
                )
            metrics.phase("rollback_test", "failed")
            metrics.alert(
                "rollback_test",
                "Rollback test failed",
                app=app.name,
                environment=environment_name,
                image_tag=tested_tag,
                error=str(exc),
            )
            log_event(
                logger,
                40,
                "ALERT Rollback test failed",
                app=app.name,
                environment=environment_name,
                image_tag=tested_tag,
                error=exc,
            )
            raise
        finally:
            if request.restore_after_test and current_tag and app.gitlab_project_id:
                try:
                    environment = await self.applications.get_environment(app.id, environment_name)
                    if environment is not None:
                        await self._apply_environment_image_overlay(
                            app,
                            environment_name,
                            environment.namespace,
                            current_tag,
                            (
                                f"Restore {app.name} {environment_name.upper()} "
                                "after rollback test"
                            ),
                        )
                        argocd_app_name = (
                            environment.argocd_app_name or f"{app.sid}-{environment_name}"
                        )
                        await self._sync_argocd_application(argocd_app_name)
                        await self.applications.record_event(
                            app,
                            environment_name=environment_name,
                            event_type="rollback_test_restore",
                            status="success",
                            image_tag=current_tag,
                            triggered_by=request.triggered_by,
                        )
                except Exception as restore_exc:
                    metrics.alert(
                        "rollback_test",
                        "Rollback test restore failed",
                        app=app.name,
                        environment=environment_name,
                        image_tag=current_tag,
                        error=str(restore_exc),
                    )
                    log_event(
                        logger,
                        40,
                        "ALERT Rollback test restore failed",
                        app=app.name,
                        environment=environment_name,
                        image_tag=current_tag,
                        error=restore_exc,
                    )
                    await self.applications.record_event(
                        app,
                        environment_name=environment_name,
                        event_type="rollback_test_restore",
                        status="failed",
                        image_tag=current_tag,
                        error_message=str(restore_exc),
                        triggered_by=request.triggered_by,
                    )

    async def continuous_healthcheck(
        self,
        app: Application,
        environment_name: str,
        request: ContinuousHealthcheckRequest,
    ) -> ContinuousHealthcheckResult:
        if environment_name not in {"dev", "hom", "prd"}:
            raise DeploymentError("Healthcheck environment must be 'dev', 'hom', or 'prd'.")
        environment = await self.applications.get_environment(app.id, environment_name)
        if environment is None:
            raise DeploymentError(f"Environment '{environment_name}' does not exist.")
        if not environment.argocd_app_name:
            raise DeploymentError(f"Environment '{environment_name}' does not have an ArgoCD app.")

        simulated = environment_name == "prd" and request.production_simulated
        should_sync = request.trigger_sync and not simulated
        checks: list[dict] = []
        failures: list[str] = []
        await self.applications.record_event(
            app,
            environment_name=environment_name,
            event_type="continuous_healthcheck",
            status="started",
            image_tag=environment.current_image_tag,
            triggered_by=request.triggered_by,
        )
        log_event(
            logger,
            20,
            "Continuous healthcheck started",
            app=app.name,
            environment=environment_name,
            namespace=environment.namespace,
            iterations=request.iterations,
            simulated=simulated,
        )

        for index in range(request.iterations):
            if index and request.interval_seconds:
                await asyncio.sleep(request.interval_seconds)
            check = await self._run_healthcheck_probe(
                app,
                environment_name,
                environment.namespace,
                environment.argocd_app_name,
                should_sync=should_sync,
                tail_lines=request.tail_lines,
                iteration=index + 1,
            )
            checks.append(check)
            failures.extend(check["failures"])

        status = "healthy" if not failures else "degraded"
        event_status = "success" if status == "healthy" else "failed"
        error_message = None if status == "healthy" else "; ".join(failures[:8])
        await self.applications.record_event(
            app,
            environment_name=environment_name,
            event_type="continuous_healthcheck",
            status=event_status,
            image_tag=environment.current_image_tag,
            error_message=error_message,
            triggered_by=request.triggered_by,
        )
        metrics.phase("continuous_healthcheck", event_status)
        if failures:
            metrics.alert(
                "continuous_healthcheck",
                "Continuous healthcheck failed",
                app=app.name,
                environment=environment_name,
                failures=error_message,
            )
            log_event(
                logger,
                40,
                "ALERT Continuous healthcheck failed",
                app=app.name,
                environment=environment_name,
                failures=error_message,
            )
        else:
            log_event(
                logger,
                20,
                "Continuous healthcheck succeeded",
                app=app.name,
                environment=environment_name,
                checks=len(checks),
            )
        return ContinuousHealthcheckResult(
            app=app,
            environment=environment_name,
            status=status,
            simulated=simulated,
            checks=checks,
            failures=failures,
        )

    async def _resolve_source_project(self, app: Application) -> dict:
        if app.source_gitlab_project_id:
            project = await self.gitlab.find_project_by_path(app.source_gitlab_project_id)
            if project is not None:
                return await self._ensure_pipeline_project_visibility(project)
        path = self._extract_project_path(app.source_git_url)
        project = await self.gitlab.find_project_by_path(path)
        if project is None:
            raise DeploymentError(
                f"Source GitLab project not found for path '{path}'. "
                "Ensure the source repository exists and the orchestrator token has access."
            )
        return await self._ensure_pipeline_project_visibility(project)

    async def _generate_kubeforge_artifacts(
        self,
        app: Application,
        branch: str,
        config: dict,
    ) -> bytes:
        if not app.kubeforge_session_id:
            raise DeploymentError("Application does not have a KubeForge session id.")

        try:
            return await self._generate_and_download(app.kubeforge_session_id, config)
        except KubeForgeError as exc:
            if app.kubeforge_session_id.startswith(
                "dev-fallback-"
            ) or self._is_git_clone_auth_error(str(exc)):
                return self._dev_fallback_artifacts(app, config)
            if not self._is_expired_kubeforge_session_error(str(exc)):
                raise

        try:
            analysis = await self.kubeforge.analyze_git(app.source_git_url, branch)
            session_id = analysis.get("session_id")
            if not session_id:
                raise DeploymentError("KubeForge did not return a new session id.")
            refreshed_app = await self.applications.set_kubeforge_session_id(app, str(session_id))
            app.kubeforge_session_id = refreshed_app.kubeforge_session_id
            return await self._generate_and_download(str(session_id), config)
        except KubeForgeError as exc:
            if self._is_git_clone_auth_error(str(exc)):
                return self._dev_fallback_artifacts(app, config)
            raise

    async def _generate_and_download(self, session_id: str, config: dict) -> bytes:
        await self.kubeforge.generate(session_id, config)
        return await self.kubeforge.download_zip(session_id)

    @staticmethod
    def _dev_fallback_artifacts(app: Application, config: dict) -> bytes:
        app_name = str(config["app_name"])
        namespace = str(config["namespace"])
        image = str(config["image"])
        port = int(config.get("port") or app.detected_port or 8000)
        replicas = int(config.get("replicas") or 1)
        files = {
            "Dockerfile": DeploymentOrchestrator._generic_dockerfile(port),
            "k8s/deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}
  namespace: {namespace}
  labels:
    app: {app_name}
spec:
  replicas: {replicas}
  selector:
    matchLabels:
      app: {app_name}
  template:
    metadata:
      labels:
        app: {app_name}
    spec:
      containers:
        - name: {app_name}
          image: {image}
          ports:
            - containerPort: {port}
          readinessProbe:
            httpGet:
              path: /health
              port: {port}
            initialDelaySeconds: 10
            periodSeconds: 10
          livenessProbe:
            httpGet:
              path: /health
              port: {port}
            initialDelaySeconds: 30
            periodSeconds: 20
""",
            "k8s/service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}
  namespace: {namespace}
  labels:
    app: {app_name}
spec:
  selector:
    app: {app_name}
  ports:
    - name: http
      port: 80
      targetPort: {port}
""",
            "k8s/kustomization.yaml": """resources:
  - deployment.yaml
  - service.yaml
""",
        }
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            for path, content in files.items():
                archive.writestr(path, content)
        return buffer.getvalue()

    @staticmethod
    def _is_expired_kubeforge_session_error(message: str) -> bool:
        normalized = message.lower()
        return "sess" in normalized and (
            "expir" in normalized or "inv" in normalized or "invalid" in normalized
        )

    @staticmethod
    def _is_git_clone_auth_error(message: str) -> bool:
        normalized = message.lower()
        return (
            "falha ao clonar" in normalized
            or "could not read username" in normalized
            or "authentication failed" in normalized
            or "repository not found" in normalized
        )

    async def _actions_for_files(
        self,
        project_id: int | str,
        branch: str,
        files: dict[str, bytes],
    ) -> dict[str, str]:
        actions: dict[str, str] = {}
        for path in files:
            existing = await self.gitlab.get_repository_file(project_id, path, ref=branch)
            actions[path] = "update" if existing else "create"
        return actions

    async def _commit_gitops_files_safely(
        self,
        project_id: int | str,
        app_name: str,
        purpose: str,
        commit_message: str,
        files: dict[str, bytes | str],
        action: str = "create",
        actions_per_file: dict[str, str] | None = None,
        target_branch: str = "main",
    ) -> dict:
        temp_branch = self._temporary_gitops_branch(app_name, purpose)
        try:
            await self.gitlab.create_branch(project_id, temp_branch, ref=target_branch)
            commit = await self.gitlab.commit_files(
                project_id,
                temp_branch,
                commit_message,
                files,
                action=action,
                actions_per_file=actions_per_file,
            )
            await self.gitlab.merge_branch(
                project_id,
                temp_branch,
                target_branch=target_branch,
                title=commit_message,
                remove_source_branch=True,
            )
            return commit
        except GitLabMergeConflictError as exc:
            raise DeploymentError(
                "Conflito ao atualizar o GitOps: outra alteração chegou ao branch "
                f"{target_branch} antes do merge da branch temporária {temp_branch}. "
                "Reexecute o deploy após revisar o conflito no GitLab."
            ) from exc
        finally:
            try:
                await self.gitlab.delete_branch(project_id, temp_branch)
            except GitLabError:
                pass

    async def _validate_gitops_manifests(
        self,
        app: Application,
        gitops_files: dict[str, bytes],
    ) -> None:
        result = self.manifest_validator.validate_files(gitops_files)
        logs = "\n".join(result.logs[-20:])
        if result.ok:
            metrics.phase("manifest_validation", "success")
            log_event(
                logger,
                20,
                "Manifest validation succeeded",
                app=app.name,
                files=len(gitops_files),
            )
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="manifest_validation",
                status="success",
                error_message="Manifestos GitOps validados com kubectl dry-run client.",
            )
            return

        metrics.phase("manifest_validation", "failed")
        metrics.alert("manifest_validation", "Manifest validation failed", app=app.name, logs=logs)
        log_event(logger, 40, "ALERT Manifest validation failed", app=app.name, logs=logs)
        await self.applications.record_event(
            app,
            environment_name="dev",
            event_type="manifest_validation",
            status="failed",
            error_message=logs or "Manifest validation failed.",
        )
        raise DeploymentError(
            "Manifest validation failed before GitOps commit:\n"
            f"{logs or 'no validator output'}"
        )

    async def _wait_for_source_pipeline(
        self,
        app: Application,
        project_id: int | str,
        commit_sha: str,
    ) -> dict:
        if not commit_sha:
            return {}

        await self.applications.record_event(
            app,
            environment_name="dev",
            event_type="image_build",
            status="started",
            git_commit_sha=commit_sha,
        )
        metrics.phase("image_build", "started")
        log_event(logger, 20, "Source pipeline wait started", app=app.name, commit=commit_sha[:8])

        elapsed = 0.0
        step = max(self.pipeline_poll_interval_s, 0.01)
        last_status: str | None = None
        while elapsed < self.pipeline_wait_timeout_s:
            try:
                pipelines = await self.gitlab.list_pipelines(project_id, per_page=20)
            except GitLabError as exc:
                raise DeploymentError(f"Failed to list GitLab pipelines: {exc}") from exc

            match = next((p for p in pipelines if p.get("sha") == commit_sha), None)
            if match is not None:
                pipeline_status = str(match.get("status") or "")
                if pipeline_status != last_status:
                    last_status = pipeline_status
                    await self.applications.record_event(
                        app,
                        environment_name="dev",
                        event_type="image_build",
                        status=pipeline_status or "unknown",
                        git_commit_sha=commit_sha,
                    )

                if pipeline_status == "success":
                    metrics.phase("image_build", "success")
                    log_event(
                        logger,
                        20,
                        "Source pipeline succeeded",
                        app=app.name,
                        commit=commit_sha[:8],
                    )
                    return match
                if pipeline_status in {"failed", "canceled", "skipped"}:
                    error_message = (
                        f"GitLab pipeline {pipeline_status} for commit {commit_sha[:8]}"
                    )
                    metrics.phase("image_build", "failed")
                    metrics.alert("gitlab_pipeline", error_message, app=app.name)
                    log_event(
                        logger,
                        40,
                        "ALERT Source pipeline failed",
                        app=app.name,
                        status=pipeline_status,
                    )
                    raise DeploymentError(error_message)
                if pipeline_status == "pending" and await self._pipeline_has_no_runner(
                    project_id,
                    match,
                ):
                    metrics.phase("image_build", "failed")
                    metrics.alert(
                        "gitlab_pipeline",
                        "Pipeline pending without runner",
                        app=app.name,
                    )
                    raise DeploymentError(
                        f"GitLab pipeline pending without runner for commit {commit_sha[:8]}"
                    )

            await asyncio.sleep(self.pipeline_poll_interval_s)
            elapsed += step

        metrics.phase("image_build", "failed")
        metrics.alert("gitlab_pipeline", "Pipeline wait timed out", app=app.name)
        raise DeploymentError(
            f"GitLab pipeline did not complete within {self.pipeline_wait_timeout_s}s"
            f" for commit {commit_sha[:8]}"
        )

    async def _pipeline_has_no_runner(self, project_id: int | str, pipeline: dict) -> bool:
        pipeline_id = pipeline.get("id")
        if pipeline_id is None or not hasattr(self.gitlab, "list_pipeline_jobs"):
            return False
        try:
            jobs = await self.gitlab.list_pipeline_jobs(project_id, pipeline_id)
        except GitLabError:
            return False
        pending_jobs = [job for job in jobs if job.get("status") == "pending"]
        if not pending_jobs:
            return False
        return all(not job.get("runner") for job in pending_jobs)

    async def _detect_python_entrypoint(self, project_id: int | str, branch: str) -> str:
        for path in ("dashboard_api.py", "app.py", "main.py", "wsgi.py"):
            if await self.gitlab.get_repository_file(project_id, path, ref=branch):
                return path
        return "app.py"

    async def _detect_source_docker_build(
        self,
        project_id: int | str,
        branch: str,
    ) -> SourceDockerBuild | None:
        try:
            tree = await self.gitlab.list_repository_tree(
                project_id,
                ref=branch,
                recursive=True,
                per_page=500,
            )
        except Exception:
            tree = []

        files = {
            str(item.get("path") or "")
            for item in tree
            if item.get("type") == "blob" and str(item.get("path") or "")
        }
        dockerfiles = [path for path in files if path.endswith("Dockerfile")]
        if not dockerfiles:
            return None

        def score(path: str) -> tuple[int, int, int, str]:
            directory = path.rsplit("/", 1)[0] if "/" in path else ""
            has_requirements = f"{directory}/requirements.txt" in files if directory else False
            has_compose = any(
                candidate in files
                for candidate in (
                    f"{directory}/docker-compose.yml" if directory else "docker-compose.yml",
                    f"{directory}/docker-compose.yaml" if directory else "docker-compose.yaml",
                )
            )
            is_root = 1 if path == "Dockerfile" else 0
            return (is_root, 0 if has_requirements else 1, 0 if has_compose else 1, path)

        dockerfile_path = sorted(dockerfiles, key=score)[0]
        context_dir = dockerfile_path.rsplit("/", 1)[0] if "/" in dockerfile_path else "."
        content = await self._source_text(project_id, dockerfile_path, branch)
        return SourceDockerBuild(
            dockerfile_path=dockerfile_path,
            context_dir=context_dir,
            exposed_port=self._extract_dockerfile_exposed_port(content or ""),
        )

    async def _detect_fastapi_entrypoint(self, project_id: int | str, branch: str) -> str:
        try:
            tree = await self.gitlab.list_repository_tree(
                project_id,
                ref=branch,
                recursive=True,
                per_page=500,
            )
        except Exception:
            tree = []

        python_paths = [
            str(item.get("path") or "")
            for item in tree
            if item.get("type") == "blob" and str(item.get("path") or "").endswith(".py")
        ]
        preferred_paths = [
            "main.py",
            "app.py",
            *sorted(python_paths, key=lambda path: (path.count("/"), path)),
        ]
        seen: set[str] = set()
        for path in preferred_paths:
            if not path or path in seen:
                continue
            seen.add(path)
            file = await self.gitlab.get_repository_file(project_id, path, ref=branch)
            if not file:
                continue
            text = self._decode_gitlab_file(file)
            if "FastAPI(" not in text and "from fastapi import" not in text:
                continue
            module = path.removesuffix(".py").replace("/", ".").replace("\\", ".")
            return f"{module}:app"
        return "main:app"

    async def _detect_flask_health_path(
        self,
        project_id: int | str,
        branch: str,
        entrypoint: str,
    ) -> str | None:
        content = await self._source_text(project_id, entrypoint, branch)
        if content is None:
            return None
        if "/api/health" in content:
            return "/api/health"
        if "/health" in content:
            return "/health"
        return None

    async def _detect_fastapi_health_path(
        self,
        project_id: int | str,
        branch: str,
        entrypoint: str,
    ) -> str | None:
        module = entrypoint.split(":", 1)[0]
        entrypoint_path = f"{module.replace('.', '/')}.py"
        content = await self._source_text(project_id, entrypoint_path, branch)
        if content is None:
            return None

        direct = re.search(
            r'@app\.(?:get|api_route)\(\s*["\']([^"\']*health[^"\']*)["\']',
            content,
        )
        if direct:
            return direct.group(1)

        prefix_match = re.search(
            r'@app\.(?:get|api_route)\(\s*API_PREFIX\s*\+\s*["\']([^"\']*health[^"\']*)["\']',
            content,
        )
        if prefix_match:
            prefix = await self._detect_fastapi_api_prefix(
                project_id,
                branch,
                entrypoint_path,
            )
            return f"{prefix.rstrip('/')}/{prefix_match.group(1).lstrip('/')}"
        return None

    async def _detect_fastapi_api_prefix(
        self,
        project_id: int | str,
        branch: str,
        entrypoint_path: str,
    ) -> str:
        directory = entrypoint_path.rsplit("/", 1)[0] if "/" in entrypoint_path else ""
        candidates = [f"{directory}/config.py" if directory else "config.py", "config.py"]
        for path in dict.fromkeys(candidates):
            content = await self._source_text(project_id, path, branch)
            if content is None:
                continue
            match = re.search(r"api_prefix\s*:\s*str\s*=\s*[\"']([^\"']+)[\"']", content)
            if match:
                return match.group(1)
        return "/api/v1"

    @staticmethod
    def _extract_dockerfile_exposed_port(content: str) -> int | None:
        match = re.search(r"(?im)^\s*EXPOSE\s+(\d{2,5})(?:/tcp)?\s*$", content)
        if not match:
            return None
        port = int(match.group(1))
        if 1 <= port <= 65535:
            return port
        return None

    async def _detect_flask_runtime_port(
        self,
        project_id: int | str,
        branch: str,
        entrypoint: str,
    ) -> int | None:
        candidates = [entrypoint, "config.py", ".env.example"]
        for path in dict.fromkeys(candidates):
            content = await self._source_text(project_id, path, branch)
            if content is None:
                continue
            port = self._extract_runtime_port(content)
            if port is not None:
                return port
        return None

    @staticmethod
    def _extract_runtime_port(content: str) -> int | None:
        patterns = (
            r"\bapp\.run\([^)]*port\s*=\s*(\d{2,5})",
            r"\bport\s*=\s*int\s*\(\s*os\.(?:environ\.get|getenv)\([^,]+,\s*(\d{2,5})",
            r"\bport\s*=\s*int\([^)]*default\s*=\s*[\"']?(\d{2,5})",
            r"\bPORT\s*=\s*[\"']?(\d{2,5})",
            r"\bporta\s+(\d{2,5})\b",
        )
        for pattern in patterns:
            match = re.search(pattern, content, flags=re.IGNORECASE | re.DOTALL)
            if not match:
                continue
            port = int(match.group(1))
            if 1 <= port <= 65535:
                return port
        return None

    async def _source_text(
        self,
        project_id: int | str,
        path: str,
        branch: str,
    ) -> str | None:
        file_data = await self.gitlab.get_repository_file(project_id, path, ref=branch)
        if not file_data:
            return None
        if isinstance(file_data, dict):
            content = file_data.get("content")
            if isinstance(content, str):
                try:
                    return base64.b64decode(content).decode("utf-8")
                except (ValueError, UnicodeDecodeError):
                    return None
        if isinstance(file_data, bytes):
            return file_data.decode("utf-8", errors="ignore")
        if isinstance(file_data, str):
            return file_data
        return None

    async def _set_source_ci_variables(
        self,
        project_id: int | str,
        image_repository: str,
        runtime_secret_values: dict[str, str] | None = None,
    ) -> None:
        variables = {
            "HARBOR_HOST": self._harbor_host(),
            "IMAGE_REPOSITORY": image_repository,
        }
        if self.harbor_user:
            variables["HARBOR_USER"] = self.harbor_user
        if self.harbor_token:
            variables["HARBOR_TOKEN"] = self.harbor_token

        masked_keys = {"HARBOR_TOKEN"}
        for key, value in (runtime_secret_values or {}).items():
            if key and value:
                variables[key] = value
                if is_sensitive_key(key):
                    masked_keys.add(key)

        for key, value in variables.items():
            if not value:
                continue
            masked = key in masked_keys
            try:
                await self.gitlab.upsert_project_variable(
                    project_id,
                    key,
                    value,
                    masked=masked,
                    protected=False,
                )
            except GitLabError as exc:
                if masked and self._is_gitlab_masked_value_invalid_error(str(exc)):
                    raise DeploymentError(
                        "GitLab recusou a variável CI mascarada "
                        f"{key}. O valor precisa atender às regras de mask do GitLab. "
                        "Atualize essa credencial no DeployHub/GitLab ou use um valor "
                        "compatível com variável masked."
                    ) from exc
                raise

    async def _get_or_create_gitops_project(self, app_name: str) -> dict:
        project_name = self._gitops_project_name(app_name)
        existing = await self.gitlab.find_group_project(self.gitlab_group_id, project_name)
        if existing is not None:
            return await self._ensure_pipeline_project_visibility(existing)
        return await self.gitlab.create_project(
            project_name,
            self.gitlab_group_id,
            visibility="internal",
        )

    async def _ensure_pipeline_project_visibility(self, project: dict) -> dict:
        if project.get("visibility") != "private":
            return project
        project_id = project.get("id")
        if not project_id:
            return project
        try:
            return await self.gitlab.update_project_visibility(project_id, "internal")
        except GitLabError as exc:
            raise DeploymentError(
                "GitLab project is private and cannot be prepared for pipeline clone. "
                "Set project/group visibility to internal or allow the runner job token "
                "to read the repository."
            ) from exc

    @staticmethod
    def _validate_deploy_request(request: DeployRequest) -> None:
        if request.deploy_strategy == "canary" and not request.canary.steps:
            raise DeploymentError(
                "Canary deploy strategy requires at least one canary step."
            )
        if request.on_failure == "rollback" and not (
            request.validations.http or request.smoke_tests
        ):
            raise DeploymentError(
                "Rollback policy requires post-deploy validations or smoke tests."
            )

    @staticmethod
    def _is_gitlab_masked_value_invalid_error(message: str) -> bool:
        normalized = message.lower()
        return "value" in normalized and "invalid" in normalized

    @staticmethod
    def _validate_plaintext_env(
        env: dict[str, str],
        *,
        allow_plaintext_gitops_secrets: bool = False,
    ) -> None:
        if allow_plaintext_gitops_secrets:
            return
        sensitive = plaintext_secret_env_names(env)
        if not sensitive:
            return
        raise DeploymentError(
            "Sensitive environment variables must be provided through Kubernetes "
            "Secret, SealedSecret, or ExternalSecret manifests, not plaintext deploy env: "
            f"{', '.join(sensitive)}."
        )

    @staticmethod
    def _validate_gitops_secret_scan(gitops_files: dict[str, bytes]) -> None:
        findings = scan_plaintext_secrets(gitops_files)
        if not findings:
            return
        rendered = "; ".join(finding.render() for finding in findings[:5])
        raise DeploymentError(f"Secret scanner blocked GitOps commit: {rendered}")

    @staticmethod
    def _validate_sensitive_configmaps(gitops_files: dict[str, bytes]) -> None:
        findings = scan_sensitive_configmap_values(gitops_files)
        if not findings:
            return
        rendered = "; ".join(finding.render() for finding in findings[:5])
        raise DeploymentError(
            "Sensitive runtime configuration cannot be published in ConfigMap. "
            "Use Kubernetes Secret, SealedSecret, or ExternalSecret for these keys: "
            f"{rendered}"
        )

    async def _apply_environment_image_overlay(
        self,
        app: Application,
        environment_name: str,
        namespace: str,
        image_tag: str,
        commit_message: str,
    ) -> dict:
        if not app.gitlab_project_id:
            raise DeploymentError("Application does not have a GitLab project id.")
        if not app.image_repository:
            raise DeploymentError("Application does not have an image repository.")
        overlay_path = f"overlays/{environment_name}/kustomization.yaml"
        overlay_content = self._promotion_overlay(
            app.image_repository,
            namespace,
            image_tag,
        )
        return await self._commit_gitops_files_safely(
            app.gitlab_project_id,
            app.name,
            f"rollback-test-{environment_name}",
            commit_message,
            {overlay_path: overlay_content},
            action="update",
        )

    async def _previous_image_tag(self, app: Application, current_tag: str) -> str:
        if not app.image_repository:
            raise DeploymentError("Application does not have an image repository.")
        if not self.harbor_user or not self.harbor_token:
            raise DeploymentError("Harbor credentials are required to discover previous tags.")
        project, repository = self._harbor_project_repository(app.image_repository)
        harbor = HarborClient(
            self.harbor_url,
            self.harbor_user,
            self.harbor_token,
            verify_ssl=self.harbor_verify_ssl,
            timeout=15.0,
        )
        tags = await harbor.list_tags(project, repository)
        for item in tags:
            tag = item.get("tag")
            if tag and tag != current_tag:
                return str(tag)
        raise DeploymentError(
            f"Could not find a previous Harbor tag for {app.image_repository}."
        )

    def _harbor_project_repository(self, image_repository: str) -> tuple[str, str]:
        host = self._harbor_host()
        repository_path = image_repository
        if repository_path.startswith(f"{host}/"):
            repository_path = repository_path[len(host) + 1 :]
        if "/" not in repository_path:
            raise DeploymentError(
                f"Invalid image repository for Harbor validation: {image_repository}"
            )
        project, repository = repository_path.split("/", 1)
        return project, repository

    async def _validate_external_tokens_before_deploy(self, app: Application) -> None:
        failures: list[str] = []
        for service, client in (("gitlab", self.gitlab), ("argocd", self.argocd)):
            health = getattr(client, "health", None)
            if health is None:
                continue
            try:
                await health()
            except Exception as exc:
                failures.append(self._token_failure_message(service, exc))

        if self.harbor_validate_image_exists:
            if not self.harbor_user or not self.harbor_token:
                failures.append(
                    "Harbor token is missing. Renew it through PUT /api/credentials/harbor "
                    "or update HARBOR_ROBOT_USER/HARBOR_ROBOT_TOKEN in .env."
                )
            else:
                try:
                    await HarborClient(
                        self.harbor_url,
                        self.harbor_user,
                        self.harbor_token,
                        verify_ssl=self.harbor_verify_ssl,
                        timeout=10.0,
                    ).health()
                except Exception as exc:
                    failures.append(self._token_failure_message("harbor", exc))

        if not failures:
            metrics.phase("credential_validation", "success")
            log_event(logger, 20, "Credential validation succeeded", app=app.name)
            return

        message = "Credential validation failed before deploy: " + "; ".join(failures)
        await self.applications.record_event(
            app,
            environment_name="dev",
            event_type="credential_validation",
            status="failed",
            error_message=message,
        )
        metrics.phase("credential_validation", "failed")
        metrics.alert("credentials", "Credential validation failed", app=app.name, error=message)
        log_event(logger, 40, "ALERT Credential validation failed", app=app.name, error=message)
        raise DeploymentError(message)

    @staticmethod
    def _token_failure_message(service: str, exc: Exception) -> str:
        return (
            f"{service} token is invalid or expired. Renew it through "
            f"PUT /api/credentials/{service} or update the corresponding .env variables. "
            f"Cause: {exc}"
        )

    async def _validate_image_tag_exists(self, image_repository: str, tag: str) -> None:
        if not self.harbor_validate_image_exists:
            return
        if not self.harbor_user or not self.harbor_token:
            raise DeploymentError("Harbor image validation is enabled but credentials are missing.")

        project, repository = self._harbor_project_repository(image_repository)
        harbor = HarborClient(
            self.harbor_url,
            self.harbor_user,
            self.harbor_token,
            verify_ssl=self.harbor_verify_ssl,
            timeout=15.0,
        )
        last_error: str | None = None
        for _ in range(6):
            try:
                tags = await harbor.list_tags(project, repository)
            except httpx.HTTPError as exc:
                last_error = str(exc)
            else:
                if any(item.get("tag") == tag for item in tags):
                    return
                last_error = f"tag {tag} not present"
            await asyncio.sleep(5)
        raise DeploymentError(
            f"Image tag not found in Harbor: {image_repository}:{tag}. {last_error or ''}".strip()
        )

    async def _ensure_harbor_image_tag_available(
        self,
        app: Application,
        image_repository: str,
        tag: str,
    ) -> None:
        try:
            await self._validate_image_tag_exists(image_repository, tag)
        except Exception as exc:
            metrics.alert(
                "harbor",
                "Image tag unavailable",
                image=f"{image_repository}:{tag}",
                error=str(exc),
            )
            log_event(
                logger,
                40,
                "ALERT Harbor image tag unavailable",
                image=f"{image_repository}:{tag}",
                error=exc,
            )
            await self.applications.record_event(
                app,
                environment_name="dev",
                event_type="image_publish",
                status="failed",
                image_tag=tag,
                error_message=(
                    "Tag da imagem indisponível no Harbor; GitOps não será atualizado: "
                    f"{image_repository}:{tag}. {exc}"
                ),
            )
            raise

    async def _run_post_deploy_validations(
        self,
        ingress_host: str | None,
        request: DeployRequest,
    ) -> None:
        if not ingress_host:
            raise DeploymentError("Post-deploy HTTP validations require an ingress host.")

        checks = [
            (
                item.path,
                item.expect_status,
                item.timeout_seconds,
                item.max_latency_ms,
                item.min_body_bytes,
                item.response_contains,
                item.response_not_contains,
            )
            for item in request.validations.http
        ]
        checks.extend(
            (
                item.path,
                item.expect_status,
                item.timeout_seconds,
                item.max_latency_ms,
                item.min_body_bytes,
                item.response_contains,
                item.response_not_contains,
            )
            for item in request.smoke_tests
        )
        for (
            path,
            expect_status,
            timeout_seconds,
            max_latency_ms,
            min_body_bytes,
            response_contains,
            response_not_contains,
        ) in checks:
            await self._check_http_smoke(
                ingress_host,
                path,
                expect_status,
                timeout_seconds,
                max_latency_ms,
                min_body_bytes,
                response_contains,
                response_not_contains,
            )

    async def _run_runtime_circuit_breaker(
        self,
        namespace: str,
        app_sid: str,
        request: DeployRequest,
    ) -> None:
        if not self.rancher or not request.validations.check_events:
            return
        last_report: dict | None = None
        for _ in range(12):
            try:
                snapshot = await self.rancher.runtime_snapshot(namespace, app_sid, tail_lines=120)
            except RancherError as exc:
                metrics.alert(
                    "rancher",
                    "Runtime snapshot failed",
                    namespace=namespace,
                    error=str(exc),
                )
                log_event(
                    logger,
                    40,
                    "ALERT Rancher runtime snapshot failed",
                    namespace=namespace,
                    error=exc,
                )
                raise DeploymentError(f"Runtime validation failed through Rancher: {exc}") from exc
            report = evaluate_runtime_circuit(snapshot)
            last_report = report
            for pod in snapshot.get("pods") or []:
                log_event(
                    logger,
                    20,
                    "Deploy pod status",
                    namespace=namespace,
                    pod=pod.get("name"),
                    phase=pod.get("phase"),
                    ready=pod.get("ready"),
                    restarts=pod.get("restart_count"),
                )
            if report["ok"]:
                logs = "\n".join(
                    str(pod.get("logs") or "") for pod in snapshot.get("pods") or []
                )
                if request.validations.log_error_pattern and re.search(
                    request.validations.log_error_pattern,
                    logs,
                    flags=re.IGNORECASE,
                ):
                    metrics.alert(
                        "runtime",
                        "Runtime log error pattern matched",
                        namespace=namespace,
                    )
                    log_event(
                        logger,
                        40,
                        "ALERT Runtime log error pattern matched",
                        namespace=namespace,
                    )
                    raise DeploymentError(
                        "Runtime validation failed: log error pattern matched."
                    )
                metrics.phase("runtime_validation", "success")
                return
            await asyncio.sleep(5)
        breaches = ", ".join((last_report or {}).get("breaches") or ["unknown breach"])
        metrics.phase("runtime_validation", "failed")
        metrics.alert(
            "runtime",
            "Runtime circuit breaker opened",
            namespace=namespace,
            breaches=breaches,
        )
        log_event(
            logger,
            40,
            "ALERT Runtime circuit breaker opened",
            namespace=namespace,
            breaches=breaches,
        )
        raise DeploymentError(f"Runtime circuit breaker opened: {breaches}")

    async def _ensure_runtime_secret(
        self,
        namespace: str,
        secret_name: str,
        provided_values: dict[str, str],
        required_keys: set[str],
        fallback_values: dict[str, str] | None = None,
        allow_unresolved_keys: set[str] | None = None,
    ) -> dict[str, str]:
        fallback_values = fallback_values or {}
        allow_unresolved_keys = allow_unresolved_keys or set()
        provided_keys = {key for key, value in provided_values.items() if value}
        empty_keys = sorted(key for key, value in provided_values.items() if not value)
        if empty_keys:
            raise DeploymentError(
                "Runtime Secret values cannot be empty: " + ", ".join(empty_keys)
            )
        if not required_keys and not provided_keys:
            return {}
        if self.rancher is None:
            raise DeploymentError(
                "Runtime Secret management requires Rancher credentials. "
                f"Required Secret: {secret_name}; keys: "
                f"{', '.join(sorted(required_keys or provided_keys))}."
            )

        try:
            await self.rancher.ensure_namespace(namespace)
            existing_keys = await self.rancher.secret_keys(namespace, secret_name)
            keys_needing_values = set(required_keys - provided_keys)
            reused_values: dict[str, str] = {}
            if keys_needing_values and hasattr(self.rancher, "find_secret_values"):
                raw_reused_values = await self.rancher.find_secret_values(
                    keys_needing_values,
                    preferred_secret_names={secret_name},
                )
                reused_values = {
                    key: value
                    for key, value in raw_reused_values.items()
                    if value and not self._is_runtime_secret_placeholder(value)
                }
                provided_keys.update(reused_values)
            valid_existing_keys = {
                key
                for key in existing_keys
                if key not in keys_needing_values or key in reused_values
            }
            missing_keys = sorted(required_keys - valid_existing_keys - provided_keys)
            fallback_to_write = {
                key: value
                for key, value in fallback_values.items()
                if (
                    key in missing_keys
                    and value
                    and not self._is_runtime_secret_placeholder(value)
                )
            }
            if fallback_to_write:
                provided_keys.update(fallback_to_write)
                missing_keys = sorted(required_keys - existing_keys - provided_keys)
            generated_values = {
                key: self._default_runtime_secret_value(key)
                for key in missing_keys
                if self._can_generate_runtime_secret_value(key)
            }
            if generated_values:
                provided_keys.update(generated_values)
                fallback_to_write.update(generated_values)
                missing_keys = sorted(required_keys - existing_keys - provided_keys)
            if missing_keys:
                unresolved_defaults = {
                    key: ""
                    for key in missing_keys
                    if (key in allow_unresolved_keys or key in existing_keys)
                    and self._can_deploy_with_unresolved_runtime_secret(key)
                }
                if unresolved_defaults:
                    fallback_to_write.update(unresolved_defaults)
                    provided_keys.update(unresolved_defaults)
                    missing_keys = sorted(
                        required_keys - existing_keys - provided_keys
                    )
                if missing_keys:
                    raise DeploymentError(
                        f"Missing runtime Secret values for {secret_name}: "
                        f"{', '.join(missing_keys)}. Provide them through automatic "
                        "runtime credentials or create the Kubernetes Secret before deploying."
                    )
            values_to_write = {**fallback_to_write, **reused_values, **provided_values}
            if values_to_write:
                await self.rancher.upsert_secret_data(
                    namespace,
                    secret_name,
                    values_to_write,
                )
            return values_to_write
        except RancherError as exc:
            raise DeploymentError(f"Runtime Secret management failed: {exc}") from exc

    async def _ensure_environment_runtime_secrets(
        self,
        environments: list[dict[str, object]],
        secret_name: str,
        values: dict[str, str],
        *,
        primary_namespace: str,
    ) -> None:
        if not values:
            return
        if self.rancher is None:
            return
        try:
            for environment in environments:
                namespace = str(environment["namespace"])
                if namespace == primary_namespace:
                    continue
                await self.rancher.ensure_namespace(namespace)
                await self.rancher.upsert_secret_data(namespace, secret_name, values)
        except RancherError as exc:
            raise DeploymentError(
                f"Runtime Secret replication failed for {secret_name}: {exc}"
            ) from exc

    async def _ensure_environment_image_pull_secrets(
        self,
        environments: list[dict[str, object]],
    ) -> None:
        if not self.harbor_image_pull_secret_name:
            return
        if not self.harbor_user or not self.harbor_token:
            return
        if self.rancher is None:
            return
        registry = self._harbor_host()
        try:
            for environment in environments:
                namespace = str(environment["namespace"])
                await self.rancher.ensure_namespace(namespace)
                if hasattr(self.rancher, "upsert_dockerconfig_secret"):
                    await self.rancher.upsert_dockerconfig_secret(
                        namespace,
                        self.harbor_image_pull_secret_name,
                        registry,
                        self.harbor_user,
                        self.harbor_token,
                    )
        except RancherError as exc:
            raise DeploymentError(
                f"Harbor image pull Secret management failed: {exc}"
            ) from exc

    async def _runtime_secret_values_from_source(
        self,
        source_project_id: int | str,
        branch: str,
        required_keys: set[str],
    ) -> dict[str, str]:
        required_keys = {key for key in required_keys if key}
        if not required_keys:
            return {}

        values: dict[str, str] = {}
        for path in await self._source_runtime_value_paths(source_project_id, branch):
            file = await self.gitlab.get_repository_file(source_project_id, path, branch)
            if not file:
                continue
            text = self._decode_gitlab_file(file)
            values.update(self._source_config_values(text, required_keys - set(values)))
            if required_keys <= set(values):
                return values

        return values

    async def _source_runtime_value_paths(
        self,
        source_project_id: int | str,
        branch: str,
    ) -> list[str]:
        preferred = [
            ".env",
            ".env.local",
            ".env.development",
            ".env.production",
            "docker-compose.yml",
            "docker-compose.yaml",
        ]
        paths: list[str] = []
        try:
            tree = await self.gitlab.list_repository_tree(
                source_project_id,
                ref=branch,
                recursive=True,
                per_page=500,
            )
        except Exception:
            tree = []
        discovered = [
            str(item.get("path") or "")
            for item in tree
            if item.get("type") == "blob"
            and self._should_scan_source_runtime_values(str(item.get("path") or ""))
        ]
        for path in [*preferred, *discovered]:
            if path and path not in paths:
                paths.append(path)
        return paths

    async def _runtime_secret_values_from_gitlab_ci(
        self,
        source_project_id: int | str,
        source_project: dict,
        required_keys: set[str],
    ) -> dict[str, str]:
        required_keys = {key for key in required_keys if key}
        if not required_keys or not hasattr(self.gitlab, "get_project_variable"):
            return {}

        values: dict[str, str] = {}
        for key in sorted(required_keys):
            try:
                variable = await self.gitlab.get_project_variable(source_project_id, key)
            except GitLabError:
                variable = None
            if not variable:
                variable = await self._gitlab_group_variable(source_project, key)
            if not variable:
                continue
            value = str(variable.get("value") or "")
            if value and not self._is_runtime_secret_placeholder(value):
                values[key] = value
        return values

    async def _gitlab_group_variable(self, source_project: dict, key: str) -> dict | None:
        if not hasattr(self.gitlab, "get_group_variable"):
            return None
        group_ids = self._source_project_group_ids(source_project)
        for group_id in group_ids:
            try:
                variable = await self.gitlab.get_group_variable(group_id, key)
            except GitLabError as exc:
                self.runtime_secret_lookup_errors.append(
                    f"GitLab group {group_id} variable {key}: {exc}"
                )
                continue
            if variable:
                return variable
        return None

    def _source_project_group_ids(self, source_project: dict) -> list[int | str]:
        group_ids: list[int | str] = []
        namespace = source_project.get("namespace")
        if isinstance(namespace, dict) and namespace.get("id"):
            group_ids.append(namespace["id"])
        if self.gitlab_group_id not in group_ids:
            group_ids.append(self.gitlab_group_id)
        return group_ids

    def _runtime_secret_values_from_credentials(self, required_keys: set[str]) -> dict[str, str]:
        values: dict[str, str] = {}
        for key in sorted(required_keys):
            credential = self._credential_for_env_key(key)
            if credential is None:
                continue
            value = self._credential_secret_value(credential, key)
            if value and not self._is_runtime_secret_placeholder(value):
                values[key] = value
        return values

    def _runtime_env_values_from_credentials(self, names: set[str]) -> dict[str, str]:
        values: dict[str, str] = {}
        for name in sorted(names):
            credential = self._credential_for_env_key(name)
            if credential is None:
                continue
            value = self._credential_config_value(credential, name)
            if value:
                values[name] = value
        return values

    def _credential_for_env_key(self, key: str) -> CredentialResolved | None:
        prefix = str(key).split("_", 1)[0].lower().replace("-", "_")
        if not prefix:
            return None
        return self.runtime_credentials.get(prefix) or self.runtime_credentials.get(
            prefix.replace("_", "-")
        )

    def _missing_runtime_credential_services(self, keys: list[str]) -> list[str]:
        services: set[str] = set()
        for key in keys:
            service = str(key).split("_", 1)[0].lower().replace("-", "_")
            if service and self._credential_for_env_key(key) is None:
                services.add(service)
        return sorted(services)

    @staticmethod
    def _can_deploy_with_unresolved_runtime_secret(key: str) -> bool:
        return bool(str(key).split("_", 1)[0])

    def _credential_secret_value(
        self,
        credential: CredentialResolved,
        key: str,
    ) -> str | None:
        normalized = key.upper()
        if normalized.endswith(("_PASS", "_PASSWORD", "_PWD")):
            return credential.secrets.get("password")
        if normalized.endswith(("_TOKEN", "_SECRET", "_API_KEY", "_APIKEY", "_PRIVATE_KEY")):
            return credential.secrets.get("token") or credential.secrets.get("password")
        return None

    def _credential_config_value(
        self,
        credential: CredentialResolved,
        key: str,
    ) -> str | None:
        normalized = key.upper()
        parsed = urlparse(str(credential.base_url or ""))
        if normalized.endswith(("_URL", "_ENDPOINT", "_BASE_URL")):
            return credential.base_url
        if normalized.endswith("_HOST"):
            return parsed.hostname or credential.base_url
        if normalized.endswith("_PORT") and parsed.port:
            return str(parsed.port)
        if normalized.endswith(("_USER", "_USERNAME")):
            return credential.config.get("username")
        if normalized.endswith("_VERIFY_SSL"):
            return str(credential.config.get("verify_ssl", True)).lower()
        return None

    @staticmethod
    def _merge_runtime_env(
        credential_values: dict[str, str],
        explicit_values: dict[str, str],
    ) -> dict[str, str]:
        merged = dict(credential_values)
        for key, value in explicit_values.items():
            if value not in (None, ""):
                merged[key] = value
            elif key not in merged:
                merged[key] = value
        return merged

    async def _source_environment_variable_refs(
        self,
        source_project_id: int | str,
        branch: str,
    ) -> set[str]:
        refs: set[str] = set()
        try:
            tree = await self.gitlab.list_repository_tree(
                source_project_id,
                ref=branch,
                recursive=True,
                per_page=200,
            )
        except Exception:
            tree = []

        for item in tree:
            if item.get("type") != "blob":
                continue
            path = str(item.get("path") or "")
            if not self._should_scan_source_env_refs(path):
                continue
            file = await self.gitlab.get_repository_file(source_project_id, path, branch)
            if not file:
                continue
            refs.update(
                find_environment_variable_refs(
                    {path: self._decode_gitlab_file(file).encode("utf-8")}
                )
            )
        return refs

    @staticmethod
    def _should_scan_source_env_refs(path: str) -> bool:
        normalized = path.replace("\\", "/").lower()
        if any(part in normalized.split("/") for part in ("__pycache__", "node_modules")):
            return False
        return normalized.endswith(
            (
                ".env",
                ".example",
                ".json",
                ".yaml",
                ".yml",
                ".py",
                ".toml",
                ".ini",
                ".cfg",
                ".conf",
            )
        )

    @staticmethod
    def _decode_gitlab_file(file: dict) -> str:
        content = str(file.get("content") or "")
        try:
            return base64.b64decode(content).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return content

    @staticmethod
    def _should_scan_source_runtime_values(path: str) -> bool:
        normalized = path.replace("\\", "/").lower()
        if any(part in normalized.split("/") for part in ("__pycache__", "node_modules")):
            return False
        filename = normalized.rsplit("/", 1)[-1]
        return (
            filename.startswith(".env")
            or filename in {"docker-compose.yml", "docker-compose.yaml"}
            or normalized.endswith((".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".conf"))
        )

    @classmethod
    def _source_config_values(cls, text: str, required_keys: set[str]) -> dict[str, str]:
        if not required_keys:
            return {}
        values: dict[str, str] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            stripped = stripped.removeprefix("-").strip()
            separator = "=" if "=" in stripped else ":" if ":" in stripped else None
            if separator is None:
                continue
            key, value = stripped.split(separator, 1)
            key = key.strip().strip('"').strip("'")
            if key not in required_keys:
                continue
            value = cls._normalize_source_config_value(value)
            if value and not value.startswith("$ENV:"):
                values[key] = value
        return values

    @staticmethod
    def _normalize_source_config_value(value: str) -> str:
        normalized = value.strip().strip(",").strip('"').strip("'")
        if normalized.startswith("${") and normalized.endswith("}"):
            expression = normalized[2:-1]
            if ":-" in expression:
                normalized = expression.split(":-", 1)[1].strip()
            elif "-" in expression:
                normalized = expression.split("-", 1)[1].strip()
            else:
                return ""
            normalized = normalized.strip('"').strip("'")
        if normalized in {"", "changeme", "CHANGE_ME", "placeholder", "replace-me"}:
            return ""
        return normalized

    async def _check_http_smoke(
        self,
        ingress_host: str,
        path: str,
        expect_status: int,
        timeout_seconds: float,
        max_latency_ms: int | None,
        min_body_bytes: int | None = None,
        response_contains: list[str] | None = None,
        response_not_contains: list[str] | None = None,
    ) -> None:
        normalized_path = path if path.startswith("/") else f"/{path}"
        url = f"http://{ingress_host}{normalized_path}"
        last_error = "not attempted"
        for _ in range(12):
            started = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                    response = await client.get(url)
                latency_ms = int((time.perf_counter() - started) * 1000)
                body = response.text
                body_errors = self._http_body_validation_errors(
                    body,
                    min_body_bytes=min_body_bytes,
                    response_contains=response_contains or [],
                    response_not_contains=response_not_contains or [],
                )
                if (
                    response.status_code == expect_status
                    and (max_latency_ms is None or latency_ms <= max_latency_ms)
                    and not body_errors
                ):
                    return
                last_error = (
                    f"status={response.status_code} expected={expect_status} "
                    f"latency_ms={latency_ms}"
                )
                if body_errors:
                    last_error += " " + "; ".join(body_errors)
            except httpx.HTTPError as exc:
                last_error = str(exc)
            await asyncio.sleep(5)
        raise DeploymentError(f"Post-deploy HTTP validation failed for {url}: {last_error}")

    @staticmethod
    def _http_body_validation_errors(
        body: str,
        *,
        min_body_bytes: int | None,
        response_contains: list[str],
        response_not_contains: list[str],
    ) -> list[str]:
        errors: list[str] = []
        if min_body_bytes is not None and len(body.encode("utf-8")) < min_body_bytes:
            errors.append(f"body_bytes below minimum {min_body_bytes}")
        for needle in response_contains:
            if needle and needle not in body:
                errors.append(f"response missing required text: {needle[:80]}")
        for needle in response_not_contains:
            if needle and needle in body:
                errors.append(f"response contains forbidden text: {needle[:80]}")
        return errors

    async def _rollback_dev_if_possible(self, app: Application, argocd_app_name: str) -> None:
        if not app.gitlab_project_id or not app.image_repository:
            return
        current_dev = await self.applications.get_environment(app.id, "dev")
        if current_dev is None or not current_dev.current_image_tag:
            return
        overlay_path = "overlays/dev/kustomization.yaml"
        await self._commit_gitops_files_safely(
            app.gitlab_project_id,
            app.name,
            "rollback-dev-validation",
            f"Rollback {app.name} DEV after failed validation",
            {
                overlay_path: self._promotion_overlay(
                    app.image_repository,
                    current_dev.namespace,
                    current_dev.current_image_tag,
                )
            },
            action="update",
        )
        try:
            await self._sync_argocd_application(argocd_app_name)
        except ArgoCDError:
            pass

    async def _sync_argocd_application(self, name: str) -> dict:
        try:
            return await self.argocd.sync(name)
        except ArgoCDError as exc:
            if not self._is_argocd_operation_in_progress_error(str(exc)):
                raise
            return await self._wait_for_argocd_operation(name)

    async def _argocd_status_snapshot(self, name: str) -> dict:
        try:
            status = await self.argocd.get_status(name)
            log_event(
                logger,
                20,
                "ArgoCD application status",
                app=name,
                sync_status=status.get("sync_status"),
                health_status=status.get("health_status"),
                images=len(status.get("images") or []),
            )
            return status
        except ArgoCDError as exc:
            log_event(logger, 30, "ArgoCD status read after sync failed", app=name, error=exc)
            return {}

    async def _verify_rollback_runtime(
        self,
        app: Application,
        environment_name: str,
        namespace: str,
        argocd_app_name: str,
    ) -> dict:
        status = await self._argocd_status_snapshot(argocd_app_name)
        if status.get("sync_status") != "Synced" or status.get("health_status") not in {
            "Healthy",
            "Progressing",
            None,
        }:
            raise DeploymentError(
                "ArgoCD rollback verification failed: "
                f"sync={status.get('sync_status')}, health={status.get('health_status')}."
            )

        verification: dict = {"argocd": status}
        if not self.rancher:
            verification["runtime"] = {
                "checked": False,
                "reason": "Rancher client is not configured.",
            }
            return verification

        try:
            snapshot = await self.rancher.runtime_snapshot(namespace, app.name, tail_lines=120)
        except RancherError as exc:
            raise DeploymentError(
                f"Rollback runtime verification failed through Rancher: {exc}"
            ) from exc

        runtime_report = evaluate_runtime_circuit(snapshot)
        for pod in snapshot.get("pods") or []:
            log_event(
                logger,
                20,
                "Rollback test pod status",
                namespace=namespace,
                pod=pod.get("name"),
                phase=pod.get("phase"),
                ready=pod.get("ready"),
                restarts=pod.get("restart_count"),
            )
        verification["runtime"] = runtime_report
        verification["environment"] = environment_name
        if not runtime_report["ok"]:
            breaches = ", ".join(runtime_report.get("breaches") or ["unknown breach"])
            raise DeploymentError(f"Rollback runtime verification failed: {breaches}")
        return verification

    async def _run_healthcheck_probe(
        self,
        app: Application,
        environment_name: str,
        namespace: str,
        argocd_app_name: str,
        *,
        should_sync: bool,
        tail_lines: int,
        iteration: int,
    ) -> dict:
        failures: list[str] = []
        if should_sync:
            try:
                await self._sync_argocd_application(argocd_app_name)
            except ArgoCDError as exc:
                failures.append(f"ArgoCD sync failed: {exc}")

        argocd_status = await self._argocd_status_snapshot(argocd_app_name)
        if argocd_status.get("sync_status") != "Synced":
            failures.append(f"ArgoCD sync_status={argocd_status.get('sync_status')}")
        if argocd_status.get("health_status") not in {"Healthy", "Progressing"}:
            failures.append(f"ArgoCD health_status={argocd_status.get('health_status')}")

        runtime: dict = {
            "checked": False,
            "circuit_breaker": {
                "ok": False,
                "breaches": ["Rancher client is not configured."],
                "ready_pods": 0,
                "pod_count": 0,
            },
            "pods": [],
            "services": [],
        }
        if not self.rancher:
            failures.append("Rancher client is not configured.")
        else:
            try:
                snapshot = await self.rancher.runtime_snapshot(
                    namespace,
                    app.name,
                    tail_lines=tail_lines,
                )
            except RancherError as exc:
                failures.append(f"Rancher runtime snapshot failed: {exc}")
            else:
                circuit = evaluate_runtime_circuit(snapshot)
                services = snapshot.get("services") or []
                runtime = {
                    "checked": True,
                    "cluster": snapshot.get("cluster"),
                    "namespace": snapshot.get("namespace"),
                    "circuit_breaker": circuit,
                    "pods": snapshot.get("pods") or [],
                    "services": services,
                    "events": snapshot.get("events") or [],
                }
                if not circuit["ok"]:
                    failures.extend(f"Runtime validation: {item}" for item in circuit["breaches"])
                if not services:
                    failures.append("No Kubernetes Service found for application.")
                for pod in snapshot.get("pods") or []:
                    log_event(
                        logger,
                        20,
                        "Continuous healthcheck pod status",
                        environment=environment_name,
                        namespace=namespace,
                        pod=pod.get("name"),
                        phase=pod.get("phase"),
                        ready=pod.get("ready"),
                        restarts=pod.get("restart_count"),
                    )
                for service in services:
                    log_event(
                        logger,
                        20,
                        "Continuous healthcheck service status",
                        environment=environment_name,
                        namespace=namespace,
                        service=service.get("name"),
                        service_type=service.get("type"),
                        ports=len(service.get("ports") or []),
                    )

        return {
            "iteration": iteration,
            "status": "healthy" if not failures else "degraded",
            "argocd": argocd_status,
            "runtime": runtime,
            "failures": failures,
        }

    async def _wait_for_argocd_operation(self, name: str) -> dict:
        last_status: dict = {}
        for _ in range(24):
            await asyncio.sleep(5)
            try:
                last_status = await self.argocd.get_status(name)
            except ArgoCDError:
                continue
            if (
                last_status.get("sync_status") == "Synced"
                and last_status.get("health_status") in {"Healthy", "Progressing", None}
            ):
                return {"status": "already_in_progress", **last_status}
        raise ArgoCDError(
            f"ArgoCD operation for {name} is still in progress after waiting."
        )

    @staticmethod
    def _is_argocd_operation_in_progress_error(message: str) -> bool:
        return "another operation is already in progress" in message.lower()

    @staticmethod
    def _partition_artifacts(
        files: dict[str, bytes],
    ) -> tuple[dict[str, bytes], dict[str, bytes]]:
        source_files: dict[str, bytes] = {}
        gitops_files: dict[str, bytes] = {}
        for path, content in files.items():
            normalized = path.replace("\\", "/")
            if normalized.startswith("k8s/"):
                gitops_files[path] = content
            else:
                source_files[path] = content
        return source_files, gitops_files

    @staticmethod
    def _extract_project_path(source_git_url: str) -> str:
        parsed = urlparse(source_git_url)
        path = parsed.path or source_git_url
        path = path.strip("/")
        if path.endswith(".git"):
            path = path[: -len(".git")]
        if not path:
            raise DeploymentError(f"Cannot derive GitLab project path from URL '{source_git_url}'.")
        return path

    def _harbor_host(self) -> str:
        parsed = urlparse(self.harbor_url)
        host = parsed.netloc or parsed.path
        return host.strip("/")

    def _default_image_repository(self, app_name: str) -> str:
        return f"{self._harbor_host()}/{self.harbor_project}/{app_name}"

    @staticmethod
    def _runtime_secret_name(sid: str) -> str:
        return f"{sid}-runtime-secret"

    @staticmethod
    def _json_password_env_name(sid: str) -> str:
        prefix = re.sub(r"[^A-Za-z0-9]+", "_", sid.strip().upper()).strip("_")
        if not prefix:
            prefix = "APP"
        if prefix[0].isdigit():
            prefix = f"APP_{prefix}"
        return f"{prefix}_PASSWORD"

    @staticmethod
    def _default_runtime_env_value(name: str, port: int | None) -> str:
        normalized = name.upper()
        if normalized.endswith("_PORT") and port:
            return str(port)
        if normalized.endswith("_DEBUG"):
            return "false"
        if normalized.endswith("_HOST"):
            return "0.0.0.0"
        return ""

    @staticmethod
    def _can_generate_runtime_secret_value(name: str) -> bool:
        normalized = name.upper()
        return not (
            normalized.endswith("_PASS")
            or normalized.endswith("_PASSWORD")
            or normalized.endswith("_TOKEN")
            or normalized.endswith("_SECRET")
            or normalized.endswith("_API_KEY")
            or normalized.endswith("_APIKEY")
            or normalized.endswith("_PRIVATE_KEY")
        )

    @staticmethod
    def _default_runtime_secret_value(name: str) -> str:
        normalized = re.sub(r"[^A-Za-z0-9]+", "-", name.strip().lower()).strip("-")
        return f"deployhub-auto-{normalized or 'secret'}"

    @staticmethod
    def _is_runtime_secret_placeholder(value: str) -> bool:
        text = str(value).strip().lower()
        placeholder_tokens = (
            "placeholder",
            "changeme",
            "change_me",
            "replace-me",
            "replace_me",
            "example",
            "exemplo",
            "informe",
            "your_",
            "fake",
            "auto-generated",
            "deployhub-generated",
            "deployhub-auto-",
        )
        return not text or any(token in text for token in placeholder_tokens)

    @staticmethod
    def _commit_image_tag(commit: dict) -> str:
        short_id = commit.get("short_id")
        if short_id:
            return str(short_id)
        commit_id = str(commit.get("id") or "")
        return commit_id[:8] if len(commit_id) >= 8 else "dev"

    def _default_ingress_host(self, sid: str) -> str | None:
        if self.ingress_domain:
            return f"{sid}.{self.ingress_domain}"
        host = self._harbor_host().split(":", 1)[0]
        if not host:
            return None
        if host.startswith("harbor."):
            host = host[len("harbor.") :]
        return f"{sid}.{host}"

    def _resolve_ingress_host(self, sid: str, requested_host: str | None) -> str | None:
        default_host = self._default_ingress_host(sid)
        if not requested_host:
            return default_host

        normalized = requested_host.strip().lower()
        normalized = re.sub(r"^https?://", "", normalized).split("/", 1)[0]
        if not normalized:
            return default_host
        if self.ingress_domain and not normalized.endswith(f".{self.ingress_domain}"):
            return default_host
        return normalized

    @staticmethod
    def _gitops_project_name(app_name: str) -> str:
        return f"{app_name}-gitops"

    @staticmethod
    def _temporary_gitops_branch(app_name: str, purpose: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", app_name.lower()).strip("-") or "app"
        normalized_purpose = re.sub(r"[^a-z0-9]+", "-", purpose.lower()).strip("-") or "deploy"
        return f"deployhub/{slug}/{normalized_purpose}-{int(time.time())}-{uuid4().hex[:8]}"

    @staticmethod
    def _environment_plan(sid: str, dev_namespace: str | None) -> list[dict[str, object]]:
        return [
            {
                "name": "dev",
                "namespace": dev_namespace or f"{sid}-dev",
                "argocd_app_name": f"{sid}-dev",
                "auto_sync": True,
            },
            {
                "name": "hom",
                "namespace": f"{sid}-hom",
                "argocd_app_name": f"{sid}-hom",
                "auto_sync": True,
            },
            {
                "name": "prd",
                "namespace": f"{sid}-prd",
                "argocd_app_name": f"{sid}-prd",
                "auto_sync": True,
            },
        ]

    @staticmethod
    def _validate_environment_refs(files: dict[str, bytes], provided_env: set[str]) -> None:
        referenced = find_environment_variable_refs(files)
        if not referenced:
            return

        declared = kubernetes_workload_env_names(files) | provided_env
        missing = sorted(referenced - declared)
        if not missing:
            return

        missing_list = ", ".join(missing)
        raise DeploymentError(
            "Application artifacts reference environment variables that are not "
            f"configured in the Kubernetes workload: {missing_list}. "
            "Provide them in the deploy env payload or define them in the Kubernetes manifests."
        )

    @staticmethod
    def _gitlab_ci(context_dir: str = ".", dockerfile_path: str = "Dockerfile") -> str:
        return f"""stages:
  - build

variables:
  DOCKER_CONTEXT: "{context_dir}"
  DOCKERFILE_PATH: "{dockerfile_path}"

build:
  stage: build
  image:
    name: gcr.io/kaniko-project/executor:v1.23.2-debug
    entrypoint: [""]
  script:
    - mkdir -p /kaniko/.docker
    - |
      cat > /kaniko/.docker/config.json <<EOF
      {{"auths":{{"$HARBOR_HOST":{{"username":"$HARBOR_USER","password":"$HARBOR_TOKEN"}}}}}}
      EOF
    - >-
      /kaniko/executor
      --context "${{CI_PROJECT_DIR}}/${{DOCKER_CONTEXT}}"
      --dockerfile "${{CI_PROJECT_DIR}}/${{DOCKERFILE_PATH}}"
      --destination "${{IMAGE_REPOSITORY}}:${{CI_COMMIT_SHORT_SHA}}"
      --destination "${{IMAGE_REPOSITORY}}:dev"
      --skip-tls-verify
      --insecure
      --single-snapshot
"""

    @staticmethod
    def _dockerignore() -> str:
        return """.git
.gitignore
.venv
venv
env
__pycache__
*.py[cod]
.pytest_cache
.ruff_cache
.mypy_cache
.coverage
htmlcov
node_modules
npm-debug.log*
yarn-debug.log*
yarn-error.log*
.env
.env.*
!.env.example
*.log
*.sqlite
*.sqlite3
dist/.cache
build/.cache
"""

    @staticmethod
    def _generic_dockerfile(port: int) -> str:
        return f"""FROM python:3.12-slim

WORKDIR /app

COPY . .
RUN if [ -f requirements.txt ]; then pip install --no-cache-dir -r requirements.txt; fi

EXPOSE {port}

CMD ["python", "app.py"]
"""

    @staticmethod
    def _flask_dockerfile(port: int) -> str:
        return f"""FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip

COPY . .
RUN if [ -f requirements.txt ]; then \\
        pip install --no-cache-dir -r requirements.txt; \\
    else \\
        pip install --no-cache-dir flask; \\
    fi \\
    && pip install --no-cache-dir gunicorn

RUN useradd --create-home --shell /usr/sbin/nologin --uid 1001 appuser

RUN chown -R appuser:appuser /app

USER appuser
EXPOSE {port}

CMD ["gunicorn", "-b", "0.0.0.0:{port}", "--workers", "2", \
"--worker-class", "gthread", "--threads", "8", "--timeout", "120", \
"--access-logfile", "-", "_deployhub_run:app"]
"""

    @staticmethod
    def _fastapi_dockerfile(port: int, entrypoint: str) -> str:
        return f"""FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip

COPY . .
RUN if [ -f pyproject.toml ]; then \\
        pip install --no-cache-dir .; \\
    elif [ -f requirements.txt ]; then \\
        pip install --no-cache-dir -r requirements.txt; \\
    else \\
        pip install --no-cache-dir fastapi "uvicorn[standard]"; \\
    fi

RUN useradd --create-home --shell /usr/sbin/nologin --uid 1001 appuser \\
    && chown -R appuser:appuser /app

USER appuser
EXPOSE {port}

CMD ["uvicorn", "{entrypoint}", "--host", "0.0.0.0", "--port", "{port}"]
"""

    @staticmethod
    def _flask_run_wrapper(entrypoint: str) -> str:
        module = entrypoint.removesuffix(".py").replace("/", ".").replace("\\", ".")
        return f'''"""DeployHub-generated wrapper. Neutralizes Flask.run() so the
user's entrypoint imports cleanly, then exposes `app` for gunicorn."""
import flask

_original_run = flask.Flask.run


def _noop_run(self, *args, **kwargs):  # type: ignore[no-untyped-def]
    return None


flask.Flask.run = _noop_run
try:
    import {module} as _user_module
finally:
    flask.Flask.run = _original_run

app = getattr(_user_module, "app", None) or getattr(_user_module, "application", None)

if app is None:
    raise RuntimeError(
        "DeployHub: Flask app object not found in '{module}'. "
        "Expected a module-level variable named 'app' or 'application'."
    )
'''

    @staticmethod
    def _promotion_overlay(image_repository: str, namespace: str, image_tag: str) -> str:
        quoted_image_tag = json.dumps(str(image_tag))
        return f"""resources:
  - ../../k8s

namespace: {namespace}

images:
  - name: {image_repository}
    newName: {image_repository}
    newTag: {quoted_image_tag}
"""
