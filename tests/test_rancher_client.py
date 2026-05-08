import httpx
import pytest
import respx

from app.services.rancher_client import RancherClient


@pytest.mark.asyncio
@respx.mock
async def test_rancher_health_logs_in() -> None:
    route = respx.post(
        "https://rancher.internal.test/v3-public/localProviders/local?action=login"
    ).mock(return_value=httpx.Response(200, json={"token": "rancher-token"}))
    client = RancherClient("https://rancher.internal.test", "admin", "secret")

    result = await client.health()

    assert result == {"authenticated": True}
    assert route.calls.last.request.content == b'{"username":"admin","password":"secret"}'


@pytest.mark.asyncio
@respx.mock
async def test_rancher_cluster_pods_lists_all_namespaces() -> None:
    respx.post("https://rancher.internal.test/v3-public/localProviders/local?action=login").mock(
        return_value=httpx.Response(200, json={"token": "rancher-token"})
    )
    respx.get("https://rancher.internal.test/v3/clusters").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "local", "name": "dev"}]})
    )
    respx.get("https://rancher.internal.test/k8s/clusters/local/api/v1/pods").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "metadata": {
                            "name": "billing-api-7f9c8d7f44-nj2cx",
                            "namespace": "billing-dev",
                            "creationTimestamp": "2026-05-06T12:00:00Z",
                            "labels": {"app.kubernetes.io/name": "billing-api"},
                            "ownerReferences": [
                                {"kind": "ReplicaSet", "name": "billing-api-7f9c8d7f44"}
                            ],
                        },
                        "spec": {"nodeName": "worker-1"},
                        "status": {
                            "phase": "Running",
                            "conditions": [{"type": "Ready", "status": "True"}],
                            "containerStatuses": [
                                {
                                    "image": "harbor.example.com/deployhub/billing-api:dev",
                                    "restartCount": 2,
                                }
                            ],
                        },
                    }
                ]
            },
        )
    )
    client = RancherClient("https://rancher.internal.test", "admin", "secret")

    result = await client.cluster_pods()

    assert result["cluster"] == {"id": "local", "name": "dev"}
    assert result["pods"][0]["namespace"] == "billing-dev"
    assert result["pods"][0]["name"] == "billing-api-7f9c8d7f44-nj2cx"
    assert result["pods"][0]["app_name"] == "billing-api"
    assert result["pods"][0]["workload"] == "billing-api"
    assert result["pods"][0]["ready"] is True
    assert result["pods"][0]["restart_count"] == 2
