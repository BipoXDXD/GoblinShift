"""Intenções, recebimento de conteúdo, consulta e exclusão de uploads (1.6, 1.7 e 3.6)."""

import hashlib
import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from goblinshift import capacity
from goblinshift.files.errors import (
    InvalidUploadRequestError,
    UploadContentTooLargeError,
    UploadGoneError,
    UploadNotFoundError,
    UploadObjectNotPendingError,
    UploadSignatureMismatchError,
    UploadSizeMismatchError,
    UploadStateConflictError,
)
from goblinshift.files.limits import MAX_FILE_BYTES
from goblinshift.files.objects import hold, release
from goblinshift.files.retention import anonymize_deleted_uploads
from goblinshift.files.states import Availability, HolderKind, UploadState
from goblinshift.files.storage import FileStorage
from goblinshift.files.tables import stored_object, upload
from goblinshift.files.uploads import (
    UploadIntent,
    create_intents,
    get_upload,
    lock_ready_uploads,
    receive_content,
    request_deletion,
)
from goblinshift.platform.db import transaction_now, unit_of_work
from tests.capacity.support import account_reserved, live_amount
from tests.files.support import (
    create_intent,
    create_user,
    pass_expiry_after_deletion,
    ready_upload,
)

pytestmark = pytest.mark.integration

MIB = 1024 * 1024
# Por extenso, nunca pela constante: o teste não acompanha um valor errado (ADR 062).
EXPECTED_MAX_FILE_BYTES = 50 * MIB
MAX_BATCH_BYTES = 512 * MIB


class ClientDisconnectedError(Exception):
    pass


def count_rows(factory: sessionmaker[Session]) -> tuple[int, int]:
    with factory() as session:
        uploads = session.execute(select(func.count()).select_from(upload)).scalar_one()
        objects = session.execute(select(func.count()).select_from(stored_object)).scalar_one()
    return uploads, objects


def object_state(factory: sessionmaker[Session], upload_id: uuid.UUID) -> str:
    with factory() as session:
        state: str = session.execute(
            select(stored_object.c.state)
            .join(upload, upload.c.object_id == stored_object.c.id)
            .where(upload.c.id == upload_id)
        ).scalar_one()
    return state


def files_under(storage: FileStorage) -> list[str]:
    return [p.name for p in storage.root.rglob("*") if p.is_file()]


# --- Intenções --------------------------------------------------------------------------------


def test_lote_cria_intencoes_na_ordem_enviada(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")

    with unit_of_work(factory) as session:
        views = create_intents(session, owner, [("b.csv", 10), ("a.png", 0)])

    assert [(v.original_name, v.expected_size) for v in views] == [("b.csv", 10), ("a.png", 0)]
    assert all(v.state is UploadState.CREATED for v in views)
    assert all(v.sha256 is None and v.size_bytes is None for v in views)
    assert len({v.id for v in views}) == 2


def test_intencao_expira_uma_hora_depois_da_criacao(factory: sessionmaker[Session]) -> None:
    view = create_intent(factory, create_user(factory, "a"))

    assert view.expires_at - view.created_at == timedelta(hours=1)


def test_lote_com_100_itens_e_aceito(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")

    with unit_of_work(factory) as session:
        views = create_intents(session, owner, [(f"f{i}.txt", 1) for i in range(100)])

    assert len(views) == 100


def test_lote_com_101_itens_e_recusado_sem_gravar_nada(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [(f"f{i}.txt", 1) for i in range(101)])

    assert error.value.field == "items"
    assert count_rows(factory) == (0, 0)


def test_lote_vazio_e_recusado(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [])

    assert error.value.field == "items"


def full_batch() -> list[tuple[str, int]]:
    """Arquivos cheios (10 de 50 MiB) e o resto (12 MiB) até somar o teto exato do lote."""
    full, rest = divmod(MAX_BATCH_BYTES, EXPECTED_MAX_FILE_BYTES)
    items = [(f"f{i}", EXPECTED_MAX_FILE_BYTES) for i in range(full)]
    return [*items, ("resto", rest)] if rest else items


def test_soma_de_exatamente_512_mib_e_aceita(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")
    items = full_batch()

    with unit_of_work(factory) as session:
        views = create_intents(session, owner, items)

    assert sum(v.expected_size for v in views) == MAX_BATCH_BYTES


def test_soma_um_byte_acima_de_512_mib_e_recusada(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")
    items = full_batch()
    items.append(("extra", 1))

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, items)

    assert error.value.field == "items"
    assert count_rows(factory) == (0, 0)


@pytest.mark.parametrize("size", [0, EXPECTED_MAX_FILE_BYTES])
def test_tamanho_nas_bordas_e_aceito(factory: sessionmaker[Session], size: int) -> None:
    view = create_intent(factory, create_user(factory, "a"), size=size)

    assert view.expected_size == size


@pytest.mark.parametrize("size", [-1, EXPECTED_MAX_FILE_BYTES + 1])
def test_tamanho_fora_das_bordas_e_recusado(factory: sessionmaker[Session], size: int) -> None:
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [("ok.txt", 1), ("a.txt", size)])

    assert error.value.field == "items[1].expected_size"


MAX_VIDEO_FILE_BYTES = 256 * MIB


@pytest.mark.parametrize("name", ["video.mp4", "VIDEO.MOV", "clipe.webm", "a.b.Mp4"])
def test_video_pelo_nome_aceita_ate_256_mib(factory: sessionmaker[Session], name: str) -> None:
    # 1.7: "vídeo, quando disponível, até 256 MiB". A extensão é só indício: o conteúdo é
    # conferido no executor, e só o Media Mill aceita uma entrada desse tamanho (ADR 036).
    view = create_intent(factory, create_user(factory, "a"), name=name, size=MAX_VIDEO_FILE_BYTES)

    assert view.expected_size == MAX_VIDEO_FILE_BYTES


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("video.mp4", MAX_VIDEO_FILE_BYTES + 1),
        ("video.mp4.csv", EXPECTED_MAX_FILE_BYTES + 1),
        ("video.mkv", EXPECTED_MAX_FILE_BYTES + 1),
        ("mp4", EXPECTED_MAX_FILE_BYTES + 1),
    ],
)
def test_acima_do_teto_do_tipo_pelo_nome_e_recusado(
    factory: sessionmaker[Session], name: str, size: int
) -> None:
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [(name, size)])

    assert error.value.field == "items[0].expected_size"


@pytest.mark.parametrize(
    "name",
    [
        "a",
        "x" * 255,
        "relatório final (1).CSV",
        "..oculto",
        "a.b.",
        # ZWNJ (escrita persa) e ZWJ (emoji composto) são Cf, mas legítimos em nome de arquivo.
        "a\u200cb.pdf",
        "foto \U0001f468\u200d\U0001f469\u200d\U0001f467.jpg",
    ],
)
def test_nome_valido_e_guardado_como_recebido(factory: sessionmaker[Session], name: str) -> None:
    view = create_intent(factory, create_user(factory, "a"), name=name)

    assert view.original_name == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "x" * 256,
        ".",
        "..",
        "a/b",
        "../etc/passwd",
        "a\\b",
        "a\x00b",
        "a\nb",
        "a\x7fb",
        "a\u2028b",
        "\ud800",
    ],
)
def test_nome_invalido_e_recusado(factory: sessionmaker[Session], name: str) -> None:
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [UploadIntent(name, 1)])

    assert error.value.field == "items[0].name"
    assert count_rows(factory) == (0, 0)


@pytest.mark.parametrize(
    "name",
    [
        "fatura\u202efdp.exe",
        "a\u200bb.pdf",
        "a\u2066b.pdf",
        "a\ufeffb.pdf",
        "a\u00adb.pdf",
        "a\U000e0001b.pdf",
    ],
    ids=["RLO", "ZWSP", "LRI", "BOM", "SHY", "TAG"],
)
def test_nome_com_caractere_de_formato_e_recusado(
    factory: sessionmaker[Session], name: str
) -> None:
    # Formato invisível (Cf) reordena ou esconde parte do nome exibido: `fatura<RLO>fdp.exe`
    # aparece como `faturaexe.pdf`. O U+E0001 fica fora do padrão publicado, mas é recusado aqui.
    owner = create_user(factory, "a")

    with pytest.raises(InvalidUploadRequestError) as error, unit_of_work(factory) as session:
        create_intents(session, owner, [UploadIntent(name, 1)])

    assert error.value.field == "items[0].name"
    assert "formato invisível" in error.value.reason
    assert count_rows(factory) == (0, 0)


# --- Recebimento de conteúdo ------------------------------------------------------------------


def test_conteudo_completo_deixa_upload_pronto_com_hash_e_tamanho(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=6)

    with factory() as session:
        view = receive_content(session, storage, owner, intent.id, [b"abc", b"def"])

    assert view.state is UploadState.READY
    assert view.size_bytes == 6
    assert view.sha256 == hashlib.sha256(b"abcdef").digest()
    assert view.ready_at is not None
    assert view.expires_at - view.ready_at == timedelta(hours=24)
    assert object_state(factory, intent.id) == "committed"
    assert files_under(storage) != []


def test_conteudo_no_teto_comum_exato_e_aceito(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=EXPECTED_MAX_FILE_BYTES)
    chunks = (b"\x00" * MIB for _ in range(EXPECTED_MAX_FILE_BYTES // MIB))

    with factory() as session:
        view = receive_content(session, storage, owner, intent.id, chunks)

    assert view.size_bytes == EXPECTED_MAX_FILE_BYTES


# Cabeçalhos mínimos que `detect_container` reconhece: caixa `ftyp` do ISO BMFF e EBML com DocType.
MP4_HEADER = b"\x00\x00\x00\x18ftypisom"
WEBM_HEADER = b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84webm"


def content_of(
    size: int, header: bytes = b"", *, header_block: int | None = None
) -> Iterator[bytes]:
    """`size` bytes: `header` (em blocos de `header_block`, se dado) e depois zeros."""
    if header_block is None:
        yield header
    else:
        for start in range(0, len(header), header_block):
            yield header[start : start + header_block]
    left = size - len(header)
    while left > 0:
        block = min(MIB, left)
        yield b"\x00" * block
        left -= block


def assert_failed_without_object(
    factory: sessionmaker[Session], storage: FileStorage, owner: uuid.UUID, upload_id: uuid.UUID
) -> None:
    with factory() as session:
        assert get_upload(session, owner, upload_id).state is UploadState.FAILED
    assert object_state(factory, upload_id) == "pending"
    assert files_under(storage) == []
    # A recusa devolve a reserva da intenção à cota, como qualquer outra falha do envio.
    assert live_amount(factory, capacity.HolderKind.UPLOAD, upload_id) is None
    assert account_reserved(factory, owner) == 0


@pytest.mark.parametrize(("size", "checked"), [(MAX_FILE_BYTES, False), (MAX_FILE_BYTES + 1, True)])
def test_assinatura_so_e_conferida_acima_do_teto_comum(
    factory: sessionmaker[Session], storage: FileStorage, size: int, checked: bool
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, name="clip.mp4", size=size)

    if not checked:
        with factory() as session:
            view = receive_content(session, storage, owner, intent.id, content_of(size))
        assert view.state is UploadState.READY
        return

    with pytest.raises(UploadSignatureMismatchError), factory() as session:
        receive_content(session, storage, owner, intent.id, content_of(size))
    assert_failed_without_object(factory, storage, owner, intent.id)


def test_recusa_de_assinatura_nao_e_erro_de_tamanho(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    size = MAX_FILE_BYTES + 1
    intent = create_intent(factory, owner, name="clip.mp4", size=size)
    assert live_amount(factory, capacity.HolderKind.UPLOAD, intent.id) == size

    with pytest.raises(UploadSignatureMismatchError) as error, factory() as session:
        receive_content(session, storage, owner, intent.id, [b"\x00" * 100])

    assert not isinstance(error.value, UploadSizeMismatchError)
    assert_failed_without_object(factory, storage, owner, intent.id)


@pytest.mark.parametrize(("name", "header"), [("clip.mp4", MP4_HEADER), ("clip.webm", WEBM_HEADER)])
def test_video_grande_com_assinatura_fica_pronto(
    factory: sessionmaker[Session], storage: FileStorage, name: str, header: bytes
) -> None:
    owner = create_user(factory, "a")
    size = MAX_FILE_BYTES + 1
    intent = create_intent(factory, owner, name=name, size=size)

    with factory() as session:
        view = receive_content(session, storage, owner, intent.id, content_of(size, header))

    assert view.state is UploadState.READY
    assert view.size_bytes == size


def test_assinatura_conferida_com_cabecalho_fatiado(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    size = MAX_FILE_BYTES + 1
    good = create_intent(factory, owner, name="bom.mp4", size=size)
    bad = create_intent(factory, owner, name="lixo.mp4", size=size)
    garbage = b"\x01" * 64

    with factory() as session:
        view = receive_content(
            session, storage, owner, good.id, content_of(size, MP4_HEADER, header_block=1)
        )
    assert view.state is UploadState.READY

    with pytest.raises(UploadSignatureMismatchError), factory() as session:
        receive_content(session, storage, owner, bad.id, content_of(size, garbage, header_block=1))
    with factory() as session:
        assert get_upload(session, owner, bad.id).state is UploadState.FAILED
    assert live_amount(factory, capacity.HolderKind.UPLOAD, bad.id) is None


def test_objeto_fora_de_pending_na_conclusao_e_estado_impossivel(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)

    def sabotaged_chunks() -> Iterator[bytes]:
        # Sabotagem: outro escritor tira o objeto de `pending` no meio da transferência, o que
        # nenhum caminho do código faz enquanto o upload está `receiving`.
        with unit_of_work(factory) as other:
            other.execute(
                update(stored_object)
                .where(
                    stored_object.c.id
                    == select(upload.c.object_id).where(upload.c.id == intent.id).scalar_subquery()
                )
                .values(state="missing", sha256=b"\x00" * 32, size_bytes=3)
            )
        yield b"abc"

    with factory() as session, pytest.raises(UploadObjectNotPendingError):
        receive_content(session, storage, owner, intent.id, sabotaged_chunks())

    with factory() as session:
        state = session.execute(select(upload.c.state).where(upload.c.id == intent.id)).scalar_one()
    assert state == UploadState.RECEIVING


@pytest.mark.parametrize("content", [b"ab", b"abcd"])
def test_tamanho_real_diferente_do_declarado_falha_e_apaga_o_objeto(
    factory: sessionmaker[Session], storage: FileStorage, content: bytes
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)

    with pytest.raises(UploadSizeMismatchError), factory() as session:
        receive_content(session, storage, owner, intent.id, [content])

    with factory() as session:
        assert get_upload(session, owner, intent.id).state is UploadState.FAILED
    assert object_state(factory, intent.id) == "pending"
    assert files_under(storage) == []


def test_conteudo_maior_que_o_declarado_tem_erro_proprio(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)

    with pytest.raises(UploadContentTooLargeError) as error, factory() as session:
        receive_content(session, storage, owner, intent.id, [b"ab", b"cd"])

    assert error.value.expected_size == 3
    with factory() as session:
        assert get_upload(session, owner, intent.id).state is UploadState.FAILED


def test_conteudo_menor_que_o_declarado_nao_e_erro_de_excesso(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)

    with pytest.raises(UploadSizeMismatchError) as error, factory() as session:
        receive_content(session, storage, owner, intent.id, [b"ab"])

    assert not isinstance(error.value, UploadContentTooLargeError)


def test_envio_interrompido_falha_sem_deixar_arquivo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)

    def interrupted() -> Iterator[bytes]:
        yield b"a"
        raise ClientDisconnectedError

    with pytest.raises(ClientDisconnectedError), factory() as session:
        receive_content(session, storage, owner, intent.id, interrupted())

    with factory() as session:
        assert get_upload(session, owner, intent.id).state is UploadState.FAILED
    assert files_under(storage) == []


def test_upload_falho_nao_reabre_para_novo_envio(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)
    with pytest.raises(UploadSizeMismatchError), factory() as session:
        receive_content(session, storage, owner, intent.id, [b"x"])

    with pytest.raises(UploadStateConflictError) as error, factory() as session:
        receive_content(session, storage, owner, intent.id, [b"abc"])

    assert error.value.state is UploadState.FAILED


def test_upload_pronto_nao_aceita_segundo_envio(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner, b"abc")

    with pytest.raises(UploadStateConflictError), factory() as session:
        receive_content(session, storage, owner, view.id, [b"xyz"])

    with storage.open(_storage_key(factory, view.id)) as stream:
        assert stream.read() == b"abc"


def test_dois_escritores_concorrentes_so_um_passa(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=6)
    first_chunk_sent = threading.Event()
    second_writer_done = threading.Event()
    outcome: dict[str, object] = {}

    def slow_chunks() -> Iterator[bytes]:
        yield b"abc"
        first_chunk_sent.set()
        # O primeiro escritor só termina depois que o segundo tentou entrar.
        second_writer_done.wait(timeout=10)
        yield b"def"

    def first_writer() -> None:
        with factory() as session:
            outcome["first"] = receive_content(session, storage, owner, intent.id, slow_chunks())

    thread = threading.Thread(target=first_writer)
    thread.start()
    assert first_chunk_sent.wait(timeout=10)
    try:
        with pytest.raises(UploadStateConflictError) as error, factory() as session:
            receive_content(session, storage, owner, intent.id, [b"zzzzzz"])
    finally:
        second_writer_done.set()
        thread.join(timeout=10)

    assert error.value.state is UploadState.RECEIVING
    with factory() as session:
        final = get_upload(session, owner, intent.id)
    assert final.state is UploadState.READY
    assert final.sha256 == hashlib.sha256(b"abcdef").digest()


def test_upload_expirado_nao_aceita_conteudo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)
    _expire_now(factory, intent.id)

    with pytest.raises(UploadGoneError), factory() as session:
        receive_content(session, storage, owner, intent.id, [b"abc"])


def test_upload_excluido_nao_aceita_conteudo(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner, size=3)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, intent.id)

    with pytest.raises(UploadGoneError), factory() as session:
        receive_content(session, storage, owner, intent.id, [b"abc"])
    assert files_under(storage) == []


def test_upload_novo_esta_disponivel(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner)

    with factory() as session:
        view = get_upload(session, owner, intent.id)

    assert intent.availability is Availability.AVAILABLE
    assert view.availability is Availability.AVAILABLE


def test_upload_vencido_aparece_como_expirado(factory: sessionmaker[Session]) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner)
    _expire_now(factory, intent.id)

    with factory() as session:
        assert get_upload(session, owner, intent.id).availability is Availability.EXPIRED


def test_upload_excluido_antes_do_prazo_continua_excluido_depois_dele(
    factory: sessionmaker[Session],
) -> None:
    owner = create_user(factory, "a")
    intent = create_intent(factory, owner)
    with unit_of_work(factory) as session:
        request_deletion(session, owner, intent.id)
    pass_expiry_after_deletion(factory, intent.id)

    with factory() as session:
        assert get_upload(session, owner, intent.id).availability is Availability.DELETED


# --- Isolamento entre contas ------------------------------------------------------------------


def test_dono_b_recebe_o_mesmo_erro_de_upload_inexistente(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner_a = create_user(factory, "a")
    owner_b = create_user(factory, "b")
    upload_a = ready_upload(factory, storage, owner_a, b"segredo de A")
    missing = uuid.uuid4()

    errors = []
    for upload_id in [upload_a.id, missing]:
        with pytest.raises(UploadNotFoundError) as read_error, factory() as session:
            get_upload(session, owner_b, upload_id)
        with pytest.raises(UploadNotFoundError) as write_error, factory() as session:
            receive_content(session, storage, owner_b, upload_id, [b"x"])
        with pytest.raises(UploadNotFoundError) as delete_error, unit_of_work(factory) as session:
            request_deletion(session, owner_b, upload_id)
        errors.append(
            [
                str(e.value).replace(str(upload_id), "<id>")
                for e in (read_error, write_error, delete_error)
            ]
        )

    assert errors[0] == errors[1]
    with factory() as session:
        intact = get_upload(session, owner_a, upload_a.id)
    assert intact == upload_a


# --- Exclusão ---------------------------------------------------------------------------------


def test_exclusao_marca_upload_e_pede_remocao_do_objeto(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)

    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)

    with factory() as session:
        deleted = get_upload(session, owner, view.id)
    assert deleted.deleted_at is not None
    assert object_state(factory, view.id) == "delete_requested"


def test_exclusao_repetida_e_sucesso(factory: sessionmaker[Session], storage: FileStorage) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)

    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
    with factory() as session:
        first = get_upload(session, owner, view.id).deleted_at
    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)

    with factory() as session:
        assert get_upload(session, owner, view.id).deleted_at == first


def test_excluir_upload_sem_uso_anula_o_nome_na_mesma_transacao(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)

    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
        name_in_tx = session.execute(
            select(upload.c.original_name).where(upload.c.id == view.id)
        ).scalar_one()

    assert name_in_tx is None
    with factory() as session:
        assert get_upload(session, owner, view.id).original_name is None


def test_excluir_upload_em_uso_mantem_o_nome_ate_o_fim_do_uso(
    factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = create_user(factory, "a")
    view = ready_upload(factory, storage, owner)
    run_id = uuid.uuid4()
    with unit_of_work(factory) as session:
        [ready] = lock_ready_uploads(session, owner, [view.id])
        hold(session, [ready.object_id], HolderKind.RUN, run_id)

    with unit_of_work(factory) as session:
        request_deletion(session, owner, view.id)
        name_during_use = session.execute(
            select(upload.c.original_name).where(upload.c.id == view.id)
        ).scalar_one()
        assert anonymize_deleted_uploads(session, transaction_now(session), 10) == 0

    assert name_during_use == view.original_name

    with unit_of_work(factory) as session:
        release(session, HolderKind.RUN, run_id)
        assert anonymize_deleted_uploads(session, transaction_now(session), 10) == 1
        name_after_release = session.execute(
            select(upload.c.original_name).where(upload.c.id == view.id)
        ).scalar_one()

    assert name_after_release is None


def _storage_key(factory: sessionmaker[Session], upload_id: uuid.UUID) -> str:
    with factory() as session:
        key: str = session.execute(
            select(stored_object.c.storage_key)
            .join(upload, upload.c.object_id == stored_object.c.id)
            .where(upload.c.id == upload_id)
        ).scalar_one()
    return key


def _expire_now(factory: sessionmaker[Session], upload_id: uuid.UUID) -> None:
    with unit_of_work(factory) as session:
        session.execute(
            update(upload)
            .where(upload.c.id == upload_id)
            .values(expires_at=func.now() - timedelta(seconds=1))
        )
