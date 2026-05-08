"""deploy contract

Revision ID: 20260429_0004
Revises: 20260429_0003
Create Date: 2026-04-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260429_0004"
down_revision: str | None = "20260429_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE applications ADD COLUMN IF NOT EXISTS deploy_contract TEXT")


def downgrade() -> None:
    op.drop_column("applications", "deploy_contract")
