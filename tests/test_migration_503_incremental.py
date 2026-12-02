"""Cauda503 de expansão: índices e novas constraints ainda NOT VALID."""

from collections.abc import Iterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations
from tests.schema_snapshot import schema_snapshot

PAIR_AND_CODES = {
    "stored_object_attempt_id_fkey",
    "stored_object_attempt_generation_check",
    "run_stop_reason_check",
    "run_error_code_check",
    "attempt_error_code_check",
    "run_input_error_code_check",
}


def test_cauda_503_e_alcancavel_de_0031_e_0032() -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    expected = ["0037", "0036", "0035", "0034", "0033"]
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


@pytest.mark.integration
def test_expand_nao_valida_e_reverte_indice_associado(
    db_settings: Settings, migration_engine: Engine
) -> None:
    engine = migration_engine
    run_migrations(db_settings, "base")
    run_migrations(db_settings, "0034")
    with engine.connect() as conn:
        before = schema_snapshot(conn, "public")
    run_migrations(db_settings, "0035")
    downgrade_migrations(db_settings, "0034", allow_lossy=False)
    with engine.connect() as conn:
        assert schema_snapshot(conn, "public") == before
    run_migrations(db_settings, "0037")
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT conname, convalidated FROM pg_constraint WHERE conname=ANY(:names)"),
            {"names": sorted(PAIR_AND_CODES)},
        ).all()
    assert dict(rows) == dict.fromkeys(PAIR_AND_CODES, False)
