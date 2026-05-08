import base64

import pytest

from app.services.app_detection import detect_app_type


class DetectionGitLab:
    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    async def get_repository_file(
        self,
        project_id: int | str,
        file_path: str,
        ref: str,
    ) -> dict | None:
        content = self.files.get(file_path)
        if content is None:
            return None
        return {"content": base64.b64encode(content.encode("utf-8")).decode("ascii")}


@pytest.mark.asyncio
async def test_detect_app_type_detects_fastapi() -> None:
    detection = await detect_app_type(
        DetectionGitLab({"main.py": "from fastapi import FastAPI\napp = FastAPI()\n"}),  # type: ignore[arg-type]
        1,
        "main",
    )

    assert detection.framework == "fastapi"
    assert detection.suggested_profile == "web-api"
