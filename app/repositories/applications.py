from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Application, DeploymentEvent, Environment
from app.schemas.app import ApplicationCreate, ApplicationUpdate, DeployContract


class ApplicationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _list_statement(
        self,
        q: str | None = None,
        status: str | None = None,
        sid: str | None = None,
        created_by: str | None = None,
    ):
        statement = select(Application)
        if q:
            search = f"%{q.strip()}%"
            statement = statement.where(
                or_(
                    Application.name.ilike(search),
                    Application.sid.ilike(search),
                    Application.source_git_url.ilike(search),
                )
            )
        if status:
            statement = statement.where(Application.status == status)
        if sid:
            statement = statement.where(Application.sid == sid)
        if created_by:
            statement = statement.where(Application.created_by == created_by)
        return statement

    async def list(
        self,
        q: str | None = None,
        status: str | None = None,
        sid: str | None = None,
        created_by: str | None = None,
    ) -> list[Application]:
        statement = self._list_statement(q, status, sid, created_by).order_by(
            Application.created_at.desc()
        )

        result = await self.session.scalars(statement)
        return list(result.all())

    async def list_page(
        self,
        page: int,
        page_size: int,
        q: str | None = None,
        status: str | None = None,
        sid: str | None = None,
        created_by: str | None = None,
    ) -> tuple[list[Application], int]:
        statement = self._list_statement(q, status, sid, created_by)
        total_result = await self.session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        items_result = await self.session.scalars(
            statement.order_by(Application.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items_result.all()), int(total_result or 0)

    async def summary(self) -> dict[str, int]:
        result = await self.session.execute(
            select(Application.status, func.count()).group_by(Application.status)
        )
        return {status: int(count) for status, count in result.all()}

    async def get_by_name(self, name: str) -> Application | None:
        result = await self.session.scalars(select(Application).where(Application.name == name))
        return result.first()

    async def get_by_id(self, app_id: UUID) -> Application | None:
        return await self.session.get(Application, app_id)

    async def get_with_environments(self, app_id: UUID) -> Application | None:
        result = await self.session.scalars(
            select(Application)
            .options(selectinload(Application.environments))
            .where(Application.id == app_id)
        )
        return result.first()

    def _events_statement(
        self,
        app_id: UUID | None = None,
        environment: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
    ):
        statement = select(DeploymentEvent)
        if app_id:
            statement = statement.where(DeploymentEvent.app_id == app_id)
        if environment:
            statement = statement.where(DeploymentEvent.environment == environment)
        if event_type:
            statement = statement.where(DeploymentEvent.event_type == event_type)
        if status:
            statement = statement.where(DeploymentEvent.status == status)
        return statement

    async def list_events(
        self,
        app_id: UUID,
        environment: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
    ) -> list[DeploymentEvent]:
        statement = self._events_statement(app_id, environment, event_type, status).order_by(
            DeploymentEvent.timestamp.desc(), DeploymentEvent.id.desc()
        )
        result = await self.session.scalars(statement)
        return list(result.all())

    async def list_events_page(
        self,
        app_id: UUID,
        page: int,
        page_size: int,
        environment: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
    ) -> tuple[list[DeploymentEvent], int]:
        statement = self._events_statement(app_id, environment, event_type, status)
        total_result = await self.session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        items_result = await self.session.scalars(
            statement.order_by(DeploymentEvent.timestamp.desc(), DeploymentEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items_result.all()), int(total_result or 0)

    async def list_all_events_page(
        self,
        page: int,
        page_size: int,
        app_id: UUID | None = None,
        environment: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
    ) -> tuple[list[DeploymentEvent], int]:
        statement = self._events_statement(app_id, environment, event_type, status)
        total_result = await self.session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        items_result = await self.session.scalars(
            statement.order_by(DeploymentEvent.timestamp.desc(), DeploymentEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items_result.all()), int(total_result or 0)

    async def get_environment(self, app_id: UUID, name: str) -> Environment | None:
        result = await self.session.scalars(
            select(Environment).where(Environment.app_id == app_id, Environment.name == name)
        )
        return result.first()

    async def delete(self, app: Application) -> None:
        await self.session.execute(delete(DeploymentEvent).where(DeploymentEvent.app_id == app.id))
        await self.session.execute(delete(Environment).where(Environment.app_id == app.id))
        await self.session.delete(app)
        await self.session.commit()

    async def create(self, payload: ApplicationCreate) -> Application:
        app = Application(
            name=payload.name,
            sid=payload.sid,
            source_git_url=str(payload.source_git_url),
            source_branch=payload.source_branch,
            language=payload.language,
            framework=payload.framework,
            detected_port=payload.detected_port,
            image_repository=payload.image_repository,
            kubeforge_session_id=payload.kubeforge_session_id,
            deploy_contract=(
                payload.deploy_contract.model_dump_json(exclude_none=True)
                if payload.deploy_contract
                else None
            ),
            status="pending_review",
            created_by=payload.created_by,
        )
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def update(self, app: Application, payload: ApplicationUpdate) -> Application:
        values = payload.model_dump(exclude_unset=True)
        if "source_git_url" in values and values["source_git_url"] is not None:
            values["source_git_url"] = str(values["source_git_url"])
        if "deploy_contract" in values:
            contract = values["deploy_contract"]
            values["deploy_contract"] = (
                DeployContract.model_validate(contract).model_dump_json(exclude_none=True)
                if contract
                else None
            )

        for field, value in values.items():
            setattr(app, field, value)

        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def set_deploy_contract(
        self,
        app: Application,
        contract: DeployContract | None,
    ) -> Application:
        app.deploy_contract = contract.model_dump_json(exclude_none=True) if contract else None
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_deploying(self, app: Application) -> Application:
        app.status = "deploying"
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def set_source_gitlab_project_id(
        self, app: Application, source_gitlab_project_id: str
    ) -> Application:
        app.source_gitlab_project_id = source_gitlab_project_id
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def set_kubeforge_session_id(
        self, app: Application, kubeforge_session_id: str
    ) -> Application:
        app.kubeforge_session_id = kubeforge_session_id
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def set_detected_port(self, app: Application, detected_port: int) -> Application:
        app.detected_port = detected_port
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def set_status(self, app: Application, status: str) -> Application:
        app.status = status
        self.session.add(app)
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_deployed(
        self,
        app: Application,
        gitops_repo_url: str,
        gitlab_project_id: str,
        image_repository: str,
        environments: list[dict[str, object]],
        ingress_host: str | None,
        git_commit_sha: str | None,
        source_gitlab_project_id: str | None = None,
        dev_image_tag: str = "dev",
    ) -> Application:
        app.status = "deployed"
        app.gitops_repo_url = gitops_repo_url
        app.gitlab_project_id = gitlab_project_id
        app.image_repository = image_repository
        if source_gitlab_project_id is not None:
            app.source_gitlab_project_id = source_gitlab_project_id

        existing_environments = {
            environment.name: environment
            for environment in (
                await self.session.scalars(select(Environment).where(Environment.app_id == app.id))
            ).all()
        }
        environment_models = []
        for environment_payload in environments:
            name = str(environment_payload["name"])
            environment = existing_environments.get(name)
            if environment is None:
                environment = Environment(app_id=app.id, name=name, namespace="")
                environment_models.append(environment)

            environment.namespace = str(environment_payload["namespace"])
            environment.argocd_app_name = str(environment_payload["argocd_app_name"])
            environment.auto_sync = bool(environment_payload["auto_sync"])
            environment.current_image_tag = dev_image_tag if name == "dev" else None
            environment.ingress_host = ingress_host if name == "dev" else None

        event = DeploymentEvent(
            app_id=app.id,
            environment="dev",
            event_type="deploy",
            image_tag=dev_image_tag,
            triggered_by=app.created_by,
            status="success",
            git_commit_sha=git_commit_sha,
        )
        self.session.add_all([app, *environment_models, event])
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_materialized(
        self,
        app: Application,
        gitops_repo_url: str,
        gitlab_project_id: str,
        image_repository: str,
        environments: list[dict[str, object]],
        ingress_host: str | None,
        git_commit_sha: str | None,
        source_gitlab_project_id: str | None = None,
        dev_image_tag: str = "dev",
    ) -> Application:
        app.status = "materialized"
        app.gitops_repo_url = gitops_repo_url
        app.gitlab_project_id = gitlab_project_id
        app.image_repository = image_repository
        if source_gitlab_project_id is not None:
            app.source_gitlab_project_id = source_gitlab_project_id

        existing_environments = {
            environment.name: environment
            for environment in (
                await self.session.scalars(select(Environment).where(Environment.app_id == app.id))
            ).all()
        }
        environment_models = []
        for environment_payload in environments:
            name = str(environment_payload["name"])
            environment = existing_environments.get(name)
            if environment is None:
                environment = Environment(app_id=app.id, name=name, namespace="")
                environment_models.append(environment)

            environment.namespace = str(environment_payload["namespace"])
            environment.argocd_app_name = str(environment_payload["argocd_app_name"])
            environment.auto_sync = bool(environment_payload["auto_sync"])
            environment.current_image_tag = dev_image_tag if name == "dev" else None
            environment.ingress_host = ingress_host if name == "dev" else None

        event = DeploymentEvent(
            app_id=app.id,
            environment="dev",
            event_type="materialize",
            image_tag=None,
            triggered_by=app.created_by,
            status="success",
            git_commit_sha=git_commit_sha,
        )
        self.session.add_all([app, *environment_models, event])
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_promoted(
        self,
        app: Application,
        environment_name: str,
        image_tag: str,
        git_commit_sha: str | None,
        triggered_by: str | None = None,
    ) -> Application:
        environment = await self.get_environment(app.id, environment_name)
        if environment is None:
            raise ValueError(f"Environment '{environment_name}' does not exist.")

        environment.current_image_tag = image_tag
        event = DeploymentEvent(
            app_id=app.id,
            environment=environment_name,
            event_type="promote",
            image_tag=image_tag,
            triggered_by=triggered_by or app.created_by,
            status="success",
            git_commit_sha=git_commit_sha,
        )
        self.session.add_all([environment, event])
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_rolled_back(
        self,
        app: Application,
        environment_name: str,
        image_tag: str,
        git_commit_sha: str | None,
        triggered_by: str | None = None,
    ) -> Application:
        environment = await self.get_environment(app.id, environment_name)
        if environment is None:
            raise ValueError(f"Environment '{environment_name}' does not exist.")

        environment.current_image_tag = image_tag
        event = DeploymentEvent(
            app_id=app.id,
            environment=environment_name,
            event_type="rollback",
            image_tag=image_tag,
            triggered_by=triggered_by or app.created_by,
            status="success",
            git_commit_sha=git_commit_sha,
        )
        self.session.add_all([environment, event])
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def mark_failed(
        self,
        app: Application,
        error_message: str,
        *,
        status: str = "failed",
    ) -> Application:
        app.status = status
        event = DeploymentEvent(
            app_id=app.id,
            environment="dev",
            event_type="deploy",
            triggered_by=app.created_by,
            status="failed",
            error_message=error_message,
        )
        self.session.add_all([app, event])
        await self.session.commit()
        await self.session.refresh(app)
        return app

    async def record_event(
        self,
        app: Application,
        environment_name: str,
        event_type: str,
        status: str,
        image_tag: str | None = None,
        error_message: str | None = None,
        git_commit_sha: str | None = None,
        triggered_by: str | None = None,
    ) -> DeploymentEvent:
        event = DeploymentEvent(
            app_id=app.id,
            environment=environment_name,
            event_type=event_type,
            image_tag=image_tag,
            triggered_by=triggered_by or app.created_by,
            status=status,
            error_message=error_message,
            git_commit_sha=git_commit_sha,
        )
        self.session.add(event)
        await self.session.commit()
        await self.session.refresh(event)
        return event
