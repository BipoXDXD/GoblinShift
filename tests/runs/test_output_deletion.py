"""Exclusão imediata de parâmetros, detalhes e nomes das saídas (`delete_run_outputs`, #442)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.files.artifacts import publish_artifact
from goblinshift.files.states import ArtifactRole
from goblinshift.files.storage import FileStorage
from goblinshift.files.tables import artifact, upload
from goblinshift.platform.db import unit_of_work
from goblinshift.runs.output_deletion import delete_run_outputs
from goblinshift.runs.tables import run, run_input, run_output
from tests.files.support import ready_upload
from tests.runs.support import insert_finished_run, new_owner

pytestmark = pytest.mark.integration

CREATED = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def test_excluir_saidas_anula_nomes_parametros_e_detalhes(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = new_owner(factory)
    run_id = insert_finished_run(factory, owner, CREATED)
    source = ready_upload(factory, storage, owner, b"entrada")
    out_upload = ready_upload(factory, storage, owner, b"saida")
    with unit_of_work(factory) as session:
        session.execute(
            update(run).where(run.c.id == run_id).values(parameters={"filters": [{"column": "x"}]})
        )
        session.execute(
            insert(run_input).values(
                run_id=run_id,
                position=0,
                owner_id=owner,
                upload_id=source.id,
                outcome="rejected",
                error_code="CSV_STRUCTURE_INVALID",
                details={"warnings": ["ENCODING_GUESSED"], "rows_read": 3},
            )
        )
        out_object_id = session.execute(
            select(upload.c.object_id).where(upload.c.id == out_upload.id)
        ).scalar_one()
        published = publish_artifact(
            session, owner, out_object_id, ArtifactRole.OUTPUT, "resultado.csv"
        )
        session.execute(
            insert(run_output).values(
                run_id=run_id,
                position=0,
                owner_id=owner,
                artifact_id=published.id,
                logical_name="resultado.csv",
            )
        )

    with unit_of_work(factory) as session:
        delete_run_outputs(session, owner, run_id)

    with factory() as session:
        run_row = session.execute(
            select(run.c.parameters, run.c.parameters.is_(None).label("params_is_null")).where(
                run.c.id == run_id
            )
        ).one()
        input_row = session.execute(
            select(
                run_input.c.outcome,
                run_input.c.error_code,
                run_input.c.details,
                run_input.c.details.is_(None).label("details_is_null"),
            ).where(run_input.c.run_id == run_id)
        ).one()
        output_row = session.execute(
            select(run_output.c.logical_name).where(run_output.c.run_id == run_id)
        ).one()
        artifact_row = session.execute(
            select(artifact.c.file_name, artifact.c.deleted_at).where(artifact.c.id == published.id)
        ).one()

    assert run_row.parameters is None
    assert run_row.params_is_null is True
    assert input_row.outcome == "rejected"
    assert input_row.error_code is None
    assert input_row.details is None
    assert input_row.details_is_null is True
    assert output_row.logical_name is None
    assert artifact_row.file_name is None
    assert artifact_row.deleted_at is not None

    # Repetir continua idempotente.
    with unit_of_work(factory) as session:
        delete_run_outputs(session, owner, run_id)
