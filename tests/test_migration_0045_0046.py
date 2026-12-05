"""Expand/validate das duas classes de janela, sem perda no downgrade incompatível."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations
from tests.run_finish_migration_support import at_revision
from tests.schema_snapshot import schema_snapshot

pytestmark = pytest.mark.integration
CHECKS = {
    "channel_request_window_request_class_check",
    "request_window_request_class_check",
}


@pytest.fixture
def engine(db_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(db_settings)
    run_migrations(db_settings, "head")
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE app_user CASCADE"))
    try:
        yield engine
    finally:
        with engine.begin() as connection:
            connection.execute(text("TRUNCATE app_user CASCADE"))
        run_migrations(db_settings, "head")
        engine.dispose()


def validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint WHERE conname IN "
                "('channel_request_window_request_class_check','request_window_request_class_check')"
            )
        )
        return {row.conname: row.convalidated for row in rows}


def owner(engine: Engine) -> UUID:
    with engine.begin() as connection:
        value: UUID = connection.execute(
            text(
                "INSERT INTO app_user (issuer, subject, display_name) "
                "VALUES ('teste', gen_random_uuid()::text, 'Conta de teste') RETURNING id"
            )
        ).scalar_one()
    return value


def insert_window(engine: Engine, user_id: UUID, request_class: str, *, channel: bool) -> None:
    sql = (
        "INSERT INTO channel_request_window "
        "(owner_id, channel, request_class, window_start, request_count) "
        "VALUES (:owner, 'session', :request_class, date_trunc('minute', now()), 1)"
        if channel
        else "INSERT INTO request_window (owner_id, request_class, window_start, request_count) "
        "VALUES (:owner, :request_class, date_trunc('minute', now()), 1)"
    )
    with engine.begin() as connection:
        connection.execute(text(sql), {"owner": user_id, "request_class": request_class})


def test_expand_not_valid_e_validate_preservam_classes_antigas(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0044")
    assert validated(engine) == dict.fromkeys(CHECKS, True)
    user_id = owner(engine)
    for channel in (False, True):
        insert_window(engine, user_id, "read", channel=channel)
    run_migrations(db_settings, "0045")
    assert validated(engine) == dict.fromkeys(CHECKS, False)
    for channel in (False, True):
        insert_window(engine, user_id, "telemetry", channel=channel)
        insert_window(engine, user_id, "command", channel=channel)
        with pytest.raises(IntegrityError):
            insert_window(engine, user_id, "unknown", channel=channel)
    run_migrations(db_settings, "0046")
    assert validated(engine) == dict.fromkeys(CHECKS, True)


def test_downgrade_sem_telemetria_restaura_catalogo_anterior(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0046")
    downgrade_migrations(db_settings, "0045")
    assert validated(engine) == dict.fromkeys(CHECKS, False)
    downgrade_migrations(db_settings, "0044")
    assert validated(engine) == dict.fromkeys(CHECKS, True)
    user_id = owner(engine)
    for channel in (False, True):
        with pytest.raises(IntegrityError):
            insert_window(engine, user_id, "telemetry", channel=channel)
    run_migrations(db_settings, "0046")
    assert validated(engine) == dict.fromkeys(CHECKS, True)


@pytest.mark.parametrize("channel", [False, True])
def test_downgrade_com_telemetria_aborta_sem_apagar_linha(
    db_settings: Settings, engine: Engine, channel: bool
) -> None:
    at_revision(db_settings, "0046")
    insert_window(engine, owner(engine), "telemetry", channel=channel)
    with pytest.raises(IntegrityError):
        downgrade_migrations(db_settings, "0044")
    assert validated(engine) == dict.fromkeys(CHECKS, False)
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == "0045"
        )
        statement = (
            "SELECT count(*) FROM channel_request_window WHERE request_class='telemetry'"
            if channel
            else "SELECT count(*) FROM request_window WHERE request_class='telemetry'"
        )
        assert connection.execute(text(statement)).scalar_one() == 1


def test_upgrade_incremental_e_instalacao_nova_convergem(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0044")
    run_migrations(db_settings, "0046")
    with engine.connect() as connection:
        upgraded = schema_snapshot(connection, "public")
    downgrade_migrations(db_settings, "base")
    run_migrations(db_settings, "0046")
    with engine.connect() as connection:
        assert schema_snapshot(connection, "public") == upgraded
