"""Expiração em lote e remoção física com limitador (1.7 e 3.4)."""

import errno
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import Table, delete, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift import capacity
from goblinshift.files import retention
from goblinshift.files.artifacts import (
    commit_candidate,
    create_candidate_object,
    get_artifact,
    open_for_download,
    publish_artifact,
)
from goblinshift.files.candidates import discard_candidates
from goblinshift.files.errors import UploadGoneError, UploadNotFoundError
from goblinshift.files.limits import (
    INCOMPLETE_UPLOAD_TTL,
    MIN_INTENT_RESERVED_BYTES,
    UPLOAD_MAX_LIFETIME,
)
from goblinshift.files.objects import hold, release
from goblinshift.files.retention import (
    anonymize_deleted_uploads,
    expire_artifacts,
    expire_incomplete_uploads,
    expire_unused_uploads,
    file_removals_pending,
    next_storage_release_in,
    purge_deleted_objects,
    reconcile_capacity,
    remove_file_after_commit,
    retry_file_removals,
)
from goblinshift.files.states import ArtifactRole, Availability, HolderKind, UploadState
from goblinshift.files.storage import FileStorage, ObjectMissingError
from goblinshift.files.tables import artifact, file_removal, stored_object, upload
from goblinshift.files.uploads import (
    UploadView,
    get_upload,
    lock_ready_uploads,
    receive_content,
    request_deletion,
)
from goblinshift.platform.db import transaction_now, unit_of_work
from goblinshift.runs.tables import run
from tests.capacity.support import account_reserved, live_amount
from tests.files.support import (
    create_attempt,
    create_intent,
    create_user,
    pass_expiry_after_deletion,
    ready_upload,
)

pytestmark = pytest.mark.integration

GIB = 1024 * 1024 * 1024


def expire_row(factory: sessionmaker[Session], table: Table, row_id: uuid.UUID) -> None:
    with unit_of_work(factory) as session:
        session.execute(
            update(table)
            .where(table.c.id == row_id)
            .values(expires_at=func.now() - timedelta(seconds=1))
        )


def object_of(factory: sessionmaker[Session], upload_id: uuid.UUID) -> tuple[str, str]:
    with factory() as session:
        row = session.execute(
            select(stored_object.c.state, stored_object.c.storage_key)
            .join(upload, upload.c.object_id == stored_object.c.id)
            .where(upload.c.id == upload_id)
        ).one()
    return row.state, row.storage_key


def object_states(factory: sessionmaker[Session]) -> dict[str, int]:
    with factory() as session:
        rows = session.execute(
            select(stored_object.c.state, func.count()).group_by(stored_object.c.state)
        ).all()
    return {state: count for state, count in rows}


def seed_delete_requested(
    factory: sessionmaker[Session], owner: uuid.UUID, count: int, size_bytes: int
) -> None:
    """Objetos baratos já pedidos para exclusão, só com a linha (remover arquivo ausente é ok)."""
    with unit_of_work(factory) as session:
        session.execute(
            insert(stored_object).values(
                state="delete_requested",
                sha256=b"\x00" * 32,
                delete_requested_at=func.now(),
            ),
            [
                {"owner_id": owner, "storage_key": f"seed/{i}", "size_bytes": size_bytes}
                for i in range(count)
            ],
        )


def ready_in_use(
    factory: sessionmaker[Session], storage: FileStorage, owner: uuid.UUID, run_id: uuid.UUID
) -> UploadView:
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        hold(session, [ready.object_id], HolderKind.RUN, run_id)
    return view


# --- Uploads incompletos ----------------------------------------------------------------------


def test_upload_incompleto_vencido_perde_linha_e_objeto(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    stale = create_intent(factory, owner)
    fresh = create_intent(factory, owner)
    expire_row(factory, upload, stale.id)

    with factory() as session:
        assert expire_incomplete_uploads(session, storage).uploads == 1

    with pytest.raises(UploadNotFoundError), factory() as session:
        get_upload(session, owner, stale.id)
    with factory() as session:
        assert get_upload(session, owner, fresh.id).deleted_at is None
    assert object_states(factory) == {"pending": 1}


def test_falha_ao_apagar_um_incompleto_nao_perde_os_demais(
    factory: sessionmaker[Session], storage: FileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = create_user(factory, "a")
    for intent in (create_intent(factory, owner), create_intent(factory, owner)):
        expire_row(factory, upload, intent.id)
    attempted: list[str] = []

    def refuse_first(key: str) -> None:
        attempted.append(key)
        if len(attempted) == 1:
            raise PermissionError("disco recusou")

    monkeypatch.setattr(storage, "delete", refuse_first)

    with factory() as session:
        report = expire_incomplete_uploads(session, storage)

    assert report.uploads == 2
    assert len(set(attempted)) == 2
    # A linha já saiu: o relatório é o único jeito de quem chama contar o que ficou no disco.
    assert report.failed_keys == (attempted[0],)


def test_upload_incompleto_excluido_sai_sem_esperar_o_prazo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, intent.id)

    with factory() as session:
        assert expire_incomplete_uploads(session, storage).uploads == 1

    assert object_states(factory) == {}


# Dois blocos de 2500 bytes: o escritor fica preso entre eles, com o primeiro já no disco.
HALF_CONTENT_BYTES = 2500
CONTENT_BYTES = 2 * HALF_CONTENT_BYTES
WRITER_TIMEOUT_S = 10


@dataclass
class BlockedWriter:
    first_chunk_sent: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    error: BaseException | None = None


class FakeClock:
    """Relógio monotônico do escritor, que só anda quando o teste manda."""

    def __init__(self) -> None:
        self._now = 0.0

    def __call__(self) -> float:
        return self._now

    def advance(self, by: timedelta) -> None:
        self._now += by.total_seconds()


@contextmanager
def blocked_writer(
    factory: sessionmaker[Session],
    storage: FileStorage,
    owner: uuid.UUID,
    upload_id: uuid.UUID,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[BlockedWriter]:
    """Escritor numa thread, preso no meio da transferência até o bloco `with` terminar."""
    writer = BlockedWriter()

    def chunks() -> Iterator[bytes]:
        yield b"a" * HALF_CONTENT_BYTES
        writer.first_chunk_sent.set()
        writer.release.wait(timeout=WRITER_TIMEOUT_S)
        yield b"b" * HALF_CONTENT_BYTES

    def write() -> None:
        try:
            with factory() as session:
                receive_content(session, storage, owner, upload_id, chunks(), clock=clock)
        except BaseException as error:  # conferida pelo teste em `writer.error`
            writer.error = error

    writer.thread = threading.Thread(target=write, daemon=True)
    writer.thread.start()
    try:
        assert writer.first_chunk_sent.wait(timeout=WRITER_TIMEOUT_S)
        yield writer
    finally:
        writer.release.set()
        writer.thread.join(timeout=WRITER_TIMEOUT_S)
    assert not writer.thread.is_alive(), "o escritor não terminou"


def upload_state(factory: sessionmaker[Session], upload_id: uuid.UUID) -> str:
    with factory() as session:
        state: str = session.execute(
            select(upload.c.state).where(upload.c.id == upload_id)
        ).scalar_one()
    return state


def test_upload_recebendo_excluido_mantem_linha_e_reserva_ate_o_escritor_terminar(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=CONTENT_BYTES)

    with blocked_writer(factory, storage, owner, intent.id) as writer:
        with unit_of_work(factory) as session:
            request_deletion(session, owner, intent.id)
        with factory() as session:
            assert expire_incomplete_uploads(session, storage).uploads == 0
        assert (
            live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) == MIN_INTENT_RESERVED_BYTES
        )

    assert isinstance(writer.error, UploadGoneError)


def test_escritor_que_perde_a_vez_apaga_o_arquivo_marca_failed_e_libera_a_reserva(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=CONTENT_BYTES)
    _, storage_key = object_of(factory, intent.id)

    with (
        blocked_writer(factory, storage, owner, intent.id) as writer,
        unit_of_work(factory) as session,
    ):
        request_deletion(session, owner, intent.id)

    assert isinstance(writer.error, UploadGoneError)
    assert upload_state(factory, intent.id) == UploadState.FAILED
    assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) is None
    assert account_reserved(factory, owner) == 0
    with pytest.raises(ObjectMissingError):
        storage.stat(storage_key)
    with factory() as session:
        assert expire_incomplete_uploads(session, storage).uploads == 1


def test_upload_recebendo_vencido_sai_pela_retencao_mesmo_com_escritor_preso(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=CONTENT_BYTES)
    _, storage_key = object_of(factory, intent.id)
    clock = FakeClock()

    # Escritor preso (ou morto) esperando o cliente: o arquivo parcial não cresce, e o vencimento
    # é o limite para a reserva dele.
    with blocked_writer(factory, storage, owner, intent.id, clock) as writer:
        expire_row(factory, upload, intent.id)
        clock.advance(INCOMPLETE_UPLOAD_TTL)
        with factory() as session:
            assert expire_incomplete_uploads(session, storage).uploads == 1
        assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) is None

    # Ao acordar depois do vencimento, ele não grava o bloco seguinte e apaga o parcial.
    assert isinstance(writer.error, UploadGoneError)
    with pytest.raises(ObjectMissingError):
        storage.stat(storage_key)
    assert list(storage.root.rglob("*.part")) == []


def test_escritor_que_passa_do_vencimento_para_e_so_libera_a_reserva_junto_com_o_arquivo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=CONTENT_BYTES)
    _, storage_key = object_of(factory, intent.id)
    clock = FakeClock()

    with blocked_writer(factory, storage, owner, intent.id, clock) as writer:
        clock.advance(INCOMPLETE_UPLOAD_TTL)
        assert (
            live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) == MIN_INTENT_RESERVED_BYTES
        )

    assert isinstance(writer.error, UploadGoneError)
    assert upload_state(factory, intent.id) == UploadState.FAILED
    assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) is None
    assert account_reserved(factory, owner) == 0
    with pytest.raises(ObjectMissingError):
        storage.stat(storage_key)
    assert list(storage.root.rglob("*.part")) == []


def test_falha_ao_apagar_no_escritor_mantem_a_reserva_ate_o_vencimento(
    factory: sessionmaker[Session], storage: FileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=CONTENT_BYTES)
    _, storage_key = object_of(factory, intent.id)
    delete_from_disk = storage.delete

    with blocked_writer(factory, storage, owner, intent.id) as writer:
        with unit_of_work(factory) as session:
            request_deletion(session, owner, intent.id)

        def refuse_in_writer(key: str) -> None:
            if threading.current_thread() is writer.thread:
                raise OSError(errno.EIO, "disco recusou")
            delete_from_disk(key)

        monkeypatch.setattr(storage, "delete", refuse_in_writer)

    assert isinstance(writer.error, OSError)
    assert upload_state(factory, intent.id) == UploadState.RECEIVING
    assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) == MIN_INTENT_RESERVED_BYTES
    # O arquivo segue ocupando disco com a reserva; a retenção leva os dois no vencimento.
    expire_row(factory, upload, intent.id)
    with factory() as session:
        assert expire_incomplete_uploads(session, storage).uploads == 1
    assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) is None
    with pytest.raises(ObjectMissingError):
        storage.stat(storage_key)


# --- Uploads prontos sem uso ------------------------------------------------------------------


def test_upload_pronto_vencido_sem_uso_e_excluido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    expire_row(factory, upload, view.id)

    with factory() as session:
        assert expire_unused_uploads(session) == 1

    with factory() as session:
        assert get_upload(session, owner, view.id).deleted_at is not None
    assert object_of(factory, view.id)[0] == "delete_requested"


def test_upload_pronto_vencido_em_uso_continua_valido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_in_use(factory, storage, owner, uuid.uuid4())
    expire_row(factory, upload, view.id)

    with factory() as session:
        assert expire_unused_uploads(session) == 0

    assert object_of(factory, view.id)[0] == "committed"


def test_upload_pronto_dentro_do_prazo_nao_expira(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    ready_upload(factory, storage, owner)

    with factory() as session:
        assert expire_unused_uploads(session) == 0


def test_upload_vencido_pela_retencao_aparece_como_expirado_e_nao_como_excluido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    expire_row(factory, upload, view.id)
    with factory() as session:
        expire_unused_uploads(session)

    with factory() as session:
        assert get_upload(session, owner, view.id).availability == Availability.EXPIRED


def test_upload_excluido_pelo_usuario_antes_do_prazo_continua_excluido_depois_dele(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
    pass_expiry_after_deletion(factory, view.id)
    with factory() as session:
        assert expire_unused_uploads(session) == 0

    with factory() as session:
        assert get_upload(session, owner, view.id).availability == Availability.DELETED


def test_upload_vencido_pela_manutencao_guarda_o_nome_ate_30_dias(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    expire_row(factory, upload, view.id)
    with factory() as session:
        assert expire_unused_uploads(session) == 1
    with unit_of_work(factory) as session:
        now = transaction_now(session)
        session.execute(
            update(upload)
            .where(upload.c.id == view.id)
            .values(
                created_at=now - timedelta(days=29),
                expires_at=now - timedelta(days=28),
                deleted_at=now - timedelta(days=28) + timedelta(seconds=1),
            )
        )
        assert anonymize_deleted_uploads(session, now, 10) == 0

    with factory() as session:
        assert get_upload(session, owner, view.id).original_name == "a.txt"

    with unit_of_work(factory) as session:
        assert anonymize_deleted_uploads(session, now + timedelta(days=1), 10) == 1

    with factory() as session:
        assert get_upload(session, owner, view.id).original_name is None


def test_upload_reutilizado_vence_aos_30_dias_da_criacao(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    run_id = uuid.uuid4()
    with unit_of_work(factory) as session:
        now = transaction_now(session)
        created_29d_ago = now - timedelta(days=29)
        session.execute(
            update(upload)
            .where(upload.c.id == view.id)
            .values(created_at=created_29d_ago, expires_at=created_29d_ago + timedelta(hours=24))
        )
        object_id = session.execute(
            select(upload.c.object_id).where(upload.c.id == view.id)
        ).scalar_one()
        hold(session, [object_id], HolderKind.RUN, run_id)

    with unit_of_work(factory) as session:
        release(session, HolderKind.RUN, run_id)

    with factory() as session:
        created_at, expires_at = session.execute(
            select(upload.c.created_at, upload.c.expires_at).where(upload.c.id == view.id)
        ).one()

    assert expires_at == created_at + UPLOAD_MAX_LIFETIME
    assert expires_at == created_at + timedelta(days=30)


# --- Artefatos --------------------------------------------------------------------------------


def test_artefato_vencido_e_excluido_e_objeto_pedido_para_remocao(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        shared = publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "saida.csv")
        request_deletion(session, owner, view.id)
    assert object_of(factory, view.id)[0] == "committed"
    expire_row(factory, artifact, shared.id)

    with factory() as session:
        assert expire_artifacts(session) == 1

    assert object_of(factory, view.id)[0] == "delete_requested"


def test_artefato_vencido_pela_retencao_aparece_como_expirado_e_nao_como_excluido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        shared = publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "saida.csv")
    expire_row(factory, artifact, shared.id)
    with factory() as session:
        expire_artifacts(session)

    with factory() as session:
        assert get_artifact(session, owner, shared.id).availability == Availability.EXPIRED


def test_artefato_excluido_pelo_usuario_antes_do_prazo_continua_excluido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        shared = publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "saida.csv")
        session.execute(
            update(artifact).where(artifact.c.id == shared.id).values(deleted_at=func.now())
        )

    with factory() as session:
        assert expire_artifacts(session) == 0
        assert get_artifact(session, owner, shared.id).availability == Availability.DELETED


def test_artefato_vencido_que_divide_objeto_com_upload_valido_preserva_o_objeto(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        shared = publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "saida.csv")
    expire_row(factory, artifact, shared.id)

    with factory() as session:
        assert expire_artifacts(session) == 1

    assert object_of(factory, view.id)[0] == "committed"


# --- Remoção física ---------------------------------------------------------------------------


def test_exclusao_com_uso_aberto_so_remove_o_arquivo_depois_do_release(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    run_id = uuid.uuid4()
    view = ready_in_use(factory, storage, owner, run_id)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
    _, key = object_of(factory, view.id)

    with factory() as session:
        assert purge_deleted_objects(session, storage).objects == 0
    assert storage.stat(key).size_bytes == 3

    with unit_of_work(factory) as session:
        release(session, HolderKind.RUN, run_id)
    with factory() as session:
        report = purge_deleted_objects(session, storage)

    assert (report.objects, report.bytes, report.limit_reached) == (1, 3, False)
    assert object_of(factory, view.id)[0] == "deleted"
    with pytest.raises(ObjectMissingError):
        storage.stat(key)


def test_falha_ao_apagar_o_arquivo_registra_a_chave_no_log_e_na_outbox(
    factory: sessionmaker[Session],
    storage: FileStorage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
    _, key = object_of(factory, view.id)

    def refuse_delete(_key: str) -> None:
        raise PermissionError("disco recusou")

    monkeypatch.setattr(storage, "delete", refuse_delete)
    with factory() as session, caplog.at_level(logging.WARNING, logger=retention.__name__):
        report = purge_deleted_objects(session, storage)

    assert report.failed_keys == (key,)
    assert outbox_keys(factory) == {key}
    records = [r for r in caplog.records if getattr(r, "fields", {}).get("storage_key") == key]
    assert len(records) == 1
    assert records[0].exc_info is not None
    # Sem alerta: a manutenção repete, e a causa lê o que continua pendente depois de três voltas.
    assert "alert" not in records[0].fields  # type: ignore[attr-defined]


def test_diretorio_adulterado_no_caminho_vira_o_mesmo_alerta_sem_parar_a_remocao(
    storage: FileStorage, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # O storage recusa descer por um symlink do meio (`ObjectTamperedError`, não `OSError`): a
    # remoção depois do commit registra a chave como nas demais falhas, sem apagar o alvo.
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "alvo").write_bytes(b"segredo")
    storage.root.mkdir(parents=True)
    (storage.root / "uploads").symlink_to(outside, target_is_directory=True)

    with caplog.at_level(logging.WARNING, logger=retention.__name__):
        removed = remove_file_after_commit(storage, "uploads/alvo")

    assert not removed
    records = [r for r in caplog.records if getattr(r, "fields", {}).get("alert")]
    assert [r.fields["alert"] for r in records] == ["purge_file_not_removed"]  # type: ignore[attr-defined]
    assert (outside / "alvo").read_bytes() == b"segredo"


def test_download_em_andamento_segura_a_remocao_do_artefato_excluido(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        shared = publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "saida.csv")
        request_deletion(session, owner, view.id)
    with unit_of_work(factory) as session:
        ticket = open_for_download(session, owner, shared.id)
    expire_row(factory, artifact, shared.id)
    with factory() as session:
        expire_artifacts(session)

    with factory() as session:
        assert purge_deleted_objects(session, storage).objects == 0
    with storage.open(ticket.storage_key) as stream:
        assert stream.read() == b"abc"


def test_remocao_para_em_500_objetos_por_ciclo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    seed_delete_requested(factory, owner, count=501, size_bytes=1)

    with factory() as session:
        first = purge_deleted_objects(session, storage)
    with factory() as session:
        second = purge_deleted_objects(session, storage)

    assert (first.objects, first.limit_reached) == (500, True)
    assert (second.objects, second.limit_reached) == (1, False)
    assert object_states(factory) == {"deleted": 501}


def test_remocao_para_em_2_gib_por_ciclo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    seed_delete_requested(factory, owner, count=3, size_bytes=GIB)

    with factory() as session:
        report = purge_deleted_objects(session, storage)

    assert (report.objects, report.bytes, report.limit_reached) == (2, 2 * GIB, True)
    assert object_states(factory) == {"deleted": 2, "delete_requested": 1}


def test_objeto_maior_que_o_teto_de_bytes_nao_trava_a_remocao(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    seed_delete_requested(factory, owner, count=2, size_bytes=3 * GIB)

    with factory() as session:
        first = purge_deleted_objects(session, storage)
    with factory() as session:
        second = purge_deleted_objects(session, storage)

    assert (first.objects, first.limit_reached) == (1, True)
    assert (second.objects, second.limit_reached) == (1, False)
    assert object_states(factory) == {"deleted": 2}


def test_remocao_sem_candidatos_nao_faz_nada(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    with factory() as session:
        report = purge_deleted_objects(session, storage)

    assert (report.objects, report.bytes, report.limit_reached) == (0, 0, False)


# --- Próxima liberação de armazenamento -------------------------------------------------------


def expires_in(session: Session, table: Table, row_id: uuid.UUID, wait: timedelta) -> None:
    """Fixa o vencimento na transação da leitura: `now()` é o mesmo e a espera sai exata."""
    session.execute(update(table).where(table.c.id == row_id).values(expires_at=func.now() + wait))


def publish_output(factory: sessionmaker[Session], owner: uuid.UUID, view: UploadView) -> uuid.UUID:
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        return publish_artifact(session, owner, ready.object_id, ArtifactRole.OUTPUT, "s.csv").id


def test_proxima_liberacao_sem_upload_nem_artefato_e_none(
    factory: sessionmaker[Session],
) -> None:
    owner = create_user(factory, "a")

    with unit_of_work(factory) as session:
        assert next_storage_release_in(session, owner) is None


def test_proxima_liberacao_ignora_arquivo_de_outra_conta(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    other = create_user(factory, "b")
    publish_output(factory, other, ready_upload(factory, storage, other))

    with unit_of_work(factory) as session:
        assert next_storage_release_in(session, owner) is None


def test_proxima_liberacao_ignora_upload_e_artefato_excluidos(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    output = publish_output(factory, owner, view)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
        session.execute(
            update(artifact).where(artifact.c.id == output).values(deleted_at=func.now())
        )

    with unit_of_work(factory) as session:
        assert next_storage_release_in(session, owner) is None


def test_proxima_liberacao_e_a_espera_ate_o_upload_vencer(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)

    with unit_of_work(factory) as session:
        expires_in(session, upload, view.id, timedelta(hours=1))
        assert next_storage_release_in(session, owner) == timedelta(hours=1)


def test_proxima_liberacao_escolhe_o_vencimento_mais_proximo_entre_upload_e_artefato(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    output = publish_output(factory, owner, view)

    with unit_of_work(factory) as session:
        expires_in(session, upload, view.id, timedelta(hours=2))
        expires_in(session, artifact, output, timedelta(minutes=30))
        assert next_storage_release_in(session, owner) == timedelta(minutes=30)


@pytest.mark.parametrize("overdue", [timedelta(0), timedelta(seconds=1), timedelta(days=3)])
def test_proxima_liberacao_ja_vencida_e_zero_e_nao_negativa(
    factory: sessionmaker[Session], storage: FileStorage, overdue: timedelta
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)

    with unit_of_work(factory) as session:
        expires_in(session, upload, view.id, -overdue)
        assert next_storage_release_in(session, owner) == timedelta(0)


# --- Outbox de remoção (17b) ------------------------------------------------------------------
#
# Toda chave que sai do banco entra em `file_removal` na mesma transação; a remoção depois do
# commit apaga o arquivo e então a linha. Uma queda no meio deixa a linha, e a manutenção repete.

RETRY_AFTER = timedelta(minutes=1)


def outbox_keys(factory: sessionmaker[Session]) -> set[str]:
    with factory() as session:
        return set(session.execute(select(file_removal.c.storage_key)).scalars())


def age_outbox(factory: sessionmaker[Session], age: timedelta) -> None:
    with unit_of_work(factory) as session:
        session.execute(update(file_removal).values(requested_at=func.now() - age))


def enqueue_aged(factory: sessionmaker[Session], key: str, age: timedelta) -> None:
    with unit_of_work(factory) as session:
        session.execute(insert(file_removal).values(storage_key=key, requested_at=func.now() - age))


def deleted_upload_key(factory: sessionmaker[Session], storage: FileStorage) -> str:
    """Chave de um upload pronto que a pessoa excluiu: o expurgo o leva na próxima volta."""
    owner = create_user(factory, f"conta-{uuid.uuid4()}")
    view = ready_upload(factory, storage, owner)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
    _, key = object_of(factory, view.id)
    return key


def stale_intent_key(factory: sessionmaker[Session], storage: FileStorage) -> str:
    """Chave de um upload incompleto vencido, com o arquivo parcial no disco."""
    owner = create_user(factory, f"conta-{uuid.uuid4()}")
    intent = create_intent(factory, owner)
    expire_row(factory, upload, intent.id)
    with factory() as session:
        key: str = session.execute(
            select(stored_object.c.storage_key)
            .join(upload, upload.c.object_id == stored_object.c.id)
            .where(upload.c.id == intent.id)
        ).scalar_one()
    (storage.root / key).parent.mkdir(parents=True, exist_ok=True)
    (storage.root / key).write_bytes(b"ab")
    return key


def purge(session: Session, storage: FileStorage) -> object:
    return purge_deleted_objects(session, storage)


def expire_incomplete(session: Session, storage: FileStorage) -> object:
    return expire_incomplete_uploads(session, storage)


@pytest.mark.parametrize(
    ("seed", "step"),
    [(deleted_upload_key, purge), (stale_intent_key, expire_incomplete)],
    ids=["expurgo", "upload-incompleto"],
)
def test_queda_entre_commit_e_unlink_deixa_a_chave_na_outbox(
    factory: sessionmaker[Session],
    storage: FileStorage,
    monkeypatch: pytest.MonkeyPatch,
    seed: Callable[[sessionmaker[Session], FileStorage], str],
    step: Callable[[Session, FileStorage], object],
) -> None:
    key = seed(factory, storage)

    # O processo cai depois do commit: nada do que vem depois dele chega a rodar.
    def crash_after_commit(*_args: object) -> tuple[str, ...]:
        return ()

    monkeypatch.setattr(retention, "remove_files_after_commit", crash_after_commit)
    with factory() as session:
        step(session, storage)

    assert outbox_keys(factory) == {key}
    assert (storage.root / key).exists()


def test_descarte_de_candidato_pendente_poe_a_chave_na_outbox(
    factory: sessionmaker[Session],
) -> None:
    owner = create_user(factory, "a")
    _, attempt_id = create_attempt(factory, owner, generation=1)
    with unit_of_work(factory) as session:
        session.execute(
            insert(stored_object).values(
                owner_id=owner,
                storage_key="runs/r/g1/saida.txt",
                attempt_id=attempt_id,
                generation=1,
            )
        )
        keys = discard_candidates(session, attempt_id)

    assert keys == ["runs/r/g1/saida.txt"]
    assert outbox_keys(factory) == {"runs/r/g1/saida.txt"}


def test_remocao_bem_sucedida_tira_a_chave_da_outbox(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    key = deleted_upload_key(factory, storage)

    with factory() as session:
        report = purge_deleted_objects(session, storage)

    assert report.failed_keys == ()
    assert outbox_keys(factory) == set()
    assert not (storage.root / key).exists()


def test_retentativa_apaga_o_arquivo_e_a_linha(
    factory: sessionmaker[Session], storage: FileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = deleted_upload_key(factory, storage)

    def refuse_delete(_key: str) -> None:
        raise PermissionError("disco recusou")

    with monkeypatch.context() as broken:
        broken.setattr(storage, "delete", refuse_delete)
        with factory() as session:
            assert purge_deleted_objects(session, storage).failed_keys == (key,)
    age_outbox(factory, 2 * RETRY_AFTER)

    with factory() as session:
        retry = retry_file_removals(session, storage, older_than=RETRY_AFTER, limit=10)

    assert (retry.removed, retry.failed_keys) == (1, ())
    assert outbox_keys(factory) == set()
    assert not (storage.root / key).exists()


def test_retentativa_com_falha_mantem_a_linha_e_conta_pendente(
    factory: sessionmaker[Session], storage: FileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = deleted_upload_key(factory, storage)

    def refuse_delete(_key: str) -> None:
        raise PermissionError("disco recusou")

    monkeypatch.setattr(storage, "delete", refuse_delete)
    with factory() as session:
        purge_deleted_objects(session, storage)
    age_outbox(factory, 2 * RETRY_AFTER)

    with factory() as session:
        retry = retry_file_removals(session, storage, older_than=RETRY_AFTER, limit=10)
    with factory() as session:
        pending = file_removals_pending(session)

    assert (retry.removed, retry.failed_keys) == (0, (key,))
    assert outbox_keys(factory) == {key}
    assert pending == 1


def test_linha_recente_nao_e_repetida(factory: sessionmaker[Session], storage: FileStorage) -> None:
    enqueue_aged(factory, "uploads/recente", timedelta(seconds=59))
    enqueue_aged(factory, "uploads/antiga", timedelta(seconds=61))

    with factory() as session:
        retry = retry_file_removals(session, storage, older_than=RETRY_AFTER, limit=10)

    assert retry.removed == 1
    assert outbox_keys(factory) == {"uploads/recente"}


def test_retentativa_respeita_o_tamanho_do_lote(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    for index in range(3):
        enqueue_aged(factory, f"uploads/{index}", 2 * RETRY_AFTER)

    with factory() as session:
        retry = retry_file_removals(session, storage, older_than=RETRY_AFTER, limit=2)

    assert retry.removed == 2
    assert len(outbox_keys(factory)) == 1


def test_chave_ja_ausente_do_disco_sai_da_outbox(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    enqueue_aged(factory, "uploads/ja-saiu", 2 * RETRY_AFTER)
    assert not (storage.root / "uploads/ja-saiu").exists()

    with factory() as session:
        retry = retry_file_removals(session, storage, older_than=RETRY_AFTER, limit=10)

    assert (retry.removed, retry.failed_keys) == (1, ())
    assert outbox_keys(factory) == set()


# --- Objeto que perdeu a tentativa ------------------------------------------------------------


def test_reconciliacao_nao_reserva_de_novo_o_objeto_que_perdeu_a_tentativa(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # A purga da Run anula `attempt_id` do candidato publicado (FK `SET NULL`), e o objeto entra
    # no alcance da reconciliação como se fosse de antes da 0006. A reserva viva dele basta.
    owner = create_user(factory, "a")
    run_id, attempt_id = create_attempt(factory, owner)
    with unit_of_work(factory) as session:
        candidate = create_candidate_object(session, owner, run_id, attempt_id, 1)
    sha256, size = storage.create_exclusive(candidate.storage_key, [b"saida"], max_bytes=100)
    with unit_of_work(factory) as session:
        commit_candidate(session, owner, candidate.object_id, sha256, size)
        publish_artifact(session, owner, candidate.object_id, ArtifactRole.OUTPUT, "saida.csv")
    # Faz o papel da reserva que o worker transfere da Run para o objeto ao publicar.
    assert reconcile_capacity(factory(), limit=10).objects_adopted == 1
    with unit_of_work(factory) as session:
        session.execute(delete(run).where(run.c.id == run_id))

    report = reconcile_capacity(factory(), limit=10)

    assert report.objects_adopted == 0
    assert live_amount(factory, capacity.HolderKind.OBJECT, candidate.object_id) == 5


def test_candidato_descartado_que_perdeu_a_tentativa_tem_reserva_ate_o_expurgo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # Descartado, ainda no disco, e a purga da Run anulou `attempt_id`: a reconciliação o adota
    # como qualquer arquivo que ocupa espaço, e o expurgo libera a reserva junto com o arquivo.
    owner = create_user(factory, "a")
    run_id, attempt_id = create_attempt(factory, owner)
    with unit_of_work(factory) as session:
        candidate = create_candidate_object(session, owner, run_id, attempt_id, 1)
    sha256, size = storage.create_exclusive(candidate.storage_key, [b"descartada"], max_bytes=100)
    with unit_of_work(factory) as session:
        commit_candidate(session, owner, candidate.object_id, sha256, size)
        discard_candidates(session, attempt_id)
        session.execute(delete(run).where(run.c.id == run_id))

    adopted = reconcile_capacity(factory(), limit=10).objects_adopted
    reserved = live_amount(factory, capacity.HolderKind.OBJECT, candidate.object_id)
    purged = purge_deleted_objects(factory(), storage).objects

    assert (adopted, reserved, purged) == (1, 10, 1)
    assert live_amount(factory, capacity.HolderKind.OBJECT, candidate.object_id) is None
    with pytest.raises(ObjectMissingError):
        storage.open(candidate.storage_key)
