from __future__ import annotations

import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AnyUrl, BaseModel, Field, field_validator


class AnalyzeRequest(BaseModel):
    git_url: AnyUrl
    branch: str = Field(default="main", min_length=1, max_length=120)


class AnalyzeResponse(BaseModel):
    session_id: str
    language: str | None = None
    framework: str | None = None
    port: int | None = None
    env_vars: list[str] = Field(default_factory=list)
    matched_files: list[str] = Field(default_factory=list)
    suggested_profile: str | None = None
    suggested_command: str | None = None


class ApplicationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
    sid: str = Field(min_length=2, max_length=120, pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
    source_git_url: AnyUrl
    source_branch: str = Field(default="main", min_length=1, max_length=120)
    language: str | None = Field(default=None, max_length=80)
    framework: str | None = Field(default=None, max_length=120)
    detected_port: int | None = Field(default=None, ge=1, le=65535)
    image_repository: str | None = Field(default=None, max_length=500)
    kubeforge_session_id: str | None = Field(default=None, max_length=120)
    deploy_contract: DeployContract | None = None
    created_by: str | None = Field(default=None, max_length=120)


class ApplicationUpdate(BaseModel):
    sid: str | None = Field(
        default=None,
        min_length=2,
        max_length=120,
        pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$",
    )
    source_git_url: AnyUrl | None = None
    source_branch: str | None = Field(default=None, min_length=1, max_length=120)
    language: str | None = Field(default=None, max_length=80)
    framework: str | None = Field(default=None, max_length=120)
    detected_port: int | None = Field(default=None, ge=1, le=65535)
    image_repository: str | None = Field(default=None, max_length=500)
    kubeforge_session_id: str | None = Field(default=None, max_length=120)
    deploy_contract: DeployContract | None = None


class EnvironmentPolicy(BaseModel):
    auto_sync: bool | None = None
    requires_approval: bool = False
    allow_manual_ingress: bool = False


class DatabaseMigrationEndpoint(BaseModel):
    location: str = Field(
        default="unknown",
        max_length=120,
        description=(
            "Where the database runs, for example vm, docker, kubernetes, "
            "managed, or unknown."
        ),
    )
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, max_length=160)
    schema_name: str | None = Field(default=None, max_length=160)
    secret_ref: str | None = Field(
        default=None,
        max_length=160,
        description="Kubernetes or DeployHub secret reference containing connection credentials.",
    )
    connection_url_secret_key: str | None = Field(default=None, max_length=160)


class DatabaseMigrationPlanConfig(BaseModel):
    enabled: bool = False
    engine: Literal[
        "postgresql",
        "mysql",
        "mariadb",
        "sqlserver",
        "oracle",
        "mongodb",
        "redis",
        "generic",
    ] = "generic"
    mode: Literal["dump_restore", "replication", "cdc", "backup_restore", "manual"] = (
        "dump_restore"
    )
    downtime_allowed: bool = True
    source: DatabaseMigrationEndpoint = Field(default_factory=DatabaseMigrationEndpoint)
    target: DatabaseMigrationEndpoint = Field(default_factory=DatabaseMigrationEndpoint)
    include_roles: bool = True
    include_data: bool = True
    verify_checksums: bool = True
    cutover_window: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)


class DatabaseMigrationPlanRead(BaseModel):
    app_id: UUID
    enabled: bool
    engine: str
    mode: str
    downtime_allowed: bool
    summary: str
    phases: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    validations: list[str] = Field(default_factory=list)
    rollback: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source: DatabaseMigrationEndpoint
    target: DatabaseMigrationEndpoint


class DeployContract(BaseModel):
    port: int | None = Field(default=None, ge=1, le=65535)
    namespace: str | None = Field(default=None, max_length=120)
    ingress_host: str | None = Field(default=None, max_length=255)
    deploy_profile: (
        Literal["web-api", "frontend", "worker", "cronjob", "ml-inference"] | None
    ) = None
    deploy_strategy: Literal["rolling", "canary", "blue-green"] = "rolling"
    env: dict[str, str] = Field(default_factory=dict)
    required_secrets: list[str] = Field(default_factory=list, max_length=100)
    allow_plaintext_gitops_secrets: bool = False
    validations: DeploymentValidations = Field(default_factory=lambda: DeploymentValidations())
    smoke_tests: list[SmokeTest] = Field(default_factory=list)
    environment_policies: dict[str, EnvironmentPolicy] = Field(default_factory=dict)
    on_failure: Literal["fail", "rollback"] = "fail"
    database_migration: DatabaseMigrationPlanConfig = Field(
        default_factory=DatabaseMigrationPlanConfig
    )


class DeployContractRead(DeployContract):
    app_id: UUID


class ApplicationRead(BaseModel):
    id: UUID
    name: str
    sid: str
    source_git_url: str
    source_branch: str
    language: str | None = None
    framework: str | None = None
    detected_port: int | None = None
    image_repository: str | None = None
    gitops_repo_url: str | None = None
    gitlab_project_id: str | None = None
    source_gitlab_project_id: str | None = None
    kubeforge_session_id: str | None = None
    deploy_contract: DeployContract | None = None
    status: str
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}

    @field_validator("deploy_contract", mode="before")
    @classmethod
    def parse_deploy_contract(cls, value: object) -> object:
        if isinstance(value, str) and value.strip():
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return None
        return value


class ApplicationListRead(BaseModel):
    items: list[ApplicationRead]
    total: int
    page: int
    page_size: int


class ClusterPodRead(BaseModel):
    id: str
    cluster_id: str
    cluster_name: str | None = None
    namespace: str
    name: str
    workload: str | None = None
    app_name: str | None = None
    phase: str | None = None
    ready: bool = False
    restart_count: int = 0
    image: str | None = None
    node_name: str | None = None
    created_at: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)


class ClusterPodListRead(BaseModel):
    items: list[ClusterPodRead]
    total: int


class ApplicationSummaryRead(BaseModel):
    total: int
    by_status: dict[str, int] = Field(default_factory=dict)
    pending_review: int = 0
    deploying: int = 0
    materialized: int = 0
    image_published: int = 0
    deployed: int = 0
    failed: int = 0


class DeploymentHttpValidation(BaseModel):
    path: str = Field(default="/health", min_length=1, max_length=255)
    expect_status: int = Field(default=200, ge=100, le=599)
    timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    max_latency_ms: int | None = Field(default=None, ge=1, le=120000)
    min_body_bytes: int | None = Field(default=None, ge=1, le=10_000_000)
    response_contains: list[str] = Field(default_factory=list, max_length=20)
    response_not_contains: list[str] = Field(default_factory=list, max_length=20)


class SmokeTest(BaseModel):
    type: Literal["http"] = "http"
    path: str = Field(min_length=1, max_length=255)
    expect_status: int = Field(default=200, ge=100, le=599)
    timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    max_latency_ms: int | None = Field(default=None, ge=1, le=120000)
    min_body_bytes: int | None = Field(default=None, ge=1, le=10_000_000)
    response_contains: list[str] = Field(default_factory=list, max_length=20)
    response_not_contains: list[str] = Field(default_factory=list, max_length=20)


class DeploymentValidations(BaseModel):
    http: list[DeploymentHttpValidation] = Field(default_factory=list)
    log_error_pattern: str | None = Field(default=None, max_length=500)
    max_latency_ms: int | None = Field(default=None, ge=1, le=120000)
    check_events: bool = True


class CanarySettings(BaseModel):
    steps: list[int] = Field(default_factory=lambda: [10, 50, 100], min_length=1)
    pause_between_steps: str = Field(default="2m", min_length=1, max_length=30)


class DeployRequest(BaseModel):
    replicas: int = Field(default=1, ge=1, le=20)
    port: int | None = Field(default=None, ge=1, le=65535)
    namespace: str | None = Field(
        default=None,
        min_length=2,
        max_length=120,
        pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$",
    )
    ingress_host: str | None = Field(default=None, max_length=255)
    env: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Sensitive runtime environment variables. Values are written directly "
            "to a Kubernetes Secret through Rancher and are never committed to GitOps."
        ),
    )
    deploy_profile: (
        Literal["web-api", "frontend", "worker", "cronjob", "ml-inference"] | None
    ) = None
    deploy_strategy: Literal["rolling", "canary", "blue-green"] = "rolling"
    canary: CanarySettings = Field(default_factory=CanarySettings)
    validations: DeploymentValidations = Field(default_factory=DeploymentValidations)
    smoke_tests: list[SmokeTest] = Field(default_factory=list)
    required_secrets: list[str] = Field(default_factory=list, max_length=100)
    allow_plaintext_gitops_secrets: bool = False
    on_failure: Literal["fail", "rollback"] = "fail"


class DeployResponse(BaseModel):
    app: ApplicationRead
    gitops_repo_url: str
    argocd_app_name: str
    namespace: str


class DeploymentPreflightRead(BaseModel):
    app_id: UUID
    ready: bool
    missing_config: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    egress: list[str] = Field(default_factory=list)
    secret_findings: list[str] = Field(default_factory=list)
    supported_profiles: list[str] = Field(default_factory=list)
    supported_strategies: list[str] = Field(default_factory=lambda: ["rolling"])
    required_secrets: list[str] = Field(default_factory=list)
    database_migration: DatabaseMigrationPlanRead | None = None
    contract: DeployContract | None = None


class RuntimeSecretRead(BaseModel):
    key: str
    present: bool
    source: str | None = None


class RuntimeSecretListRead(BaseModel):
    app_id: UUID
    environment: str = "dev"
    namespace: str
    secret_name: str
    items: list[RuntimeSecretRead] = Field(default_factory=list)


class RuntimeSecretUpsert(BaseModel):
    environment: str = Field(default="dev", pattern=r"^(dev|hom|prd)$")
    values: dict[str, str] = Field(default_factory=dict)


class AppDetectionRead(BaseModel):
    app_type: str | None = None
    framework: str | None = None
    suggested_profile: str | None = None
    suggested_command: str | None = None
    matched_files: list[str] = Field(default_factory=list)


class DriftFileChangeRead(BaseModel):
    path: str
    diff: list[str] = Field(default_factory=list)


class DriftReportRead(BaseModel):
    status: str
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    changed: list[DriftFileChangeRead] = Field(default_factory=list)


class RuntimeCircuitRead(BaseModel):
    ok: bool
    breaches: list[str] = Field(default_factory=list)
    ready_pods: int = 0
    pod_count: int = 0


class ObservabilityReportRead(BaseModel):
    status: str
    cluster: dict | None = None
    namespace: str | None = None
    circuit_breaker: RuntimeCircuitRead
    pods: list[dict] = Field(default_factory=list)
    events: list[dict] = Field(default_factory=list)
    logs_excerpt: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class PromoteRequest(BaseModel):
    source_environment: str = Field(default="dev", pattern=r"^(dev|hom)$")
    image_tag: str | None = Field(default=None, min_length=1, max_length=160)
    triggered_by: str | None = Field(default=None, max_length=120)


class PromoteResponse(BaseModel):
    app: ApplicationRead
    environment: str
    image_tag: str
    git_commit_sha: str | None = None


class VersionRead(BaseModel):
    tag: str
    pushed_at: str | None = None
    digest: str | None = None


class RollbackRequest(BaseModel):
    image_tag: str = Field(min_length=1, max_length=160)
    triggered_by: str | None = Field(default=None, max_length=120)


class RollbackResponse(BaseModel):
    app: ApplicationRead
    environment: str
    image_tag: str
    git_commit_sha: str | None = None


class RollbackTestRequest(BaseModel):
    image_tag: str | None = Field(default=None, min_length=1, max_length=160)
    restore_after_test: bool = True
    triggered_by: str | None = Field(default=None, max_length=120)


class RollbackTestResponse(BaseModel):
    app: ApplicationRead
    environment: str
    tested_image_tag: str
    restored_image_tag: str | None = None
    status: str
    git_commit_sha: str | None = None
    verification: dict = Field(default_factory=dict)


class ContinuousHealthcheckRequest(BaseModel):
    iterations: int = Field(default=1, ge=1, le=10)
    interval_seconds: float = Field(default=0, ge=0, le=300)
    trigger_sync: bool = True
    production_simulated: bool = True
    tail_lines: int = Field(default=120, ge=20, le=500)
    triggered_by: str | None = Field(default=None, max_length=120)


class ContinuousHealthcheckResponse(BaseModel):
    app: ApplicationRead
    environment: str
    status: str
    simulated: bool = False
    checks: list[dict] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)


class EnvironmentStatusRead(BaseModel):
    name: str
    namespace: str
    current_image_tag: str | None = None
    argocd_app_name: str | None = None
    sync_status: str | None = None
    health_status: str | None = None
    images: list[str] = Field(default_factory=list)
    ingress_host: str | None = None


class ApplicationStatusRead(BaseModel):
    app_id: UUID
    app_name: str
    status: str
    delivery_phase: str
    image_published: bool = False
    image_tags: list[VersionRead] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    environments: list[EnvironmentStatusRead]


class DeploymentEventRead(BaseModel):
    id: UUID
    app_id: UUID
    environment: str
    event_type: str
    image_tag: str | None = None
    triggered_by: str | None = None
    timestamp: datetime
    status: str
    error_message: str | None = None
    git_commit_sha: str | None = None

    model_config = {"from_attributes": True}


class DeploymentEventListRead(BaseModel):
    items: list[DeploymentEventRead]
    total: int
    page: int
    page_size: int
