"""Reuso zero-copy de artefato `output` como entrada de upload (ADR 007)."""

import hashlib
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.capacity.tables import resource_reservation
from goblinshift.files import uploads as uploads_module
from goblinshift.files.artifacts import (
    commit_candidate,
    create_candidate_object,
    open_for_download,
    publish_artifact,
    request_artifacts_deletion,
)
from goblinshift.files.errors import (
    ArtifactNotFoundError,
    DailyUploadLimitError,
    InvalidUploadRequestError,
    LiveUploadLimitError,
    UploadRequestKeyReusedError,
)
from goblinshift.files.limits import READY_UPLOAD_TTL, UPLOAD_REQUEST_KEY_TTL
from goblinshift.files.retention import expire_unused_uploads, purge_deleted_objects
from goblinshift.files.states import ArtifactRole, Availability, ObjectState, UploadState
from goblinshift.files.storage import FileStorage
from goblinshift.files.tables import artifact, stored_object, upload
from goblinshift.files.uploads import (
    ArtifactReuseConflictError,
    _reuse_body_hash,
    _reused_upload_name,
    get_upload,
    lock_ready_uploads,
    request_deletion,
    reuse_artifact_as_upload,
)
from goblinshift.platform.db import unit_of_work
from tests.capacity.support import account_reserved
from tests.files.support import create_attempt, create_user, ready_upload


def _publish_role(
    factory: sessionmaker[Session],
    storage: FileStorage,
    owner: uuid.UUID,
    role: ArtifactRole,
    content: bytes = b"conteudo",
    file_name: str = "saida.csv",
    *,
    source_artifact_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    run_id, attempt_id = create_attempt(factory, owner)
    with unit_of_work(factory) as session:
        candidate = create_candidate_object(session, owner, run_id, attempt_id, generation=1)
    sha256, size = storage.create_exclusive(
        candidate.storage_key, [content], max_bytes=max(len(content), 1)
    )
    with unit_of_work(factory) as session:
        commit_candidate(session, owner, candidate.object_id, sha256, size)
        view = publish_artifact(
            session,
            owner,
            candidate.object_id,
            role,
            file_name,
            source_artifact_id=source_artifact_id,
        )
    return view.id, candidate.object_id, candidate.storage_key


def _object_reservation_count(factory: sessionmaker[Session], object_id: uuid.UUID) -> int:
    with factory() as session:
        count: int = session.execute(
            select(func.count())
            .select_from(resource_reservation)
            .where(
                resource_reservation.c.holder_kind == "object",
                resource_reservation.c.holder_id == object_id,
                resource_reservation.c.released_at.is_(None),
            )
        ).scalar_one()
    return count


def _storage_files(storage: FileStorage) -> list[str]:
    return sorted(str(p.relative_to(storage.root)) for p in storage.root.rglob("*") if p.is_file())


# --- Testes unitários puros (sem banco/Docker) --------------------------------------------------


def test_reused_upload_name_sanitiza_caminhos_e_limites() -> None:
    artifact_id = uuid.uuid4()

    assert _reused_upload_name(artifact_id, "saida.csv", None) == "saida.csv"
    assert _reused_upload_name(artifact_id, "images/Foto.png", None) == "Foto.png"
    assert _reused_upload_name(artifact_id, "sub\\pasta\\dado.txt", None) == "dado.txt"
    assert _reused_upload_name(artifact_id, None, None) == f"output-{artifact_id}"
    assert _reused_upload_name(artifact_id, "..", None) == f"output-{artifact_id}"
    oversized = "a" * 260 + ".jpg"
    sanitized = _reused_upload_name(artifact_id, oversized, None)
    assert len(sanitized) <= 255
    assert sanitized.endswith(".jpg")
    assert _reused_upload_name(artifact_id, "images/Foto.png", "custom.png") == "custom.png"


def test_reuse_body_hash_distingue_artefato_e_nome() -> None:
    first = uuid.uuid4()
    second = uuid.uuid4()

    assert _reuse_body_hash(first, None) == _reuse_body_hash(first, None)
    assert _reuse_body_hash(first, None) != _reuse_body_hash(second, None)
    assert _reuse_body_hash(first, None) != _reuse_body_hash(first, "a.csv")
    assert _reuse_body_hash(first, "a.csv") != _reuse_body_hash(first, "b.csv")


@pytest.mark.parametrize(
    "bad_name",
    ["", ".", "..", "a/b", "../x", "a\\b", "a\x00b", "a\x7fb", "\ud800", "x" * 256],
)
def test_override_de_nome_invalido_recusa_antes_do_banco(bad_name: str) -> None:
    with pytest.raises(InvalidUploadRequestError) as error:
        reuse_artifact_as_upload(None, uuid.uuid4(), uuid.uuid4(), filename=bad_name)  # type: ignore[arg-type]

    assert error.value.field == "filename"


# --- Integração com PostgreSQL real -----------------------------------------------------------


@pytest.mark.integration
def test_reuso_zero_copy_compartilha_objeto_e_nao_duplica_reserva(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    content = b"a,b\n1,2\n"
    artifact_id, object_id, storage_key = _publish_role(
        factory, storage, owner, ArtifactRole.OUTPUT, content=content, file_name="images/limpo.csv"
    )
    files_before = _storage_files(storage)
    reserved_before = account_reserved(factory, owner)
    reservations_before = _object_reservation_count(factory, object_id)

    with unit_of_work(factory) as session:
        view, replayed = reuse_artifact_as_upload(session, owner, artifact_id)

    assert not replayed
    assert view.state is UploadState.READY
    assert view.availability is Availability.AVAILABLE
    assert view.original_name == "limpo.csv"
    assert view.expected_size == len(content)
    assert view.size_bytes == len(content)
    assert view.sha256 == hashlib.sha256(content).digest()
    assert view.ready_at is not None
    assert view.expires_at - view.created_at == READY_UPLOAD_TTL
    assert _storage_files(storage) == files_before
    assert account_reserved(factory, owner) == reserved_before
    assert _object_reservation_count(factory, object_id) == reservations_before
    with factory() as session:
        row_obj_id, row_key = session.execute(
            select(upload.c.object_id, stored_object.c.storage_key)
            .join(stored_object, stored_object.c.id == upload.c.object_id)
            .where(upload.c.id == view.id)
        ).one()
    assert row_obj_id == object_id
    assert row_key == storage_key
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
    assert ready.object_id == object_id


@pytest.mark.integration
def test_reuso_de_artefato_do_detox_mesmo_object_id_do_upload_original(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "detox")
    original = ready_upload(factory, storage, owner, b"detox-payload")
    with factory() as session:
        original_object_id = session.execute(
            select(upload.c.object_id).where(upload.c.id == original.id)
        ).scalar_one()
    with unit_of_work(factory) as session:
        detox_artifact = publish_artifact(
            session, owner, original_object_id, ArtifactRole.OUTPUT, "detox.bin"
        )
    reserved_before = account_reserved(factory, owner)

    with unit_of_work(factory) as session:
        reused, replayed = reuse_artifact_as_upload(session, owner, detox_artifact.id)

    assert not replayed
    assert reused.id != original.id
    assert reused.size_bytes == len(b"detox-payload")
    assert account_reserved(factory, owner) == reserved_before
    assert _object_reservation_count(factory, original_object_id) == 1
    with factory() as session:
        upload_ids = list(
            session.execute(
                select(upload.c.id).where(upload.c.object_id == original_object_id)
            ).scalars()
        )
    assert set(upload_ids) == {original.id, reused.id}


@pytest.mark.integration
def test_reuso_duplo_do_mesmo_artefato_cria_dois_uploads_distintos(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "dup")
    artifact_id, object_id, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT)
    reserved_before = account_reserved(factory, owner)
    reservations_before = _object_reservation_count(factory, object_id)

    with unit_of_work(factory) as session:
        first, _ = reuse_artifact_as_upload(session, owner, artifact_id, filename="um.csv")
    with unit_of_work(factory) as session:
        second, _ = reuse_artifact_as_upload(session, owner, artifact_id, filename="dois.csv")

    assert first.id != second.id
    assert (first.original_name, second.original_name) == ("um.csv", "dois.csv")
    assert account_reserved(factory, owner) == reserved_before
    assert _object_reservation_count(factory, object_id) == reservations_before


@pytest.mark.integration
def test_exclusao_independente_entre_artefato_e_upload_reutilizado_adr_007(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "adr007")
    art_a, obj_a, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"aaa")
    with unit_of_work(factory) as session:
        upload_a, _ = reuse_artifact_as_upload(session, owner, art_a)

    # Excluir o artefato mantém o upload reutilizado legível e o objeto committed.
    with unit_of_work(factory) as session:
        request_artifacts_deletion(session, owner, [art_a])
    with factory() as session:
        assert get_upload(session, owner, upload_a.id).availability is Availability.AVAILABLE
        assert (
            session.execute(
                select(stored_object.c.state).where(stored_object.c.id == obj_a)
            ).scalar_one()
            == ObjectState.COMMITTED
        )
    assert purge_deleted_objects(factory(), storage).objects == 0

    # Excluir o upload reutilizado de outro artefato mantém o artefato baixável.
    art_b, obj_b, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"bbb")
    with unit_of_work(factory) as session:
        upload_b, _ = reuse_artifact_as_upload(session, owner, art_b)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, upload_b.id)
    with unit_of_work(factory) as session:
        ticket = open_for_download(session, owner, art_b)
    assert ticket.size_bytes == 3
    with factory() as session:
        assert (
            session.execute(
                select(stored_object.c.state).where(stored_object.c.id == obj_b)
            ).scalar_one()
            == ObjectState.COMMITTED
        )

    # Só quando ambos são excluídos o objeto pede remoção.
    with unit_of_work(factory) as session:
        request_artifacts_deletion(session, owner, [art_b])
    with factory() as session:
        assert (
            session.execute(
                select(stored_object.c.state).where(stored_object.c.id == obj_b)
            ).scalar_one()
            == ObjectState.DELETE_REQUESTED
        )


@pytest.mark.integration
def test_bola_e_artefato_inexistente_levantam_not_found(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "owner")
    other = create_user(factory, "other")
    artifact_id, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT)

    for missing in (uuid.uuid4(), artifact_id):
        caller = owner if missing != artifact_id else other
        with pytest.raises(ArtifactNotFoundError), unit_of_work(factory) as session:
            reuse_artifact_as_upload(session, caller, missing)


@pytest.mark.integration
@pytest.mark.parametrize(
    "role",
    [
        ArtifactRole.PREVIEW,
        ArtifactRole.SOURCE_PREVIEW,
        ArtifactRole.REPORT,
        ArtifactRole.MANIFEST,
        ArtifactRole.PACKAGE,
    ],
)
def test_artefato_nao_output_e_recusado_com_conflito(
    factory: sessionmaker[Session], storage: FileStorage, role: ArtifactRole
) -> None:
    owner = create_user(factory, "roles")
    source_id: uuid.UUID | None = None
    if role in (ArtifactRole.PREVIEW, ArtifactRole.SOURCE_PREVIEW):
        source_id, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT)
    artifact_id, _, _ = _publish_role(factory, storage, owner, role, source_artifact_id=source_id)

    with pytest.raises(ArtifactReuseConflictError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, artifact_id)


@pytest.mark.integration
@pytest.mark.parametrize(
    "change",
    [
        {"deleted_at": func.now()},
        {"expires_at": func.now() - timedelta(seconds=1)},
    ],
)
def test_artefato_excluido_ou_expirado_e_recusado_com_conflito(
    factory: sessionmaker[Session], storage: FileStorage, change: dict[str, object]
) -> None:
    owner = create_user(factory, "stale")
    artifact_id, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT)
    with unit_of_work(factory) as session:
        session.execute(update(artifact).where(artifact.c.id == artifact_id).values(**change))

    with pytest.raises(ArtifactReuseConflictError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, artifact_id)


@pytest.mark.integration
@pytest.mark.parametrize(
    "obj_state",
    [ObjectState.DELETE_REQUESTED, ObjectState.DELETED, ObjectState.MISSING],
)
def test_objeto_nao_committed_e_recusado_com_conflito(
    factory: sessionmaker[Session], storage: FileStorage, obj_state: ObjectState
) -> None:
    owner = create_user(factory, "objstate")
    artifact_id, object_id, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT)
    with unit_of_work(factory) as session:
        session.execute(
            update(stored_object)
            .where(stored_object.c.id == object_id)
            .values(state=obj_state.value)
        )

    with pytest.raises(ArtifactReuseConflictError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, artifact_id)


@pytest.mark.integration
def test_idempotencia_replay_e_conflito(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "idem")
    art_1, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"1")
    art_2, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"2")
    key = "k" * 16

    with unit_of_work(factory) as session:
        first, replayed_1 = reuse_artifact_as_upload(
            session, owner, art_1, filename="a.csv", idempotency_key=key
        )
    with unit_of_work(factory) as session:
        second, replayed_2 = reuse_artifact_as_upload(
            session, owner, art_1, filename="a.csv", idempotency_key=key
        )

    assert (replayed_1, replayed_2) == (False, True)
    assert second.id == first.id

    with pytest.raises(UploadRequestKeyReusedError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, art_1, filename="b.csv", idempotency_key=key)
    with pytest.raises(UploadRequestKeyReusedError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, art_2, filename="a.csv", idempotency_key=key)

    # Mesmo excluído depois, o replay devolve o mesmo upload (com availability=deleted).
    with unit_of_work(factory) as session:
        request_deletion(session, owner, first.id)
    with unit_of_work(factory) as session:
        after_delete, replayed_3 = reuse_artifact_as_upload(
            session, owner, art_1, filename="a.csv", idempotency_key=key
        )
    assert replayed_3 is True
    assert after_delete.id == first.id
    assert after_delete.availability is Availability.DELETED

    # Chave vencida cria novo upload.
    with unit_of_work(factory) as session:
        session.execute(
            update(upload)
            .where(upload.c.id == first.id)
            .values(created_at=func.now() - UPLOAD_REQUEST_KEY_TTL - timedelta(seconds=1))
        )
    with unit_of_work(factory) as session:
        fresh, replayed_4 = reuse_artifact_as_upload(
            session, owner, art_1, filename="a.csv", idempotency_key=key
        )
    assert replayed_4 is False
    assert fresh.id != first.id


@pytest.mark.integration
def test_tetos_de_uploads_vivos_e_diarios_sao_aplicados(
    factory: sessionmaker[Session], storage: FileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = create_user(factory, "limits")
    art_1, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"1")
    art_2, _, _ = _publish_role(factory, storage, owner, ArtifactRole.OUTPUT, b"2")

    monkeypatch.setattr(uploads_module, "MAX_LIVE_UPLOADS_PER_ACCOUNT", 1)
    with unit_of_work(factory) as session:
        first, _ = reuse_artifact_as_upload(session, owner, art_1)
    with pytest.raises(LiveUploadLimitError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, art_2)

    # Expirar o upload vivo libera vaga de vivos, mas o teto diário continua contando.
    with unit_of_work(factory) as session:
        session.execute(
            update(upload)
            .where(upload.c.id == first.id)
            .values(expires_at=func.now() - timedelta(seconds=1))
        )
    with factory() as session:
        assert expire_unused_uploads(session) == 1

    monkeypatch.setattr(uploads_module, "MAX_LIVE_UPLOADS_PER_ACCOUNT", 10)
    monkeypatch.setattr(uploads_module, "MAX_UPLOADS_CREATED_PER_DAY", 1)
    with pytest.raises(DailyUploadLimitError), unit_of_work(factory) as session:
        reuse_artifact_as_upload(session, owner, art_2)
