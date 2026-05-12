import httpx

from app.services.observability import get_logger, log_event

logger = get_logger(__name__)


class ArgoCDError(RuntimeError):
    pass


class ArgoCDClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.verify_ssl = verify_ssl
        self.timeout = timeout

    @classmethod
    def with_password(
        cls,
        base_url: str,
        username: str,
        password: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
    ) -> "ArgoCDPasswordClient":
        return ArgoCDPasswordClient(base_url, username, password, verify_ssl, timeout)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def _raise_for_status(self, response: httpx.Response) -> None:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = response.text.strip()
            if detail:
                message = f"{exc.response.status_code} {exc.response.reason_phrase}: {detail}"
                log_event(logger, 40, "ALERT ArgoCD API returned error", error=message)
                raise ArgoCDError(message) from exc
            log_event(logger, 40, "ALERT ArgoCD API returned error", error=exc)
            raise ArgoCDError(str(exc)) from exc

    async def health(self) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=10.0,
        ) as client:
            response = await client.get("/api/v1/session/userinfo", headers=self._headers())
            self._raise_for_status(response)
            return response.json()

    async def create_application(
        self,
        name: str,
        repo_url: str,
        path: str,
        namespace: str,
        project: str = "default",
        target_revision: str = "main",
        destination_server: str = "https://kubernetes.default.svc",
        auto_sync: bool = False,
    ) -> dict:
        payload = self._build_application_payload(
            name=name,
            repo_url=repo_url,
            path=path,
            namespace=namespace,
            project=project,
            target_revision=target_revision,
            destination_server=destination_server,
            auto_sync=auto_sync,
        )
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                "/api/v1/applications",
                headers=self._headers(),
                json=payload,
            )
            self._raise_for_status(response)
            return response.json()

    async def upsert_application(
        self,
        name: str,
        repo_url: str,
        path: str,
        namespace: str,
        project: str = "default",
        target_revision: str = "main",
        destination_server: str = "https://kubernetes.default.svc",
        auto_sync: bool = False,
    ) -> dict:
        log_event(
            logger,
            20,
            "ArgoCD application upsert started",
            app=name,
            namespace=namespace,
            path=path,
            auto_sync=auto_sync,
        )
        payload = self._build_application_payload(
            name=name,
            repo_url=repo_url,
            path=path,
            namespace=namespace,
            project=project,
            target_revision=target_revision,
            destination_server=destination_server,
            auto_sync=auto_sync,
        )
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                "/api/v1/applications",
                headers=self._headers(),
                params={"upsert": "true"},
                json=payload,
            )
            self._raise_for_status(response)
            result = response.json()
            log_event(logger, 20, "ArgoCD application upsert completed", app=name)
            return result

    @staticmethod
    def _build_application_payload(
        *,
        name: str,
        repo_url: str,
        path: str,
        namespace: str,
        project: str,
        target_revision: str,
        destination_server: str,
        auto_sync: bool,
    ) -> dict:
        payload: dict = {
            "metadata": {"name": name},
            "spec": {
                "project": project,
                "source": {
                    "repoURL": repo_url,
                    "targetRevision": target_revision,
                    "path": path,
                },
                "destination": {
                    "server": destination_server,
                    "namespace": namespace,
                },
                "ignoreDifferences": [
                    {
                        "group": "apps",
                        "kind": "Deployment",
                        "jsonPointers": ["/spec/replicas"],
                    }
                ],
            },
        }
        if auto_sync:
            payload["spec"]["syncPolicy"] = {
                "automated": {"prune": True, "selfHeal": True},
                "syncOptions": [
                    "CreateNamespace=true",
                    "PrunePropagationPolicy=foreground",
                    "RespectIgnoreDifferences=true",
                ],
            }
        return payload

    async def upsert_repository(
        self,
        repo_url: str,
        username: str | None = None,
        password: str | None = None,
        insecure: bool = False,
    ) -> dict:
        log_event(logger, 20, "ArgoCD repository upsert started", repo=repo_url)
        payload: dict[str, object] = {
            "repo": repo_url,
            "type": "git",
            "insecure": insecure,
        }
        if username:
            payload["username"] = username
        if password:
            payload["password"] = password

        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                "/api/v1/repositories",
                headers=self._headers(),
                json=payload,
            )
            if response.status_code == 409:
                log_event(logger, 20, "ArgoCD repository already exists", repo=repo_url)
                return {"repo": repo_url, "status": "exists"}
            self._raise_for_status(response)
            result = response.json()
            log_event(logger, 20, "ArgoCD repository upsert completed", repo=repo_url)
            return result

    async def get_status(self, name: str) -> dict:
        log_event(logger, 20, "ArgoCD status read started", app=name)
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v1/applications/{name}",
                headers=self._headers(),
            )
            self._raise_for_status(response)
            data = response.json()
            status = data.get("status", {})
            result = {
                "sync_status": status.get("sync", {}).get("status"),
                "health_status": status.get("health", {}).get("status"),
                "images": status.get("summary", {}).get("images", []),
            }
            log_event(
                logger,
                20,
                "ArgoCD status read completed",
                app=name,
                sync_status=result["sync_status"],
                health_status=result["health_status"],
                images=len(result["images"]),
            )
            return result

    async def sync(self, name: str, prune: bool = True) -> dict:
        log_event(logger, 20, "ArgoCD sync started", app=name, prune=prune)
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                f"/api/v1/applications/{name}/sync",
                headers=self._headers(),
                json={"prune": prune},
            )
            self._raise_for_status(response)
            result = response.json()
            log_event(logger, 20, "ArgoCD sync completed", app=name)
            return result

    async def delete_application(self, name: str, cascade: bool = True) -> dict:
        headers = {**self._headers(), "Content-Type": "application/json"}
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.request(
                "DELETE",
                f"/api/v1/applications/{name}",
                headers=headers,
                params={"cascade": str(cascade).lower()},
                json={},
            )
            if response.status_code == 404:
                return {"name": name, "status": "missing"}
            self._raise_for_status(response)
            return response.json() if response.content else {"name": name, "status": "deleted"}


class ArgoCDPasswordClient(ArgoCDClient):
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
    ) -> None:
        super().__init__(base_url, token="", verify_ssl=verify_ssl, timeout=timeout)
        self.username = username
        self.password = password

    async def _login(self) -> str:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                "/api/v1/session",
                json={"username": self.username, "password": self.password},
            )
            self._raise_for_status(response)
            return response.json()["token"]

    async def health(self) -> dict:
        token = await self._login()
        return {"authenticated": bool(token)}

    async def create_application(self, *args, **kwargs) -> dict:
        self.token = await self._login()
        return await super().create_application(*args, **kwargs)

    async def upsert_application(self, *args, **kwargs) -> dict:
        self.token = await self._login()
        return await super().upsert_application(*args, **kwargs)

    async def upsert_repository(self, *args, **kwargs) -> dict:
        self.token = await self._login()
        return await super().upsert_repository(*args, **kwargs)

    async def get_status(self, name: str) -> dict:
        self.token = await self._login()
        return await super().get_status(name)

    async def sync(self, name: str, prune: bool = True) -> dict:
        self.token = await self._login()
        return await super().sync(name, prune=prune)

    async def delete_application(self, name: str, cascade: bool = True) -> dict:
        self.token = await self._login()
        return await super().delete_application(name, cascade=cascade)
