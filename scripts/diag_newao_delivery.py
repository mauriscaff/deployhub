import asyncio
import sys

import httpx

sys.path.insert(0, ".")

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import SessionLocal
from app.repositories.applications import ApplicationRepository
from app.repositories.credentials import CredentialRepository
from app.services.harbor_client import HarborClient

APP_ID = "0a492d9d-898c-40c0-98d6-34fed22800d9"


async def main() -> None:
    settings = get_settings()
    cipher = SecretCipher(settings.credential_encryption_key)
    async with SessionLocal() as session:
        apps = ApplicationRepository(session)
        credentials = CredentialRepository(session, cipher)
        app = await apps.get_by_id(APP_ID)
        if app is None:
            print("app: missing")
            return

        print(f"app: {app.name} status={app.status}")
        print(f"source_project_id={app.source_gitlab_project_id}")
        print(f"gitops_project_id={app.gitlab_project_id}")
        print(f"image_repository={app.image_repository}")

        gitlab = await credentials.resolve("gitlab")
        if gitlab and app.source_gitlab_project_id:
            base_url = gitlab.base_url.rstrip("/")
            token = gitlab.secrets["token"]
            verify = gitlab.config.get("verify_ssl", True)
            project_ref = app.source_gitlab_project_id
            async with httpx.AsyncClient(base_url=base_url, verify=verify, timeout=30) as client:
                headers = {"PRIVATE-TOKEN": token}
                pipelines = await client.get(
                    f"/api/v4/projects/{project_ref}/pipelines",
                    headers=headers,
                    params={"per_page": 5},
                )
                print(f"gitlab_pipelines_http={pipelines.status_code}")
                latest_active_job_id = None
                latest_failed_job_id = None
                if pipelines.status_code < 400:
                    for pipeline in pipelines.json():
                        print(
                            "pipeline "
                            f"id={pipeline.get('id')} "
                            f"status={pipeline.get('status')} "
                            f"ref={pipeline.get('ref')} "
                            f"sha={pipeline.get('sha')}"
                        )
                        jobs = await client.get(
                            f"/api/v4/projects/{project_ref}/pipelines/"
                            f"{pipeline['id']}/jobs",
                            headers=headers,
                        )
                        print(f"  jobs_http={jobs.status_code}")
                        if jobs.status_code < 400:
                            for job in jobs.json():
                                if latest_active_job_id is None and job.get("status") in {
                                    "running",
                                    "pending",
                                }:
                                    latest_active_job_id = job.get("id")
                                if latest_failed_job_id is None and job.get("status") == "failed":
                                    latest_failed_job_id = job.get("id")
                                print(
                                    "  job "
                                    f"id={job.get('id')} "
                                    f"name={job.get('name')} "
                                    f"status={job.get('status')} "
                                    f"stage={job.get('stage')}"
                                )
                    trace_job_id = latest_active_job_id or latest_failed_job_id
                    if trace_job_id is not None:
                        trace = await client.get(
                            f"/api/v4/projects/{project_ref}/jobs/{trace_job_id}/trace",
                            headers=headers,
                        )
                        print(f"latest_job_trace_http={trace.status_code} job_id={trace_job_id}")
                        if trace.status_code < 400:
                            lines = trace.text.splitlines()
                            print("--- latest job trace tail ---")
                            for line in lines[-80:]:
                                print(line)
                else:
                    print(pipelines.text[:500])
        else:
            print("gitlab: missing credential or source project id")

        harbor = await credentials.resolve("harbor")
        if harbor and app.image_repository:
            project = harbor.config.get("project", settings.harbor_project)
            robot_user = harbor.config.get("robot_user") or harbor.config.get("username")
            robot_token = harbor.secrets.get("robot_token") or harbor.secrets.get("password")
            repository = app.image_repository.rsplit("/", 1)[-1]
            client = HarborClient(
                harbor.base_url,
                robot_user,
                robot_token,
                verify_ssl=harbor.config.get("verify_ssl", True),
            )
            try:
                tags = await client.list_tags(project, repository)
            except httpx.HTTPStatusError as exc:
                print(f"harbor_tags_http={exc.response.status_code}")
                print(exc.response.text[:500])
            else:
                print(f"harbor_tags_count={len(tags)}")
                for tag in tags[:10]:
                    print(
                        "harbor_tag "
                        f"name={tag.get('tag')} "
                        f"pushed_at={tag.get('pushed_at')} "
                        f"digest={tag.get('digest')}"
                    )
        else:
            print("harbor: missing credential or image repository")


asyncio.run(main())
