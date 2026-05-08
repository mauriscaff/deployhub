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
        credential = await credentials.resolve("rancher")
        if credential is None:
            print("missing rancher credential")
            return
        base_url = credential.base_url.rstrip("/").replace("/dashboard/home", "")
        verify_ssl = credential.config.get("verify_ssl", True)
        async with httpx.AsyncClient(base_url=base_url, verify=verify_ssl, timeout=30) as client:
            login = await client.post(
                "/v3-public/localProviders/local?action=login",
                json={
                    "username": credential.config["username"],
                    "password": credential.secrets["password"],
                },
            )
            login.raise_for_status()
            token = login.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}
            clusters = await client.get("/v3/clusters", headers=headers)
            clusters.raise_for_status()
            for cluster in clusters.json().get("data", []):
                cluster_id = cluster["id"]
                print(f"cluster {cluster_id} {cluster.get('name')}")
                pods = await client.get(
                    f"/k8s/clusters/{cluster_id}/api/v1/namespaces/newao-dev/pods",
                    headers=headers,
                )
                print(f"pods_http={pods.status_code}")
                if pods.status_code < 400:
                    for pod in pods.json().get("items", []):
                        print(
                            json.dumps(
                                {
                                    "name": pod["metadata"]["name"],
                                    "phase": pod.get("status", {}).get("phase"),
                                    "conditions": pod.get("status", {}).get("conditions"),
                                    "containerStatuses": pod.get("status", {}).get(
                                        "containerStatuses"
                                    ),
                                },
                                indent=2,
                            )
                        )
                    events = await client.get(
                        f"/k8s/clusters/{cluster_id}/api/v1/namespaces/newao-dev/events",
                        headers=headers,
                    )
                    print(f"events_http={events.status_code}")
                    if events.status_code < 400:
                        for event in events.json().get("items", [])[-20:]:
                            print(
                                f"{event.get('type')} {event.get('reason')} "
                                f"{event.get('involvedObject', {}).get('kind')}/"
                                f"{event.get('involvedObject', {}).get('name')}: "
                                f"{event.get('message')}"
                            )


asyncio.run(main())
