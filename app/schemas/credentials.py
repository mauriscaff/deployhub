from datetime import datetime
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, Field, model_validator


class GitLabGroupConfig(BaseModel):
    group_id: int = Field(gt=0)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=240)


class GitLabGroupConfigList(BaseModel):
    primary_group_id: int = Field(gt=0)
    groups: list[GitLabGroupConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_primary_group(self) -> "GitLabGroupConfigList":
        group_ids = {group.group_id for group in self.groups}
        if self.primary_group_id not in group_ids:
            self.groups.insert(
                0,
                GitLabGroupConfig(group_id=self.primary_group_id, name="principal"),
            )
        return self


class GitLabDiscoveredGroup(BaseModel):
    group_id: int = Field(gt=0)
    name: str
    full_path: str | None = None
    web_url: str | None = None
    description: str | None = None


class GitLabDiscoveredGroupList(BaseModel):
    items: list[GitLabDiscoveredGroup] = Field(default_factory=list)
    total: int = 0


class CredentialUpsert(BaseModel):
    service: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
    base_url: AnyHttpUrl
    token: str | None = Field(default=None, min_length=1)
    username: str | None = Field(default=None, min_length=1)
    password: str | None = Field(default=None, min_length=1)
    group_id: int | None = Field(default=None, gt=0)
    groups: list[GitLabGroupConfig] = Field(default_factory=list)
    robot_user: str | None = Field(default=None, min_length=1)
    robot_token: str | None = Field(default=None, min_length=1)
    project: str | None = Field(default=None, min_length=1, max_length=120)
    verify_ssl: bool = True

    @model_validator(mode="after")
    def validate_service_fields(self) -> "CredentialUpsert":
        if self.service == "gitlab" and (not self.token or self.group_id is None):
            raise ValueError("GitLab automation requires token and group_id.")
        if self.service == "argocd" and not self._has_token_or_password():
            raise ValueError("ArgoCD credentials require token or username/password.")
        if self.service == "harbor" and not (
            (self.robot_user and self.robot_token) or self._has_username_password()
        ):
            raise ValueError(
                "Harbor credentials require robot_user/robot_token or username/password."
            )
        if self.service == "rancher" and not self._has_username_password():
            raise ValueError("Rancher credentials require username/password.")
        if self.service not in {"gitlab", "argocd", "harbor", "rancher"} and not (
            self.token or self._has_username_password()
        ):
            raise ValueError("Runtime credentials require token or username/password.")
        return self

    def _has_token_or_password(self) -> bool:
        return bool(self.token or self._has_username_password())

    def _has_username_password(self) -> bool:
        return bool(self.username and self.password)


class CredentialRead(BaseModel):
    id: UUID
    service: str
    base_url: str | None = None
    config: dict
    has_secrets: bool
    created_at: datetime
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class CredentialResolved(BaseModel):
    service: str
    base_url: str | None = None
    config: dict
    secrets: dict


class CredentialVerificationRead(BaseModel):
    service: str
    status: str
    source: str
    message: str
    details: dict = Field(default_factory=dict)
