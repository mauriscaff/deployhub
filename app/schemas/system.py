from pydantic import BaseModel, Field


class DependencyHealthRead(BaseModel):
    name: str
    status: str
    details: dict | None = None
    error: str | None = None
    missing: list[str] | None = None


class SystemHealthRead(BaseModel):
    status: str
    dependencies: list[DependencyHealthRead] = Field(default_factory=list)


class SystemContextRead(BaseModel):
    env: str
    kubeforge_url: str
    harbor_project: str | None = None
    ingress_domain: str | None = None
    ingress_node_hostname: str | None = None
    harbor_image_pull_secret_name: str | None = None
