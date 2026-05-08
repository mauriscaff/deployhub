from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.credentials import get_credential_repository
from app.repositories.credentials import CredentialRepository
from app.schemas.system import SystemContextRead, SystemHealthRead
from app.services.system_health import SystemHealthService

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/health", response_model=SystemHealthRead)
async def system_health(
    request: Request,
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> SystemHealthRead:
    result = await SystemHealthService(request.app.state.settings, credentials).check()
    return SystemHealthRead.model_validate(result)


@router.get("/context", response_model=SystemContextRead)
async def system_context(request: Request) -> SystemContextRead:
    settings = request.app.state.settings
    return SystemContextRead(
        env=settings.env,
        kubeforge_url=str(settings.kubeforge_url),
        harbor_project=settings.harbor_project,
        ingress_domain=settings.ingress_domain,
        ingress_node_hostname=settings.ingress_node_hostname,
        harbor_image_pull_secret_name=settings.harbor_image_pull_secret_name,
    )
