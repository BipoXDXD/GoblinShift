"""Upgrade real de 0031 à cauda503; não usa stamp nem simula resultados do banco."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

# Estes casos usam PostgreSQL real. A execução depende da janela de banco autorizada.
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations
from tests.schema_snapshot import SchemaSnapshot, schema_snapshot
from tests.test_migration_0021 import new_attempt


def test_cauda_503_e_alcancavel_de_0031_e_0032() -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    expected = [
        "0052",
        "0051",
        "0050",
        "0049",
        "0048",
        "0047",
        "0046",
        "0045",
        "0044",
        "0043",
        "0042",
        "0041",
        "0040",
        "0039",
        "0038",
        "0037",
        "0036",
        "0035",
        "0034",
        "0033",
    ]
    assert [r.revision for r in script.iterate_revisions("head", "0032")] == expected
    assert [r.revision for r in script.iterate_revisions("head", "0031")] == [*expected, "0032"]
    assert script.get_revision("0025").down_revision == "0019"


@pytest.fixture
def migration_engine(db_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(db_settings)
    try:
        yield engine
    finally:
        engine.dispose()
        run_migrations(db_settings, "base")
        run_migrations(db_settings, "head")


def snapshot(engine: Engine) -> SchemaSnapshot:
    with engine.connect() as conn:
        return schema_snapshot(conn, "public")


@pytest.mark.integration
def test_0031_aplicada_e_instalacao_nova_convergem_com_inversas_exatas(
    db_settings: Settings, migration_engine: Engine
) -> None:
    engine = migration_engine
    run_migrations(db_settings, "base")
    # Executa o histórico preservado de R até0031; não marca versão sem executar DDL.
    run_migrations(db_settings, "0031")
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT to_regclass('attempt_id_generation_key')")).scalar() is None
        )
    run_migrations(db_settings, "0032")
    before = snapshot(engine)
    previous = "0032"
    for revision in [
        "0033",
        "0034",
        "0035",
        "0036",
        "0037",
        "0038",
        "0039",
        "0040",
        "0041",
        "0042",
        "0043",
        "0044",
        "0045",
        "0046",
        "0047",
        "0048",
        "0049",
        "0050",
        "0051",
        "0052",
    ]:
        run_migrations(db_settings, revision)
        after = snapshot(engine)
        downgrade_migrations(db_settings, previous, allow_lossy=False)
        assert snapshot(engine) == before, revision
        run_migrations(db_settings, revision)
        assert snapshot(engine) == after, revision
        before, previous = after, revision
    upgraded = snapshot(engine)
    run_migrations(db_settings, "base")
    run_migrations(db_settings, "head")
    assert snapshot(engine) == upgraded


@pytest.mark.integration
def test_catalogo_invalido_falha_sem_reparo(
    db_settings: Settings, migration_engine: Engine
) -> None:
    engine = migration_engine
    run_migrations(db_settings, "base")
    run_migrations(db_settings, "0035")
    with engine.begin() as conn:
        _, attempt_id = new_attempt(conn, 1)
        conn.execute(
            text("UPDATE attempt SET error_code='CODIGO_FORA_DO_CATALOGO' WHERE id=:id"),
            {"id": attempt_id},
        )
    run_migrations(db_settings, "0036")
    with pytest.raises(IntegrityError):
        run_migrations(db_settings, "0039")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT error_code FROM attempt WHERE id=:id"), {"id": attempt_id}
            ).scalar_one()
            == "CODIGO_FORA_DO_CATALOGO"
        )
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0038"
        assert not conn.execute(
            text("SELECT convalidated FROM pg_constraint WHERE conname='attempt_error_code_check'")
        ).scalar_one()


@pytest.mark.integration
def test_downgrade_b_interrompido_reconstroi_indice_ao_repetir(
    db_settings: Settings, migration_engine: Engine
) -> None:
    from sqlalchemy import Engine, event

    engine = migration_engine
    run_migrations(db_settings, "base")
    run_migrations(db_settings, "0034")
    before = snapshot(engine)
    run_migrations(db_settings, "0035")
    interrupted = False

    def fail_creation(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        nonlocal interrupted
        if statement.startswith("CREATE UNIQUE INDEX CONCURRENTLY attempt_id_generation_key"):
            interrupted = True
            raise RuntimeError("interrupcao controlada depois do DROP UNIQUE comitado")

    event.listen(Engine, "before_cursor_execute", fail_creation)
    try:
        with pytest.raises(RuntimeError, match="interrupcao controlada"):
            downgrade_migrations(db_settings, "0034", allow_lossy=False)
    finally:
        event.remove(Engine, "before_cursor_execute", fail_creation)
    assert interrupted
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0035"
    downgrade_migrations(db_settings, "0034", allow_lossy=False)
    assert snapshot(engine) == before
    run_migrations(db_settings, "0035")


@pytest.mark.integration
def test_indice_concorrente_invalido_e_retomado(
    db_settings: Settings, migration_engine: Engine, tmp_path: Path
) -> None:
    from tests.alembic_cli import db_version, run_alembic, with_password_file

    engine = migration_engine
    settings = with_password_file(db_settings, tmp_path)
    run_migrations(settings, "base")
    run_migrations(settings, "0033")
    with engine.connect() as blocker:
        transaction = blocker.begin()
        blocker.execute(text("LOCK TABLE attempt IN ROW EXCLUSIVE MODE"))
        try:
            result = run_alembic(
                settings,
                "-x",
                "lock_timeout_ms=100",
                "upgrade",
                "0034",
                environment="development",
                timeout_s=20,
            )
            assert result.returncode != 0
            assert "lock ocupado em 3 tentativas" in result.stderr
        finally:
            transaction.rollback()
    assert db_version(settings) == "0033"
    with engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT indisvalid FROM pg_index WHERE indexrelid="
                    "'attempt_id_generation_key'::regclass"
                )
            ).scalar_one()
            is False
        )
    run_migrations(settings, "0034")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT indisvalid FROM pg_index WHERE indexrelid="
                    "'attempt_id_generation_key'::regclass"
                )
            ).scalar_one()
            is True
        )
