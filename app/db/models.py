from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    sid: Mapped[str] = mapped_column(String(120), nullable=False)
    source_git_url: Mapped[str] = mapped_column(String(500), nullable=False)
    source_branch: Mapped[str] = mapped_column(String(120), default="main")

    language: Mapped[str | None] = mapped_column(String(80))
    framework: Mapped[str | None] = mapped_column(String(120))
    detected_port: Mapped[int | None] = mapped_column(Integer)

    image_repository: Mapped[str | None] = mapped_column(String(500))
    gitops_repo_url: Mapped[str | None] = mapped_column(String(500))
    gitlab_project_id: Mapped[str | None] = mapped_column(String(120))
    source_gitlab_project_id: Mapped[str | None] = mapped_column(String(120))
    kubeforge_session_id: Mapped[str | None] = mapped_column(String(120))
    deploy_contract: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="pending_review")
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        onupdate=func.now(),
    )

    environments: Mapped[list["Environment"]] = relationship(back_populates="app")
    events: Mapped[list["DeploymentEvent"]] = relationship(back_populates="app")


class Environment(Base):
    __tablename__ = "environments"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    app_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    namespace: Mapped[str] = mapped_column(String(120), nullable=False)
    current_image_tag: Mapped[str | None] = mapped_column(String(160))
    argocd_app_name: Mapped[str | None] = mapped_column(String(160))
    auto_sync: Mapped[bool] = mapped_column(Boolean, default=False)
    ingress_host: Mapped[str | None] = mapped_column(String(255))

    app: Mapped[Application] = relationship(back_populates="environments")


class DeploymentEvent(Base):
    __tablename__ = "deployment_events"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    app_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    image_tag: Mapped[str | None] = mapped_column(String(160))
    triggered_by: Mapped[str | None] = mapped_column(String(120))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    git_commit_sha: Mapped[str | None] = mapped_column(String(80))

    app: Mapped[Application] = relationship(back_populates="events")


class ExternalCredential(Base):
    __tablename__ = "external_credentials"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    service: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500))
    config: Mapped[str | None] = mapped_column(Text)
    secrets: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        onupdate=func.now(),
    )
