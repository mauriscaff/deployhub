from hashlib import sha256
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.credentials import get_credential_repository
from app.repositories.credentials import CredentialRepository
from app.schemas.app import AnalyzeRequest, AnalyzeResponse
from app.services.app_detection import detect_app_type
from app.services.artifacts import find_environment_variable_refs
from app.services.gitlab_client import GitLabClient
from app.services.kubeforge_client import KubeForgeClient, KubeForgeError

router = APIRouter()


def get_kubeforge_client(request: Request) -> KubeForgeClient:
    return KubeForgeClient(str(request.app.state.settings.kubeforge_url))


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repository(
    request: Request,
    payload: AnalyzeRequest,
    kubeforge: Annotated[KubeForgeClient, Depends(get_kubeforge_client)],
    credentials: Annotated[CredentialRepository, Depends(get_credential_repository)],
) -> AnalyzeResponse:
    try:
        analysis = await kubeforge.analyze_git(str(payload.git_url), payload.branch)
    except KubeForgeError as exc:
        if request.app.state.settings.env == "development":
            return AnalyzeResponse.model_validate(
                await _dev_fallback_analysis(payload, credentials)
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"KubeForge analysis failed: {exc}",
        ) from exc
    return AnalyzeResponse.model_validate(analysis)


async def _dev_fallback_analysis(
    payload: AnalyzeRequest,
    credentials: CredentialRepository,
) -> dict:
    git_url = str(payload.git_url)
    repo_name = _repo_name(git_url)
    normalized = repo_name.lower()
    framework = "unknown"
    language = None
    port = 8000
    env_vars: list[str] = []
    matched_files: list[str] = []
    suggested_profile = None
    suggested_command = None

    gitlab_credential = await credentials.resolve("gitlab")
    if gitlab_credential is not None:
        client = GitLabClient(
            gitlab_credential.base_url,
            gitlab_credential.secrets["token"],
            verify_ssl=gitlab_credential.config.get("verify_ssl", True),
        )
        try:
            project = await client.find_project_by_path(_project_path(git_url))
            if project is not None:
                project_id = project["id"]
                detection = await detect_app_type(client, project_id, payload.branch)
                framework = detection.framework or framework
                matched_files = detection.matched_files
                suggested_profile = detection.suggested_profile
                suggested_command = detection.suggested_command
                language = _language_for_framework(framework) or language
                source_refs, detected_port = await _source_runtime_hints(
                    client,
                    project_id,
                    payload.branch,
                )
                env_vars = sorted(source_refs)
                port = detected_port or port
        except Exception:
            pass

    if any(token in normalized for token in ("next", "react", "frontend", "web")):
        framework = "next" if "next" in normalized else "node"
        language = "javascript"
        port = 3000
    elif any(token in normalized for token in ("flask", "dashboard")):
        framework = "flask"
        language = "python"
        port = 5000
    elif "django" in normalized:
        framework = "django"
        language = "python"
    elif any(token in normalized for token in ("fastapi", "api", "backend")):
        framework = "fastapi"
        language = "python"
    elif "go" in normalized:
        framework = "go"
        language = "go"

    digest = sha256(f"{git_url}:{payload.branch}".encode()).hexdigest()[:12]
    return {
        "session_id": f"dev-fallback-{digest}",
        "language": language,
        "framework": framework,
        "port": port,
        "env_vars": env_vars,
        "matched_files": matched_files,
        "suggested_profile": suggested_profile,
        "suggested_command": suggested_command,
    }


def _repo_name(git_url: str) -> str:
    path = urlparse(git_url).path.rstrip("/")
    name = path.rsplit("/", 1)[-1] if path else git_url
    return name.removesuffix(".git")


def _project_path(git_url: str) -> str:
    path = urlparse(git_url).path.strip("/")
    return path.removesuffix(".git")


def _language_for_framework(framework: str | None) -> str | None:
    if framework in {"flask", "django", "fastapi"}:
        return "python"
    if framework in {"next", "node"}:
        return "javascript"
    if framework == "go":
        return "go"
    return None


async def _source_runtime_hints(
    gitlab: GitLabClient,
    project_id: int | str,
    branch: str,
) -> tuple[set[str], int | None]:
    refs: set[str] = set()
    port: int | None = None
    tree = await gitlab.list_repository_tree(project_id, ref=branch, recursive=True, per_page=200)
    for item in tree:
        if item.get("type") != "blob":
            continue
        path = str(item.get("path") or "")
        if not _should_scan(path):
            continue
        file_text = await gitlab.get_repository_file_text(project_id, path, branch)
        if not file_text:
            continue
        refs.update(find_environment_variable_refs({path: file_text.encode("utf-8")}))
        port = port or _extract_port(file_text)
    return refs, port


def _should_scan(path: str) -> bool:
    normalized = path.replace("\\", "/").lower()
    if any(part in normalized.split("/") for part in ("__pycache__", "node_modules")):
        return False
    return normalized.endswith(
        (".env", ".example", ".json", ".yaml", ".yml", ".py", ".toml", ".ini", ".cfg")
    )


def _extract_port(text: str) -> int | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("DASHBOARD_PORT="):
            value = stripped.split("=", 1)[1].strip().strip('"').strip("'")
            if value.isdigit():
                return int(value)
    return None
