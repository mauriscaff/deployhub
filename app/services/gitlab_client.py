import base64
from urllib.parse import quote

import httpx


class GitLabError(RuntimeError):
    pass


class GitLabMergeConflictError(GitLabError):
    pass


class GitLabClient:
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

    def _headers(self) -> dict[str, str]:
        return {"PRIVATE-TOKEN": self.token}

    async def health(self) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=10.0,
        ) as client:
            response = await client.get("/api/v4/user", headers=self._headers())
            self._raise_for_status(response)
            data = response.json()
            return {"username": data.get("username"), "id": data.get("id")}

    async def create_project(
        self,
        name: str,
        namespace_id: int,
        visibility: str = "internal",
    ) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                "/api/v4/projects",
                headers=self._headers(),
                json={
                    "name": name,
                    "namespace_id": namespace_id,
                    "visibility": visibility,
                    "initialize_with_readme": True,
                },
            )
            self._raise_for_status(response)
            return response.json()

    async def update_project_visibility(self, project_id: int | str, visibility: str) -> dict:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.put(
                f"/api/v4/projects/{project_id}",
                headers=self._headers(),
                data={"visibility": visibility},
            )
            self._raise_for_status(response)
            return response.json()

    async def find_group_project(self, namespace_id: int, project_name: str) -> dict | None:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/groups/{namespace_id}/projects",
                headers=self._headers(),
                params={"search": project_name, "include_subgroups": "false"},
            )
            self._raise_for_status(response)
            for project in response.json():
                if project.get("path") == project_name or project.get("name") == project_name:
                    return project
            return None

    async def list_groups(
        self,
        min_access_level: int | None = None,
        per_page: int = 100,
    ) -> list[dict]:
        groups: list[dict] = []
        page = 1
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            while True:
                params: dict[str, int] = {"per_page": per_page, "page": page}
                if min_access_level is not None:
                    params["min_access_level"] = min_access_level
                response = await client.get(
                    "/api/v4/groups",
                    headers=self._headers(),
                    params=params,
                )
                self._raise_for_status(response)
                payload = response.json()
                groups.extend(payload)
                next_page = response.headers.get("x-next-page")
                if not next_page:
                    break
                page = int(next_page)
            return groups

    async def commit_files(
        self,
        project_id: int | str,
        branch: str,
        commit_message: str,
        files: dict[str, bytes | str],
        action: str = "create",
        actions_per_file: dict[str, str] | None = None,
    ) -> dict:
        actions = [
            {
                "action": (actions_per_file or {}).get(path, action),
                "file_path": path,
                "content": self._encode_content(content),
                "encoding": "base64",
            }
            for path, content in files.items()
        ]
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                f"/api/v4/projects/{project_ref}/repository/commits",
                headers=self._headers(),
                json={
                    "branch": branch,
                    "commit_message": commit_message,
                    "actions": actions,
                },
            )
            self._raise_for_status(response)
            return response.json()

    async def create_branch(
        self,
        project_id: int | str,
        branch: str,
        ref: str = "main",
    ) -> dict:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.post(
                f"/api/v4/projects/{project_ref}/repository/branches",
                headers=self._headers(),
                params={"branch": branch, "ref": ref},
            )
            self._raise_for_status(response)
            return response.json()

    async def delete_branch(self, project_id: int | str, branch: str) -> dict:
        project_ref = quote(str(project_id), safe="")
        branch_ref = quote(branch, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.delete(
                f"/api/v4/projects/{project_ref}/repository/branches/{branch_ref}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return {"project_id": str(project_id), "branch": branch, "status": "missing"}
            self._raise_for_status(response)
            return {"project_id": str(project_id), "branch": branch, "status": "deleted"}

    async def merge_branch(
        self,
        project_id: int | str,
        source_branch: str,
        target_branch: str = "main",
        title: str | None = None,
        remove_source_branch: bool = True,
    ) -> dict:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            create_response = await client.post(
                f"/api/v4/projects/{project_ref}/merge_requests",
                headers=self._headers(),
                json={
                    "source_branch": source_branch,
                    "target_branch": target_branch,
                    "title": title or f"Merge {source_branch} into {target_branch}",
                    "remove_source_branch": remove_source_branch,
                    "squash": False,
                },
            )
            if create_response.is_error:
                self._raise_merge_error(create_response)
            merge_request = create_response.json()
            iid = merge_request["iid"]

            merge_response = await client.put(
                f"/api/v4/projects/{project_ref}/merge_requests/{iid}/merge",
                headers=self._headers(),
                json={
                    "merge_commit_message": title
                    or f"Merge {source_branch} into {target_branch}",
                    "should_remove_source_branch": remove_source_branch,
                },
            )
            if merge_response.is_error:
                self._raise_merge_error(merge_response)
            return {"merge_request": merge_request, "merge": merge_response.json()}

    async def unprotect_branch(self, project_id: int | str, branch: str) -> dict:
        project_ref = quote(str(project_id), safe="")
        branch_ref = quote(branch, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.delete(
                f"/api/v4/projects/{project_ref}/protected_branches/{branch_ref}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return {"project_id": str(project_id), "branch": branch, "status": "not_protected"}
            self._raise_for_status(response)
            return {"project_id": str(project_id), "branch": branch, "status": "unprotected"}

    async def find_project_by_path(self, path_with_namespace: str) -> dict | None:
        project_ref = quote(path_with_namespace, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return None
            self._raise_for_status(response)
            return response.json()

    async def get_repository_file(
        self,
        project_id: int | str,
        file_path: str,
        ref: str,
    ) -> dict | None:
        project_ref = quote(str(project_id), safe="")
        encoded = quote(file_path, safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}/repository/files/{encoded}",
                headers=self._headers(),
                params={"ref": ref},
            )
            if response.status_code == 404:
                return None
            self._raise_for_status(response)
            return response.json()

    async def get_repository_file_text(
        self,
        project_id: int | str,
        file_path: str,
        ref: str,
    ) -> str | None:
        file_data = await self.get_repository_file(project_id, file_path, ref)
        if not file_data:
            return None
        content = file_data.get("content") if isinstance(file_data, dict) else None
        if not isinstance(content, str):
            return None
        try:
            return base64.b64decode(content).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None

    async def list_repository_tree(
        self,
        project_id: int | str,
        path: str = "",
        ref: str = "main",
        recursive: bool = True,
        per_page: int = 100,
    ) -> list[dict]:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}/repository/tree",
                headers=self._headers(),
                params={
                    "path": path,
                    "ref": ref,
                    "recursive": str(recursive).lower(),
                    "per_page": per_page,
                },
            )
            self._raise_for_status(response)
            return response.json()

    async def upsert_project_variable(
        self,
        project_id: int | str,
        key: str,
        value: str,
        masked: bool = False,
        protected: bool = False,
        variable_type: str = "env_var",
    ) -> dict:
        project_ref = quote(str(project_id), safe="")
        body = {
            "key": key,
            "value": value,
            "masked": masked,
            "protected": protected,
            "variable_type": variable_type,
        }
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.put(
                f"/api/v4/projects/{project_ref}/variables/{quote(key, safe='')}",
                headers=self._headers(),
                json=body,
            )
            if response.status_code == 404:
                response = await client.post(
                    f"/api/v4/projects/{project_ref}/variables",
                    headers=self._headers(),
                    json=body,
                )
            self._raise_for_status(response)
            return response.json()

    async def get_project_variable(self, project_id: int | str, key: str) -> dict | None:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}/variables/{quote(key, safe='')}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return None
            self._raise_for_status(response)
            return response.json()

    async def get_group_variable(self, group_id: int | str, key: str) -> dict | None:
        group_ref = quote(str(group_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/groups/{group_ref}/variables/{quote(key, safe='')}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return None
            self._raise_for_status(response)
            return response.json()

    async def list_pipelines(self, project_id: int | str, per_page: int = 5) -> list[dict]:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}/pipelines",
                headers=self._headers(),
                params={"per_page": per_page},
            )
            self._raise_for_status(response)
            return response.json()

    async def list_pipeline_jobs(
        self,
        project_id: int | str,
        pipeline_id: int | str,
    ) -> list[dict]:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{project_ref}/pipelines/{pipeline_id}/jobs",
                headers=self._headers(),
            )
            self._raise_for_status(response)
            return response.json()

    async def delete_project(self, project_id: int | str) -> dict:
        project_ref = quote(str(project_id), safe="")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_ssl,
            timeout=self.timeout,
        ) as client:
            response = await client.delete(
                f"/api/v4/projects/{project_ref}",
                headers=self._headers(),
            )
            if response.status_code == 404:
                return {"project_id": str(project_id), "status": "missing"}
            self._raise_for_status(response)
            return {"project_id": str(project_id), "status": "deleted"}

    @staticmethod
    def _encode_content(content: bytes | str) -> str:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        return base64.b64encode(raw).decode("ascii")

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = GitLabClient._response_detail(response)
            raise GitLabError(str(detail or exc)) from exc

    @staticmethod
    def _raise_merge_error(response: httpx.Response) -> None:
        detail = GitLabClient._response_detail(response)
        message = str(detail or response.text or response.status_code)
        normalized = message.lower()
        if response.status_code in {405, 409} or any(
            token in normalized for token in ("conflict", "merge conflicts", "cannot be merged")
        ):
            raise GitLabMergeConflictError(
                "GitOps merge conflict while integrating temporary branch: "
                f"{message}"
            )
        GitLabClient._raise_for_status(response)

    @staticmethod
    def _response_detail(response: httpx.Response) -> object:
        try:
            body = response.json()
            return body.get("message") or body.get("error") or body.get("detail")
        except ValueError:
            return response.text
