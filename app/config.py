from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://deployhub:deployhub@localhost:5432/deployhub"
    kubeforge_url: str = Field(default="http://localhost:8001")

    gitlab_url: str | None = None
    gitlab_token: str | None = None
    gitlab_group_id: int | None = None

    harbor_url: str | None = None
    harbor_project: str = "deployhub"
    harbor_robot_user: str | None = None
    harbor_robot_token: str | None = None
    harbor_validate_image_exists: bool = True
    harbor_image_pull_secret_name: str | None = None
    ingress_domain: str | None = None
    ingress_node_hostname: str | None = None
    kubernetes_egress_allow_cidrs: str | None = None
    kubernetes_egress_allow_tcp_ports: str | None = None

    argocd_url: str | None = None
    argocd_token: str | None = None
    argocd_verify_ssl: bool = True

    sealed_secrets_enabled: bool = False
    kubeseal_bin: str = "kubeseal"
    kubeseal_cert_path: str | None = None

    auth_enabled: bool = False
    auth_admin_roles: set[str] = {"admin"}

    credential_encryption_key: str = "dev-only-change-me-32-byte-key!!"


@lru_cache
def get_settings() -> Settings:
    return Settings()
