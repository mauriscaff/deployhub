from pathlib import Path


def test_alembic_env_uses_async_engine_for_asyncpg_url() -> None:
    content = Path("alembic/env.py").read_text(encoding="utf-8")

    assert "async_engine_from_config" in content
    assert "connection.run_sync(do_run_migrations)" in content
