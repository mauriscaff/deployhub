import httpx
import pytest
import respx

from app.services.kubeforge_client import KubeForgeClient, KubeForgeError


@pytest.mark.asyncio
@respx.mock
async def test_analyze_git_posts_expected_payload() -> None:
    route = respx.post("http://kubeforge.test/analyze").mock(
        return_value=httpx.Response(
            200,
            json={
                "session_id": "abc-123",
                "analysis": {
                    "language": "python",
                    "framework": "fastapi",
                    "port": 8000,
                    "env_vars": ["DATABASE_URL"],
                },
            },
        )
    )
    client = KubeForgeClient("http://kubeforge.test")

    result = await client.analyze_git("https://gitlab.example.com/team/app.git", "main")

    assert result["session_id"] == "abc-123"
    assert result["language"] == "python"
    assert result["framework"] == "fastapi"
    assert result["port"] == 8000
    assert route.calls.last.request.content == (
        b'{"source_type":"git","git_url":"https://gitlab.example.com/team/app.git",'
        b'"branch":"main"}'
    )


@pytest.mark.asyncio
@respx.mock
async def test_download_zip_returns_bytes() -> None:
    respx.post("http://kubeforge.test/download").mock(
        return_value=httpx.Response(200, content=b"zip")
    )
    client = KubeForgeClient("http://kubeforge.test")

    result = await client.download_zip("abc-123")

    assert result == b"zip"


@pytest.mark.asyncio
@respx.mock
async def test_health_calls_kubeforge_health_endpoint() -> None:
    respx.get("http://kubeforge.test/health").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    client = KubeForgeClient("http://kubeforge.test")

    result = await client.health()

    assert result == {"status": "ok"}


@pytest.mark.asyncio
@respx.mock
async def test_analyze_git_wraps_connection_errors() -> None:
    respx.post("http://kubeforge.test/analyze").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    client = KubeForgeClient("http://kubeforge.test")

    with pytest.raises(KubeForgeError, match="connection refused"):
        await client.analyze_git("https://gitlab.example.com/team/app.git", "main")
