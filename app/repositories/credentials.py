import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import SecretCipher
from app.db.models import ExternalCredential
from app.schemas.credentials import CredentialResolved, CredentialUpsert


class CredentialRepository:
    def __init__(self, session: AsyncSession, cipher: SecretCipher) -> None:
        self.session = session
        self.cipher = cipher

    async def list(self) -> list[ExternalCredential]:
        result = await self.session.scalars(
            select(ExternalCredential).order_by(ExternalCredential.service.asc())
        )
        return list(result.all())

    async def get(self, service: str) -> ExternalCredential | None:
        result = await self.session.scalars(
            select(ExternalCredential).where(ExternalCredential.service == service)
        )
        return result.first()

    async def upsert(self, payload: CredentialUpsert) -> ExternalCredential:
        credential = await self.get(payload.service)
        if credential is None:
            credential = ExternalCredential(service=payload.service)

        config, secrets = self._split_payload(payload)
        credential.base_url = str(payload.base_url)
        credential.config = json.dumps(config, sort_keys=True)
        credential.secrets = self.cipher.encrypt(json.dumps(secrets, sort_keys=True))

        self.session.add(credential)
        await self.session.commit()
        await self.session.refresh(credential)
        return credential

    async def update_public_config(self, service: str, config: dict) -> ExternalCredential | None:
        credential = await self.get(service)
        if credential is None:
            return None
        credential.config = json.dumps(config, sort_keys=True)
        self.session.add(credential)
        await self.session.commit()
        await self.session.refresh(credential)
        return credential

    async def delete(self, service: str) -> bool:
        credential = await self.get(service)
        if credential is None:
            return False
        await self.session.delete(credential)
        await self.session.commit()
        return True

    async def resolve(self, service: str) -> CredentialResolved | None:
        credential = await self.get(service)
        if credential is None:
            return None

        config = json.loads(credential.config or "{}")
        secrets = json.loads(self.cipher.decrypt(credential.secrets)) if credential.secrets else {}
        return CredentialResolved(
            service=credential.service,
            base_url=credential.base_url,
            config=config,
            secrets=secrets,
        )

    @staticmethod
    def public_config(credential: ExternalCredential) -> dict:
        return json.loads(credential.config or "{}")

    @staticmethod
    def has_secrets(credential: ExternalCredential) -> bool:
        return bool(credential.secrets)

    @staticmethod
    def _split_payload(payload: CredentialUpsert) -> tuple[dict, dict]:
        if payload.service == "gitlab":
            groups = [
                group.model_dump(exclude_none=True)
                for group in payload.groups
                if group.group_id != payload.group_id
            ]
            config = {
                "group_id": payload.group_id,
                "verify_ssl": payload.verify_ssl,
            }
            if groups:
                config["groups"] = groups
            return config, {"token": payload.token}
        if payload.service == "argocd":
            secrets = (
                {"token": payload.token}
                if payload.token
                else {"username": payload.username, "password": payload.password}
            )
            return {"verify_ssl": payload.verify_ssl}, secrets
        if payload.service == "harbor":
            if payload.robot_user and payload.robot_token:
                return (
                    {
                        "project": payload.project or "deployhub",
                        "robot_user": payload.robot_user,
                        "verify_ssl": payload.verify_ssl,
                    },
                    {"robot_token": payload.robot_token},
                )
            return (
                {
                    "project": payload.project or "deployhub",
                    "username": payload.username,
                    "verify_ssl": payload.verify_ssl,
                },
                {"password": payload.password},
            )
        if payload.service == "rancher":
            return {"username": payload.username, "verify_ssl": payload.verify_ssl}, {
                "password": payload.password
            }
        config = {
            "username": payload.username,
            "verify_ssl": payload.verify_ssl,
        }
        secrets = {}
        if payload.token:
            secrets["token"] = payload.token
        if payload.password:
            secrets["password"] = payload.password
        return config, secrets
