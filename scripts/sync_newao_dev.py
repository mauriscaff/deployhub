import asyncio
import sys

sys.path.insert(0, ".")

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import SessionLocal
from app.repositories.credentials import CredentialRepository
from app.services.argocd_client import ArgoCDClient


async def main() -> None:
    settings = get_settings()
    cipher = SecretCipher(settings.credential_encryption_key)
    async with SessionLocal() as session:
        credentials = CredentialRepository(session, cipher)
        credential = await credentials.resolve("argocd")
        if credential is None:
            print("missing argocd credential")
            return
        verify_ssl = credential.config.get("verify_ssl", True)
        if credential.secrets.get("token"):
            client = ArgoCDClient(
                credential.base_url,
                credential.secrets["token"],
                verify_ssl=verify_ssl,
            )
        else:
            client = ArgoCDClient.with_password(
                credential.base_url,
                credential.secrets["username"],
                credential.secrets["password"],
                verify_ssl=verify_ssl,
            )
        result = await client.sync("newao-dev")
        print(result.get("metadata", {}).get("name") or "sync requested")


asyncio.run(main())
