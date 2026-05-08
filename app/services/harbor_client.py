from urllib.parse import quote

import httpx


class HarborClient:
    def __init__(
        self,
        base_url: str,
        robot_user: str,
        robot_token: str,
        verify_ssl: bool = True,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.robot_user = robot_user
        self.robot_token = robot_token
        self.verify_ssl = verify_ssl
        self.timeout = timeout

    async def list_tags(self, project: str, repository: str) -> list[dict]:
        project_ref = quote(project, safe="")
        repository_ref = quote(repository, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            auth=(self.robot_user, self.robot_token),
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v2.0/projects/{project_ref}/repositories/{repository_ref}/artifacts",
                params={"with_tag": "true", "page_size": 50},
            )
            response.raise_for_status()
            artifacts = response.json()

        tags = []
        for artifact in artifacts:
            for tag in artifact.get("tags") or []:
                tags.append(
                    {
                        "tag": tag["name"],
                        "pushed_at": tag.get("push_time"),
                        "digest": artifact.get("digest"),
                    }
                )
        return sorted(tags, key=lambda item: item["pushed_at"] or "", reverse=True)

    async def health(self) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            auth=(self.robot_user, self.robot_token),
            verify=self.verify_ssl,
            timeout=10.0,
        ) as client:
            response = await client.get("/api/v2.0/systeminfo")
            response.raise_for_status()
            data = response.json()
            return {"harbor_version": data.get("harbor_version")}

    async def delete_repository(self, project: str, repository: str) -> dict:
        project_ref = quote(project, safe="")
        repository_ref = quote(repository, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            auth=(self.robot_user, self.robot_token),
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.delete(
                f"/api/v2.0/projects/{project_ref}/repositories/{repository_ref}"
            )
            if response.status_code == 404:
                return {"repository": f"{project}/{repository}", "status": "missing"}
            response.raise_for_status()
            return {"repository": f"{project}/{repository}", "status": "deleted"}
