"""initial schema

Revision ID: 20260429_0001
Revises:
Create Date: 2026-04-29
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260429_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("sid", sa.String(length=120), nullable=False),
        sa.Column("source_git_url", sa.String(length=500), nullable=False),
        sa.Column("source_branch", sa.String(length=120), nullable=False),
        sa.Column("language", sa.String(length=80), nullable=True),
        sa.Column("framework", sa.String(length=120), nullable=True),
        sa.Column("detected_port", sa.Integer(), nullable=True),
        sa.Column("image_repository", sa.String(length=500), nullable=True),
        sa.Column("gitops_repo_url", sa.String(length=500), nullable=True),
        sa.Column("gitlab_project_id", sa.String(length=120), nullable=True),
        sa.Column("kubeforge_session_id", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "environments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("app_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=20), nullable=False),
        sa.Column("namespace", sa.String(length=120), nullable=False),
        sa.Column("current_image_tag", sa.String(length=160), nullable=True),
        sa.Column("argocd_app_name", sa.String(length=160), nullable=True),
        sa.Column("auto_sync", sa.Boolean(), nullable=False),
        sa.Column("ingress_host", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["app_id"], ["applications.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "deployment_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("app_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("image_tag", sa.String(length=160), nullable=True),
        sa.Column("triggered_by", sa.String(length=120), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("git_commit_sha", sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(["app_id"], ["applications.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

def downgrade() -> None:
    op.drop_table("deployment_events")
    op.drop_table("environments")
    op.drop_table("applications")
