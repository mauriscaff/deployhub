from dataclasses import dataclass

from app.services.gitlab_client import GitLabClient

DETECTION_RULES: tuple[dict[str, object], ...] = (
    {
        "type": "next",
        "framework": "next",
        "files": ("next.config.js", "next.config.mjs"),
        "suggested_profile": "frontend",
        "suggested_command": "next start",
    },
    {
        "type": "node",
        "framework": "node",
        "files": ("package.json",),
        "suggested_profile": "web-api",
        "suggested_command": "npm start",
    },
    {
        "type": "django",
        "framework": "django",
        "files": ("manage.py",),
        "suggested_profile": "web-api",
        "suggested_command": "gunicorn wsgi:application",
    },
    {
        "type": "fastapi",
        "framework": "fastapi",
        "files": ("main.py",),
        "content_any": ("FastAPI(", "from fastapi import"),
        "suggested_profile": "web-api",
        "suggested_command": "uvicorn main:app",
    },
    {
        "type": "flask",
        "framework": "flask",
        "files": ("app.py", "wsgi.py", "dashboard_api.py"),
        "content_any": ("Flask(", "from flask import"),
        "suggested_profile": "web-api",
        "suggested_command": "gunicorn app:app",
    },
    {
        "type": "static",
        "framework": "static",
        "files": ("index.html",),
        "suggested_profile": "frontend",
        "suggested_command": "nginx",
    },
    {
        "type": "go",
        "framework": "go",
        "files": ("go.mod", "main.go"),
        "suggested_profile": "web-api",
        "suggested_command": "./app",
    },
)


@dataclass(frozen=True)
class AppDetection:
    app_type: str | None
    framework: str | None
    suggested_profile: str | None
    suggested_command: str | None
    matched_files: list[str]


async def detect_app_type(
    gitlab: GitLabClient,
    project_id: int | str,
    branch: str,
) -> AppDetection:
    for rule in DETECTION_RULES:
        matched_files: list[str] = []
        content_any = tuple(str(item) for item in rule.get("content_any", ()))
        for file_path in rule["files"]:  # type: ignore[index]
            file_data = await gitlab.get_repository_file(project_id, str(file_path), ref=branch)
            if not file_data:
                continue
            if content_any:
                text = _decode_gitlab_file(file_data)
                if text and not any(marker in text for marker in content_any):
                    continue
            matched_files.append(str(file_path))
        if matched_files:
            return AppDetection(
                app_type=str(rule["type"]),
                framework=str(rule["framework"]),
                suggested_profile=str(rule["suggested_profile"]),
                suggested_command=str(rule["suggested_command"]),
                matched_files=matched_files,
            )
    return AppDetection(None, None, None, None, [])


def _decode_gitlab_file(file_data: object) -> str | None:
    import base64

    if isinstance(file_data, dict):
        content = file_data.get("content")
        if isinstance(content, str):
            try:
                return base64.b64decode(content).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None
    if isinstance(file_data, str):
        return file_data
    if isinstance(file_data, bytes):
        return file_data.decode("utf-8", errors="ignore")
    return None
