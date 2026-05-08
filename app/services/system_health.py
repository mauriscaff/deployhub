from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import AnyHttpUrl

from app.config import Settings
from app.repositories.credentials import CredentialRepository
from app.services.argocd_client import ArgoCDClient
from app.services.gitlab_client import GitLabClient
from app.services.harbor_client import HarborClient
from app.services.kubeforge_client import KubeForgeClient, KubeForgeError
from app.services.rancher_client import RancherClient


@dataclass(frozen=True)
class DependencyHealth:
    name: str
    status: str
    details: dict | None = None
    error: str | None = None
    missing: list[str] | None = None


class SystemHealthService:
    def __init__(
        self,
        settings: Settings,
        credentials: CredentialRepository | None = None,
    ) -> None:
        self.settings = settings
        self.credentials = credentials

    async def check(self) -> dict:
        dependencies = [
            await self._check_kubeforge(),
            await self._check_gitlab(),
            await self._check_argocd(),
            await self._check_harbor(),
            await self._check_rancher(),
        ]
        healthy_statuses = {"ok", "fallback"}
        overall_status = (
            "ok" if all(item.status in healthy_statuses for item in dependencies) else "degraded"
        )
        return {
            "status": overall_status,
            "dependencies": [item.__dict__ for item in dependencies],
        }

    async def _check_kubeforge(self) -> DependencyHealth:
        try:
            return DependencyHealth(
                name="kubeforge",
                status="ok",
                details=await KubeForgeClient(str(self.settings.kubeforge_url)).health(),
            )
        except KubeForgeError as exc:
            if exc.unavailable and self.settings.env == "development":
                return DependencyHealth(
                    name="kubeforge",
                    status="fallback",
                    details={"mode": "gitlab-dev-fallback"},
                    error=f"{exc}; usando geração local via GitLab em desenvolvimento",
                )
            return DependencyHealth(name="kubeforge", status="error", error=str(exc))
        except Exception as exc:
            return DependencyHealth(name="kubeforge", status="error", error=str(exc))

    async def _check_gitlab(self) -> DependencyHealth:
        credential = await self.credentials.resolve("gitlab") if self.credentials else None
        if credential is not None:
            return await self._safe_check(
                "gitlab",
                GitLabClient(
                    credential.base_url,
                    credential.secrets["token"],
                    verify_ssl=credential.config.get("verify_ssl", True),
                ).health,
            )

        missing = self._missing(
            {
                "GITLAB_URL": self.settings.gitlab_url,
                "GITLAB_TOKEN": self.settings.gitlab_token,
                "GITLAB_GROUP_ID": self.settings.gitlab_group_id,
            }
        )
        if missing:
            return DependencyHealth("gitlab", "missing_config", missing=missing)
        return await self._safe_check(
            "gitlab",
            GitLabClient(str(self.settings.gitlab_url), self.settings.gitlab_token).health,
        )

    async def _check_argocd(self) -> DependencyHealth:
        credential = await self.credentials.resolve("argocd") if self.credentials else None
        if credential is not None:
            client = (
                ArgoCDClient(credential.base_url, credential.secrets["token"])
                if "token" in credential.secrets
                else ArgoCDClient.with_password(
                    credential.base_url,
                    credential.secrets["username"],
                    credential.secrets["password"],
                    verify_ssl=credential.config.get("verify_ssl", True),
                )
            )
            return await self._safe_check(
                "argocd",
                client.health,
            )

        missing = self._missing(
            {
                "ARGOCD_URL": self.settings.argocd_url,
                "ARGOCD_TOKEN": self.settings.argocd_token,
            }
        )
        if missing:
            return DependencyHealth("argocd", "missing_config", missing=missing)
        return await self._safe_check(
            "argocd",
            ArgoCDClient(
                str(self.settings.argocd_url),
                self.settings.argocd_token,
                verify_ssl=self.settings.argocd_verify_ssl,
            ).health,
        )

    async def _check_harbor(self) -> DependencyHealth:
        credential = await self.credentials.resolve("harbor") if self.credentials else None
        if credential is not None:
            username = credential.config.get("robot_user") or credential.config.get("username")
            token = credential.secrets.get("robot_token") or credential.secrets.get("password")
            return await self._safe_check(
                "harbor",
                HarborClient(
                    credential.base_url,
                    username,
                    token,
                    verify_ssl=credential.config.get("verify_ssl", True),
                ).health,
            )

        missing = self._missing(
            {
                "HARBOR_URL": self.settings.harbor_url,
                "HARBOR_ROBOT_USER": self.settings.harbor_robot_user,
                "HARBOR_ROBOT_TOKEN": self.settings.harbor_robot_token,
            }
        )
        if missing:
            return DependencyHealth("harbor", "missing_config", missing=missing)
        return await self._safe_check(
            "harbor",
            HarborClient(
                str(self.settings.harbor_url),
                self.settings.harbor_robot_user,
                self.settings.harbor_robot_token,
            ).health,
        )

    async def _check_rancher(self) -> DependencyHealth:
        credential = await self.credentials.resolve("rancher") if self.credentials else None
        if credential is None:
            return DependencyHealth("rancher", "missing_config", missing=["RANCHER_CREDENTIAL"])

        return await self._safe_check(
            "rancher",
            RancherClient(
                credential.base_url,
                credential.config["username"],
                credential.secrets["password"],
                verify_ssl=credential.config.get("verify_ssl", True),
            ).health,
        )

    @staticmethod
    async def _safe_check(name: str, check: Callable[[], Awaitable[dict]]) -> DependencyHealth:
        try:
            return DependencyHealth(name=name, status="ok", details=await check())
        except Exception as exc:
            return DependencyHealth(name=name, status="error", error=str(exc))

    @staticmethod
    def _missing(values: dict[str, str | int | AnyHttpUrl | None]) -> list[str]:
        return [
            name
            for name, value in values.items()
            if value in (None, "") or SystemHealthService._is_placeholder(value)
        ]

    @staticmethod
    def _is_placeholder(value: str | int | AnyHttpUrl | None) -> bool:
        if value is None:
            return False
        if isinstance(value, int):
            return value <= 0

        text = str(value).strip().lower()
        placeholder_tokens = (
            "example.com",
            "placeholder",
            "glpat-placeholder",
            "changeme",
            "replace-me",
            "robot-deployhub-bot",
        )
        return any(token in text for token in placeholder_tokens)
