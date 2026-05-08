import asyncio
import json
import sys

import httpx

sys.path.insert(0, ".")

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import SessionLocal
from app.repositories.credentials import CredentialRepository


async def main() -> None:
    settings = get_settings()
    cipher = SecretCipher(settings.credential_encryption_key)
    async with SessionLocal() as session:
        credentials = CredentialRepository(session, cipher)
        credential = await credentials.resolve("argocd")
        if credential is None:
            print("missing argocd credential")
            return
        base_url = credential.base_url.rstrip("/")
        verify_ssl = credential.config.get("verify_ssl", True)
        async with httpx.AsyncClient(base_url=base_url, verify=verify_ssl, timeout=30) as client:
            if credential.secrets.get("token"):
                token = credential.secrets["token"]
            else:
                login = await client.post(
                    "/api/v1/session",
                    json={
                        "username": credential.secrets["username"],
                        "password": credential.secrets["password"],
                    },
                )
                login.raise_for_status()
                token = login.json()["token"]
            response = await client.get(
                "/api/v1/applications/newao-dev",
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            data = response.json()
            status = data.get("status", {})
            summary = {
                "sync": status.get("sync"),
                "health": status.get("health"),
                "conditions": status.get("conditions"),
                "operationState": status.get("operationState"),
                "resources": status.get("resources"),
                "summary": status.get("summary"),
            }
            print(json.dumps(summary, indent=2, ensure_ascii=False))


asyncio.run(main())
