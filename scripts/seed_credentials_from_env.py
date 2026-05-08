import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import Base, engine, SessionLocal
from app.repositories.credentials import CredentialRepository
from app.schemas.credentials import CredentialUpsert
from app.services.system_health import SystemHealthService


def _env_file_values() -> dict[str, str]:
    values: dict[str, str] = {}
    env_path = Path(".env")
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _value(name: str, env_values: dict[str, str]) -> str | None:
    return os.getenv(name) or env_values.get(name)


def _usable(value: object) -> bool:
    return value not in (None, "") and not SystemHealthService._is_placeholder(value)


def _payloads(env_values: dict[str, str]) -> list[CredentialUpsert]:
    payloads: list[CredentialUpsert] = []

    gitlab_url = _value("GITLAB_URL", env_values)
    gitlab_token = _value("GITLAB_TOKEN", env_values)
    gitlab_group_id = _value("GITLAB_GROUP_ID", env_values)
    if _usable(gitlab_url) and _usable(gitlab_token) and _usable(gitlab_group_id):
        payloads.append(
            CredentialUpsert(
                service="gitlab",
                base_url=gitlab_url,
                token=gitlab_token,
                group_id=int(str(gitlab_group_id)),
            )
        )

    harbor_url = _value("HARBOR_URL", env_values)
    harbor_user = _value("HARBOR_ROBOT_USER", env_values)
    harbor_token = _value("HARBOR_ROBOT_TOKEN", env_values)
    if _usable(harbor_url) and _usable(harbor_user) and _usable(harbor_token):
        payloads.append(
            CredentialUpsert(
                service="harbor",
                base_url=harbor_url,
                robot_user=harbor_user,
                robot_token=harbor_token,
                project=_value("HARBOR_PROJECT", env_values) or "deployhub",
            )
        )

    argocd_url = _value("ARGOCD_URL", env_values)
    argocd_token = _value("ARGOCD_TOKEN", env_values)
    if _usable(argocd_url) and _usable(argocd_token):
        payloads.append(
            CredentialUpsert(
                service="argocd",
                base_url=argocd_url,
                token=argocd_token,
                verify_ssl=(_value("ARGOCD_VERIFY_SSL", env_values) or "true").lower()
                == "true",
            )
        )

    rancher_url = _value("RANCHER_URL", env_values)
    rancher_username = _value("RANCHER_USERNAME", env_values)
    rancher_password = _value("RANCHER_PASSWORD", env_values)
    if _usable(rancher_url) and _usable(rancher_username) and _usable(rancher_password):
        payloads.append(
            CredentialUpsert(
                service="rancher",
                base_url=rancher_url,
                username=rancher_username,
                password=rancher_password,
            )
        )

    return payloads


async def main() -> None:
    settings = get_settings()
    env_values = _env_file_values()
    payloads = _payloads(env_values)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with SessionLocal() as session:
        repository = CredentialRepository(
            session,
            SecretCipher(settings.credential_encryption_key),
        )
        for payload in payloads:
            await repository.upsert(payload)
    services = ", ".join(payload.service for payload in payloads) or "nenhuma"
    print(f"Credenciais cadastradas a partir do ambiente: {services}")


if __name__ == "__main__":
    asyncio.run(main())
