.PHONY: install run test lint migrate db-setup compose-up compose-down compose-logs

install:
	uv sync

run:
	uv run alembic upgrade head
	uv run uvicorn app.main:app --reload

test:
	uv run pytest -q

lint:
	uv run ruff check .

migrate:
	uv run alembic upgrade head

db-setup: migrate

compose-up:
	docker compose up --build

compose-down:
	docker compose down

compose-logs:
	docker compose logs -f dh-portal
