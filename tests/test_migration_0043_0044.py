"""Migrações 0043 e 0044: inclui e valida `TRIM_OUT_OF_RANGE` em `run_input.error_code`."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text

from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations
from tests.run_finish_migration_support import at_revision

pytestmark = pytest.mark.integration

REVISION_EXPAND = "0043"
REVISION_VALIDATE = "0044"
PREVIOUS = "0042"


@pytest.fixture
def engine(db_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(db_settings)
    yield engine
    engine.dispose()
    run_migrations(db_settings, "head")


def _constraint_validated(engine: Engine) -> bool | None:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT convalidated FROM pg_constraint "
                "WHERE conrelid = CAST('run_input' AS regclass) "
                "AND conname = 'run_input_error_code_check'"
            )
        ).scalar_one_or_none()


def test_0043_alarga_check_como_not_valid_e_0044_valida(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, PREVIOUS)
    assert _constraint_validated(engine) is True

    run_migrations(db_settings, REVISION_EXPAND)
    assert _constraint_validated(engine) is False

    run_migrations(db_settings, REVISION_VALIDATE)
    assert _constraint_validated(engine) is True


def test_downgrade_0044_para_0043_e_0042_preserva_estado_esperado(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, REVISION_VALIDATE)

    downgrade_migrations(db_settings, REVISION_EXPAND)
    assert _constraint_validated(engine) is False

    downgrade_migrations(db_settings, PREVIOUS)
    assert _constraint_validated(engine) is True

    run_migrations(db_settings, REVISION_VALIDATE)
    assert _constraint_validated(engine) is True
