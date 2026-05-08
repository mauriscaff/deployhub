import httpx
import pytest
import respx

from app.services.harbor_client import HarborClient


@pytest.mark.asyncio
@respx.mock
async def test_list_tags_flattens_harbor_artifacts() -> None:
    route = respx.get(
        "https://harbor.example.com/api/v2.0/projects/deployhub/repositories/billing-api/artifacts"
    ).mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "digest": "sha256:new",
                    "tags": [{"name": "v2", "push_time": "2026-04-29T10:00:00Z"}],
                },
                {
                    "digest": "sha256:old",
                    "tags": [{"name": "v1", "push_time": "2026-04-28T10:00:00Z"}],
                },
            ],
        )
    )
    client = HarborClient("https://harbor.example.com", "robot", "token")

    tags = await client.list_tags("deployhub", "billing-api")

    assert route.calls.last.request.url.params["with_tag"] == "true"
    assert tags == [
        {"tag": "v2", "pushed_at": "2026-04-29T10:00:00Z", "digest": "sha256:new"},
        {"tag": "v1", "pushed_at": "2026-04-28T10:00:00Z", "digest": "sha256:old"},
    ]


@pytest.mark.asyncio
@respx.mock
async def test_health_calls_harbor_systeminfo_endpoint() -> None:
    respx.get("https://harbor.example.com/api/v2.0/systeminfo").mock(
        return_value=httpx.Response(200, json={"harbor_version": "2.11.0"})
    )
    client = HarborClient("https://harbor.example.com", "robot", "token")

    result = await client.health()

    assert result == {"harbor_version": "2.11.0"}
