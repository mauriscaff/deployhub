import asyncio
import sys

sys.path.insert(0, ".")

from app.config import get_settings
from app.core.crypto import SecretCipher
from app.db.base import SessionLocal
from app.repositories.credentials import CredentialRepository


async def main() -> None:
    settings = get_settings()
    cipher = SecretCipher(settings.credential_encryption_key)
    async with SessionLocal() as session:
        repo = CredentialRepository(session, cipher)
        cred = await repo.resolve("gitlab")
        if cred is None:
            print("No gitlab credential")
            return
        import httpx

        base = cred.base_url.rstrip("/")
        token = cred.secrets["token"]
        verify = cred.config.get("verify_ssl", True)
        async with httpx.AsyncClient(base_url=base, verify=verify, timeout=15) as http:
            for path in (
                "/api/v4/user",
                "/api/v4/groups/48",
                "/api/v4/groups/48/projects",
                "/api/v4/personal_access_tokens/self",
            ):
                r = await http.get(path, headers={"PRIVATE-TOKEN": token})
                body = r.text[:500]
                print(f"--- GET {path} -> {r.status_code}")
                print(body)
            user = await http.get("/api/v4/user", headers={"PRIVATE-TOKEN": token})
            uid = user.json().get("id")
            mem48 = await http.get(
                f"/api/v4/groups/48/members/all/{uid}", headers={"PRIVATE-TOKEN": token}
            )
            print(f"--- GET /api/v4/groups/48/members/all/{uid} -> {mem48.status_code}")
            print(mem48.text[:500])
            mem41 = await http.get(
                f"/api/v4/projects/41/members/all/{uid}", headers={"PRIVATE-TOKEN": token}
            )
            print(f"--- GET /api/v4/projects/41/members/all/{uid} -> {mem41.status_code}")
            print(mem41.text[:500])

            attempts = [
                {"name": "diag-test-1", "namespace_id": 48, "visibility": "private"},
                {
                    "name": "diag-test-2",
                    "namespace_id": 48,
                    "path": "diag-test-2",
                    "visibility": "private",
                },
                {"name": "diag-test-3", "namespace_id": "48", "visibility": "private"},
                {"name": "diag-test-4", "visibility": "private"},
            ]
            for body in attempts:
                r = await http.post(
                    "/api/v4/projects",
                    headers={"PRIVATE-TOKEN": token},
                    json=body,
                )
                print(f"--- POST /api/v4/projects {body} -> {r.status_code}")
                print(r.text[:500])
                try:
                    pid = r.json().get("id")
                except Exception:
                    pid = None
                if pid:
                    d = await http.delete(
                        f"/api/v4/projects/{pid}", headers={"PRIVATE-TOKEN": token}
                    )
                    print(f"    cleanup DELETE -> {d.status_code}")

            r = await http.post(
                "/api/v4/projects/user/4",
                headers={"PRIVATE-TOKEN": token},
                json={"name": "diag-test-user", "visibility": "private"},
            )
            print(f"--- POST /api/v4/projects/user/4 -> {r.status_code}")
            print(r.text[:500])
            try:
                pid = r.json().get("id")
            except Exception:
                pid = None
            if pid:
                d = await http.delete(
                    f"/api/v4/projects/{pid}", headers={"PRIVATE-TOKEN": token}
                )
                print(f"    cleanup DELETE -> {d.status_code}")


asyncio.run(main())
