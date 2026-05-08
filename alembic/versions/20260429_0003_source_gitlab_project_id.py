"""source gitlab project id

Revision ID: 20260429_0003
Revises: 20260429_0002
Create Date: 2026-04-29
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260429_0003"
down_revision: str | None = "20260429_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "applications",
        sa.Column("source_gitlab_project_id", sa.String(length=120), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("applications", "source_gitlab_project_id")
