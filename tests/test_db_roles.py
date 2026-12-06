"""Papéis de runtime do banco em `deploy/db-roles.sql` (ADR 055, proposto; issue #366).

O script é do dono e roda à mão: nada no repositório pode executá-lo sozinho num deploy. Os testes
de integração aplicam o script num PostgreSQL próprio (os papéis valem para o cluster inteiro e não
podem vazar para os outros testes) e conferem que, com ele, a aplicação faz o que faz hoje com
o papel único: a API e o worker como `gs_app`, a manutenção como `gs_maintenance`. E que nenhum
dos dois altera o `audit_event`, nem o `gs_app` o apaga.
"""

import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy import table as sql_table
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker
from testcontainers.community.postgres import PostgresContainer

from goblinshift.entrypoints.maintenance import AccountJobs
from goblinshift.files.storage import FileStorage
from goblinshift.files.uploads import create_intents, receive_content
from goblinshift.identity import (
    AuditActor,
    AuditEventType,
    AuditOutcome,
    record_audit_event,
    request_account_deletion,
)
from goblinshift.identity.login_state import save_state, take_state
from goblinshift.platform.db import make_engine, make_session_factory, unit_of_work
from goblinshift.platform.settings import Settings
from goblinshift.presets.drafts import parse_draft
from goblinshift.presets.store import create_preset, delete_preset
from goblinshift.runs.maintenance import Maintenance
from tests.conftest import POSTGRES_IMAGE, run_migrations
from tests.runs.maintenance_support import (
    MAX_CYCLES,
    cycles_until_purged,
    keep_run,
    real_canceller,
)
from tests.runs.worker_support import (
    VALID,
    claim,
    coordinator,
    create_user,
    local_runner,
    queue_run,
    run_row,
)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "db-roles.sql"
RUNTIME_LOGINS = ("gs_app", "gs_maintenance")
RUNTIME_ROLES = ("gs_runtime", *RUNTIME_LOGINS)
TEST_PASSWORD = "senha-so-do-teste"  # noqa: S105 - papel de um banco descartável
# Depois dos 90 dias de retenção do audit_event (1.7).
AFTER_AUDIT_RETENTION = timedelta(days=91)
# Onde algo que rode sozinho no deploy poderia chamar o script.
AUTOMATION_GLOBS = (
    ".github/**/*",
    "compose*.yaml",
    "deploy/**/*.json",
    "deploy/**/*.sh",
    "deploy/**/*.py",
    "deploy/**/*.service",
    "deploy/**/*.timer",
    "docker/**/*",
    "migrations/**/*",
    "scripts/**/*",
    "src/**/*",
    "Makefile",
    "alembic.ini",
    "pyproject.toml",
)


# O script não roda sozinho ------------------------------------------------------------------


def test_nenhuma_automacao_do_repositorio_chama_o_script() -> None:
    callers = [
        path.relative_to(ROOT).as_posix()
        for pattern in AUTOMATION_GLOBS
        for path in ROOT.glob(pattern)
        if path.is_file() and SCRIPT.name in path.read_text(encoding="utf-8", errors="ignore")
    ]

    assert callers == []


def test_script_nao_traz_senha() -> None:
    # A senha é posta depois, com `\password`, que manda só o hash.
    assert not re.search(r"PASSWORD\s+'", SCRIPT.read_text(), re.IGNORECASE)


def test_script_e_uma_transacao_so() -> None:
    statements = [line for line in SCRIPT.read_text().splitlines() if not line.startswith("--")]
    body = "\n".join(statements).strip()

    assert body.startswith("BEGIN;")
    assert body.endswith("COMMIT;")


# Timeouts próprios dos papéis (69b): valem para qualquer sessão, inclusive um `psql` à mão.
ROLE_TIMEOUT = re.compile(
    r"ALTER ROLE (\w+) SET (lock_timeout|idle_in_transaction_session_timeout) = (\d+);"
)
# Os mesmos da aplicação (3.2), em ms, escritos à mão.
APP_TIMEOUTS_MS = (("lock_timeout", 2000), ("idle_in_transaction_session_timeout", 30000))


def test_timeouts_dos_papeis_sao_os_da_aplicacao() -> None:
    found = {
        (role, name): int(value) for role, name, value in ROLE_TIMEOUT.findall(SCRIPT.read_text())
    }

    assert found == {
        (role, name): value for role in RUNTIME_LOGINS for name, value in APP_TIMEOUTS_MS
    }


def test_timeouts_esperados_dos_papeis_sao_os_defaults_da_aplicacao() -> None:
    # Mudar o default de um lado quebra aqui até o script acompanhar.
    defaults = {
        "lock_timeout": Settings.model_fields["db_lock_timeout_ms"].default,
        "idle_in_transaction_session_timeout": Settings.model_fields[
            "db_idle_in_transaction_timeout_ms"
        ].default,
    }

    assert defaults == dict(APP_TIMEOUTS_MS)


# Integração com PostgreSQL real -------------------------------------------------------------


@pytest.fixture(scope="module")
def roles_postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer(POSTGRES_IMAGE, driver=None) as container:
        yield container


def _settings(container: PostgresContainer, user: str, password: str) -> Settings:
    return Settings(
        environment="test",
        db_host=container.get_container_host_ip(),
        db_port=int(container.get_exposed_port(5432)),
        db_user=user,
        db_password=SecretStr(password),
        db_name=container.dbname,
    )


@pytest.fixture(scope="module")
def owner(roles_postgres: PostgresContainer) -> Iterator[Engine]:
    """O papel do `migrate`: dono do esquema no head, que aplica o script duas vezes."""
    settings = _settings(roles_postgres, roles_postgres.username, roles_postgres.password)
    run_migrations(settings, "head")
    engine = make_engine(settings)
    for _ in range(2):
        _apply_script(settings)
    with engine.begin() as connection:
        for role in RUNTIME_LOGINS:
            connection.exec_driver_sql(f"ALTER ROLE {role} PASSWORD '{TEST_PASSWORD}'")
    yield engine
    engine.dispose()


def _apply_script(settings: Settings) -> None:
    # Como o `psql -f`: o texto inteiro numa ida, com o BEGIN e o COMMIT do próprio script.
    with psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        dbname=settings.db_name,
        autocommit=True,
    ) as connection:
        connection.execute(SCRIPT.read_text().encode())


@pytest.fixture(scope="module")
def runtime_factory(
    roles_postgres: PostgresContainer, owner: Engine
) -> Iterator[Callable[[str], sessionmaker[Session]]]:
    engines: list[Engine] = []

    def factory_for(role: str) -> sessionmaker[Session]:
        engine = make_engine(_settings(roles_postgres, role, TEST_PASSWORD))
        engines.append(engine)
        return make_session_factory(engine)

    yield factory_for
    for engine in engines:
        engine.dispose()


def _privileges(owner: Engine, role: str, table: str) -> set[str]:
    query = text(
        "SELECT p FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p "
        "WHERE has_table_privilege(:role, :table, p)"
    )
    with owner.connect() as connection:
        return set(connection.execute(query, {"role": role, "table": table}).scalars())


def _tables(owner: Engine) -> list[str]:
    with owner.connect() as connection:
        return list(
            connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )


DML = {"SELECT", "INSERT", "UPDATE", "DELETE"}
DML_WITHOUT_DELETE = {"SELECT", "INSERT", "UPDATE"}
APP_DELETE_TABLES = frozenset(
    {"login_state", "transfer_slot", "preset", "stored_object", "file_removal"}
)


@pytest.mark.integration
@pytest.mark.parametrize("role", RUNTIME_ROLES)
def test_papel_de_runtime_nao_tem_atributo_especial(owner: Engine, role: str) -> None:
    query = text(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = :role"
    )
    with owner.connect() as connection:
        attributes = connection.execute(query, {"role": role}).one()

    assert tuple(attributes) == (False, False, False, False, False)


@pytest.mark.integration
@pytest.mark.parametrize("role", RUNTIME_LOGINS)
def test_papel_conectado_sem_options_tem_os_timeouts(
    roles_postgres: PostgresContainer, owner: Engine, role: str
) -> None:
    # Sem o `make_engine`, que manda os timeouts nas `options`: como um `psql` como o papel.
    engine = create_engine(_settings(roles_postgres, role, TEST_PASSWORD).database_url)
    try:
        with engine.connect() as connection:
            shown = {
                name: connection.exec_driver_sql(f"SHOW {name}").scalar_one()
                for name in ("lock_timeout", "idle_in_transaction_session_timeout")
            }
    finally:
        engine.dispose()

    assert shown == {"lock_timeout": "2s", "idle_in_transaction_session_timeout": "30s"}


@pytest.mark.integration
def test_public_nao_tem_connect_nem_temp_no_banco(owner: Engine) -> None:
    query = text("SELECT has_database_privilege(:role, current_database(), :priv)")
    with owner.connect() as connection:
        for privilege in ("CONNECT", "TEMP"):
            assert not connection.execute(
                query, {"role": "public", "priv": privilege}
            ).scalar_one(), privilege
            for role in RUNTIME_ROLES:
                assert connection.execute(query, {"role": role, "priv": privilege}).scalar_one(), (
                    role,
                    privilege,
                )


@pytest.mark.integration
def test_gs_app_tem_dml_nas_tabelas_da_aplicacao_e_nao_mexe_no_audit_e_na_versao(
    owner: Engine,
) -> None:
    expected = {
        "alembic_version": {"SELECT"},
        "audit_event": {"SELECT", "INSERT"},
        **{table: DML for table in APP_DELETE_TABLES},
    }

    privileges = {table: _privileges(owner, "gs_app", table) for table in _tables(owner)}

    assert privileges == {table: expected.get(table, DML_WITHOUT_DELETE) for table in privileges}


@pytest.mark.integration
def test_matriz_de_delete_por_papel(
    owner: Engine, runtime_factory: Callable[[str], sessionmaker[Session]]
) -> None:
    tables = set(_tables(owner))
    assert tables >= APP_DELETE_TABLES

    for role in ("gs_runtime", "gs_app"):
        deletable = {t for t in tables if "DELETE" in _privileges(owner, role, t)}
        assert deletable == set(APP_DELETE_TABLES), role

    maint_deletable = {t for t in tables if "DELETE" in _privileges(owner, "gs_maintenance", t)}
    assert maint_deletable == tables - {"alembic_version"}
    assert _privileges(owner, "gs_maintenance", "alembic_version") == {"SELECT"}
    assert "UPDATE" not in _privileges(owner, "gs_maintenance", "audit_event")

    app_factory = runtime_factory("gs_app")
    for table_name in sorted(tables - APP_DELETE_TABLES):
        with (
            pytest.raises(ProgrammingError, match="permission denied"),
            unit_of_work(app_factory) as session,
        ):
            session.execute(delete(sql_table(table_name)))


@pytest.mark.integration
def test_so_a_manutencao_apaga_do_audit_event(owner: Engine) -> None:
    assert _privileges(owner, "gs_maintenance", "audit_event") == {"SELECT", "INSERT", "DELETE"}


@pytest.mark.integration
def test_nenhum_papel_de_runtime_tem_update_em_coluna_do_audit_event(owner: Engine) -> None:
    # UPDATE por coluna escapa do `has_table_privilege`: até `UPDATE (id)` deixaria trocar o
    # `id` de um evento com `SET id = DEFAULT`.
    query = text(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'audit_event'::regclass "
        "AND attnum > 0 AND NOT attisdropped "
        "AND has_column_privilege(:role, 'audit_event', attname, 'UPDATE')"
    )
    with owner.connect() as connection:
        updatable = {
            role: set(connection.execute(query, {"role": role}).scalars())
            for role in RUNTIME_LOGINS
        }

    assert updatable == {"gs_app": set(), "gs_maintenance": set()}


@pytest.mark.integration
def test_script_retira_update_de_coluna_dado_antes_no_audit_event(
    roles_postgres: PostgresContainer,
    owner: Engine,
    runtime_factory: Callable[[str], sessionmaker[Session]],
) -> None:
    # Estado de um banco que rodou uma versão anterior do script, ou recebeu um GRANT à mão.
    with owner.begin() as connection:
        for role in RUNTIME_ROLES:
            connection.exec_driver_sql(f"GRANT UPDATE (id) ON audit_event TO {role}")

    _apply_script(_settings(roles_postgres, roles_postgres.username, roles_postgres.password))

    for role in RUNTIME_LOGINS:
        with (
            pytest.raises(ProgrammingError, match="permission denied"),
            unit_of_work(runtime_factory(role)) as session,
        ):
            session.execute(text("UPDATE audit_event SET id = DEFAULT"))


@pytest.mark.integration
def test_script_retira_privilegio_legado_fora_do_estado_pretendido(
    roles_postgres: PostgresContainer, owner: Engine
) -> None:
    with owner.begin() as connection:
        for role in RUNTIME_ROLES:
            connection.exec_driver_sql(f"GRANT TRUNCATE ON ALL TABLES IN SCHEMA public TO {role}")

    _apply_script(_settings(roles_postgres, roles_postgres.username, roles_postgres.password))

    truncatable = {
        (role, table)
        for role in RUNTIME_ROLES
        for table in _tables(owner)
        if "TRUNCATE" in _privileges(owner, role, table)
    }
    assert truncatable == set()


@pytest.mark.integration
def test_tabela_nova_de_migration_futura_ja_nasce_acessivel(owner: Engine) -> None:
    with owner.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE migracao_futura (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY)"
        )
    try:
        assert _privileges(owner, "gs_app", "migracao_futura") == DML
    finally:
        with owner.begin() as connection:
            connection.exec_driver_sql("DROP TABLE migracao_futura")


@pytest.mark.integration
def test_worker_e_manutencao_rodam_o_ciclo_de_uma_run_com_os_papeis_novos(
    runtime_factory: Callable[[str], sessionmaker[Session]], tmp_path: Path
) -> None:
    app = runtime_factory("gs_app")
    maintenance = runtime_factory("gs_maintenance")
    storage = FileStorage(tmp_path / "storage")
    runner = local_runner(tmp_path / "work")
    # API: conta, upload e Run na fila. Worker: claim, executor e conclusão.
    run_id = queue_run(app, storage, create_user(app, "papel-runtime"))
    claimed = claim(app, storage)
    coordinator(app, storage, runner).run(claimed)

    assert run_row(app, run_id)["status"] == "succeeded"
    # Manutenção: reconciliação e retenção das Runs, contas e janelas, sem erro de permissão.
    Maintenance(maintenance, storage, runner).run_cycle()
    AccountJobs(maintenance, cancel_active_run=real_canceller(maintenance, storage)).run_cycle()


@pytest.mark.integration
def test_ciclo_real_sob_gs_app_e_gs_maintenance(
    runtime_factory: Callable[[str], sessionmaker[Session]], tmp_path: Path
) -> None:
    app = runtime_factory("gs_app")
    maintenance = runtime_factory("gs_maintenance")
    storage = FileStorage(tmp_path / "storage")
    runner = local_runner(tmp_path / "work")
    now = datetime.now(UTC)

    # Caminhos de DELETE permitidos a gs_app: login_state, preset, transfer_slot,
    # stored_object e file_removal (via upload duplicado).
    with unit_of_work(app) as session:
        save_state(session, "state-ciclo-real", '{"ok":true}', now + timedelta(minutes=5))
        assert take_state(session, "state-ciclo-real", now) == '{"ok":true}'

    user_id = create_user(app, "ciclo-real-runtime")
    with unit_of_work(app) as session:
        created = create_preset(session, user_id, parse_draft("padrao", "csv-janitor", 1, {}))
        delete_preset(session, user_id, created.id, created.revision)

    with unit_of_work(app) as session:
        [first, second] = create_intents(
            session, user_id, [("a.csv", len(VALID)), ("b.csv", len(VALID))]
        )
    with app() as session:
        receive_content(session, storage, user_id, first.id, [VALID])
    with app() as session:
        receive_content(session, storage, user_id, second.id, [VALID])

    run_id = queue_run(app, storage, user_id)
    claimed = claim(app, storage)
    coordinator(app, storage, runner).run(claimed)
    assert run_row(app, run_id)["status"] == "succeeded"

    with unit_of_work(app) as session:
        request_account_deletion(session, user_id, now)

    Maintenance(maintenance, storage, runner).run_cycle()
    jobs = AccountJobs(maintenance, cancel_active_run=real_canceller(maintenance, storage))
    counts = jobs.run_cycle()
    assert counts["accounts_cancel_failed"] == 0


@pytest.mark.integration
def test_manutencao_cancela_e_purga_a_run_da_conta_pedida_com_o_papel_novo(
    runtime_factory: Callable[[str], sessionmaker[Session]], owner: Engine, tmp_path: Path
) -> None:
    """#442: a Run que o `DELETE /me` não cancelou é cancelada pela purga, como `gs_maintenance`."""
    app = runtime_factory("gs_app")
    maintenance = runtime_factory("gs_maintenance")
    storage = FileStorage(tmp_path / "storage")
    user_id = create_user(app, "cancelamento-na-purga")
    run_id = queue_run(app, storage, user_id)
    with unit_of_work(app) as session:
        request_account_deletion(session, user_id, datetime.now(UTC))
    jobs = AccountJobs(maintenance, cancel_active_run=real_canceller(maintenance, storage))

    counts = jobs.run_cycle()

    assert counts["accounts_cancel_failed"] == 0
    assert run_row(app, run_id)["status"] == "canceled"
    cycles = Maintenance(maintenance, storage, local_runner(tmp_path / "work"))
    # A contagem lê como dono do esquema: a prova não depende das permissões dos papéis.
    assert cycles_until_purged(make_session_factory(owner), cycles, jobs, user_id) <= MAX_CYCLES


@pytest.mark.integration
def test_manutencao_apaga_o_audit_event_vencido_e_a_conta_pedida(
    runtime_factory: Callable[[str], sessionmaker[Session]], owner: Engine
) -> None:
    app = runtime_factory("gs_app")
    now = datetime.now(UTC)
    user_id = create_user(app, "auditoria-vencida")
    _audit(app, user_id, now)
    # A API marca a exclusão como `gs_app`; a purga da conta é da manutenção.
    with unit_of_work(app) as session:
        request_account_deletion(session, user_id, now)
    later = now + AFTER_AUDIT_RETENTION

    jobs = AccountJobs(
        runtime_factory("gs_maintenance"),
        cancel_active_run=keep_run,
        clock=lambda: later,
    )
    counts = jobs.run_cycle()

    # Outro teste do módulo pode deixar outra conta com exclusão pedida: os contadores são do
    # ciclo inteiro, e a prova de que a conta pedida sumiu é relê-la.
    assert counts["audit_events_removed"] >= 1
    assert counts["accounts_purged"] >= 1
    # Passo que falha fica fora das contagens: o papel conta o atraso e lê o `pg_class`.
    assert {"audit_events_overdue", "audit_events_estimated"} <= counts.keys()
    with owner.connect() as connection:
        remaining = connection.execute(
            text("SELECT count(*) FROM app_user WHERE id = :id"), {"id": user_id}
        ).scalar_one()
    assert remaining == 0


def _audit(factory: sessionmaker[Session], user_id: UUID, now: datetime) -> None:
    with unit_of_work(factory) as session:
        record_audit_event(
            session,
            event=AuditEventType.KEY_ISSUED,
            user_id=user_id,
            ip=None,
            outcome=AuditOutcome.SUCCESS,
            now=now,
            actor=AuditActor.USER,
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("gs_app", "UPDATE audit_event SET outcome = outcome"),
        ("gs_app", "DELETE FROM audit_event"),
        ("gs_app", "TRUNCATE audit_event"),
        ("gs_maintenance", "UPDATE audit_event SET outcome = outcome"),
        ("gs_maintenance", "UPDATE audit_event SET user_id = NULL, details = NULL"),
        ("gs_app", "UPDATE audit_event SET id = DEFAULT"),
        ("gs_maintenance", "UPDATE audit_event SET id = DEFAULT"),
        ("gs_maintenance", "SELECT id FROM audit_event FOR UPDATE"),
        ("gs_app", "UPDATE alembic_version SET version_num = version_num"),
        ("gs_app", "CREATE TABLE intrusa (id int)"),
        ("gs_maintenance", "CREATE TABLE intrusa (id int)"),
    ],
)
def test_papel_de_runtime_e_recusado(
    runtime_factory: Callable[[str], sessionmaker[Session]], role: str, statement: str
) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        unit_of_work(runtime_factory(role)) as session,
    ):
        session.execute(text(statement))
