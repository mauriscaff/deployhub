from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, get_current_user, require_admin
from app.core.crypto import SecretCipher
from app.db.base import get_session
from app.repositories.credentials import CredentialRepository
from app.schemas.credentials import (
    CredentialRead,
    CredentialUpsert,
    GitLabDiscoveredGroup,
    GitLabDiscoveredGroupList,
    GitLabGroupConfig,
    GitLabGroupConfigList,
)
from app.services.gitlab_client import GitLabClient, GitLabError

router = APIRouter(prefix="/credentials", tags=["credentials"])


def get_credential_repository(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CredentialRepository:
    return CredentialRepository(
        session,
        SecretCipher(request.app.state.settings.credential_encryption_key),
    )


@router.get("", response_model=list[CredentialRead])
async def list_credentials(
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> list[CredentialRead]:
    credentials = await repository.list()
    return [
        CredentialRead(
            id=credential.id,
            service=credential.service,
            base_url=credential.base_url,
            config=repository.public_config(credential),
            has_secrets=repository.has_secrets(credential),
            created_at=credential.created_at,
            updated_at=credential.updated_at,
        )
        for credential in credentials
    ]


@router.get("/gitlab/groups", response_model=GitLabGroupConfigList)
async def list_gitlab_groups(
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> GitLabGroupConfigList:
    credential = await repository.get("gitlab")
    if credential is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GitLab credential not found.")
    config = repository.public_config(credential)
    primary_group_id = config.get("group_id")
    if not primary_group_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="GitLab credential has no primary group_id configured.",
        )
    return _gitlab_groups_from_config(config)


@router.get("/gitlab/discovered-groups", response_model=GitLabDiscoveredGroupList)
async def list_discovered_gitlab_groups(
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> GitLabDiscoveredGroupList:
    credential = await repository.get("gitlab")
    if credential is None:
        return GitLabDiscoveredGroupList(items=[], total=0)

    config = repository.public_config(credential)
    resolved = await repository.resolve("gitlab")
    if resolved is None or not resolved.base_url or not resolved.secrets.get("token"):
        return GitLabDiscoveredGroupList(items=[], total=0)

    configured_ids = {group.group_id for group in _gitlab_groups_from_config(config).groups}
    try:
        groups = await GitLabClient(
            resolved.base_url,
            resolved.secrets["token"],
            verify_ssl=config.get("verify_ssl", True),
        ).list_groups()
    except GitLabError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"GitLab group discovery failed: {exc}",
        ) from exc

    discovered = [
        GitLabDiscoveredGroup(
            group_id=int(group["id"]),
            name=str(group.get("name") or group.get("path") or group["id"]),
            full_path=group.get("full_path"),
            web_url=group.get("web_url"),
            description=group.get("description"),
        )
        for group in groups
        if group.get("id") is not None and int(group["id"]) not in configured_ids
    ]
    return GitLabDiscoveredGroupList(items=discovered, total=len(discovered))


@router.put("/gitlab/groups", response_model=GitLabGroupConfigList)
async def update_gitlab_groups(
    payload: GitLabGroupConfigList,
    request: Request,
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> GitLabGroupConfigList:
    require_admin(current_user, request.app.state.settings.auth_admin_roles)
    credential = await repository.get("gitlab")
    if credential is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="GitLab credential not found.")

    config = repository.public_config(credential)
    config["group_id"] = payload.primary_group_id
    config["groups"] = [
        group.model_dump(exclude_none=True)
        for group in _dedupe_gitlab_groups(payload.groups)
        if group.group_id != payload.primary_group_id
    ]
    await repository.update_public_config("gitlab", config)
    return _gitlab_groups_from_config(config)


@router.put("/{service}", response_model=CredentialRead)
async def upsert_credential(
    service: str,
    payload: CredentialUpsert,
    request: Request,
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> CredentialRead:
    require_admin(current_user, request.app.state.settings.auth_admin_roles)
    if service != payload.service:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Credential service in path and body must match.",
        )

    credential = await repository.upsert(payload)
    return CredentialRead(
        id=credential.id,
        service=credential.service,
        base_url=credential.base_url,
        config=repository.public_config(credential),
        has_secrets=repository.has_secrets(credential),
        created_at=credential.created_at,
        updated_at=credential.updated_at,
    )


@router.delete("/{service}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(
    service: str,
    request: Request,
    repository: Annotated[CredentialRepository, Depends(get_credential_repository)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> None:
    require_admin(current_user, request.app.state.settings.auth_admin_roles)
    deleted = await repository.delete(service)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Credential not found.")


def _gitlab_groups_from_config(config: dict) -> GitLabGroupConfigList:
    primary_group_id = int(config["group_id"])
    groups = [
        GitLabGroupConfig(group_id=primary_group_id, name="principal"),
        *[
            GitLabGroupConfig.model_validate(group)
            for group in config.get("groups", [])
            if group.get("group_id") != primary_group_id
        ],
    ]
    return GitLabGroupConfigList(
        primary_group_id=primary_group_id,
        groups=_dedupe_gitlab_groups(groups),
    )


def _dedupe_gitlab_groups(groups: list[GitLabGroupConfig]) -> list[GitLabGroupConfig]:
    seen = set()
    result = []
    for group in groups:
        if group.group_id in seen:
            continue
        seen.add(group.group_id)
        result.append(group)
    return result
