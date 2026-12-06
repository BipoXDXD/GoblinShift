"""Expand/validate de `source_preview` e reuso em `upload` (0047/0048)."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import CheckConstraint, Engine, Index, UniqueConstraint, text
from sqlalchemy.exc import IntegrityError

from goblinshift.files.states import ArtifactRole
from goblinshift.files.tables import artifact, upload
from goblinshift.platform.db import make_engine
from goblinshift.platform.settings import Settings
from tests.conftest import downgrade_migrations, run_migrations
from tests.run_finish_migration_support import at_revision
from tests.schema_snapshot import schema_snapshot

CHECKS = {
    "artifact_role_check",
    "artifact_preview_source_check",
}


def test_schema_declara_source_preview_e_indice_nao_unico_em_upload() -> None:
    assert ArtifactRole.SOURCE_PREVIEW.value == "source_preview"
    assert [role.value for role in ArtifactRole] == [
        "output",
        "report",
        "manifest",
        "package",
        "preview",
        "source_preview",
    ]
    assert upload.c.object_id.unique is not True
    upload_indexes = {str(idx.name): idx for idx in upload.indexes if idx.name is not None}
    assert "upload_object_id_idx" in upload_indexes
    idx = upload_indexes["upload_object_id_idx"]
    assert isinstance(idx, Index)
    assert not idx.unique
    assert [col.name for col in idx.columns] == ["object_id"]
    unique_cols = [
        [col.name for col in c.columns]
        for c in upload.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["object_id"] not in unique_cols

    checks = {
        str(c.name): str(c.sqltext)
        for c in artifact.constraints
        if isinstance(c, CheckConstraint) and c.name is not None
    }
    assert "'source_preview'" in checks["artifact_role_check"]
    assert "IN ('preview', 'source_preview')" in checks["artifact_preview_source_check"]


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


def _validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint WHERE conname IN "
                "('artifact_role_check', 'artifact_preview_source_check')"
            )
        )
        return {row.conname: row.convalidated for row in rows}


def _owner(engine: Engine) -> UUID:
    with engine.begin() as connection:
        value: UUID = connection.execute(
            text(
                "INSERT INTO app_user (issuer, subject, display_name) "
                "VALUES ('teste', gen_random_uuid()::text, 'Conta de teste') RETURNING id"
            )
        ).scalar_one()
    return value


def _object(engine: Engine, owner_id: UUID) -> UUID:
    with engine.begin() as connection:
        value: UUID = connection.execute(
            text(
                "INSERT INTO stored_object (owner_id, storage_key, state, sha256, size_bytes, "
                "committed_at) VALUES (:owner, gen_random_uuid()::text, 'committed', "
                "decode(repeat('00', 32), 'hex'), 1, now()) RETURNING id"
            ),
            {"owner": owner_id},
        ).scalar_one()
    return value


def _insert_upload(engine: Engine, owner_id: UUID, object_id: UUID) -> UUID:
    with engine.begin() as connection:
        value: UUID = connection.execute(
            text(
                "INSERT INTO upload (owner_id, object_id, original_name, expected_size, state, "
                "expires_at) VALUES (:owner, :object, 'entrada.png', 1, 'ready', "
                "now() + interval '1 hour') RETURNING id"
            ),
            {"owner": owner_id, "object": object_id},
        ).scalar_one()
    return value


def _insert_artifact(
    engine: Engine,
    owner_id: UUID,
    object_id: UUID,
    role: str,
    *,
    source_artifact_id: UUID | None = None,
) -> UUID:
    with engine.begin() as connection:
        value: UUID = connection.execute(
            text(
                "INSERT INTO artifact (owner_id, object_id, role, file_name, expires_at, "
                "source_artifact_id) VALUES (:owner, :object, :role, 'saida.jpg', "
                "now() + interval '48 hours', :source) RETURNING id"
            ),
            {
                "owner": owner_id,
                "object": object_id,
                "role": role,
                "source": source_artifact_id,
            },
        ).scalar_one()
    return value


@pytest.mark.integration
def test_expand_not_valid_reuso_e_validate_em_0047_e_0048(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0046")
    assert _validated(engine) == dict.fromkeys(CHECKS, True)
    owner_id = _owner(engine)
    shared_obj = _object(engine, owner_id)
    _insert_upload(engine, owner_id, shared_obj)
    with pytest.raises(IntegrityError):
        _insert_upload(engine, owner_id, shared_obj)

    output_id = _insert_artifact(engine, owner_id, _object(engine, owner_id), "output")

    run_migrations(db_settings, "0047")
    assert _validated(engine) == dict.fromkeys(CHECKS, False)

    # Múltiplos uploads para o mesmo objeto são aceitos já na 0047.
    _insert_upload(engine, owner_id, shared_obj)

    # source_preview exige source_artifact_id, e é aceito com ele.
    _insert_artifact(
        engine,
        owner_id,
        _object(engine, owner_id),
        "source_preview",
        source_artifact_id=output_id,
    )
    with pytest.raises(IntegrityError):
        _insert_artifact(engine, owner_id, _object(engine, owner_id), "source_preview")

    run_migrations(db_settings, "0048")
    assert _validated(engine) == dict.fromkeys(CHECKS, True)


@pytest.mark.integration
def test_downgrade_sem_dados_novos_restaura_0046(db_settings: Settings, engine: Engine) -> None:
    at_revision(db_settings, "0048")
    downgrade_migrations(db_settings, "0047")
    assert _validated(engine) == dict.fromkeys(CHECKS, False)
    downgrade_migrations(db_settings, "0046")
    assert _validated(engine) == dict.fromkeys(CHECKS, True)
    owner_id = _owner(engine)
    output_id = _insert_artifact(engine, owner_id, _object(engine, owner_id), "output")
    with pytest.raises(IntegrityError):
        _insert_artifact(
            engine,
            owner_id,
            _object(engine, owner_id),
            "source_preview",
            source_artifact_id=output_id,
        )
    run_migrations(db_settings, "0048")
    assert _validated(engine) == dict.fromkeys(CHECKS, True)


@pytest.mark.integration
def test_downgrade_com_source_preview_aborta_sem_perda(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0048")
    owner_id = _owner(engine)
    output_id = _insert_artifact(engine, owner_id, _object(engine, owner_id), "output")
    _insert_artifact(
        engine,
        owner_id,
        _object(engine, owner_id),
        "source_preview",
        source_artifact_id=output_id,
    )
    with pytest.raises(IntegrityError):
        downgrade_migrations(db_settings, "0046")
    with engine.connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM artifact WHERE role = 'source_preview'")
        ).scalar_one()
        assert count == 1


@pytest.mark.integration
def test_downgrade_com_upload_reusado_aborta_sem_perda(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0048")
    owner_id = _owner(engine)
    shared_obj = _object(engine, owner_id)
    _insert_upload(engine, owner_id, shared_obj)
    _insert_upload(engine, owner_id, shared_obj)
    with pytest.raises(IntegrityError):
        downgrade_migrations(db_settings, "0046")
    with engine.connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM upload WHERE object_id = :obj"), {"obj": shared_obj}
        ).scalar_one()
        assert count == 2


@pytest.mark.integration
def test_upgrade_incremental_e_instalacao_nova_convergem_em_0048(
    db_settings: Settings, engine: Engine
) -> None:
    at_revision(db_settings, "0046")
    run_migrations(db_settings, "0048")
    with engine.connect() as connection:
        upgraded = schema_snapshot(connection, "public")
    downgrade_migrations(db_settings, "base")
    run_migrations(db_settings, "0048")
    with engine.connect() as connection:
        assert schema_snapshot(connection, "public") == upgraded
