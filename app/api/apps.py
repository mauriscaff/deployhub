import json
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.credentials import get_credential_repository
from app.core.auth import CurrentUser, get_current_user, require_admin
from app.db.base import get_session
from app.repositories.applications import ApplicationRepository
from app.repositories.credentials import CredentialRepository
from app.schemas.app import (
    AppDetectionRead,
    ApplicationCreate,
    ApplicationListRead,
    ApplicationRead,
    ApplicationStatusRead,
    ApplicationSummaryRead,
    ApplicationUpdate,
    ClusterPodListRead,
    ClusterPodRead,
    ContinuousHealthcheckRequest,
    ContinuousHealthcheckResponse,
    DatabaseMigrationPlanRead,
    DeployContract,
    DeployContractRead,
    DeploymentEventListRead,
    DeploymentEventRead,
    DeploymentPreflightRead,
    DeployRequest,
    DeployResponse,
    DriftReportRead,
    EnvironmentStatusRead,
    ObservabilityReportRead,
    PromoteRequest,
    PromoteResponse,
    RollbackRequest,
    RollbackResponse,
    RollbackTestRequest,
    RollbackTestResponse,
    RuntimeSecretListRead,
    RuntimeSecretRead,
    RuntimeSecretUpsert,
    VersionRead,
)
from app.services.app_detection import detect_app_type
from app.services.argocd_client import ArgoCDClient, ArgoCDError
from app.services.circuit_breaker import build_observability_report, evaluate_runtime_circuit
from app.services.database_migration import build_database_migration_plan
from app.services.deploy_profiles import SUPPORTED_DEPLOY_PROFILES
from app.services.drift import build_drift_report
from app.services.gitlab_client import GitLabClient
from app.services.harbor_client import HarborClient
from app.services.kubeforge_client import KubeForgeClient
from app.services.orchestrator import DeploymentError, DeploymentOrchestrator
from app.services.rancher_client import RancherClient, RancherError
from app.services.sealed_secrets import KubesealSecretSealer
from app.services.system_health import SystemHealthService

router = APIRouter(prefix="/apps", tags=["applications"])
events_router = APIRouter(prefix="/events", tags=["events"])
DEPLOYING_STALE_AFTER = timedelta(minutes=30)


def get_application_repository(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ApplicationRepository:
    return ApplicationRepository(session)


@events_router.get("", response_model=DeploymentEventListRead)
async def list_global_events(
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    app_id: UUID | None = None,
    environment: str | None = None,
    event_type: str | None = None,
    event_status: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> DeploymentEventListRead:
    events, total = await repository.list_all_events_page(
        page=page,
        page_size=page_size,
        app_id=app_id,
        environment=environment,
        event_type=event_type,
        status=event_status,
    )
    return DeploymentEventListRead(
        items=[DeploymentEventRead.model_validate(event) for event in events],
        total=total,
        page=page,
        page_size=page_size,
    )


async def get_deployment_orchestrator(
    request: Request,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> DeploymentOrchestrator:
    settings = request.app.state.settings
    gitlab_credential = await credentials.resolve("gitlab")
    argocd_credential = await credentials.resolve("argocd")
    harbor_credential = await credentials.resolve("harbor")
    rancher_credential = await credentials.resolve("rancher")
    runtime_credentials = {
        credential.service.replace("-", "_"): credential
        for item in await credentials.list()
        if item.service not in {"gitlab", "argocd", "harbor", "rancher"}
        for credential in [await credentials.resolve(item.service)]
        if credential is not None
    }

    gitlab_url = gitlab_credential.base_url if gitlab_credential else settings.gitlab_url
    gitlab_token = (
        gitlab_credential.secrets["token"] if gitlab_credential else settings.gitlab_token
    )
    gitlab_group_id = (
        gitlab_credential.config["group_id"] if gitlab_credential else settings.gitlab_group_id
    )
    gitlab_verify_ssl = (
        gitlab_credential.config.get("verify_ssl", True) if gitlab_credential else True
    )
    argocd_url = argocd_credential.base_url if argocd_credential else settings.argocd_url
    argocd_token = (
        argocd_credential.secrets.get("token") if argocd_credential else settings.argocd_token
    )
    argocd_password_available = bool(
        argocd_credential
        and argocd_credential.secrets.get("username")
        and argocd_credential.secrets.get("password")
    )
    argocd_verify_ssl = (
        argocd_credential.config.get("verify_ssl", True)
        if argocd_credential
        else settings.argocd_verify_ssl
    )
    harbor_url = harbor_credential.base_url if harbor_credential else settings.harbor_url
    harbor_project = (
        harbor_credential.config.get("project", settings.harbor_project)
        if harbor_credential
        else settings.harbor_project
    )
    harbor_user = (
        harbor_credential.config.get("robot_user") or harbor_credential.config.get("username")
        if harbor_credential
        else settings.harbor_robot_user
    )
    harbor_token = (
        harbor_credential.secrets.get("robot_token") or harbor_credential.secrets.get("password")
        if harbor_credential
        else settings.harbor_robot_token
    )
    harbor_verify_ssl = (
        harbor_credential.config.get("verify_ssl", True) if harbor_credential else True
    )

    missing = _missing_deployment_settings(
        gitlab_url=gitlab_url,
        gitlab_token=gitlab_token,
        gitlab_group_id=gitlab_group_id,
        argocd_url=argocd_url,
        argocd_token=argocd_token,
        argocd_password_available=argocd_password_available,
        harbor_url=harbor_url,
    )
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Missing deployment settings: {', '.join(missing)}",
        )

    return DeploymentOrchestrator(
        applications=repository,
        kubeforge=KubeForgeClient(str(settings.kubeforge_url)),
        gitlab=GitLabClient(str(gitlab_url), gitlab_token, verify_ssl=gitlab_verify_ssl),
        argocd=(
            ArgoCDClient(str(argocd_url), argocd_token, verify_ssl=argocd_verify_ssl)
            if argocd_token
            else ArgoCDClient.with_password(
                str(argocd_url),
                argocd_credential.secrets["username"],
                argocd_credential.secrets["password"],
                verify_ssl=argocd_verify_ssl,
            )
        ),
        gitlab_group_id=gitlab_group_id,
        harbor_project=harbor_project,
        harbor_url=str(harbor_url),
        ingress_domain=settings.ingress_domain,
        ingress_node_hostname=settings.ingress_node_hostname,
        harbor_image_pull_secret_name=settings.harbor_image_pull_secret_name,
        network_policy_egress_cidrs=_split_csv(settings.kubernetes_egress_allow_cidrs),
        network_policy_egress_tcp_ports=_split_int_csv(
            settings.kubernetes_egress_allow_tcp_ports
        ),
        harbor_user=harbor_user,
        harbor_token=harbor_token,
        harbor_verify_ssl=harbor_verify_ssl,
        harbor_validate_image_exists=settings.harbor_validate_image_exists,
        secret_sealer=KubesealSecretSealer(settings.kubeseal_cert_path, settings.kubeseal_bin),
        rancher=(
            RancherClient(
                rancher_credential.base_url,
                rancher_credential.config["username"],
                rancher_credential.secrets["password"],
                verify_ssl=rancher_credential.config.get("verify_ssl", True),
            )
            if rancher_credential
            and rancher_credential.config.get("username")
            and rancher_credential.secrets.get("password")
            else None
        ),
        runtime_credentials=runtime_credentials,
    )


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _split_int_csv(value: str | None) -> tuple[int, ...]:
    return tuple(int(item) for item in _split_csv(value))


def _utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


async def _recover_stale_deployment_lock(
    app,
    repository: ApplicationRepository,
):
    if app.status != "deploying":
        return app

    last_update = _utc_datetime(app.updated_at) or _utc_datetime(app.created_at)
    if last_update is None:
        return app
    if datetime.now(UTC) - last_update < DEPLOYING_STALE_AFTER:
        return app

    return await repository.mark_failed(
        app,
        (
            "Deployment lock expired before completion; "
            "the previous deployment may have been interrupted."
        ),
        status="failed",
    )


async def _read_gitops_files(
    gitlab: GitLabClient,
    project_id: int | str,
    roots: tuple[str, ...],
) -> dict[str, str]:
    files: dict[str, str] = {}
    for root in roots:
        try:
            tree = await gitlab.list_repository_tree(project_id, path=root, ref="main")
        except Exception:
            continue
        for item in tree:
            if item.get("type") != "blob":
                continue
            path = item.get("path")
            if not isinstance(path, str):
                continue
            text = await gitlab.get_repository_file_text(project_id, path, "main")
            if text is not None:
                files[path] = text
    return files


async def get_argocd_client(
    request: Request,
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> ArgoCDClient:
    settings = request.app.state.settings
    credential = await credentials.resolve("argocd")
    argocd_url = credential.base_url if credential else settings.argocd_url
    argocd_token = credential.secrets.get("token") if credential else settings.argocd_token
    verify_ssl = (
        credential.config.get("verify_ssl", True) if credential else settings.argocd_verify_ssl
    )

    if not argocd_url or (not argocd_token and not credential):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Missing deployment settings: ARGOCD_URL, ARGOCD_TOKEN",
        )
    return (
        ArgoCDClient(str(argocd_url), argocd_token, verify_ssl=verify_ssl)
        if argocd_token
        else ArgoCDClient.with_password(
            str(argocd_url),
            credential.secrets["username"],
            credential.secrets["password"],
            verify_ssl=verify_ssl,
        )
    )


async def get_harbor_client(
    request: Request,
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> HarborClient:
    settings = request.app.state.settings
    credential = await credentials.resolve("harbor")
    harbor_url = credential.base_url if credential else settings.harbor_url
    harbor_robot_user = (
        credential.config.get("robot_user") or credential.config.get("username")
        if credential
        else settings.harbor_robot_user
    )
    harbor_robot_token = (
        credential.secrets.get("robot_token") or credential.secrets.get("password")
        if credential
        else settings.harbor_robot_token
    )
    harbor_verify_ssl = credential.config.get("verify_ssl", True) if credential else True
    missing = [
        name
        for name, value in {
            "HARBOR_URL": harbor_url,
            "HARBOR_ROBOT_USER": harbor_robot_user,
            "HARBOR_ROBOT_TOKEN": harbor_robot_token,
        }.items()
        if value in (None, "") or SystemHealthService._is_placeholder(value)
    ]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Missing Harbor settings: {', '.join(missing)}",
        )
    return HarborClient(
        str(harbor_url),
        harbor_robot_user,
        harbor_robot_token,
        verify_ssl=harbor_verify_ssl,
    )


async def get_rancher_client(
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> RancherClient:
    credential = await credentials.resolve("rancher")
    if not credential:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Missing Rancher credential.",
        )
    username = credential.config.get("username")
    password = credential.secrets.get("password")
    if not username or not password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Missing Rancher username/password.",
        )
    return RancherClient(
        credential.base_url,
        username,
        password,
        verify_ssl=credential.config.get("verify_ssl", True),
    )


async def _optional_rancher_client(credentials: CredentialRepository) -> RancherClient | None:
    credential = await credentials.resolve("rancher")
    if not credential:
        return None
    username = credential.config.get("username")
    password = credential.secrets.get("password")
    if not username or not password:
        return None
    return RancherClient(
        credential.base_url,
        username,
        password,
        verify_ssl=credential.config.get("verify_ssl", True),
    )


async def get_gitlab_client(
    request: Request,
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> GitLabClient:
    settings = request.app.state.settings
    credential = await credentials.resolve("gitlab")
    gitlab_url = credential.base_url if credential else settings.gitlab_url
    gitlab_token = credential.secrets["token"] if credential else settings.gitlab_token
    verify_ssl = credential.config.get("verify_ssl", True) if credential else True
    if not gitlab_url or not gitlab_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Missing GitLab settings: GITLAB_URL, GITLAB_TOKEN",
        )
    return GitLabClient(str(gitlab_url), gitlab_token, verify_ssl=verify_ssl)


async def _deployment_settings(
    settings,
    credentials: CredentialRepository,
) -> dict[str, object]:
    gitlab_credential = await credentials.resolve("gitlab")
    argocd_credential = await credentials.resolve("argocd")
    harbor_credential = await credentials.resolve("harbor")

    argocd_token = (
        argocd_credential.secrets.get("token") if argocd_credential else settings.argocd_token
    )
    argocd_password_available = bool(
        argocd_credential
        and argocd_credential.secrets.get("username")
        and argocd_credential.secrets.get("password")
    )

    return {
        "gitlab_url": gitlab_credential.base_url if gitlab_credential else settings.gitlab_url,
        "gitlab_token": (
            gitlab_credential.secrets["token"] if gitlab_credential else settings.gitlab_token
        ),
        "gitlab_group_id": (
            gitlab_credential.config["group_id"]
            if gitlab_credential
            else settings.gitlab_group_id
        ),
        "argocd_url": argocd_credential.base_url if argocd_credential else settings.argocd_url,
        "argocd_token": argocd_token,
        "argocd_password_available": argocd_password_available,
        "harbor_url": harbor_credential.base_url if harbor_credential else settings.harbor_url,
    }


def _missing_deployment_settings(
    gitlab_url,
    gitlab_token,
    gitlab_group_id,
    argocd_url,
    argocd_token,
    argocd_password_available,
    harbor_url,
) -> list[str]:
    missing = [
        name
        for name, value in {
            "GITLAB_URL": gitlab_url,
            "GITLAB_TOKEN": gitlab_token,
            "GITLAB_GROUP_ID": gitlab_group_id,
            "ARGOCD_URL": argocd_url,
            "HARBOR_URL": harbor_url,
        }.items()
        if value in (None, "") or SystemHealthService._is_placeholder(value)
    ]
    if (
        not argocd_password_available
        and (not argocd_token or SystemHealthService._is_placeholder(argocd_token))
    ):
        missing.append("ARGOCD_TOKEN")
    return missing


@router.get("", response_model=list[ApplicationRead] | ApplicationListRead)
async def list_applications(
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    q: str | None = None,
    status: str | None = None,
    sid: str | None = None,
    created_by: str | None = None,
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> list[ApplicationRead] | ApplicationListRead:
    if page is not None:
        apps, total = await repository.list_page(
            page=page,
            page_size=page_size,
            q=q,
            status=status,
            sid=sid,
            created_by=created_by,
        )
        return ApplicationListRead(
            items=[ApplicationRead.model_validate(app) for app in apps],
            total=total,
            page=page,
            page_size=page_size,
        )

    apps = await repository.list(q=q, status=status, sid=sid, created_by=created_by)
    return [ApplicationRead.model_validate(app) for app in apps]


@router.get("/summary", response_model=ApplicationSummaryRead)
async def get_applications_summary(
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> ApplicationSummaryRead:
    by_status = await repository.summary()
    return ApplicationSummaryRead(
        total=sum(by_status.values()),
        by_status=by_status,
        pending_review=by_status.get("pending_review", 0),
        deploying=by_status.get("deploying", 0),
        materialized=by_status.get("materialized", 0),
        image_published=by_status.get("image_published", 0),
        deployed=by_status.get("deployed", 0),
        failed=by_status.get("failed", 0),
    )


@router.get("/cluster-pods", response_model=ClusterPodListRead)
async def list_cluster_pods(
    rancher: Annotated[RancherClient, Depends(get_rancher_client)],
    q: str | None = None,
    namespace: str | None = None,
) -> ClusterPodListRead:
    try:
        snapshot = await rancher.cluster_pods()
    except RancherError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Rancher pod inventory failed: {exc}",
        ) from exc

    needle = q.strip().lower() if q else None
    namespace_filter = namespace.strip().lower() if namespace else None
    pods = []
    for pod in snapshot["pods"]:
        searchable = " ".join(
            str(value or "")
            for value in (
                pod.get("app_name"),
                pod.get("name"),
                pod.get("namespace"),
                pod.get("workload"),
                pod.get("image"),
                pod.get("phase"),
            )
        ).lower()
        if namespace_filter and str(pod.get("namespace", "")).lower() != namespace_filter:
            continue
        if needle and needle not in searchable:
            continue
        pods.append(ClusterPodRead.model_validate(pod))
    return ClusterPodListRead(items=pods, total=len(pods))


@router.post("", response_model=ApplicationRead, status_code=status.HTTP_201_CREATED)
async def create_application(
    payload: ApplicationCreate,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> ApplicationRead:
    existing = await repository.get_by_name(payload.name)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Application '{payload.name}' already exists.",
        )

    payload.created_by = payload.created_by or current_user.username
    app = await repository.create(payload)
    return ApplicationRead.model_validate(app)


@router.get("/{app_id}", response_model=ApplicationRead)
async def get_application(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> ApplicationRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)
    return ApplicationRead.model_validate(app)


@router.patch("/{app_id}", response_model=ApplicationRead)
async def update_application(
    app_id: UUID,
    payload: ApplicationUpdate,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> ApplicationRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)
    if app.status == "deploying":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application deployment is already in progress.",
        )

    updated = await repository.update(app, payload)
    return ApplicationRead.model_validate(updated)


def _load_deploy_contract(app) -> DeployContract:
    if not app.deploy_contract:
        return DeployContract(port=app.detected_port)
    try:
        return DeployContract.model_validate(json.loads(app.deploy_contract))
    except (json.JSONDecodeError, ValueError, TypeError):
        return DeployContract(port=app.detected_port)


def _merge_deploy_contract(payload: DeployRequest, contract: DeployContract) -> DeployRequest:
    data = payload.model_dump()
    fields_set = payload.model_fields_set
    for field in (
        "port",
        "namespace",
        "ingress_host",
        "deploy_profile",
        "deploy_strategy",
        "on_failure",
    ):
        value = getattr(contract, field)
        if field not in fields_set and value not in (None, "", []):
            data[field] = value

    if contract.allow_plaintext_gitops_secrets:
        data["allow_plaintext_gitops_secrets"] = True
    elif "allow_plaintext_gitops_secrets" not in fields_set:
        data["allow_plaintext_gitops_secrets"] = contract.allow_plaintext_gitops_secrets

    data["env"] = {**contract.env, **payload.env}
    data["required_secrets"] = sorted(
        {str(item) for item in contract.required_secrets + payload.required_secrets if item}
    )
    if "validations" not in fields_set:
        data["validations"] = contract.validations.model_dump()
    if "smoke_tests" not in fields_set and contract.smoke_tests:
        data["smoke_tests"] = [item.model_dump() for item in contract.smoke_tests]
    return DeployRequest.model_validate(data)


@router.get("/{app_id}/contract", response_model=DeployContractRead)
async def get_deploy_contract(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> DeployContractRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    contract = _load_deploy_contract(app)
    return DeployContractRead(app_id=app.id, **contract.model_dump())


@router.put("/{app_id}/contract", response_model=DeployContractRead)
async def put_deploy_contract(
    app_id: UUID,
    payload: DeployContract,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> DeployContractRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    updated = await repository.set_deploy_contract(app, payload)
    contract = _load_deploy_contract(updated)
    return DeployContractRead(app_id=updated.id, **contract.model_dump())


async def _runtime_secret_location(
    app,
    repository: ApplicationRepository,
    environment: str,
) -> tuple[str, str]:
    env = await repository.get_environment(app.id, environment)
    namespace = env.namespace if env and env.namespace else f"{app.sid}-{environment}"
    return namespace, f"{app.sid}-runtime-secret"


@router.get("/{app_id}/runtime-secrets", response_model=RuntimeSecretListRead)
async def list_runtime_secrets(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    rancher: Annotated[RancherClient, Depends(get_rancher_client)],
    environment: str = Query(default="dev", pattern=r"^(dev|hom|prd)$"),
) -> RuntimeSecretListRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    contract = _load_deploy_contract(app)
    namespace, secret_name = await _runtime_secret_location(app, repository, environment)
    try:
        existing_keys = await rancher.secret_keys(namespace, secret_name)
    except RancherError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Runtime Secret read failed: {exc}",
        ) from exc
    keys = sorted(set(contract.required_secrets) | existing_keys)
    return RuntimeSecretListRead(
        app_id=app.id,
        environment=environment,
        namespace=namespace,
        secret_name=secret_name,
        items=[
            RuntimeSecretRead(
                key=key,
                present=key in existing_keys,
                source="kubernetes-secret" if key in existing_keys else "deploy-contract",
            )
            for key in keys
        ],
    )


@router.put("/{app_id}/runtime-secrets", response_model=RuntimeSecretListRead)
async def put_runtime_secrets(
    app_id: UUID,
    payload: RuntimeSecretUpsert,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    rancher: Annotated[RancherClient, Depends(get_rancher_client)],
) -> RuntimeSecretListRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    values = {key: value for key, value in payload.values.items() if key and value}
    if not values:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Runtime Secret update requires at least one non-empty value.",
        )
    namespace, secret_name = await _runtime_secret_location(app, repository, payload.environment)
    try:
        await rancher.ensure_namespace(namespace)
        await rancher.upsert_secret_data(namespace, secret_name, values)
    except RancherError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Runtime Secret update failed: {exc}",
        ) from exc
    return await list_runtime_secrets(app_id, repository, rancher, payload.environment)


@router.post("/{app_id}/deploy", response_model=DeployResponse)
async def deploy_application(
    app_id: UUID,
    payload: DeployRequest,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    orchestrator: Annotated[DeploymentOrchestrator, Depends(get_deployment_orchestrator)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> DeployResponse:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)
    if app.status == "deploying":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application deployment is already in progress.",
        )
    payload = _merge_deploy_contract(payload, _load_deploy_contract(app))

    try:
        result = await orchestrator.deploy_to_dev(app, payload)
    except DeploymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return DeployResponse(
        app=ApplicationRead.model_validate(result.app),
        gitops_repo_url=result.gitops_repo_url,
        argocd_app_name=result.argocd_app_name,
        namespace=result.namespace,
    )


@router.get("/{app_id}/preflight", response_model=DeploymentPreflightRead)
async def get_deployment_preflight(
    app_id: UUID,
    request: Request,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> DeploymentPreflightRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)

    contract = _load_deploy_contract(app)
    resolved = await _deployment_settings(request.app.state.settings, credentials)
    missing_config = _missing_deployment_settings(**resolved)
    blockers = []
    warnings = []

    if app.status == "deploying":
        blockers.append("Application deployment is already in progress.")
    if not app.kubeforge_session_id:
        blockers.append("Application has no KubeForge session id.")
    if not app.detected_port:
        warnings.append("Application has no detected port; deploy request must provide one.")
    if not (contract.port or app.detected_port):
        warnings.append("Deploy contract has no application port; deploy request must provide one.")
    if not app.image_repository:
        warnings.append("Application image repository will be generated from Harbor settings.")
    if not request.app.state.settings.harbor_validate_image_exists:
        warnings.append("Harbor image tag validation is disabled.")
    if contract.required_secrets and not contract.allow_plaintext_gitops_secrets:
        rancher = await _optional_rancher_client(credentials)
        if rancher is None:
            blockers.append(
                "Deploy contract requires runtime secrets, but Rancher is not configured."
            )
        else:
            namespace = contract.namespace or f"{app.sid}-dev"
            secret_name = f"{app.sid}-runtime-secret"
            try:
                existing_keys = await rancher.secret_keys(namespace, secret_name)
            except RancherError as exc:
                blockers.append(f"Runtime Secret preflight failed: {exc}")
            else:
                missing = sorted(set(contract.required_secrets) - existing_keys)
                if missing:
                    warnings.append(
                        f"Missing runtime Secret values for {secret_name}: {', '.join(missing)}."
                    )

    database_migration = build_database_migration_plan(app.id, contract.database_migration)
    warnings.extend(database_migration.warnings)

    return DeploymentPreflightRead(
        app_id=app.id,
        ready=not missing_config and not blockers,
        missing_config=missing_config,
        blockers=blockers,
        warnings=warnings,
        env={
            "status": (
                "plaintext deploy env lab mode is enabled; plain Kubernetes Secret "
                "manifests are still blocked and must be sealed with kubeseal"
                if contract.allow_plaintext_gitops_secrets
                else (
                    "deploy env is checked at runtime; sensitive keys must use "
                    "Kubernetes SealedSecret"
                )
            )
        },
        egress=list(_split_csv(request.app.state.settings.kubernetes_egress_allow_cidrs)),
        supported_profiles=list(SUPPORTED_DEPLOY_PROFILES),
        supported_strategies=["rolling", "canary", "blue-green"],
        required_secrets=contract.required_secrets,
        database_migration=database_migration if contract.database_migration.enabled else None,
        contract=contract,
    )


@router.get("/{app_id}/database-migration-plan", response_model=DatabaseMigrationPlanRead)
async def get_database_migration_plan(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
) -> DatabaseMigrationPlanRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    contract = _load_deploy_contract(app)
    return build_database_migration_plan(app.id, contract.database_migration)


@router.get("/{app_id}/detect", response_model=AppDetectionRead)
async def detect_application_type(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    gitlab: Annotated[GitLabClient, Depends(get_gitlab_client)],
) -> AppDetectionRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    project_id = app.source_gitlab_project_id
    if not project_id:
        source_project = await gitlab.find_project_by_path(
            DeploymentOrchestrator._extract_project_path(app.source_git_url)
        )
        project_id = str(source_project["id"]) if source_project else None
    if not project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Application source GitLab project was not resolved yet.",
        )
    detection = await detect_app_type(gitlab, project_id, app.source_branch or "main")
    return AppDetectionRead(
        app_type=detection.app_type,
        framework=detection.framework,
        suggested_profile=detection.suggested_profile,
        suggested_command=detection.suggested_command,
        matched_files=detection.matched_files,
    )


@router.delete("/{app_id}")
async def delete_application(
    app_id: UUID,
    request: Request,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    verbose: bool = False,
    strict: bool = False,
    preserve_gitlab: bool = True,
) -> Response:
    app = await repository.get_with_environments(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)
    if app.status == "deploying":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application deployment is already in progress.",
        )

    require_admin(current_user, request.app.state.settings.auth_admin_roles)
    cleanup_errors = []
    cleanup_log = [f"[deployhub] iniciando exclusão de {app.name} ({app.sid})"]
    argocd: ArgoCDClient | None = None
    gitlab: GitLabClient | None = None
    harbor: HarborClient | None = None
    rancher: RancherClient | None = None

    for environment in app.environments:
        if environment.argocd_app_name:
            try:
                cleanup_log.append(f"[argocd] removendo app {environment.argocd_app_name}")
                if argocd is None:
                    argocd = await get_argocd_client(request, credentials)
                result = await argocd.delete_application(
                    environment.argocd_app_name, cascade=True
                )
                cleanup_log.append(
                    f"[argocd] {environment.argocd_app_name}: {result.get('status', 'ok')}"
                )
            except ArgoCDError as exc:
                if not _is_argocd_permission_denied(exc):
                    message = f"ArgoCD {environment.argocd_app_name}: {exc}"
                    cleanup_errors.append(message)
                    cleanup_log.append(f"[erro] {message}")
                    continue
                cleanup_log.append(
                    "[argocd] token sem permissão de delete; tentando remover CRD via Rancher"
                )
                try:
                    if rancher is None:
                        rancher = await get_rancher_client(credentials)
                    result = await rancher.delete_argocd_application(
                        environment.argocd_app_name
                    )
                    cleanup_log.append(
                        f"[rancher/argocd] {environment.argocd_app_name}: "
                        f"{result.get('status', 'ok')}"
                    )
                except Exception as fallback_exc:
                    message = (
                        f"ArgoCD {environment.argocd_app_name}: {exc}; "
                        f"fallback Rancher: {fallback_exc}"
                    )
                    cleanup_errors.append(message)
                    cleanup_log.append(f"[erro] {message}")
            except Exception as exc:
                message = f"ArgoCD {environment.argocd_app_name}: {exc}"
                cleanup_errors.append(message)
                cleanup_log.append(f"[erro] {message}")
        if environment.namespace:
            try:
                cleanup_log.append(f"[rancher] removendo namespace {environment.namespace}")
                if rancher is None:
                    rancher = await get_rancher_client(credentials)
                result = await rancher.delete_namespace(environment.namespace)
                cleanup_log.append(
                    f"[rancher] {environment.namespace}: {result.get('status', 'ok')}"
                )
            except Exception as exc:
                message = f"Rancher namespace {environment.namespace}: {exc}"
                cleanup_errors.append(message)
                cleanup_log.append(f"[erro] {message}")

    if app.image_repository:
        image_parts = app.image_repository.rstrip("/").split("/")
        if len(image_parts) >= 3:
            try:
                cleanup_log.append(
                    f"[harbor] removendo repositório {image_parts[-2]}/{image_parts[-1]}"
                )
                if harbor is None:
                    harbor = await get_harbor_client(request, credentials)
                result = await harbor.delete_repository(image_parts[-2], image_parts[-1])
                cleanup_log.append(
                    f"[harbor] {image_parts[-2]}/{image_parts[-1]}: "
                    f"{result.get('status', 'ok')}"
                )
            except Exception as exc:
                message = f"Harbor {image_parts[-2]}/{image_parts[-1]}: {exc}"
                cleanup_errors.append(message)
                cleanup_log.append(f"[erro] {message}")

    if preserve_gitlab:
        cleanup_log.append("[gitlab] preservando projetos/repositórios GitLab")
    elif app.gitlab_project_id:
        try:
            cleanup_log.append(f"[gitlab] removendo projeto GitOps {app.gitlab_project_id}")
            if gitlab is None:
                gitlab = await get_gitlab_client(request, credentials)
            result = await gitlab.delete_project(app.gitlab_project_id)
            cleanup_log.append(
                f"[gitlab] projeto {app.gitlab_project_id}: {result.get('status', 'ok')}"
            )
        except Exception as exc:
            message = f"GitLab GitOps project {app.gitlab_project_id}: {exc}"
            if "403" in str(exc) or "Forbidden" in str(exc):
                message += (
                    " (o token atual precisa ser Owner/admin ou ter permissão "
                    "para excluir projetos)"
                )
            cleanup_errors.append(message)
            cleanup_log.append(f"[erro] {message}")

    if cleanup_errors:
        if strict:
            cleanup_log.append("[deployhub] exclusão interrompida; cadastro local preservado")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "message": "Cleanup failed: " + " | ".join(cleanup_errors),
                    "logs": cleanup_log,
                },
            )
        cleanup_log.append(
            "[deployhub] avisos encontrados; cadastro local será removido mesmo assim"
        )

    cleanup_log.append("[deployhub] removendo cadastro local")
    await repository.delete(app)
    cleanup_log.append(
        "[deployhub] exclusão concluída"
        if not cleanup_errors
        else "[deployhub] exclusão concluída com avisos"
    )
    if verbose:
        return JSONResponse(
            {
                "status": "deleted" if not cleanup_errors else "deleted_with_warnings",
                "warnings": cleanup_errors,
                "logs": cleanup_log,
            }
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _is_argocd_permission_denied(exc: ArgoCDError) -> bool:
    message = str(exc).lower()
    return "403" in message or "permission denied" in message or "forbidden" in message


@router.post("/{app_id}/promote/{target_environment}", response_model=PromoteResponse)
async def promote_application(
    app_id: UUID,
    target_environment: str,
    payload: PromoteRequest,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    orchestrator: Annotated[DeploymentOrchestrator, Depends(get_deployment_orchestrator)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    request: Request,
) -> PromoteResponse:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    if target_environment == "prd":
        require_admin(current_user, request.app.state.settings.auth_admin_roles)
    payload.triggered_by = payload.triggered_by or current_user.username

    try:
        result = await orchestrator.promote(app, target_environment, payload)
    except DeploymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return PromoteResponse(
        app=ApplicationRead.model_validate(result.app),
        environment=result.environment,
        image_tag=result.image_tag,
        git_commit_sha=result.git_commit_sha,
    )


@router.get("/{app_id}/versions", response_model=list[VersionRead])
async def list_application_versions(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    harbor: Annotated[HarborClient, Depends(get_harbor_client)],
) -> list[VersionRead]:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    if not app.image_repository:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Application does not have an image repository.",
        )

    image_parts = app.image_repository.rstrip("/").split("/")
    if len(image_parts) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Application image repository must include registry, project, and repository.",
        )
    project_name = image_parts[-2]
    repository_name = image_parts[-1]
    tags = await harbor.list_tags(project_name, repository_name)
    return [VersionRead.model_validate(tag) for tag in tags]


@router.post("/{app_id}/rollback/{environment_name}", response_model=RollbackResponse)
async def rollback_application(
    app_id: UUID,
    environment_name: str,
    payload: RollbackRequest,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    orchestrator: Annotated[DeploymentOrchestrator, Depends(get_deployment_orchestrator)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    request: Request,
) -> RollbackResponse:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    if environment_name == "prd":
        require_admin(current_user, request.app.state.settings.auth_admin_roles)
    payload.triggered_by = payload.triggered_by or current_user.username

    try:
        result = await orchestrator.rollback(app, environment_name, payload)
    except DeploymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return RollbackResponse(
        app=ApplicationRead.model_validate(result.app),
        environment=result.environment,
        image_tag=result.image_tag,
        git_commit_sha=result.git_commit_sha,
    )


@router.post(
    "/{app_id}/rollback-test/{environment_name}",
    response_model=RollbackTestResponse,
)
async def test_rollback_application(
    app_id: UUID,
    environment_name: str,
    payload: RollbackTestRequest,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    orchestrator: Annotated[DeploymentOrchestrator, Depends(get_deployment_orchestrator)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> RollbackTestResponse:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    payload.triggered_by = payload.triggered_by or current_user.username
    try:
        result = await orchestrator.test_rollback(app, environment_name, payload)
    except DeploymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return RollbackTestResponse(
        app=ApplicationRead.model_validate(result.app),
        environment=result.environment,
        tested_image_tag=result.tested_image_tag,
        restored_image_tag=result.restored_image_tag,
        status=result.status,
        git_commit_sha=result.git_commit_sha,
        verification=result.verification,
    )


@router.post(
    "/{app_id}/healthcheck/{environment_name}",
    response_model=ContinuousHealthcheckResponse,
)
async def continuous_healthcheck_application(
    app_id: UUID,
    environment_name: str,
    payload: ContinuousHealthcheckRequest,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    orchestrator: Annotated[DeploymentOrchestrator, Depends(get_deployment_orchestrator)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    request: Request,
) -> ContinuousHealthcheckResponse:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    if environment_name == "prd" and not payload.production_simulated:
        require_admin(current_user, request.app.state.settings.auth_admin_roles)
    payload.triggered_by = payload.triggered_by or current_user.username
    try:
        result = await orchestrator.continuous_healthcheck(app, environment_name, payload)
    except DeploymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ContinuousHealthcheckResponse(
        app=ApplicationRead.model_validate(result.app),
        environment=result.environment,
        status=result.status,
        simulated=result.simulated,
        checks=result.checks,
        failures=result.failures,
    )


@router.get("/{app_id}/status", response_model=ApplicationStatusRead)
async def get_application_status(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
    argocd: Annotated[ArgoCDClient, Depends(get_argocd_client)],
    harbor: Annotated[HarborClient, Depends(get_harbor_client)],
    gitlab: Annotated[GitLabClient, Depends(get_gitlab_client)],
) -> ApplicationStatusRead:
    app = await repository.get_with_environments(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    app = await _recover_stale_deployment_lock(app, repository)

    blockers = []
    image_tags = []
    if app.image_repository:
        image_parts = app.image_repository.rstrip("/").split("/")
        if len(image_parts) >= 3:
            try:
                image_tags = [
                    VersionRead.model_validate(tag)
                    for tag in await harbor.list_tags(image_parts[-2], image_parts[-1])
                ]
            except Exception as exc:
                blockers.append(f"Harbor image check failed: {exc}")
        else:
            blockers.append("Image repository must include registry, project, and repository.")
    else:
        blockers.append("Image repository has not been generated yet.")

    image_published = bool(image_tags)
    latest_pipeline_status = None
    latest_pipeline_id = None
    if app.source_gitlab_project_id:
        try:
            pipelines = await gitlab.list_pipelines(app.source_gitlab_project_id, per_page=1)
            if pipelines:
                latest_pipeline_status = pipelines[0].get("status")
                latest_pipeline_id = pipelines[0].get("id")
        except Exception as exc:
            blockers.append(f"GitLab pipeline check failed: {exc}")

    if app.gitops_repo_url and not image_published:
        if latest_pipeline_status == "failed":
            blockers.append(
                f"Latest GitLab pipeline {latest_pipeline_id} failed before publishing image."
            )
        elif latest_pipeline_status in {"running", "pending"}:
            blockers.append(
                f"Latest GitLab pipeline {latest_pipeline_id} is still {latest_pipeline_status}."
            )
        else:
            blockers.append("Image has not been published to Harbor yet.")

    environments = []
    environment_order = {"dev": 0, "hom": 1, "prd": 2}
    sorted_environments = sorted(
        app.environments,
        key=lambda environment: environment_order.get(environment.name, 99),
    )
    for environment in sorted_environments:
        try:
            argocd_status = (
                await argocd.get_status(environment.argocd_app_name)
                if environment.argocd_app_name
                else {}
            )
        except Exception as exc:
            blockers.append(f"ArgoCD status failed for {environment.name}: {exc}")
            argocd_status = {}
        runtime_image_tag = _runtime_image_tag(
            argocd_status.get("images", []),
            app.image_repository,
        )
        current_image_tag = (
            runtime_image_tag
            if argocd_status.get("health_status") not in {None, "Missing"}
            else environment.current_image_tag
        )
        environments.append(
            EnvironmentStatusRead(
                name=environment.name,
                namespace=environment.namespace,
                current_image_tag=current_image_tag,
                argocd_app_name=environment.argocd_app_name,
                sync_status=argocd_status.get("sync_status"),
                health_status=argocd_status.get("health_status"),
                images=argocd_status.get("images", []),
                ingress_host=environment.ingress_host,
            )
        )

    dev_environment = next((env for env in environments if env.name == "dev"), None)
    dev_ready = bool(
        dev_environment
        and dev_environment.sync_status == "Synced"
        and dev_environment.health_status == "Healthy"
    )
    runtime_degraded = False
    if dev_ready and dev_environment:
        rancher = await _optional_rancher_client(credentials)
        if rancher is not None:
            try:
                snapshot = await rancher.runtime_snapshot(
                    dev_environment.namespace,
                    app.name,
                    tail_lines=200,
                )
                runtime_report = evaluate_runtime_circuit(snapshot)
                runtime_degraded = not runtime_report["ok"]
                blockers.extend(
                    f"Runtime validation: {breach}"
                    for breach in runtime_report["breaches"][:5]
                )
            except Exception as exc:
                blockers.append(f"Runtime status failed for dev: {exc}")

    if app.status in {"pending_review", "failed"}:
        delivery_phase = app.status
    elif latest_pipeline_status == "failed" and not image_published:
        delivery_phase = "image_failed"
    elif not image_published:
        delivery_phase = "image_pending"
    elif not dev_ready:
        delivery_phase = "cluster_pending"
    elif runtime_degraded:
        delivery_phase = "runtime_degraded"
    else:
        delivery_phase = "deployed"

    if (
        delivery_phase in {"image_failed", "runtime_degraded", "deployed"}
        and app.status != delivery_phase
    ):
        app = await repository.set_status(app, delivery_phase)

    return ApplicationStatusRead(
        app_id=app.id,
        app_name=app.name,
        status=app.status,
        delivery_phase=delivery_phase,
        image_published=image_published,
        image_tags=image_tags,
        blockers=blockers,
        environments=environments,
    )


def _runtime_image_tag(images: list[str], image_repository: str | None) -> str | None:
    if not image_repository:
        return None
    prefix = f"{image_repository}:"
    for image in images:
        if image.startswith(prefix):
            tag = image[len(prefix) :]
            return tag or None
    return None


@router.get("/{app_id}/runtime")
async def get_application_runtime(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    rancher: Annotated[RancherClient, Depends(get_rancher_client)],
    environment: str = Query(default="dev", pattern=r"^(dev|hom|prd)$"),
    tail_lines: int = Query(default=160, ge=20, le=500),
) -> dict:
    app = await repository.get_with_environments(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    target_environment = next((item for item in app.environments if item.name == environment), None)
    namespace = target_environment.namespace if target_environment else f"{app.sid}-{environment}"
    try:
        snapshot = await rancher.runtime_snapshot(namespace, app.name, tail_lines=tail_lines)
    except RancherError as exc:
        return {
            "status": "error",
            "namespace": namespace,
            "pods": [],
            "events": [],
            "logs": [str(exc)],
        }

    lines: list[str] = [
        f"[rancher] cluster={snapshot['cluster'].get('name') or snapshot['cluster'].get('id')}",
        f"[k8s] namespace={snapshot['namespace']}",
    ]
    for pod in snapshot["pods"]:
        ready = "Ready" if pod["ready"] else "NotReady"
        lines.append(
            "[pod] "
            f"{pod['name']} phase={pod.get('phase')} ready={ready} "
            f"restarts={pod.get('restart_count')} reason={pod.get('state_reason') or '-'}"
        )
        if pod.get("last_exit_code") is not None:
            lines.append(f"[pod] last_exit_code={pod['last_exit_code']}")
        pod_logs = (pod.get("logs") or "").strip()
        if pod_logs:
            lines.append(f"[logs:{pod['name']}]\n{pod_logs}")
    for event in snapshot["events"]:
        lines.append(
            "[event] "
            f"{event.get('type') or '-'} {event.get('reason') or '-'}: "
            f"{event.get('message') or '-'}"
        )
    return {
        "status": "ok",
        "namespace": snapshot["namespace"],
        "cluster": snapshot["cluster"],
        "pods": snapshot["pods"],
        "events": snapshot["events"],
        "circuit_breaker": evaluate_runtime_circuit(snapshot),
        "logs": lines,
    }


@router.get("/{app_id}/observability", response_model=ObservabilityReportRead)
async def get_application_observability(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    rancher: Annotated[RancherClient, Depends(get_rancher_client)],
    environment: str = Query(default="dev", pattern=r"^(dev|hom|prd)$"),
    tail_lines: int = Query(default=160, ge=20, le=500),
) -> ObservabilityReportRead:
    app = await repository.get_with_environments(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    target_environment = next((item for item in app.environments if item.name == environment), None)
    namespace = target_environment.namespace if target_environment else f"{app.sid}-{environment}"
    try:
        snapshot = await rancher.runtime_snapshot(namespace, app.name, tail_lines=tail_lines)
    except RancherError as exc:
        report = {
            "status": "degraded",
            "cluster": None,
            "namespace": namespace,
            "circuit_breaker": {
                "ok": False,
                "breaches": [str(exc)],
                "ready_pods": 0,
                "pod_count": 0,
            },
            "pods": [],
            "events": [],
            "logs_excerpt": [str(exc)],
            "recommendations": ["Check Rancher credentials and cluster API reachability."],
        }
        return ObservabilityReportRead.model_validate(report)
    return ObservabilityReportRead.model_validate(build_observability_report(snapshot))


@router.get("/{app_id}/drift", response_model=DriftReportRead)
async def get_application_drift(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    gitlab: Annotated[GitLabClient, Depends(get_gitlab_client)],
    environment: str = Query(default="dev", pattern=r"^(dev|hom|prd)$"),
) -> DriftReportRead:
    app = await repository.get_with_environments(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    if not app.gitlab_project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Application does not have a GitOps project id.",
        )

    desired_files = await _read_gitops_files(
        gitlab,
        app.gitlab_project_id,
        ("k8s", f"overlays/{environment}"),
    )
    live_files: dict[str, bytes | str] = {}
    for path in desired_files:
        live_text = await gitlab.get_repository_file_text(app.gitlab_project_id, path, "main")
        if live_text is not None:
            live_files[path] = live_text
    return DriftReportRead.model_validate(build_drift_report(desired_files, live_files))


@router.get("/{app_id}/events", response_model=list[DeploymentEventRead] | DeploymentEventListRead)
async def list_application_events(
    app_id: UUID,
    repository: Annotated[ApplicationRepository, Depends(get_application_repository)],
    environment: str | None = None,
    event_type: str | None = None,
    event_status: str | None = Query(default=None, alias="status"),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> list[DeploymentEventRead] | DeploymentEventListRead:
    app = await repository.get_by_id(app_id)
    if app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    if page is not None:
        events, total = await repository.list_events_page(
            app_id,
            page=page,
            page_size=page_size,
            environment=environment,
            event_type=event_type,
            status=event_status,
        )
        return DeploymentEventListRead(
            items=[DeploymentEventRead.model_validate(event) for event in events],
            total=total,
            page=page,
            page_size=page_size,
        )

    events = await repository.list_events(
        app_id,
        environment=environment,
        event_type=event_type,
        status=event_status,
    )
    return [DeploymentEventRead.model_validate(event) for event in events]
