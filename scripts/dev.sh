#!/usr/bin/env sh
set -eu

uv run alembic upgrade head
exec uv run uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --reload
