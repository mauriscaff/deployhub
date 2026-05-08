import httpx


class KubeForgeError(RuntimeError):
    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable


class KubeForgeClient:
    def __init__(self, base_url: str, timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def analyze_git(self, git_url: str, branch: str = "main") -> dict:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
            try:
                response = await client.post(
                    "/analyze",
                    json={"source_type": "git", "git_url": git_url, "branch": branch},
                )
            except httpx.RequestError as exc:
                raise KubeForgeError(str(exc), unavailable=True) from exc
            self._raise_for_status(response)
            return self._normalize_analysis(response.json())

    async def health(self) -> dict:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                response = await client.get("/health")
            except httpx.RequestError as exc:
                raise KubeForgeError(str(exc), unavailable=True) from exc
            self._raise_for_status(response)
            return response.json()

    async def generate(self, session_id: str, config: dict) -> dict:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
            try:
                response = await client.post("/generate", json={"session_id": session_id, **config})
            except httpx.RequestError as exc:
                raise KubeForgeError(str(exc), unavailable=True) from exc
            self._raise_for_status(response)
            return response.json()

    async def download_zip(self, session_id: str) -> bytes:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
            try:
                response = await client.post("/download", json={"session_id": session_id})
            except httpx.RequestError as exc:
                raise KubeForgeError(str(exc), unavailable=True) from exc
            self._raise_for_status(response)
            return response.content

    @staticmethod
    def _normalize_analysis(payload: dict) -> dict:
        analysis = payload.get("analysis") or {}
        return {
            "session_id": payload.get("session_id"),
            "language": analysis.get("language") or payload.get("language"),
            "framework": analysis.get("framework") or payload.get("framework"),
            "port": analysis.get("port") or payload.get("port"),
            "env_vars": analysis.get("env_vars") or payload.get("env_vars") or [],
        }

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = None
            try:
                body = response.json()
                detail = body.get("detail")
            except ValueError:
                detail = response.text
            raise KubeForgeError(detail or str(exc)) from exc
