from pathlib import Path


def test_start_script_runs_migrations_before_uvicorn() -> None:
    script = Path("scripts/start.sh").read_text(encoding="utf-8")

    assert "uv run alembic upgrade head" in script
    assert script.index("uv run alembic upgrade head") < script.index("uv run uvicorn")
    assert "exec uv run uvicorn app.main:app" in script


def test_dev_script_uses_reload_after_migrations() -> None:
    script = Path("scripts/dev.sh").read_text(encoding="utf-8")

    assert "uv run alembic upgrade head" in script
    assert "--reload" in script
