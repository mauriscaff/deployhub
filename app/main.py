from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette import status
from sqlalchemy import text

from app.api import router
from app.config import get_settings
from app.db.base import Base, engine

WEB_DIR = Path(__file__).parent / "web"
ASSETS_DIR = WEB_DIR / "assets"


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="DeployHub Portal", version="0.1.0")
    app.state.settings = settings
    app.include_router(router)
    if ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
    else:
        app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")

    @app.on_event("startup")
    async def ensure_schema() -> None:
        if not str(settings.database_url).startswith("sqlite"):
            return
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            try:
                await conn.execute(text("ALTER TABLE applications ADD COLUMN deploy_contract TEXT"))
            except Exception:
                pass

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index() -> str:
        return (WEB_DIR / "index.html").read_text(encoding="utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/{full_path:path}", response_class=HTMLResponse, include_in_schema=False)
    async def spa_fallback(full_path: str) -> str:
        if full_path.startswith(("api/", "health")):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        return (WEB_DIR / "index.html").read_text(encoding="utf-8")

    return app


app = create_app()
