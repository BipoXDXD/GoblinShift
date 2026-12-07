"""Ambiente do Alembic: a URL vem das mesmas configurações da aplicação.

Cada revisão pendente roda na sua transação (`transaction_per_migration`), com `lock_timeout`
curto e `statement_timeout` finito (ADR 057). Uma migration que não consegue o lock desiste em
segundos, sem enfileirar a API atrás dela, e é repetida algumas vezes com espera sorteada; as
anteriores a ela ficam aplicadas. Esgotadas as tentativas, o comando falha e a API nova não
sobe. `-x lock_timeout_ms=<ms>` troca o `lock_timeout` de uma execução.

O `migrate` de uma imagem anterior encontra o banco numa revisão que ela não conhece depois de
um rollback do app. Pela política expand/contract (docs/GoblinShiftPlan.md, 3.8) essa imagem
tolera o schema mais novo, então o `upgrade` para o head avisa e termina com sucesso, sem
migrar. Em produção o único destino aceito é o head: descer o schema é restauração de backup.

Os downgrades que apagariam linhas abortam numa guarda SQL sem `GS_ALLOW_LOSSY_DOWNGRADE=1`. No
modo offline (`--sql`) a licença vale na hora de gerar o script: gerado com ela, o script sai
sem a guarda. Aplique o script com `psql -v ON_ERROR_STOP=1`: cada revisão vem na sua transação
(`transaction_per_migration`), e sem essa opção o psql desfaz só a revisão que abortou e segue
para as seguintes.
"""

import logging
from collections.abc import Sequence
from logging.config import fileConfig

from alembic import command, context
from alembic.script import ScriptDirectory
from alembic.script.revision import _relative_destination
from alembic.util import CommandError
from sqlalchemy import Connection, Engine

# As tabelas de cada módulo se registram no MetaData comum ao serem importadas.
import goblinshift.capacity.tables
import goblinshift.files.tables
import goblinshift.identity.tables
import goblinshift.presets.tables
import goblinshift.runs.tables
import goblinshift.webhooks.tables  # noqa: F401
from goblinshift.platform.db import MIGRATE_POOL, make_engine, metadata
from goblinshift.platform.migration_locks import (
    MIGRATION_LOCK_TIMEOUT_MS,
    RelativeMigrationPlan,
    run_with_lock_retries,
    session_settings,
)
from goblinshift.platform.schema import read_db_heads
from goblinshift.platform.settings import Settings

config = context.config
cli_command = getattr(config.cmd_opts, "cmd", (None,))[0]
if config.config_file_name is not None:
    # Sem desligar os loggers já criados: no mesmo processo (testes, CLI), o padrão do
    # fileConfig silenciaria para sempre os logs da aplicação importados antes da migração.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = metadata
log = logging.getLogger("alembic.env")


def run_migrations_offline() -> None:
    settings = Settings()
    script = ScriptDirectory.from_config(config)
    _check_production_destination(settings, _destination(script), frozenset(script.get_heads()))
    lock_timeout_ms = _lock_timeout_ms()
    context.configure(
        url=settings.database_url.render_as_string(hide_password=False),
        target_metadata=target_metadata,
        literal_binds=True,
        transaction_per_migration=True,
    )
    # O script gerado leva os mesmos limites de sessão que o migrate aplica ao conectar.
    for statement in session_settings(lock_timeout_ms):
        context.execute(statement)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    settings = Settings()
    script = ScriptDirectory.from_config(config)
    image_heads = frozenset(script.get_heads())
    destination = _destination(script)
    goes_to_head = destination == image_heads
    _check_production_destination(settings, destination, image_heads)
    lock_timeout_ms = _lock_timeout_ms()
    relative_plan = (
        RelativeMigrationPlan()
        if any(_relative_destination.match(target) for target in destination or ())
        else None
    )
    engine = make_engine(settings, pool=MIGRATE_POOL)
    try:
        if goes_to_head:
            with engine.connect() as connection:
                if _db_is_ahead_of_image(connection, script, image_heads):
                    return
        run_with_lock_retries(lambda: _migrate(engine, lock_timeout_ms, relative_plan))
    finally:
        engine.dispose()


def _migrate(
    engine: Engine, lock_timeout_ms: int, relative_plan: RelativeMigrationPlan | None
) -> None:
    """Uma rodada do comando numa conexão nova, cada migration na sua transação."""
    with engine.connect() as connection:
        for statement in session_settings(lock_timeout_ms):
            connection.exec_driver_sql(statement)
        # O commit preserva os SETs de sessão entre revisões e deixa o Alembic abrir a transação.
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
            on_version_apply=relative_plan.record_heads if relative_plan is not None else None,
        )
        if relative_plan is not None:
            relative_plan.install(context.get_context())
        with context.begin_transaction():
            context.run_migrations()


def _lock_timeout_ms() -> int:
    raw = context.get_x_argument(as_dictionary=True).get("lock_timeout_ms")
    if raw is None:
        return MIGRATION_LOCK_TIMEOUT_MS
    try:
        lock_timeout_ms = int(raw)
    except ValueError:
        raise CommandError(f"-x lock_timeout_ms precisa ser inteiro, veio {raw!r}") from None
    if lock_timeout_ms <= 0:
        # 0 desliga o limite no PostgreSQL: a migration voltaria a esperar o lock para sempre.
        raise CommandError(f"-x lock_timeout_ms precisa ser positivo, veio {lock_timeout_ms}")
    return lock_timeout_ms


def _check_production_destination(
    settings: Settings, destination: frozenset[str] | None, image_heads: frozenset[str]
) -> None:
    if settings.environment != "production":
        return
    if cli_command is command.downgrade or (destination is not None and destination != image_heads):
        raise CommandError(
            "em produção o migrate só sobe para o head; descer o schema é restaurar o backup"
        )


def _destination(script: ScriptDirectory) -> frozenset[str] | None:
    """Resolve todos os destinos do comando, reservando None para inspeções sem destino."""
    elements: Sequence[str | None]
    options = config.cmd_opts
    if options is not None and cli_command in (command.upgrade, command.downgrade, command.stamp):
        # get_revision_argument perde qualificadores de ramo e pode descartar destinos do stamp.
        targets: Sequence[str] = (
            options.revisions if cli_command is command.stamp else (options.revision,)
        )
        elements = (
            [target.rsplit(":", 1)[-1] for target in targets]
            if context.is_offline_mode()
            else targets
        )
    else:
        try:
            argument = context.get_revision_argument()
        except KeyError:
            return None
        elements = argument if isinstance(argument, tuple) else (argument,)
    revisions: set[str] = set()
    for element in elements:
        # Um destino relativo depende da revisão corrente e segue para o Alembic fora de produção.
        if element is not None and _relative_destination.match(element):
            revisions.add(element)
            continue
        resolved = script.get_revisions(element) if element is not None else ()
        revisions.update(revision.revision for revision in resolved)
        if not resolved:
            revisions.add("base")
    return frozenset(revisions)


def _db_is_ahead_of_image(
    connection: Connection, script: ScriptDirectory, image_heads: frozenset[str]
) -> bool:
    """Avisa e devolve True se o banco tem uma revisão que esta imagem não conhece."""
    db_heads = read_db_heads(connection)
    # A leitura abre uma transação implícita; sem fechá-la, o `begin_transaction` do Alembic
    # entraria nela, e as migrações seriam desfeitas quando a conexão fechasse.
    connection.rollback()
    known = frozenset(revision.revision for revision in script.walk_revisions())
    unknown = db_heads - known
    if not unknown:
        return False
    log.warning(
        "banco na revisão %s, que esta imagem não conhece (head da imagem: %s): "
        "migração não aplicada; a imagem anterior tolera o schema mais novo (expand/contract)",
        ", ".join(sorted(unknown)),
        ", ".join(sorted(image_heads)),
    )
    return True


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
