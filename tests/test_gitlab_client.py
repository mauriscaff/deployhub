import base64
import json

import httpx
import pytest
import respx

from app.services.gitlab_client import GitLabClient, GitLabError, GitLabMergeConflictError


@pytest.mark.asyncio
@respx.mock
async def test_create_project_posts_to_gitlab_api() -> None:
    route = respx.post("https://gitlab.example.com/api/v4/projects").mock(
        return_value=httpx.Response(201, json={"id": 123, "http_url_to_repo": "repo-url"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.create_project("billing-api", namespace_id=42)

    assert result["id"] == 123
    assert route.calls.last.request.headers["PRIVATE-TOKEN"] == "token"
    assert route.calls.last.request.read() == (
        b'{"name":"billing-api","namespace_id":42,"visibility":"internal",'
        b'"initialize_with_readme":true}'
    )


@pytest.mark.asyncio
@respx.mock
async def test_commit_files_sends_base64_create_actions() -> None:
    route = respx.post(
        "https://gitlab.example.com/api/v4/projects/group%2Fbilling/repository/commits"
    ).mock(return_value=httpx.Response(201, json={"id": "sha"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.commit_files(
        "group/billing",
        "main",
        "Initial GitOps files",
        {"Dockerfile": "FROM python:3.12", "k8s/deployment.yaml": b"apiVersion: apps/v1"},
    )

    body = json.loads(route.calls.last.request.content)
    assert result["id"] == "sha"
    assert body["branch"] == "main"
    assert body["actions"][0]["content"] == base64.b64encode(b"FROM python:3.12").decode("ascii")
    assert body["actions"][1]["encoding"] == "base64"


@pytest.mark.asyncio
@respx.mock
async def test_commit_files_can_send_update_actions() -> None:
    route = respx.post(
        "https://gitlab.example.com/api/v4/projects/123/repository/commits"
    ).mock(return_value=httpx.Response(201, json={"id": "sha"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    await client.commit_files(
        123,
        "main",
        "Promote hom",
        {"overlays/hom/kustomization.yaml": "newTag: dev"},
        action="update",
    )

    body = json.loads(route.calls.last.request.content)
    assert body["actions"][0]["action"] == "update"


@pytest.mark.asyncio
@respx.mock
async def test_health_calls_gitlab_user_endpoint() -> None:
    route = respx.get("https://gitlab.example.com/api/v4/user").mock(
        return_value=httpx.Response(200, json={"id": 7, "username": "deployhub"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.health()

    assert result == {"id": 7, "username": "deployhub"}
    assert route.calls.last.request.headers["PRIVATE-TOKEN"] == "token"


@pytest.mark.asyncio
@respx.mock
async def test_create_project_raises_readable_gitlab_error() -> None:
    respx.post("https://gitlab.example.com/api/v4/projects").mock(
        return_value=httpx.Response(400, json={"message": {"namespace": ["is not valid"]}})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    with pytest.raises(GitLabError, match="namespace"):
        await client.create_project("billing-api", namespace_id=42)


@pytest.mark.asyncio
@respx.mock
async def test_find_group_project_returns_exact_match() -> None:
    respx.get("https://gitlab.example.com/api/v4/groups/42/projects").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 1, "name": "billing-api-old", "path": "billing-api-old"},
                {"id": 2, "name": "billing-api", "path": "billing-api"},
            ],
        )
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.find_group_project(42, "billing-api")

    assert result is not None
    assert result["id"] == 2


@pytest.mark.asyncio
@respx.mock
async def test_list_groups_reads_accessible_gitlab_groups() -> None:
    route = respx.get("https://gitlab.example.com/api/v4/groups").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": 77, "name": "deployhub-new", "full_path": "deployhub-new"}],
            headers={"x-next-page": ""},
        )
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.list_groups()

    assert result == [{"id": 77, "name": "deployhub-new", "full_path": "deployhub-new"}]
    assert "min_access_level" not in route.calls.last.request.url.params
    assert route.calls.last.request.url.params["per_page"] == "100"


@pytest.mark.asyncio
@respx.mock
async def test_commit_files_uses_per_file_actions() -> None:
    route = respx.post(
        "https://gitlab.example.com/api/v4/projects/41/repository/commits"
    ).mock(return_value=httpx.Response(201, json={"id": "sha"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    await client.commit_files(
        41,
        "main",
        "bootstrap",
        {"Dockerfile": "FROM python", ".gitlab-ci.yml": "stages: [build]"},
        actions_per_file={"Dockerfile": "update", ".gitlab-ci.yml": "create"},
    )

    body = json.loads(route.calls.last.request.content)
    actions = {a["file_path"]: a["action"] for a in body["actions"]}
    assert actions == {"Dockerfile": "update", ".gitlab-ci.yml": "create"}


@pytest.mark.asyncio
@respx.mock
async def test_create_branch_posts_ref_to_gitlab() -> None:
    route = respx.post(
        "https://gitlab.example.com/api/v4/projects/41/repository/branches"
    ).mock(return_value=httpx.Response(201, json={"name": "deployhub/app/deploy-1"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.create_branch(41, "deployhub/app/deploy-1", ref="main")

    assert result == {"name": "deployhub/app/deploy-1"}
    assert route.calls.last.request.url.params["branch"] == "deployhub/app/deploy-1"
    assert route.calls.last.request.url.params["ref"] == "main"


@pytest.mark.asyncio
@respx.mock
async def test_merge_branch_creates_and_accepts_merge_request() -> None:
    create_route = respx.post("https://gitlab.example.com/api/v4/projects/41/merge_requests").mock(
        return_value=httpx.Response(201, json={"iid": 7, "source_branch": "tmp"})
    )
    merge_route = respx.put(
        "https://gitlab.example.com/api/v4/projects/41/merge_requests/7/merge"
    ).mock(return_value=httpx.Response(200, json={"sha": "merge-sha"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.merge_branch(41, "tmp", target_branch="main", title="GitOps")

    create_body = json.loads(create_route.calls.last.request.content)
    merge_body = json.loads(merge_route.calls.last.request.content)
    assert create_body["source_branch"] == "tmp"
    assert create_body["target_branch"] == "main"
    assert create_body["remove_source_branch"] is True
    assert merge_body["should_remove_source_branch"] is True
    assert result["merge"]["sha"] == "merge-sha"


@pytest.mark.asyncio
@respx.mock
async def test_merge_branch_raises_conflict_error() -> None:
    respx.post("https://gitlab.example.com/api/v4/projects/41/merge_requests").mock(
        return_value=httpx.Response(201, json={"iid": 7})
    )
    respx.put("https://gitlab.example.com/api/v4/projects/41/merge_requests/7/merge").mock(
        return_value=httpx.Response(409, json={"message": "Branch cannot be merged"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    with pytest.raises(GitLabMergeConflictError, match="GitOps merge conflict"):
        await client.merge_branch(41, "tmp")


@pytest.mark.asyncio
@respx.mock
async def test_unprotect_branch_deletes_protection() -> None:
    route = respx.delete(
        "https://gitlab.example.com/api/v4/projects/41/protected_branches/main"
    ).mock(return_value=httpx.Response(204))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.unprotect_branch(41, "main")

    assert route.called
    assert result == {"project_id": "41", "branch": "main", "status": "unprotected"}


@pytest.mark.asyncio
@respx.mock
async def test_unprotect_branch_ignores_unprotected_branch() -> None:
    respx.delete("https://gitlab.example.com/api/v4/projects/41/protected_branches/main").mock(
        return_value=httpx.Response(404)
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.unprotect_branch(41, "main")

    assert result == {"project_id": "41", "branch": "main", "status": "not_protected"}


@pytest.mark.asyncio
@respx.mock
async def test_find_project_by_path_returns_project_when_found() -> None:
    respx.get("https://gitlab.example.com/api/v4/projects/group%2Fbilling-api").mock(
        return_value=httpx.Response(
            200,
            json={"id": 41, "path_with_namespace": "group/billing-api"},
        )
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    project = await client.find_project_by_path("group/billing-api")

    assert project == {"id": 41, "path_with_namespace": "group/billing-api"}


@pytest.mark.asyncio
@respx.mock
async def test_find_project_by_path_returns_none_on_404() -> None:
    respx.get("https://gitlab.example.com/api/v4/projects/group%2Fmissing").mock(
        return_value=httpx.Response(404, json={"message": "404 Not Found"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    assert await client.find_project_by_path("group/missing") is None


@pytest.mark.asyncio
@respx.mock
async def test_get_repository_file_returns_none_on_404() -> None:
    respx.get(
        "https://gitlab.example.com/api/v4/projects/41/repository/files/Dockerfile"
    ).mock(return_value=httpx.Response(404))
    client = GitLabClient("https://gitlab.example.com", "token")

    assert await client.get_repository_file(41, "Dockerfile", ref="main") is None


@pytest.mark.asyncio
@respx.mock
async def test_get_repository_file_returns_payload_when_present() -> None:
    respx.get(
        "https://gitlab.example.com/api/v4/projects/41/repository/files/Dockerfile"
    ).mock(return_value=httpx.Response(200, json={"file_path": "Dockerfile", "size": 10}))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.get_repository_file(41, "Dockerfile", ref="main")

    assert result == {"file_path": "Dockerfile", "size": 10}


@pytest.mark.asyncio
@respx.mock
async def test_upsert_project_variable_uses_put_when_variable_exists() -> None:
    route = respx.put(
        "https://gitlab.example.com/api/v4/projects/41/variables/HARBOR_TOKEN"
    ).mock(return_value=httpx.Response(200, json={"key": "HARBOR_TOKEN", "value": "x"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.upsert_project_variable(41, "HARBOR_TOKEN", "x", masked=True)

    assert result["key"] == "HARBOR_TOKEN"
    body = json.loads(route.calls.last.request.content)
    assert body["masked"] is True


@pytest.mark.asyncio
@respx.mock
async def test_upsert_project_variable_falls_back_to_post_when_not_found() -> None:
    respx.put(
        "https://gitlab.example.com/api/v4/projects/41/variables/HARBOR_TOKEN"
    ).mock(return_value=httpx.Response(404))
    post_route = respx.post(
        "https://gitlab.example.com/api/v4/projects/41/variables"
    ).mock(return_value=httpx.Response(201, json={"key": "HARBOR_TOKEN", "value": "x"}))
    client = GitLabClient("https://gitlab.example.com", "token")

    await client.upsert_project_variable(41, "HARBOR_TOKEN", "x")

    assert post_route.called


@pytest.mark.asyncio
@respx.mock
async def test_get_project_variable_returns_value() -> None:
    respx.get("https://gitlab.example.com/api/v4/projects/41/variables/VCENTER_PASS").mock(
        return_value=httpx.Response(200, json={"key": "VCENTER_PASS", "value": "secret"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.get_project_variable(41, "VCENTER_PASS")

    assert result == {"key": "VCENTER_PASS", "value": "secret"}


@pytest.mark.asyncio
@respx.mock
async def test_get_project_variable_returns_none_when_missing() -> None:
    respx.get("https://gitlab.example.com/api/v4/projects/41/variables/VCENTER_PASS").mock(
        return_value=httpx.Response(404)
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    assert await client.get_project_variable(41, "VCENTER_PASS") is None


@pytest.mark.asyncio
@respx.mock
async def test_get_group_variable_returns_value() -> None:
    respx.get("https://gitlab.example.com/api/v4/groups/77/variables/VCENTER_PASS").mock(
        return_value=httpx.Response(200, json={"key": "VCENTER_PASS", "value": "secret"})
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.get_group_variable(77, "VCENTER_PASS")

    assert result == {"key": "VCENTER_PASS", "value": "secret"}


@pytest.mark.asyncio
@respx.mock
async def test_list_pipelines_returns_recent_pipelines() -> None:
    respx.get("https://gitlab.example.com/api/v4/projects/41/pipelines").mock(
        return_value=httpx.Response(200, json=[{"id": 128, "status": "failed"}])
    )
    client = GitLabClient("https://gitlab.example.com", "token")

    result = await client.list_pipelines(41, per_page=1)

    assert result == [{"id": 128, "status": "failed"}]
