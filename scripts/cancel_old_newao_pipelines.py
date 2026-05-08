import asyncio
import sys

import httpx

sys.path.insert(0, ".")

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import SessionLocal
from app.repositories.credentials import CredentialRepository

PROJECT_ID = "41"
KEEP_LATEST = 1


async def main() -> None:
    settings = get_settings()
    cipher = SecretCipher(settings.credential_encryption_key)
    async with SessionLocal() as session:
        credentials = CredentialRepository(session, cipher)
        gitlab = await credentials.resolve("gitlab")
        if gitlab is None:
            print("missing gitlab credential")
            return
        headers = {"PRIVATE-TOKEN": gitlab.secrets["token"]}
        async with httpx.AsyncClient(
            base_url=gitlab.base_url.rstrip("/"),
            verify=gitlab.config.get("verify_ssl", True),
            timeout=30,
        ) as client:
            response = await client.get(
                f"/api/v4/projects/{PROJECT_ID}/pipelines",
                headers=headers,
                params={"per_page": 10},
            )
            response.raise_for_status()
            running = [
                pipeline
                for pipeline in response.json()
                if pipeline.get("status") in {"running", "pending"}
            ]
            for pipeline in running[KEEP_LATEST:]:
                cancel = await client.post(
                    f"/api/v4/projects/{PROJECT_ID}/pipelines/{pipeline['id']}/cancel",
                    headers=headers,
                )
                print(f"cancel pipeline {pipeline['id']} -> {cancel.status_code}")


asyncio.run(main())
