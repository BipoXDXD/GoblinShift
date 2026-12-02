"""Cauda503: constraints NOT VALID e validação sem reparo de valores.

O legado é semeado em0032, antes das constraints próprias da cauda.
"""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations

pytestmark = pytest.mark.integration

CONSTRAINTS = ["stored_object_attempt_id_fkey", "stored_object_attempt_generation_check"]
OBJECTS = ["orphan", "divergent", "no_generation", "generation_only", "intact"]


@pytest.fixture
def engine(db_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(db_settings)
    yield engine
    engine.dispose()
    run_migrations(db_settings, "base")
    run_migrations(db_settings, "head")


def at_0032(settings: Settings) -> None:
    """Leva o schema a 0032 venha ele de baixo (banco novo) ou de cima (head)."""
    run_migrations(settings, "0032")
    downgrade_migrations(settings, "0032")


def new_attempt(conn: Connection, generation: int) -> tuple[UUID, UUID]:
    """Conta nova com uma Run terminal e uma tentativa encerrada; devolve `(owner, attempt_id)`."""
    owner: UUID = conn.execute(
        text(
            "INSERT INTO app_user (issuer, subject, display_name) "
            "VALUES ('teste', gen_random_uuid()::text, 'Ana') RETURNING id"
        )
    ).scalar_one()
    run_id = conn.execute(
        text(
            "INSERT INTO run (owner_id, recipe_id, recipe_version, executor_digest, limits, "
            "status, error_code, queue_expires_at, finished_at) "
            "VALUES (:owner, 'csv-janitor', 1, 'sha256:0', '{}', 'failed', 'INFRA_POISON', "
            "now(), now()) RETURNING id"
        ),
        {"owner": owner},
    ).scalar_one()
    attempt_id: UUID = conn.execute(
        text(
            "INSERT INTO attempt (run_id, number, generation, container_name, lease_expires_at, "
            "ended_at) VALUES (:run, 1, :generation, gen_random_uuid()::text, now(), now()) "
            "RETURNING id"
        ),
        {"run": run_id, "generation": generation},
    ).scalar_one()
    return owner, attempt_id


def new_object(
    conn: Connection, owner: UUID, attempt_id: UUID | None, generation: int | None
) -> UUID:
    object_id: UUID = conn.execute(
        text(
            "INSERT INTO stored_object (owner_id, storage_key, attempt_id, generation) "
            "VALUES (:owner, gen_random_uuid()::text, :attempt, :generation) RETURNING id"
        ),
        {"owner": owner, "attempt": attempt_id, "generation": generation},
    ).scalar_one()
    return object_id


def pairs(engine: Engine, objects: list[UUID]) -> dict[UUID, tuple[UUID | None, int | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, attempt_id, generation FROM stored_object WHERE id = ANY(:objects)"),
            {"objects": objects},
        ).all()
    return {row.id: (row.attempt_id, row.generation) for row in rows}


def validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT conname, convalidated FROM pg_constraint WHERE conname = ANY(:names)"),
            {"names": CONSTRAINTS},
        ).all()
    return {row.conname: row.convalidated for row in rows}


def seed_legacy(settings: Settings, engine: Engine) -> dict[str, UUID]:
    """Na 0032, sem FK nem CHECK: um objeto por regra do reparo e um já correto."""
    at_0032(settings)
    missing_attempt = uuid4()
    with engine.begin() as conn:
        owner, attempt_id = new_attempt(conn, generation=2)
        return {
            "attempt": attempt_id,
            "missing_attempt": missing_attempt,
            "orphan": new_object(conn, owner, missing_attempt, 1),
            "divergent": new_object(conn, owner, attempt_id, 1),
            "no_generation": new_object(conn, owner, attempt_id, None),
            "generation_only": new_object(conn, owner, None, 3),
            "intact": new_object(conn, owner, attempt_id, 2),
        }


def test_0035_cria_as_constraints_sem_validar_nem_mexer_no_legado(
    db_settings: Settings, engine: Engine
) -> None:
    seeded = seed_legacy(db_settings, engine)

    run_migrations(db_settings, "0035")

    assert validated(engine) == dict.fromkeys(CONSTRAINTS, False)
    attempt_id = seeded["attempt"]
    assert pairs(engine, [seeded[name] for name in OBJECTS]) == {
        seeded["orphan"]: (seeded["missing_attempt"], 1),
        seeded["divergent"]: (attempt_id, 1),
        seeded["no_generation"]: (attempt_id, None),
        seeded["generation_only"]: (None, 3),
        seeded["intact"]: (attempt_id, 2),
    }


def test_0038_recusa_legado_sem_alterar_valores(db_settings: Settings, engine: Engine) -> None:
    seeded = seed_legacy(db_settings, engine)
    ids = [seeded[name] for name in OBJECTS]
    before = pairs(engine, ids)
    run_migrations(db_settings, "0035")

    with pytest.raises(IntegrityError):
        run_migrations(db_settings, "0038")

    assert pairs(engine, ids) == before
    assert validated(engine) == dict.fromkeys(CONSTRAINTS, False)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0037"


def test_0038_valida_par_correto_sem_reescrever(db_settings: Settings, engine: Engine) -> None:
    at_0032(db_settings)
    with engine.begin() as conn:
        owner, attempt_id = new_attempt(conn, generation=2)
        object_id = new_object(conn, owner, attempt_id, 2)
    before = pairs(engine, [object_id])
    run_migrations(db_settings, "0038")
    assert validated(engine) == dict.fromkeys(CONSTRAINTS, True)
    assert pairs(engine, [object_id]) == before
