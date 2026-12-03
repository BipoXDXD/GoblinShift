"""CLI do administrador contra o PostgreSQL real (docs/GoblinShiftPlan.md, fatia 3 em 3.9)."""

import hashlib
import hmac
import io
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4, uuid7

import pytest
from psycopg import OperationalError as PsycopgOperationalError
from sqlalchemy import func, select, text, update
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import Session, sessionmaker

from goblinshift import capacity
from goblinshift.entrypoints import admin_cli
from goblinshift.entrypoints.admin_cli import (
    EXIT_FAILURE,
    EXIT_MISSING_SECRET,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_USAGE,
    main,
)
from goblinshift.entrypoints.maintenance import AccountJobs
from goblinshift.files.storage import FileStorage
from goblinshift.identity import (
    MAX_ACTIVE_KEYS,
    MAX_STORED_KEYS,
    Scope,
    authenticate_api_key,
    block_account,
    request_account_deletion,
)
from goblinshift.identity.tables import api_key, app_user, audit_event
from goblinshift.platform.db import unit_of_work
from goblinshift.platform.settings import Settings
from goblinshift.runs.finished import RunFinishedReporter
from goblinshift.runs.lifecycle import Status
from goblinshift.runs.maintenance import Maintenance
from goblinshift.runs.quotas import QuotaOverride, quota_override
from goblinshift.runs.tables import run as run_table
from tests.identity.support import HASHER, new_key, new_user
from tests.runs.finished_support import RecordedFinished
from tests.runs.maintenance_support import real_canceller
from tests.runs.worker_support import local_runner, queue_run

pytestmark = pytest.mark.integration

MAX_PURGE_CYCLES = 5


@pytest.fixture(autouse=True)
def cli_environment(db_settings: Settings, engine: object) -> Iterator[None]:
    """A CLI lê as mesmas variáveis GS_* que a API; `engine` deixa o banco limpo."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GS_DB_HOST", db_settings.db_host)
        mp.setenv("GS_DB_PORT", str(db_settings.db_port))
        mp.setenv("GS_DB_USER", db_settings.db_user)
        mp.setenv("GS_DB_PASSWORD", db_settings.db_password.get_secret_value())
        mp.setenv("GS_DB_NAME", db_settings.db_name)
        yield


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    exit_code = main(list(args))
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


def create_user(capsys: pytest.CaptureFixture[str]) -> str:
    exit_code, out, _ = run(capsys, "create-user", "--display-name", "Ana")
    assert exit_code == EXIT_OK
    return out.strip()


def test_create_user_imprime_so_o_id_da_conta(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code, out, _ = run(capsys, "create-user", "--display-name", "Ana")

    assert exit_code == EXIT_OK
    UUID(out.strip())
    assert out.count("\n") == 1


def test_chave_emitida_pela_cli_autentica_ate_ser_revogada(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)

    exit_code, out, err = run(
        capsys, "issue-key", "--user", user_id, "--scopes", "files:read,runs:write", "--days", "7"
    )
    token = out.strip()

    assert exit_code == EXIT_OK
    assert out.count("\n") == 1
    assert token.startswith("gsk_")
    # Os metadados vão para stderr, para que `> arquivo` capture só o segredo.
    public_id = token.split("_")[1]
    assert public_id in err
    assert token not in err
    with unit_of_work(factory) as session:
        principal = authenticate_api_key(session, token, datetime.now(UTC), hasher=HASHER)
        row = session.execute(select(api_key.c.created_at, api_key.c.expires_at)).one()
    assert principal is not None
    assert principal.owner_id == UUID(user_id)
    assert principal.scopes == {Scope.FILES_READ, Scope.RUNS_WRITE}
    assert row.expires_at - row.created_at == timedelta(days=7)

    exit_code, _, _ = run(capsys, "revoke-key", "--key", public_id)

    assert exit_code == EXIT_OK
    with unit_of_work(factory) as session:
        assert authenticate_api_key(session, token, datetime.now(UTC), hasher=HASHER) is None


def test_validade_padrao_e_de_30_dias(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)

    exit_code, _, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "runs:read")

    assert exit_code == EXIT_OK
    with unit_of_work(factory) as session:
        row = session.execute(select(api_key.c.created_at, api_key.c.expires_at)).one()
    assert row.expires_at - row.created_at == timedelta(days=30)


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(["--scopes", "files:read,admin"], id="escopo-desconhecido"),
        pytest.param(["--scopes", ""], id="sem-escopos"),
        pytest.param(["--scopes", "files:read", "--days", "91"], id="validade-longa"),
        pytest.param(["--scopes", "files:read", "--days", "0"], id="validade-zero"),
    ],
)
def test_emissao_com_parametro_invalido_sai_com_erro_de_uso(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], extra: list[str]
) -> None:
    user_id = create_user(capsys)

    exit_code, out, err = run(capsys, "issue-key", "--user", user_id, *extra)

    assert exit_code == EXIT_USAGE
    assert out == ""
    assert err.startswith("gs-admin: ")
    with unit_of_work(factory) as session:
        assert session.execute(select(api_key.c.id)).first() is None


def test_emissao_para_conta_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code, out, _ = run(capsys, "issue-key", "--user", str(uuid7()), "--scopes", "files:read")

    assert exit_code == EXIT_NOT_FOUND
    assert out == ""


def test_revogar_chave_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code, _, err = run(capsys, "revoke-key", "--key", "0" * 16)

    assert exit_code == EXIT_NOT_FOUND
    assert "0" * 16 in err


# --- Emissão travada pela conta e auditoria das chaves, da criação e da busca ------------------


def keys_of(factory: sessionmaker[Session], user_id: str) -> int:
    with factory() as session:
        found: int = session.execute(
            select(func.count()).select_from(api_key).where(api_key.c.owner_id == UUID(user_id))
        ).scalar_one()
    return found


def put_in_state(factory: sessionmaker[Session], user_id: str, state: str) -> None:
    owner_id = UUID(user_id)
    with unit_of_work(factory) as session:
        if state == "bloqueada":
            block_account(session, owner_id, datetime.now(UTC))
        elif state == "pendente":
            session.execute(
                update(app_user)
                .where(app_user.c.id == owner_id)
                .values(status="blocked", awaiting_approval=True)
            )
        elif state == "exclusao-pedida":
            request_account_deletion(session, owner_id, datetime.now(UTC))


@pytest.mark.parametrize("state", ["bloqueada", "pendente", "exclusao-pedida"])
def test_issue_key_recusa_conta_que_nao_esta_ativa(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], state: str
) -> None:
    user_id = create_user(capsys)
    put_in_state(factory, user_id, state)

    exit_code, out, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")

    assert exit_code == EXIT_NOT_FOUND
    assert out == ""
    assert keys_of(factory, user_id) == 0


def test_issue_key_acima_do_teto_sai_com_2(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    for _ in range(MAX_ACTIVE_KEYS):
        new_key(factory, UUID(user_id))

    exit_code, out, err = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")

    assert exit_code == EXIT_USAGE
    assert out == ""
    assert f"a conta já tem {MAX_ACTIVE_KEYS} chaves ativas" in err
    assert keys_of(factory, user_id) == MAX_ACTIVE_KEYS


def test_issue_key_abaixo_do_teto_emite_a_ultima_vaga(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    for _ in range(MAX_ACTIVE_KEYS - 1):
        new_key(factory, UUID(user_id))

    exit_code, _, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")

    assert exit_code == EXIT_OK
    assert keys_of(factory, user_id) == MAX_ACTIVE_KEYS


def test_issue_key_com_o_teto_de_guardadas_sai_com_2(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    # Revogada logo depois de emitida, para não esbarrar no teto de ativas.
    for _ in range(MAX_STORED_KEYS):
        new_key(factory, UUID(user_id))
        with unit_of_work(factory) as session:
            session.execute(update(api_key).values(revoked_at=datetime.now(UTC)))

    exit_code, out, err = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")

    assert exit_code == EXIT_USAGE
    assert out == ""
    assert f"{MAX_STORED_KEYS} chaves" in err
    assert keys_of(factory, user_id) == MAX_STORED_KEYS


def test_issue_key_grava_key_issued_com_o_dono(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)

    exit_code, _, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")

    assert exit_code == EXIT_OK
    assert actors(factory, user_id) == [("ACCOUNT_CREATED", "admin"), ("KEY_ISSUED", "admin")]


def test_revoke_key_grava_key_revoked_com_o_dono(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    issued = new_key(factory, UUID(user_id))

    exit_code, _, _ = run(capsys, "revoke-key", "--key", issued.public_id)

    assert exit_code == EXIT_OK
    assert actors(factory, user_id) == [("ACCOUNT_CREATED", "admin"), ("KEY_REVOKED", "admin")]


def test_revoke_key_inexistente_nao_grava_evento(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    exit_code, _, _ = run(capsys, "revoke-key", "--key", "0" * 16)

    assert exit_code == EXIT_NOT_FOUND
    with factory() as session:
        assert session.execute(select(audit_event.c.id)).first() is None


def test_create_user_grava_account_created(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)

    assert actors(factory, user_id) == [("ACCOUNT_CREATED", "admin")]


def test_nome_em_branco_sai_com_erro_de_uso(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code, out, _ = run(capsys, "create-user", "--display-name", "   ")

    assert exit_code == EXIT_USAGE
    assert out == ""


def test_id_de_conta_que_nao_e_uuid_e_recusado_pelo_argparse(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["issue-key", "--user", "ana", "--scopes", "files:read"])

    assert raised.value.code == EXIT_USAGE


# --- Fatia 6: bloqueio, liberação e listagem ---------------------------------------------------


@pytest.fixture
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileStorage:
    """O bloqueio cancela a execução ativa, que pode apagar saídas descartadas do disco."""
    root = tmp_path / "storage"
    monkeypatch.setenv("GS_STORAGE_ROOT", str(root))
    return FileStorage(root)


def status_of(factory: sessionmaker[Session], user_id: str) -> str:
    with factory() as session:
        status: str = session.execute(
            select(app_user.c.status).where(app_user.c.id == UUID(user_id))
        ).scalar_one()
    return status


def deletion_requested_at(factory: sessionmaker[Session], user_id: str) -> datetime | None:
    with factory() as session:
        requested_at: datetime | None = session.execute(
            select(app_user.c.deletion_requested_at).where(app_user.c.id == UUID(user_id))
        ).scalar_one()
    return requested_at


def audited(factory: sessionmaker[Session], user_id: str) -> list[str]:
    with factory() as session:
        return list(
            session.execute(
                select(audit_event.c.event_type)
                .where(audit_event.c.user_id == UUID(user_id))
                .order_by(audit_event.c.id)
            ).scalars()
        )


def test_block_bloqueia_revoga_chaves_e_cancela_a_execucao(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    _, token, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, out, err = run(capsys, "block", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert out == ""
    assert user_id in err
    assert status_of(factory, user_id) == "blocked"
    with unit_of_work(factory) as session:
        assert (
            authenticate_api_key(session, token.strip(), datetime.now(UTC), hasher=HASHER) is None
        )
        run_status = session.execute(select(run_table.c.status).where(run_table.c.id == run_id))
        assert run_status.scalar_one() == Status.CANCELED
    assert audited(factory, user_id) == ["ACCOUNT_CREATED", "KEY_ISSUED", "ACCOUNT_BLOCKED"]


@pytest.fixture
def finished(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> Iterator[RecordedFinished]:
    """O `run.finished` que a CLI emitiria pelo tracer do processo, gravado em memória."""
    recorded = RecordedFinished(factory)

    @contextmanager
    def reporter(*_args: object) -> Iterator[RunFinishedReporter]:
        yield recorded.reporter

    monkeypatch.setattr(admin_cli, "run_finished_reporter", reporter)
    yield recorded
    recorded.shutdown()


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_cancelamento_pela_cli_emite_um_termino_cancelado(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    storage: FileStorage,
    finished: RecordedFinished,
    command: str,
) -> None:
    user_id = create_user(capsys)
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, _, _ = run(capsys, command, "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    [event] = finished.events()
    assert (event["run_id"], event["run.state"]) == (str(run_id), "canceled")


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_sem_segredo_do_user_hash_em_producao_falha_antes_de_gravar(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    storage: FileStorage,
    monkeypatch: pytest.MonkeyPatch,
    db_settings: Settings,
    tmp_path: Path,
    command: str,
) -> None:
    user_id = create_user(capsys)
    run_id = queue_run(factory, storage, UUID(user_id))
    # Produção exige a senha do banco em arquivo; só o segredo do `user.hash` fica faltando.
    password_file = tmp_path / "db_password"
    password_file.write_text(db_settings.db_password.get_secret_value())
    monkeypatch.setenv("GS_DB_PASSWORD_FILE", str(password_file))
    monkeypatch.setenv("GS_ENVIRONMENT", "production")
    monkeypatch.delenv("GS_USER_HASH_SECRET", raising=False)

    exit_code, _, err = run(capsys, command, "--user", user_id, "--yes")

    assert exit_code == EXIT_MISSING_SECRET
    assert "GS_USER_HASH_SECRET" in err
    assert status_of(factory, user_id) == "active"
    assert deletion_requested_at(factory, user_id) is None
    assert audited(factory, user_id) == ["ACCOUNT_CREATED"]
    with factory() as session:
        status = session.execute(
            select(run_table.c.status).where(run_table.c.id == run_id)
        ).scalar_one()
    assert status == Status.QUEUED


def test_block_repetido_completa_o_que_faltou(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # A primeira chamada caiu entre as duas transações: conta bloqueada, execução na fila.
    user_id = create_user(capsys)
    run_id = queue_run(factory, storage, UUID(user_id))
    with unit_of_work(factory) as session:
        block_account(session, UUID(user_id), datetime.now(UTC))

    exit_code, _, _ = run(capsys, "block", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    with factory() as session:
        status = session.execute(
            select(run_table.c.status).where(run_table.c.id == run_id)
        ).scalar_one()
    assert status == Status.CANCELED


def test_block_de_conta_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str], storage: FileStorage
) -> None:
    exit_code, out, _ = run(capsys, "block", "--user", str(uuid7()), "--yes")

    assert exit_code == EXIT_NOT_FOUND
    assert out == ""


def test_unblock_libera_a_conta(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "block", "--user", user_id, "--yes")

    exit_code, _, err = run(capsys, "unblock", "--user", user_id)

    assert exit_code == EXIT_OK
    assert user_id in err
    assert status_of(factory, user_id) == "active"
    assert audited(factory, user_id) == ["ACCOUNT_CREATED", "ACCOUNT_BLOCKED", "ACCOUNT_UNBLOCKED"]


def test_unblock_de_conta_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code, _, _ = run(capsys, "unblock", "--user", str(uuid7()))

    assert exit_code == EXIT_NOT_FOUND


def test_unblock_de_conta_em_exclusao_e_recusado_sem_auditoria(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "block", "--user", user_id, "--yes")
    with unit_of_work(factory) as session:
        request_account_deletion(session, UUID(user_id), datetime.now(UTC))

    exit_code, _, err = run(capsys, "unblock", "--user", user_id)

    assert exit_code == EXIT_NOT_FOUND
    assert "exclusão" in err
    assert status_of(factory, user_id) == "blocked"
    assert audited(factory, user_id) == ["ACCOUNT_CREATED", "ACCOUNT_BLOCKED"]


def run_status(factory: sessionmaker[Session], run_id: UUID) -> str:
    with factory() as session:
        status: str = session.execute(
            select(run_table.c.status).where(run_table.c.id == run_id)
        ).scalar_one()
    return status


def open_keys(factory: sessionmaker[Session], user_id: str) -> int:
    with factory() as session:
        found: int = session.execute(
            select(func.count())
            .select_from(api_key)
            .where(api_key.c.owner_id == UUID(user_id), api_key.c.revoked_at.is_(None))
        ).scalar_one()
    return found


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_sem_yes_sai_com_2_e_pede_a_confirmacao(
    capsys: pytest.CaptureFixture[str], command: str
) -> None:
    user_id = create_user(capsys)

    exit_code, out, err = run(capsys, command, "--user", user_id)

    assert exit_code == EXIT_USAGE
    assert out == ""
    assert "confirme com --yes" in err


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_sem_yes_mostra_o_resumo_do_impacto(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    storage: FileStorage,
    command: str,
) -> None:
    user_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    _, _, err = run(capsys, command, "--user", user_id)

    assert "Ana" in err
    assert "ativa;" in err
    assert "1 chave(s) ativa(s)" in err
    assert str(run_id) in err


def test_block_dry_run_mostra_o_impacto_e_nao_grava(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, out, err = run(capsys, "block", "--user", user_id, "--dry-run")

    assert exit_code == EXIT_OK
    assert out == ""
    assert "Ana" in err
    assert "1 chave(s) ativa(s)" in err
    assert "0 sessão(ões) ativa(s)" in err
    assert str(run_id) in err
    assert status_of(factory, user_id) == "active"
    assert run_status(factory, run_id) == Status.QUEUED
    assert audited(factory, user_id) == ["ACCOUNT_CREATED", "KEY_ISSUED"]


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_dry_run_de_conta_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str], command: str
) -> None:
    exit_code, _, _ = run(capsys, command, "--user", str(uuid7()), "--dry-run")

    assert exit_code == EXIT_NOT_FOUND


@pytest.mark.parametrize("command", ["block", "request-deletion"])
def test_yes_e_dry_run_juntos_e_erro_de_uso(
    capsys: pytest.CaptureFixture[str], command: str
) -> None:
    user_id = create_user(capsys)

    with pytest.raises(SystemExit) as usage_error:
        main([command, "--user", user_id, "--yes", "--dry-run"])
    capsys.readouterr()

    assert usage_error.value.code == EXIT_USAGE


def test_block_com_yes_bloqueia_revoga_e_cancela(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, _, _ = run(capsys, "block", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert status_of(factory, user_id) == "blocked"
    assert open_keys(factory, user_id) == 0
    assert run_status(factory, run_id) == Status.CANCELED
    assert actors(factory, user_id)[-1] == ("ACCOUNT_BLOCKED", "admin")


def row_snapshot(factory: sessionmaker[Session], user_id: str) -> dict[str, object]:
    """Tudo o que o comando destrutivo mexeria: conta, chaves, execuções e auditoria."""
    owner_id = UUID(user_id)
    with factory() as session:
        account = dict(
            session.execute(select(app_user).where(app_user.c.id == owner_id)).one()._mapping
        )
        keys = session.execute(
            select(api_key.c.public_id, api_key.c.revoked_at)
            .where(api_key.c.owner_id == owner_id)
            .order_by(api_key.c.public_id)
        ).all()
        runs = session.execute(
            select(run_table.c.id, run_table.c.status, run_table.c.finished_at)
            .where(run_table.c.owner_id == owner_id)
            .order_by(run_table.c.id)
        ).all()
        events = session.execute(select(func.count()).select_from(audit_event)).scalar_one()
    return {"account": account, "keys": keys, "runs": runs, "events": events}


@pytest.mark.parametrize("command", ["block", "request-deletion"])
@pytest.mark.parametrize("confirmation", [(), ("--dry-run",)], ids=["sem-yes", "dry-run"])
def test_sem_confirmacao_nao_altera_linhas(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    storage: FileStorage,
    command: str,
    confirmation: tuple[str, ...],
) -> None:
    user_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    queue_run(factory, storage, UUID(user_id))
    before = row_snapshot(factory, user_id)

    run(capsys, command, "--user", user_id, *confirmation)

    assert row_snapshot(factory, user_id) == before


def test_unblock_de_conta_pendente_sai_com_1_e_sugere_approve(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    put_in_state(factory, user_id, "pendente")

    exit_code, _, err = run(capsys, "unblock", "--user", user_id)

    assert exit_code == EXIT_NOT_FOUND
    assert "approve" in err
    assert status_of(factory, user_id) == "blocked"
    assert audited(factory, user_id) == ["ACCOUNT_CREATED"]


@pytest.mark.parametrize(
    ("state", "expected", "status", "events"),
    [
        ("pendente", EXIT_OK, "active", ["ACCOUNT_CREATED", "ACCOUNT_APPROVED"]),
        ("bloqueada", EXIT_NOT_FOUND, "blocked", ["ACCOUNT_CREATED"]),
    ],
)
def test_approve_libera_so_conta_pendente(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    state: str,
    expected: int,
    status: str,
    events: list[str],
) -> None:
    user_id = create_user(capsys)
    put_in_state(factory, user_id, state)

    exit_code, out, err = run(capsys, "approve", "--user", user_id)

    assert (exit_code, out) == (expected, "")
    assert user_id in err
    assert status_of(factory, user_id) == status
    assert audited(factory, user_id) == events


def test_approve_grava_actor_admin(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    put_in_state(factory, user_id, "pendente")

    run(capsys, "approve", "--user", user_id)

    assert actors(factory, user_id)[-1] == ("ACCOUNT_APPROVED", "admin")


def test_unblock_de_bloqueio_por_abuso_continua_valendo(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "block", "--user", user_id, "--yes")

    exit_code, _, _ = run(capsys, "unblock", "--user", user_id)

    assert exit_code == EXIT_OK
    assert status_of(factory, user_id) == "active"
    assert audited(factory, user_id)[-1] == "ACCOUNT_UNBLOCKED"


def test_request_deletion_marca_revoga_cancela_e_audita(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    _, token, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, out, err = run(capsys, "request-deletion", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert out == ""
    assert user_id in err
    assert deletion_requested_at(factory, user_id) is not None
    with unit_of_work(factory) as session:
        assert (
            authenticate_api_key(session, token.strip(), datetime.now(UTC), hasher=HASHER) is None
        )
        run_status = session.execute(select(run_table.c.status).where(run_table.c.id == run_id))
        assert run_status.scalar_one() == Status.CANCELED
    assert audited(factory, user_id) == [
        "ACCOUNT_CREATED",
        "KEY_ISSUED",
        "ACCOUNT_DELETION_REQUESTED",
    ]


def test_request_deletion_dry_run_mostra_o_impacto_e_nao_grava(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    put_in_state(factory, user_id, "bloqueada")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, out, err = run(capsys, "request-deletion", "--user", user_id, "--dry-run")

    assert (exit_code, out) == (EXIT_OK, "")
    assert "Ana" in err
    assert "bloqueada" in err
    assert "0 chave(s) ativa(s)" in err
    assert str(run_id) in err
    assert "exclusão" in err
    assert deletion_requested_at(factory, user_id) is None
    assert run_status(factory, run_id) == Status.QUEUED
    assert "ACCOUNT_DELETION_REQUESTED" not in audited(factory, user_id)


def test_request_deletion_com_yes_pede_revoga_e_cancela(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    run_id = queue_run(factory, storage, UUID(user_id))

    exit_code, _, _ = run(capsys, "request-deletion", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert deletion_requested_at(factory, user_id) is not None
    assert open_keys(factory, user_id) == 0
    assert run_status(factory, run_id) == Status.CANCELED
    assert actors(factory, user_id)[-1] == ("ACCOUNT_DELETION_REQUESTED", "admin")


def actors(factory: sessionmaker[Session], user_id: str) -> list[tuple[str, str | None]]:
    """Tipo e quem agiu de cada evento da conta, na ordem de gravação."""
    with factory() as session:
        rows = session.execute(
            select(audit_event.c.event_type, audit_event.c.actor, audit_event.c.ip_prefix)
            .where(audit_event.c.user_id == UUID(user_id))
            .order_by(audit_event.c.id)
        ).all()
    # A ação do administrador roda no servidor: nunca há IP de cliente.
    assert all(row.ip_prefix is None for row in rows if row.actor == "admin")
    return [(row.event_type, row.actor) for row in rows]


def test_request_deletion_do_gs_admin_grava_actor_admin(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    user_id = create_user(capsys)

    exit_code, _, _ = run(capsys, "request-deletion", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert ("ACCOUNT_DELETION_REQUESTED", "admin") in actors(factory, user_id)


def test_request_deletion_repetido_mantem_o_primeiro_pedido_e_completa_o_que_faltou(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # A primeira chamada caiu entre as duas transações: exclusão pedida, execução na fila.
    user_id = create_user(capsys)
    run_id = queue_run(factory, storage, UUID(user_id))
    first_request = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    with unit_of_work(factory) as session:
        request_account_deletion(session, UUID(user_id), first_request)

    exit_code, _, _ = run(capsys, "request-deletion", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    assert deletion_requested_at(factory, user_id) == first_request
    with factory() as session:
        status = session.execute(
            select(run_table.c.status).where(run_table.c.id == run_id)
        ).scalar_one()
    assert status == Status.CANCELED


def test_request_deletion_de_conta_inexistente_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    missing = str(uuid7())

    exit_code, out, err = run(capsys, "request-deletion", "--user", missing, "--yes")

    assert exit_code == EXIT_NOT_FOUND
    assert out == ""
    assert missing in err
    assert audited(factory, missing) == []


def test_conta_bloqueada_com_exclusao_pedida_e_purgada_pela_manutencao(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    storage: FileStorage,
    tmp_path: Path,
) -> None:
    user_id = create_user(capsys)
    other_id = create_user(capsys)
    run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
    queue_run(factory, storage, UUID(user_id))
    run(capsys, "block", "--user", user_id, "--yes")
    assert status_of(factory, user_id) == "blocked"

    exit_code, _, _ = run(capsys, "request-deletion", "--user", user_id, "--yes")

    assert exit_code == EXIT_OK
    maintenance = Maintenance(factory, storage, local_runner(tmp_path / "work"))
    jobs = AccountJobs(factory, cancel_active_run=real_canceller(factory, storage))
    for _ in range(MAX_PURGE_CYCLES):
        maintenance.run_cycle()
        jobs.run_cycle()
    with factory() as session:
        remaining = set(session.execute(select(app_user.c.id)).scalars())
        keys = session.execute(select(api_key.c.id)).first()
        runs = session.execute(select(run_table.c.id)).first()
    assert remaining == {UUID(other_id)}
    assert keys is None
    assert runs is None
    # A auditoria fica por 90 dias depois da exclusão (ADR 026).
    assert audited(factory, user_id) == [
        "ACCOUNT_CREATED",
        "KEY_ISSUED",
        "ACCOUNT_BLOCKED",
        "ACCOUNT_DELETION_REQUESTED",
    ]


def test_list_users_imprime_id_emissor_estado_e_criacao_sem_sujeito(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    with factory() as session:
        row = session.execute(select(app_user).where(app_user.c.id == UUID(user_id))).one()

    exit_code, out, _ = run(capsys, "list-users")

    assert exit_code == EXIT_OK
    [line] = out.splitlines()
    assert line.split("\t") == [user_id, row.issuer, "active", row.created_at.isoformat()]
    assert row.subject not in out


def test_list_users_pending_mostra_so_as_pendentes(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    create_user(capsys)
    pending = str(new_user(factory, blocked=True))

    exit_code, out, _ = run(capsys, "list-users", "--pending")

    assert exit_code == EXIT_OK
    assert [line.split("\t")[0] for line in out.splitlines()] == [pending]


def test_list_users_sem_contas_nao_imprime_nada(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code, out, _ = run(capsys, "list-users")

    assert exit_code == EXIT_OK
    assert out == ""


# --- Roteiro de abuso: do `user.hash` da telemetria à conta ------------------------------------

USER_HASH_SECRET = "segredo-de-teste-do-user-hash-com-32-chars"  # noqa: S105 (valor de teste)


def user_hash(user_id: str) -> str:
    """O `user.hash` dos eventos amplos (3.7): HMAC-SHA256 do UUID em bytes."""
    return hmac.new(USER_HASH_SECRET.encode(), UUID(user_id).bytes, hashlib.sha256).hexdigest()


@pytest.fixture
def user_hash_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GS_USER_HASH_SECRET", USER_HASH_SECRET)


@pytest.mark.usefixtures("user_hash_secret")
def test_find_user_traduz_o_user_hash_no_id_da_conta(capsys: pytest.CaptureFixture[str]) -> None:
    create_user(capsys)
    wanted = create_user(capsys)

    exit_code, out, _ = run(capsys, "find-user", "--user-hash", user_hash(wanted))

    assert exit_code == EXIT_OK
    assert out == f"{wanted}\n"


@pytest.mark.usefixtures("user_hash_secret")
def test_find_user_aceita_o_hash_em_maiusculas(capsys: pytest.CaptureFixture[str]) -> None:
    wanted = create_user(capsys)

    exit_code, out, _ = run(capsys, "find-user", "--user-hash", user_hash(wanted).upper())

    assert exit_code == EXIT_OK
    assert out == f"{wanted}\n"


@pytest.mark.usefixtures("user_hash_secret")
def test_find_user_de_hash_sem_conta_sai_como_nao_encontrada(
    capsys: pytest.CaptureFixture[str],
) -> None:
    create_user(capsys)

    exit_code, out, err = run(capsys, "find-user", "--user-hash", "0" * 64)

    assert exit_code == EXIT_NOT_FOUND
    assert out == ""
    assert "nenhuma conta" in err


@pytest.mark.usefixtures("user_hash_secret")
def test_find_user_grava_o_evento_com_a_conta_achada(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    other = create_user(capsys)
    wanted = create_user(capsys)

    exit_code, _, _ = run(capsys, "find-user", "--user-hash", user_hash(wanted))

    assert exit_code == EXIT_OK
    assert actors(factory, wanted) == [("ACCOUNT_CREATED", "admin"), ("ACCOUNT_LOOKED_UP", "admin")]
    assert actors(factory, other) == [("ACCOUNT_CREATED", "admin")]


@pytest.mark.usefixtures("user_hash_secret")
def test_find_user_sem_conta_nao_grava(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    create_user(capsys)

    exit_code, _, _ = run(capsys, "find-user", "--user-hash", "0" * 64)

    assert exit_code == EXIT_NOT_FOUND
    with factory() as session:
        looked_up = session.execute(
            select(audit_event.c.id).where(audit_event.c.event_type == "ACCOUNT_LOOKED_UP")
        ).first()
    assert looked_up is None


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param("", id="vazio"),
        pytest.param("a" * 63, id="63-caracteres"),
        pytest.param("a" * 65, id="65-caracteres"),
        pytest.param("g" * 64, id="nao-hexadecimal"),
    ],
)
def test_find_user_com_hash_malformado_sai_com_erro_de_uso(
    capsys: pytest.CaptureFixture[str], malformed: str
) -> None:
    exit_code, out, _ = run(capsys, "find-user", "--user-hash", malformed)

    assert exit_code == EXIT_USAGE
    assert out == ""


# --- `--user-hash -`: o hash pela entrada padrão, fora da linha de comando e do log do sudo ----


def run_with_stdin(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, stdin: str
) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return run(capsys, "find-user", "--user-hash", "-")


@pytest.mark.usefixtures("user_hash_secret")
@pytest.mark.parametrize(
    "surround",
    [
        pytest.param("{}", id="sem-quebra-de-linha"),
        pytest.param("{}\n", id="quebra-de-linha"),
        pytest.param("  {}  \n", id="espacos"),
        pytest.param("\t{}\r\n", id="tab-e-crlf"),
    ],
)
def test_find_user_le_o_hash_da_entrada_padrao(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, surround: str
) -> None:
    wanted = create_user(capsys)

    exit_code, out, _ = run_with_stdin(capsys, monkeypatch, surround.format(user_hash(wanted)))

    assert exit_code == EXIT_OK
    assert out == f"{wanted}\n"


@pytest.mark.parametrize(
    "stdin",
    [
        pytest.param("", id="vazia"),
        pytest.param("\n", id="so-quebra-de-linha"),
        pytest.param("a" * 63 + "\n", id="63-caracteres"),
        pytest.param("a" * 32 + " " + "a" * 32, id="espaco-no-meio"),
        pytest.param("a" * 64 + "\n" + "b" * 64 + "\n", id="dois-hashes"),
        pytest.param("g" * 64, id="nao-hexadecimal"),
    ],
)
def test_find_user_com_entrada_padrao_vazia_ou_malformada_sai_com_erro_de_uso(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, stdin: str
) -> None:
    exit_code, out, err = run_with_stdin(capsys, monkeypatch, stdin)

    assert exit_code == EXIT_USAGE
    assert out == ""
    assert "64 caracteres hexadecimais" in err


# --- set-limits e usage (1.7 e 1.8) ----------------------------------------------------------


def usage_lines(capsys: pytest.CaptureFixture[str], user_id: str) -> dict[str, list[str]]:
    exit_code, out, _ = run(capsys, "usage", "--user", user_id)
    assert exit_code == EXIT_OK
    lines = [line.split("\t") for line in out.strip().splitlines()]
    return {fields[0]: fields[1:] for fields in lines}


def test_usage_de_conta_nova_mostra_consumo_zero_e_limites_padrao(
    capsys: pytest.CaptureFixture[str],
) -> None:
    user_id = create_user(capsys)

    found = usage_lines(capsys, user_id)

    assert found == {
        "runs_last_24h": ["0"],
        "input_bytes_last_24h": ["0"],
        "executor_ms_last_24h": ["0"],
        "storage_reserved_bytes": ["0"],
        "runs_per_24h": ["30", "padrão"],
        "input_bytes_per_24h": [str(2 * 1024**3), "padrão"],
        "storage_bytes": [str(4 * 1024**3), "padrão"],
    }


def test_set_limits_sobrepoe_e_default_desfaz(capsys: pytest.CaptureFixture[str]) -> None:
    user_id = create_user(capsys)

    exit_code, out, err = run(
        capsys,
        "set-limits",
        "--user",
        user_id,
        "--runs-per-24h",
        "5",
        "--storage-bytes",
        "1048576",
    )
    changed = usage_lines(capsys, user_id)
    run(capsys, "set-limits", "--user", user_id, "--runs-per-24h", "default")
    restored = usage_lines(capsys, user_id)

    assert (exit_code, out) == (EXIT_OK, "")
    assert user_id in err
    assert changed["runs_per_24h"] == ["5", "conta"]
    assert changed["storage_bytes"] == ["1048576", "conta"]
    assert changed["input_bytes_per_24h"] == [str(2 * 1024**3), "padrão"]
    assert restored["runs_per_24h"] == ["30", "padrão"]
    assert restored["storage_bytes"] == ["1048576", "conta"]


def limits_events(factory: sessionmaker[Session], user_id: str) -> list[tuple[str, object]]:
    with factory() as session:
        rows = session.execute(
            select(audit_event.c.outcome, audit_event.c.details)
            .where(
                audit_event.c.user_id == UUID(user_id),
                audit_event.c.event_type == "ACCOUNT_LIMITS_CHANGED",
            )
            .order_by(audit_event.c.id)
        ).all()
    return [(row.outcome, row.details) for row in rows]


def test_set_limits_audita_os_valores_antigos_e_novos_dos_itens_citados(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)

    run(
        capsys, "set-limits", "--user", user_id, "--runs-per-24h", "5", "--storage-bytes", "1048576"
    )
    run(capsys, "set-limits", "--user", user_id, "--runs-per-24h", "default")

    # `null` é "sem override": vale o padrão das settings. O que não foi citado não aparece.
    assert limits_events(factory, user_id) == [
        (
            "success",
            {
                "changes": {
                    "runs_per_24h": {"old": None, "new": 5},
                    "storage_bytes": {"old": 4 * 1024**3, "new": 1048576},
                }
            },
        ),
        ("success", {"changes": {"runs_per_24h": {"old": 5, "new": None}}}),
    ]


def test_set_limits_audita_o_teto_de_armazenamento_que_volta_ao_padrao(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session]
) -> None:
    user_id = create_user(capsys)
    run(capsys, "set-limits", "--user", user_id, "--storage-bytes", "1048576")

    run(capsys, "set-limits", "--user", user_id, "--storage-bytes", "default")

    assert limits_events(factory, user_id)[-1] == (
        "success",
        {"changes": {"storage_bytes": {"old": 1048576, "new": 4 * 1024**3}}},
    )


@pytest.mark.parametrize(
    "args",
    [
        ("--runs-per-24h", "0"),
        ("--runs-per-24h", "-3"),
        ("--input-bytes-per-24h", "muito"),
        ("--storage-bytes", "0"),
    ],
)
def test_set_limits_recusa_valor_invalido_sem_mudar_nada(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], args: tuple[str, ...]
) -> None:
    user_id = create_user(capsys)
    before = usage_lines(capsys, user_id)

    with pytest.raises(SystemExit) as usage_error:
        main(["set-limits", "--user", user_id, *args])
    capsys.readouterr()

    assert usage_error.value.code == EXIT_USAGE
    assert usage_lines(capsys, user_id) == before
    assert limits_events(factory, user_id) == []


def stored_limits(factory: sessionmaker[Session], user_id: str) -> tuple[object, object]:
    """O override das cotas e o teto do pool da conta, como o banco os guarda."""
    with factory() as session:
        return quota_override(session, UUID(user_id)), capacity.usage(session, UUID(user_id))


@pytest.mark.parametrize(
    "args",
    [
        ("--runs-per-24h", "2147483648"),
        ("--input-bytes-per-24h", "1125899906842625"),
        ("--storage-bytes", "21474836481"),
        ("--storage-bytes", "9223372036854775808"),
    ],
    ids=[
        "execucoes-2-31",
        "entrada-2-50-mais-1",
        "armazenamento-global-mais-1",
        "armazenamento-2-63",
    ],
)
def test_set_limits_acima_do_teto_sai_com_2_e_nao_grava(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], args: tuple[str, ...]
) -> None:
    user_id = create_user(capsys)
    before = stored_limits(factory, user_id)

    with pytest.raises(SystemExit) as usage_error:
        main(["set-limits", "--user", user_id, *args])
    err = capsys.readouterr().err

    assert usage_error.value.code == EXIT_USAGE
    assert "Traceback" not in err
    assert "teto" in err
    assert stored_limits(factory, user_id) == before
    assert limits_events(factory, user_id) == []


@pytest.mark.parametrize(
    ("flag", "value", "item"),
    [
        ("--runs-per-24h", "2147483647", "runs_per_24h"),
        ("--input-bytes-per-24h", "1125899906842624", "input_bytes_per_24h"),
        ("--storage-bytes", "21474836480", "storage_bytes"),
    ],
)
def test_set_limits_no_teto_exato_passa(
    capsys: pytest.CaptureFixture[str], flag: str, value: str, item: str
) -> None:
    user_id = create_user(capsys)

    exit_code, _, _ = run(capsys, "set-limits", "--user", user_id, flag, value)

    assert exit_code == EXIT_OK
    assert usage_lines(capsys, user_id)[item] == [value, "conta"]


@pytest.mark.parametrize("flag", ["--runs-per-24h", "--input-bytes-per-24h", "--storage-bytes"])
def test_default_continua_aceito(capsys: pytest.CaptureFixture[str], flag: str) -> None:
    user_id = create_user(capsys)

    exit_code, _, _ = run(capsys, "set-limits", "--user", user_id, flag, "default")

    assert exit_code == EXIT_OK


def test_set_limits_sem_nada_a_mudar_sai_com_2(capsys: pytest.CaptureFixture[str]) -> None:
    user_id = create_user(capsys)

    exit_code, _, err = run(capsys, "set-limits", "--user", user_id)

    assert exit_code == EXIT_USAGE
    assert "nada a mudar" in err


@pytest.mark.parametrize(
    "args",
    [("--storage-bytes", "1"), ("--runs-per-24h", "5", "--storage-bytes", "1")],
    ids=["so-armazenamento", "cota-e-armazenamento"],
)
def test_set_limits_abaixo_do_reservado_sai_com_2(
    capsys: pytest.CaptureFixture[str],
    factory: sessionmaker[Session],
    tmp_path: Path,
    args: tuple[str, ...],
) -> None:
    """A cota citada junto também não muda: a transação inteira é desfeita, sem evento."""
    owner = new_user(factory)
    queue_run(factory, FileStorage(tmp_path), owner)  # entrada de alguns bytes reservada

    exit_code, _, err = run(capsys, "set-limits", "--user", str(owner), *args)

    assert exit_code == EXIT_USAGE
    assert "reservou" in err
    with factory() as session:
        assert quota_override(session, owner) == QuotaOverride()
    assert limits_events(factory, str(owner)) == []


@pytest.mark.parametrize("command", ["usage", "set-limits"])
def test_conta_inexistente_sai_com_1(capsys: pytest.CaptureFixture[str], command: str) -> None:
    extra = ["--runs-per-24h", "5"] if command == "set-limits" else []

    exit_code, _, err = run(capsys, command, "--user", str(uuid7()), *extra)

    assert exit_code == EXIT_NOT_FOUND
    assert "não existe" in err


def test_erro_do_postgresql_sai_com_4_e_o_sqlstate_sem_o_parametro(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    factory: sessionmaker[Session],
) -> None:
    """O PostgreSQL repete o valor recusado na mensagem; a tela só recebe tipo e SQLSTATE."""
    canary = f"CANARY-{uuid4()}"

    def create_admin_user(session: Session, display_name: str) -> UUID:
        session.execute(text("SELECT CAST(:value AS integer)"), {"value": display_name})
        raise AssertionError("o CAST acima falha no banco")

    monkeypatch.setattr(admin_cli, "create_admin_user", create_admin_user)

    exit_code, out, err = run(capsys, "create-user", "--display-name", canary)

    assert exit_code == EXIT_FAILURE
    assert out == ""
    assert err == "gs-admin: falha no banco de dados (DataError, SQLSTATE 22P02)\n"
    with unit_of_work(factory) as session:
        assert session.execute(select(app_user.c.id)).first() is None


def test_erro_do_pool_ao_fechar_a_conexao_nao_leva_o_detalhe_ao_stderr(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """O pool registra a falha do `close` com o repr da conexão (host, usuário, banco) e a
    exceção; sem o filtro, o `logging.lastResort` escreveria tudo no stderr."""
    canary = f"CANARY-{uuid4()}"

    # Fechadas só depois do log: aberta, a conexão mostra host, porta, usuário e banco no repr.
    stranded: list[DBAPIConnection] = []

    def do_close(self: DefaultDialect, connection: DBAPIConnection) -> None:
        stranded.append(connection)
        raise PsycopgOperationalError(f'connection to server at "{canary}" failed')

    monkeypatch.setattr(DefaultDialect, "do_close", do_close)

    try:
        exit_code, _, err = run(capsys, "list-users")
    finally:
        for connection in stranded:
            connection.close()

    assert exit_code == EXIT_OK
    assert "Exception closing connection <psycopg connection>" in err
    assert canary not in err
    assert "host=" not in err
    assert "Traceback" not in err


FIXED_NOW = datetime(2001, 2, 3, 4, 5, 6, tzinfo=UTC)


def audited_at(factory: sessionmaker[Session], user_id: str, event_type: str) -> datetime:
    with factory() as session:
        occurred_at: datetime = session.execute(
            select(audit_event.c.occurred_at).where(
                audit_event.c.user_id == UUID(user_id), audit_event.c.event_type == event_type
            )
        ).scalar_one()
    return occurred_at


def key_times(factory: sessionmaker[Session]) -> tuple[datetime, datetime | None]:
    with factory() as session:
        row = session.execute(select(api_key.c.expires_at, api_key.c.revoked_at)).one()
    return row.expires_at, row.revoked_at


@pytest.mark.usefixtures("storage")
@pytest.mark.parametrize(
    "command",
    ["issue-key", "revoke-key", "block", "unblock", "request-deletion", "set-limits"],
)
def test_comandos_gravam_o_now_injetado(
    capsys: pytest.CaptureFixture[str], factory: sessionmaker[Session], command: str
) -> None:
    """Cada comando que grava um instante usa o `now` injetado, não o relógio do sistema."""
    user_id = create_user(capsys)
    argv = ["--user", user_id]
    if command == "issue-key":
        argv += ["--scopes", "files:read", "--days", "7"]
    elif command == "revoke-key":
        _, token, _ = run(capsys, "issue-key", "--user", user_id, "--scopes", "files:read")
        argv = ["--key", token.split("_")[1]]
    elif command == "unblock":
        assert run(capsys, "block", "--user", user_id, "--yes")[0] == EXIT_OK
    elif command in {"block", "request-deletion"}:
        argv += ["--yes"]
    elif command == "set-limits":
        argv += ["--runs-per-24h", "5"]

    exit_code = main([command, *argv], now=lambda: FIXED_NOW)
    capsys.readouterr()

    assert exit_code == EXIT_OK
    match command:
        case "issue-key":
            assert key_times(factory)[0] == FIXED_NOW + timedelta(days=7)
        case "revoke-key":
            assert key_times(factory)[1] == FIXED_NOW
        case "block":
            assert audited_at(factory, user_id, "ACCOUNT_BLOCKED") == FIXED_NOW
        case "unblock":
            assert audited_at(factory, user_id, "ACCOUNT_UNBLOCKED") == FIXED_NOW
        case "request-deletion":
            assert deletion_requested_at(factory, user_id) == FIXED_NOW
            assert audited_at(factory, user_id, "ACCOUNT_DELETION_REQUESTED") == FIXED_NOW
        case "set-limits":
            assert audited_at(factory, user_id, "ACCOUNT_LIMITS_CHANGED") == FIXED_NOW
