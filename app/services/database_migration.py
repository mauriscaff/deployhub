from uuid import UUID

from app.schemas.app import (
    DatabaseMigrationPlanConfig,
    DatabaseMigrationPlanRead,
)


def build_database_migration_plan(
    app_id: UUID,
    config: DatabaseMigrationPlanConfig,
) -> DatabaseMigrationPlanRead:
    if not config.enabled:
        return DatabaseMigrationPlanRead(
            app_id=app_id,
            enabled=False,
            engine=config.engine,
            mode=config.mode,
            downtime_allowed=config.downtime_allowed,
            summary="Migração de banco não habilitada para esta aplicação.",
            phases=[],
            commands=[],
            validations=[],
            rollback=[],
            warnings=[],
            source=config.source,
            target=config.target,
        )

    commands = _commands_for(config)
    phases = [
        "Inventariar versão, extensões, usuários, schemas, jobs e dependências externas.",
        "Criar banco destino e cadastrar credenciais em Secret fora do GitOps.",
        "Executar backup/exportação consistente da origem.",
        "Restaurar/importar no destino.",
        "Rodar validações de contagem, permissões e smoke tests da aplicação.",
        "Abrir janela de parada, bloquear escrita na origem, aplicar delta final e virar a aplicação.",
        "Monitorar logs, conexões, latência e erros antes de encerrar a janela.",
    ]
    validations = [
        "Comparar quantidade de tabelas/coleções entre origem e destino.",
        "Validar contagens das tabelas críticas ou checksums quando disponíveis.",
        "Validar usuários/roles, grants e extensões/plug-ins exigidos pela aplicação.",
        "Executar healthcheck e fluxos de escrita/leitura da aplicação no destino.",
        "Confirmar que secrets da aplicação apontam somente para o banco destino após o corte.",
    ]
    rollback = [
        "Manter banco origem intacto até aceite operacional.",
        "Se o corte falhar, recolocar a aplicação apontando para o banco origem.",
        "Bloquear escrita no destino antes de voltar para evitar divergência de dados.",
        "Registrar o delta gerado durante a tentativa para análise posterior.",
    ]
    warnings = _warnings_for(config)

    return DatabaseMigrationPlanRead(
        app_id=app_id,
        enabled=True,
        engine=config.engine,
        mode=config.mode,
        downtime_allowed=config.downtime_allowed,
        summary=(
            f"Plano {config.mode} para {config.engine}; "
            + ("janela de parada permitida." if config.downtime_allowed else "requer delta/replicação.")
        ),
        phases=phases,
        commands=commands,
        validations=validations,
        rollback=rollback,
        warnings=warnings,
        source=config.source,
        target=config.target,
    )


def _commands_for(config: DatabaseMigrationPlanConfig) -> list[str]:
    src = _source_placeholder(config)
    dst = _target_placeholder(config)
    if config.engine == "postgresql":
        return [
            f"pg_dump --format=custom --no-owner --file=backup.dump {src}",
            f"createdb {dst}",
            f"pg_restore --clean --if-exists --no-owner --dbname={dst} backup.dump",
            f"psql {dst} -c 'select now();'",
        ]
    if config.engine in {"mysql", "mariadb"}:
        return [
            f"mysqldump --single-transaction --routines --triggers --events {src} > backup.sql",
            f"mysql {dst} < backup.sql",
            f"mysql {dst} -e 'select now();'",
        ]
    if config.engine == "sqlserver":
        return [
            "BACKUP DATABASE [source_db] TO DISK = N'/backup/source_db.bak' WITH COPY_ONLY, COMPRESSION;",
            "RESTORE DATABASE [target_db] FROM DISK = N'/backup/source_db.bak' WITH MOVE ...;",
            "sqlcmd -Q \"SELECT GETDATE()\"",
        ]
    if config.engine == "oracle":
        return [
            "expdp system/<secret> schemas=<schema> directory=DATA_PUMP_DIR dumpfile=app.dmp logfile=exp.log",
            "impdp system/<secret> schemas=<schema> directory=DATA_PUMP_DIR dumpfile=app.dmp logfile=imp.log",
            "sqlplus <target> @validate.sql",
        ]
    if config.engine == "mongodb":
        return [
            f"mongodump --uri='{src}' --archive=backup.archive --gzip",
            f"mongorestore --uri='{dst}' --archive=backup.archive --gzip --drop",
            f"mongosh '{dst}' --eval 'db.runCommand({{ ping: 1 }})'",
        ]
    if config.engine == "redis":
        return [
            "redis-cli --rdb dump.rdb",
            "Copiar dump.rdb para o destino e reiniciar Redis de forma controlada.",
            "redis-cli -h <target> ping",
        ]
    return [
        "Executar exportação consistente usando ferramenta nativa do fornecedor.",
        "Restaurar no destino usando ferramenta nativa do fornecedor.",
        "Executar validação funcional e contagem/checksum dos dados críticos.",
    ]


def _warnings_for(config: DatabaseMigrationPlanConfig) -> list[str]:
    warnings: list[str] = []
    if config.mode in {"replication", "cdc"} and config.downtime_allowed:
        warnings.append("Com parada permitida, dump/restore costuma ser mais simples que CDC.")
    if not config.source.secret_ref and not config.source.connection_url_secret_key:
        warnings.append("Credencial da origem ainda não foi referenciada por Secret.")
    if not config.target.secret_ref and not config.target.connection_url_secret_key:
        warnings.append("Credencial do destino ainda não foi referenciada por Secret.")
    if config.engine == "generic":
        warnings.append("Engine genérica exige comandos manuais do fornecedor antes do corte.")
    return warnings


def _source_placeholder(config: DatabaseMigrationPlanConfig) -> str:
    return config.source.connection_url_secret_key or config.source.database or "<source-connection>"


def _target_placeholder(config: DatabaseMigrationPlanConfig) -> str:
    return config.target.connection_url_secret_key or config.target.database or "<target-connection>"
