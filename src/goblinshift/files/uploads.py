"""Uploads: intenções, recebimento de conteúdo, consulta e exclusão (docs/GoblinShiftPlan.md, 3.6).

Transaction scripts sobre a Session (3.2). `receive_content` abre as próprias transações, porque a
transferência acontece entre duas delas; as demais funções rodam na transação de quem chama.
Prazos usam o relógio do banco (`now()`), o mesmo para API, worker e manutenção.
"""

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, NamedTuple, NoReturn

from sqlalchemy import ColumnElement, Row, case, exists, func, insert, select, update
from sqlalchemy.orm import Session

from goblinshift import capacity
from goblinshift.files.errors import (
    ArtifactNotFoundError,
    DailyUploadLimitError,
    FilesError,
    InputNotAvailableError,
    InvalidUploadRequestError,
    LiveUploadLimitError,
    UploadContentTooLargeError,
    UploadGoneError,
    UploadNotFoundError,
    UploadObjectNotPendingError,
    UploadRequestInProgressError,
    UploadRequestKeyReusedError,
    UploadSignatureMismatchError,
    UploadSizeMismatchError,
    UploadStateConflictError,
)
from goblinshift.files.limits import (
    INCOMPLETE_UPLOAD_TTL,
    MAX_BATCH_BYTES,
    MAX_BATCH_FILES,
    MAX_FILE_BYTES,
    MAX_LIVE_UPLOADS_PER_ACCOUNT,
    MAX_NAME_CHARS,
    MAX_UPLOADS_CREATED_PER_DAY,
    MIN_INTENT_RESERVED_BYTES,
    READY_UPLOAD_TTL,
    UPLOAD_CREATION_WINDOW,
    UPLOAD_REQUEST_KEY_TTL,
    max_file_bytes_for,
)
from goblinshift.files.objects import request_deletion_of_unreferenced
from goblinshift.files.states import ArtifactRole, Availability, ObjectState, UploadState
from goblinshift.files.storage import ContentTooLargeError, FileStorage
from goblinshift.files.tables import artifact, object_use, stored_object, upload
from goblinshift.platform.db import retry_on_pool_timeout
from goblinshift.processing.media_mill.rejection import MediaRejected
from goblinshift.processing.media_mill.signature import HEADER_BYTES, detect_container
from goblinshift.processing.names import extension_of, has_unsafe_char, safe_stem

logger = logging.getLogger(__name__)

_UPLOAD_KEY_PREFIX = "uploads"
_NAME_SEPARATORS = frozenset("/\\")
# Controles (Cc), separadores de linha/parágrafo (Zl, Zp) e formato invisível (Cf) do plano básico,
# em faixas escritas à mão porque o JSON Schema (ECMA-262) não tem `\p{...}`; um teste confere que
# elas cobrem exatamente essas categorias.
_CONTROL_CHARS = r"\x00-\x1f\x7f-\x9f\u2028\u2029"
# Fora ficam ZWNJ (U+200C, escrita persa) e ZWJ (U+200D, emoji composto): são Cf, mas legítimos
# num nome de arquivo e não reordenam nem escondem o texto.
_ALLOWED_FORMAT_CHARS = {0x200C: None, 0x200D: None}
_BMP_FORMAT_CHARS = (
    r"\xad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u180e\u200b\u200e\u200f\u202a-\u202e"
    r"\u2060-\u2064\u2066-\u206f\ufeff\ufff9-\ufffb"
)
# Mais os surrogates soltos (Cs), que o PostgreSQL nem aceitaria em UTF-8.
_FORBIDDEN_NAME_CHAR = re.compile(rf"[{_CONTROL_CHARS}\ud800-\udfff]")
# Publicado no contrato (`pattern` de `items[].name`); vale em Python e em ECMA-262. Fora dele
# ficam o comprimento, com minLength/maxLength próprios; os nomes "." e "..", que exigiriam
# lookahead; os surrogates soltos, cuja faixa num conjunto negado o gerador do Schemathesis
# 4.31 interpreta errado (gera caracteres que o padrão recusa); e o formato invisível fora do
# plano básico (U+E0001 e afins), que sem a flag `u` o ECMA-262 só escreve como par de
# surrogates. Todos seguem recusados aqui.
UPLOAD_NAME_PATTERN = rf"^[^/\\{_CONTROL_CHARS}{_BMP_FORMAT_CHARS}]*$"

_LIVE_STATES = (UploadState.CREATED, UploadState.RECEIVING, UploadState.READY)
# Classe do advisory lock, ao lado das de `runs.acceptance` (0x6773_0001 e 0x6773_0002) e de
# `upload_requests` (0x6773_0003).
ADVISORY_CLASS_LIVE_UPLOADS = 0x6773_0004
ADVISORY_CLASS_ARTIFACT_REUSE = 0x6773_0005
REUSE_ARTIFACT_OPERATION = "reuse_artifact"
_CANONICAL_SEPARATORS = (",", ":")

# Só o que `_view` lê: uma coluna nova na tabela não entra na projeção sem que alguém a use.
_VIEW_COLUMNS = (
    upload.c.id,
    upload.c.original_name,
    upload.c.expected_size,
    upload.c.state,
    upload.c.created_at,
    upload.c.ready_at,
    upload.c.expires_at,
    upload.c.deleted_at,
)


class ArtifactReuseConflictError(FilesError):
    """O artefato ou seu objeto não pode ser reutilizado como upload (→ 409 `STATE_CONFLICT`)."""


class UploadIntent(NamedTuple):
    name: str
    expected_size: int


class _WriterClaim(NamedTuple):
    storage_key: str
    expected_size: int
    # Do claim até o vencimento do upload, pelo relógio do banco.
    time_left: timedelta


@dataclass(frozen=True)
class UploadView:
    id: uuid.UUID
    # `None` 30 dias depois, só em upload excluído (1.7, "Retenção").
    original_name: str | None
    expected_size: int
    state: UploadState
    # Conhecidos só depois que o conteúdo foi persistido.
    size_bytes: int | None
    sha256: bytes | None
    created_at: datetime
    ready_at: datetime | None
    expires_at: datetime
    deleted_at: datetime | None
    availability: Availability


@dataclass(frozen=True)
class IdempotentRequest:
    """Idempotency-Key do pedido e o SHA-256 do corpo, gravados em cada linha do lote."""

    key: str
    body_hash: bytes


@dataclass(frozen=True)
class ReadyUpload:
    upload_id: uuid.UUID
    object_id: uuid.UUID
    original_name: str
    size_bytes: int
    sha256: bytes


def create_intents(
    session: Session,
    owner_id: uuid.UUID,
    items: Sequence[tuple[str, int]],
    request: IdempotentRequest | None = None,
) -> list[UploadView]:
    """Cria um lote de intenções de upload, na ordem recebida, cada uma com seu objeto pendente.

    O lote que passaria de `MAX_LIVE_UPLOADS_PER_ACCOUNT` uploads vivos é recusado inteiro com
    `LiveUploadLimitError`, e o que passaria de `MAX_UPLOADS_CREATED_PER_DAY` criados em 24 h, com
    `DailyUploadLimitError`. Reserva o tamanho declarado de cada intenção, no mínimo
    `MIN_INTENT_RESERVED_BYTES` (detentor `upload`), tudo ou nada: acima do teto levanta
    `AccountCapacityExceededError` ou `GlobalCapacityExceededError`, e quem chama desfaz. Com
    `request`, cada linha guarda a chave, o hash do corpo e a própria posição no pedido, para
    `upload_requests` achar o lote de novo.
    """
    intents = parse_intents(items)
    _ensure_creation_room(session, owner_id, len(intents))
    object_ids = session.execute(
        insert(stored_object).returning(stored_object.c.id, sort_by_parameter_order=True),
        [{"owner_id": owner_id, "storage_key": _new_upload_key()} for _ in intents],
    ).scalars()
    rows = session.execute(
        insert(upload)
        .values(expires_at=func.now() + INCOMPLETE_UPLOAD_TTL)
        .returning(*_VIEW_COLUMNS, sort_by_parameter_order=True),
        [
            {
                "owner_id": owner_id,
                "object_id": object_id,
                "original_name": intent.name,
                "expected_size": intent.expected_size,
                **_request_columns(request, index),
            }
            for index, (intent, object_id) in enumerate(zip(intents, object_ids, strict=True))
        ],
    ).all()
    capacity.reserve_many(
        session,
        owner_id=owner_id,
        holder=capacity.HolderKind.UPLOAD,
        resource=capacity.Resource.STORAGE_BYTES,
        amounts={row.id: max(row.expected_size, MIN_INTENT_RESERVED_BYTES) for row in rows},
    )
    return [
        _view(row, size_bytes=None, sha256=None, availability=Availability.AVAILABLE)
        for row in rows
    ]


def reuse_artifact_as_upload(
    session: Session,
    owner_id: uuid.UUID,
    artifact_id: uuid.UUID,
    *,
    filename: str | None = None,
    idempotency_key: str | None = None,
) -> tuple[UploadView, bool]:
    """Cria um upload `ready` apontando para o `StoredObject` de um artefato `output` (ADR 007).

    Zero-copy e sem nova reserva em `capacity` (o objeto já tem reserva própria). Aplica os tetos
    de uploads vivos (`MAX_LIVE_UPLOADS_PER_ACCOUNT`) e diários (`MAX_UPLOADS_CREATED_PER_DAY`).
    Quando `idempotency_key` é informada, segue o mesmo modelo de `upload_requests`: trava a chave
    sem espera e faz replay enquanto vigente, recusando reuso com outro corpo ou artefato.

    Ordem de travas (ADR 071): chave de idempotência (sem espera) → conta (quem chama) →
    advisory dos uploads vivos (`ADVISORY_CLASS_LIVE_UPLOADS`) → Artifact (`FOR SHARE`) →
    StoredObject (`FOR SHARE`).
    """
    if filename is not None:
        problem = _name_problem(filename)
        if problem is not None:
            raise InvalidUploadRequestError("filename", problem)
    request: IdempotentRequest | None = None
    if idempotency_key is not None:
        request = IdempotentRequest(idempotency_key, _reuse_body_hash(artifact_id, filename))
        replay = _claim_reuse_idempotency(session, owner_id, request)
        if replay is not None:
            return replay, True
    _ensure_creation_room(session, owner_id, 1)
    artifact_row = _lock_reusable_artifact(session, owner_id, artifact_id)
    object_row = _lock_committed_object(session, owner_id, artifact_row.object_id)
    original_name = _reused_upload_name(artifact_id, artifact_row.file_name, filename)
    row = session.execute(
        insert(upload)
        .values(
            owner_id=owner_id,
            object_id=artifact_row.object_id,
            original_name=original_name,
            expected_size=object_row.size_bytes,
            state=UploadState.READY,
            ready_at=func.now(),
            expires_at=func.now() + READY_UPLOAD_TTL,
            **_request_columns(request, 0),
        )
        .returning(*_VIEW_COLUMNS)
    ).one()
    return (
        _view(
            row,
            size_bytes=object_row.size_bytes,
            sha256=object_row.sha256,
            availability=Availability.AVAILABLE,
        ),
        False,
    )


def receive_content(
    session: Session,
    storage: FileStorage,
    owner_id: uuid.UUID,
    upload_id: uuid.UUID,
    chunks: Iterable[bytes],
    *,
    clock: Callable[[], float] = time.monotonic,
    pool_patience_s: float = 0.0,
) -> UploadView:
    """Grava o conteúdo de um upload `created` e o deixa `ready`.

    Uma transação curta reserva o único escritor (`created → receiving`), a transferência para o
    storage acontece sem transação aberta, e outra transação curta conclui. Qualquer falha no
    caminho, inclusive perder a vez para a exclusão, apaga o que chegou ao disco e deixa o upload
    `failed`, sem reabri-lo. Se nem apagar der certo, ele segue `receiving`, com a reserva, até a
    retenção vencê-lo.

    O prazo total da transferência é o vencimento do upload: passou dele, o escritor para antes do
    bloco seguinte e falha com `UploadGoneError`, porque a retenção já pode ter liberado a reserva.
    `clock` (segundos, monotônico) mede esse prazo a partir de antes do claim, então o escritor
    não inicia bloco depois do vencimento visto pelo banco.

    As transações depois da transferência (concluir, falhar, ler o resultado) esperam o pool por
    até `pool_patience_s`: com o conteúdo já no disco, um pico curto de requisições não pode
    derrubar o envio.
    """
    started = clock()
    with session.begin():
        claim = _claim_writer(session, owner_id, upload_id)
    storage_key, expected_size = claim.storage_key, claim.expected_size
    deadline = started + claim.time_left.total_seconds()
    if expected_size > MAX_FILE_BYTES:
        # Só vídeo passa do teto comum (`max_file_bytes_for`); a extensão não prova que é vídeo.
        chunks = _require_video_signature(chunks)
    try:
        sha256, size = storage.create_exclusive(
            storage_key, _until_expiry(chunks, deadline, clock), max_bytes=expected_size
        )
    except ContentTooLargeError:
        _fail(session, storage, owner_id, upload_id, storage_key, pool_patience_s)
        raise UploadContentTooLargeError(expected_size) from None
    except Exception:
        _fail(session, storage, owner_id, upload_id, storage_key, pool_patience_s)
        raise
    if size != expected_size:
        _fail(session, storage, owner_id, upload_id, storage_key, pool_patience_s)
        raise UploadSizeMismatchError(expected_size)

    def complete() -> bool:
        with session.begin():
            return _complete(session, owner_id, upload_id, sha256, size)

    if not retry_on_pool_timeout(complete, patience_s=pool_patience_s):
        # Excluído ou expirado durante a transferência: o arquivo novo não tem dono.
        _fail(session, storage, owner_id, upload_id, storage_key, pool_patience_s)
        with session.begin():
            _raise_unavailable(session, owner_id, upload_id)

    def current() -> UploadView:
        with session.begin():
            return get_upload(session, owner_id, upload_id)

    return retry_on_pool_timeout(current, patience_s=pool_patience_s)


def get_upload(session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID) -> UploadView:
    views = get_uploads(session, owner_id, [upload_id])
    if not views:
        raise UploadNotFoundError
    return views[0]


def get_uploads(
    session: Session, owner_id: uuid.UUID, upload_ids: Sequence[uuid.UUID]
) -> list[UploadView]:
    """Estado atual dos uploads do dono, na ordem pedida; os que não existem ficam de fora."""
    rows = session.execute(
        select(
            *_VIEW_COLUMNS,
            stored_object.c.size_bytes,
            stored_object.c.sha256,
            stored_object.c.state.label("object_state"),
            (upload.c.expires_at <= func.now()).label("expired"),
        )
        .join(stored_object, stored_object.c.id == upload.c.object_id)
        .where(upload.c.id.in_(upload_ids), upload.c.owner_id == owner_id)
    ).all()
    by_id = {row.id: _current_view(row) for row in rows}
    return [by_id[upload_id] for upload_id in upload_ids if upload_id in by_id]


def request_deletion(session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID) -> None:
    """Torna o upload indisponível na hora; repetir é sucesso.

    Ordem de locks (ADR 071): Upload (`FOR UPDATE`) → StoredObject. O arquivo só sai do disco pela
    manutenção, quando não houver uso aberto. Upload incompleto não tem conteúdo confirmado: a
    retenção remove objeto e linha.
    """
    row = session.execute(
        select(upload.c.object_id, upload.c.deleted_at)
        .where(upload.c.id == upload_id, upload.c.owner_id == owner_id)
        .with_for_update()
    ).one_or_none()
    if row is None:
        raise UploadNotFoundError
    if row.deleted_at is not None:
        return
    open_use = exists().where(
        object_use.c.object_id == upload.c.object_id,
        object_use.c.ended_at.is_(None),
    )
    session.execute(
        update(upload)
        .where(upload.c.id == upload_id)
        .values(
            deleted_at=func.now(),
            original_name=case((~open_use, None), else_=upload.c.original_name),
        )
    )
    request_deletion_of_unreferenced(session, [row.object_id])


def lock_ready_uploads(
    session: Session, owner_id: uuid.UUID, upload_ids: Sequence[uuid.UUID]
) -> list[ReadyUpload]:
    """Confere e trava (`FOR SHARE`, em ordem de ID) uploads do dono prontos para uma execução.

    Devolve na ordem pedida. Qualquer um indisponível, pelo motivo que for, gera um único
    `InputNotAvailableError`. O `FOR SHARE` impede que a exclusão (`FOR UPDATE`) passe na frente
    até o fim da transação de quem chama, que registra o uso com `hold`.
    """
    if len(set(upload_ids)) != len(upload_ids):
        # Contrato de quem chama: `runs` recusa IDs repetidos antes de chegar aqui (1.6).
        raise ValueError("upload_ids repetidos")
    rows = session.execute(
        select(
            upload.c.id,
            upload.c.object_id,
            upload.c.original_name,
            stored_object.c.size_bytes,
            stored_object.c.sha256,
        )
        .join(stored_object, stored_object.c.id == upload.c.object_id)
        .where(
            upload.c.id.in_(upload_ids),
            upload.c.owner_id == owner_id,
            upload.c.state == UploadState.READY,
            upload.c.deleted_at.is_(None),
            upload.c.expires_at > func.now(),
            stored_object.c.state == ObjectState.COMMITTED,
        )
        .order_by(upload.c.id)
        .with_for_update(read=True, of=upload)
    ).all()
    if len(rows) != len(upload_ids):
        raise InputNotAvailableError
    by_id = {
        row.id: ReadyUpload(row.id, row.object_id, row.original_name, row.size_bytes, row.sha256)
        for row in rows
    }
    return [by_id[upload_id] for upload_id in upload_ids]


def stored_size_of(upload_id: ColumnElement[uuid.UUID]) -> ColumnElement[int]:
    """Bytes guardados do upload (0 se ainda sem conteúdo), como subconsulta correlacionada.

    Para `runs` somar a entrada processada sem ler as tabelas de `files`.
    """
    return (
        select(func.coalesce(stored_object.c.size_bytes, 0))
        .join(upload, upload.c.object_id == stored_object.c.id)
        .where(upload.c.id == upload_id)
        .scalar_subquery()
    )


def _ensure_creation_room(session: Session, owner_id: uuid.UUID, batch_size: int) -> None:
    """Recusa o lote que passaria do teto de uploads vivos ou do de criados em 24 h da conta.

    `LiveUploadLimitError` para o primeiro, `DailyUploadLimitError` para o segundo; se os dois
    estouram, vai o de espera maior, para o cliente não voltar cedo e levar outro 429. A trava vale
    até o fim da transação e serializa só as criações de lote da mesma conta: cada lote conta e
    insere antes que o próximo conte, então dois lotes paralelos não passam juntos de um teto.
    Ordem das travas (ADR 071): chave do lote (`upload_requests`) → vivos → pools do `capacity`.
    O objeto da trava é um hash de 32 bits; uma colisão só faz duas contas esperarem uma pela outra.
    """
    session.execute(
        select(
            func.pg_advisory_xact_lock(ADVISORY_CLASS_LIVE_UPLOADS, func.hashtext(str(owner_id)))
        )
    )
    refusals = [
        refusal
        for refusal in (
            _live_refusal(session, owner_id, batch_size),
            _daily_refusal(session, owner_id, batch_size),
        )
        if refusal is not None
    ]
    if refusals:
        raise max(refusals, key=lambda refusal: refusal.retry_after)


def _live_refusal(
    session: Session, owner_id: uuid.UUID, batch_size: int
) -> LiveUploadLimitError | None:
    live = session.execute(select(func.count()).where(*_live_uploads_of(owner_id))).scalar_one()
    excess = live + batch_size - MAX_LIVE_UPLOADS_PER_ACCOUNT
    if excess <= 0:
        return None
    wait = _wait_until_nth(
        session,
        upload.c.expires_at - func.now(),
        _live_uploads_of(owner_id),
        upload.c.expires_at,
        min(excess, live),
    )
    return LiveUploadLimitError(wait)


def _daily_refusal(
    session: Session, owner_id: uuid.UUID, batch_size: int
) -> DailyUploadLimitError | None:
    """Conta toda linha da janela, excluída ou falha, pelo índice `(owner_id, created_at)`."""
    created = session.execute(
        select(func.count()).where(*_created_in_window_of(owner_id))
    ).scalar_one()
    excess = created + batch_size - MAX_UPLOADS_CREATED_PER_DAY
    if excess <= 0:
        return None
    wait = _wait_until_nth(
        session,
        upload.c.created_at + UPLOAD_CREATION_WINDOW - func.now(),
        _created_in_window_of(owner_id),
        upload.c.created_at,
        min(excess, created),
    )
    return DailyUploadLimitError(wait)


def _wait_until_nth(
    session: Session,
    time_left: ColumnElement[timedelta],
    where: tuple[ColumnElement[bool], ...],
    order_by: ColumnElement[Any],
    count: int,
) -> timedelta:
    """`time_left` da `count`-ésima linha de `where` na ordem de `order_by`, nunca negativo.

    Outra instrução, outro snapshot, sem trava sobre as linhas: se elas vencem, são excluídas ou a
    retenção as remove depois da contagem, não há a `count`-ésima, e a espera fica em zero; quem
    chama aplica o piso.
    """
    if count == 0:
        return timedelta(0)
    wait: timedelta | None = session.execute(
        select(time_left).where(*where).order_by(order_by).offset(count - 1).limit(1)
    ).scalar_one_or_none()
    return max(wait or timedelta(0), timedelta(0))


def _created_in_window_of(owner_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    return (
        upload.c.owner_id == owner_id,
        upload.c.created_at > func.now() - UPLOAD_CREATION_WINDOW,
    )


def _live_uploads_of(owner_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    """Vivo: ainda pode receber conteúdo ou servir de entrada, pelo relógio do banco.

    `deleted_at IS NULL` sem parâmetro casa com o predicado do índice parcial
    `upload_owner_id_expires_at_idx`, que limita a varredura às linhas ainda não vencidas da conta.
    """
    return (
        upload.c.owner_id == owner_id,
        upload.c.deleted_at.is_(None),
        upload.c.expires_at > func.now(),
        upload.c.state.in_(_LIVE_STATES),
    )


def _request_columns(request: IdempotentRequest | None, index: int) -> dict[str, object]:
    if request is None:
        return {}
    return {
        "request_key": request.key,
        "request_hash": request.body_hash,
        "request_index": index,
    }


def _current_view(row: Row[Any, *tuple[Any, ...]]) -> UploadView:
    return _view(
        row,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        availability=Availability.of(
            deleted_at=row.deleted_at,
            expires_at=row.expires_at,
            expired=row.expired,
            object_missing=row.object_state == ObjectState.MISSING,
        ),
    )


def parse_intents(items: Sequence[tuple[str, int]]) -> list[UploadIntent]:
    """Confere o lote (contagem, nomes, tamanhos) e o devolve como intenções.

    Levanta `InvalidUploadRequestError` com o caminho do item. `upload_requests` chama antes de
    olhar a chave, para um lote inválido não virar recusa de chave nem quebrar o hash do corpo.
    """
    if not 1 <= len(items) <= MAX_BATCH_FILES:
        raise InvalidUploadRequestError("items", f"o lote deve ter de 1 a {MAX_BATCH_FILES} itens")
    intents = [UploadIntent(*item) for item in items]
    for index, intent in enumerate(intents):
        name_problem = _name_problem(intent.name)
        if name_problem is not None:
            raise InvalidUploadRequestError(f"items[{index}].name", name_problem)
        max_bytes = max_file_bytes_for(intent.name)
        if not 0 <= intent.expected_size <= max_bytes:
            raise InvalidUploadRequestError(
                f"items[{index}].expected_size", f"deve estar entre 0 e {max_bytes} bytes"
            )
    if sum(intent.expected_size for intent in intents) > MAX_BATCH_BYTES:
        raise InvalidUploadRequestError("items", f"o lote passa de {MAX_BATCH_BYTES} bytes")
    return intents


def _name_problem(name: str) -> str | None:
    """Nomes são dados, nunca caminhos (3.6): recusa o que poderia virar caminho ou controle."""
    if not 1 <= len(name) <= MAX_NAME_CHARS:
        return f"deve ter de 1 a {MAX_NAME_CHARS} caracteres"
    if name in {".", ".."}:
        return "não pode ser '.' nem '..'"
    if any(char in _NAME_SEPARATORS for char in name):
        return "não pode conter separadores de caminho"
    # Formato invisível (Cf) reordena ou esconde parte do nome exibido, como no nome do preset.
    if _FORBIDDEN_NAME_CHAR.search(name) or has_unsafe_char(name.translate(_ALLOWED_FORMAT_CHARS)):
        return "não pode conter caracteres de controle nem de formato invisível"
    return None


def _new_upload_key() -> str:
    # Aleatória e sem relação com o nome do usuário.
    return f"{_UPLOAD_KEY_PREFIX}/{uuid.uuid4().hex}"


def _claim_writer(session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID) -> _WriterClaim:
    """`created → receiving` por atualização condicional: só um escritor passa."""
    row = session.execute(
        update(upload)
        .where(
            upload.c.id == upload_id,
            upload.c.owner_id == owner_id,
            upload.c.state == UploadState.CREATED,
            upload.c.deleted_at.is_(None),
            upload.c.expires_at > func.now(),
            stored_object.c.id == upload.c.object_id,
        )
        .values(state=UploadState.RECEIVING, expires_at=func.now() + INCOMPLETE_UPLOAD_TTL)
        .returning(
            stored_object.c.storage_key,
            upload.c.expected_size,
            (upload.c.expires_at - func.now()).label("time_left"),
        )
    ).one_or_none()
    if row is None:
        _raise_unavailable(session, owner_id, upload_id)
    return _WriterClaim(row.storage_key, row.expected_size, row.time_left)


def _until_expiry(
    chunks: Iterable[bytes], deadline: float, clock: Callable[[], float]
) -> Iterator[bytes]:
    """Repassa os blocos ao storage enquanto o upload não venceu; depois, o escritor perde a vez."""
    for chunk in chunks:
        if clock() >= deadline:
            raise UploadGoneError
        yield chunk


def _require_video_signature(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """Repassa os blocos só se os primeiros `HEADER_BYTES` bytes forem de MP4, MOV ou WebM.

    Acumula o cabeçalho, mesmo fatiado em blocos pequenos, e confere antes de entregar o primeiro
    byte; depois repassa os blocos sem copiar. Conteúdo menor que o cabeçalho é conferido inteiro.
    """
    iterator = iter(chunks)
    held: list[bytes] = []
    held_bytes = 0
    for chunk in iterator:
        held.append(chunk)
        held_bytes += len(chunk)
        if held_bytes >= HEADER_BYTES:
            break
    try:
        # Cada bloco contribui no máximo com `HEADER_BYTES`: um bloco grande não é copiado.
        detect_container(b"".join(chunk[:HEADER_BYTES] for chunk in held)[:HEADER_BYTES])
    except MediaRejected:
        raise UploadSignatureMismatchError from None
    yield from held
    yield from iterator


def _complete(
    session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID, sha256: bytes, size: int
) -> bool:
    """`receiving → ready` e objeto `committed`, na mesma transação; `False` se perdeu a vez.

    A reserva da intenção passa para o objeto pelo tamanho real, que é o declarado; a sobra do
    mínimo por intenção volta para a cota.
    """
    object_id = session.execute(
        update(upload)
        .where(
            upload.c.id == upload_id,
            upload.c.owner_id == owner_id,
            upload.c.state == UploadState.RECEIVING,
            upload.c.deleted_at.is_(None),
        )
        .values(
            state=UploadState.READY,
            ready_at=func.now(),
            expires_at=func.now() + READY_UPLOAD_TTL,
        )
        .returning(upload.c.object_id)
    ).scalar_one_or_none()
    if object_id is None:
        return False
    committed = session.execute(
        update(stored_object)
        .where(stored_object.c.id == object_id, stored_object.c.state == ObjectState.PENDING)
        .values(
            state=ObjectState.COMMITTED, sha256=sha256, size_bytes=size, committed_at=func.now()
        )
        .returning(stored_object.c.id)
    ).scalar_one_or_none()
    if committed is None:
        raise UploadObjectNotPendingError(object_id)
    _move_reservation_to_object(session, upload_id, object_id, size)
    return True


def _move_reservation_to_object(
    session: Session, upload_id: uuid.UUID, object_id: uuid.UUID, size: int
) -> None:
    try:
        capacity.transfer(
            session,
            from_holder=(capacity.HolderKind.UPLOAD, upload_id),
            to_holder=(capacity.HolderKind.OBJECT, object_id),
            amount=size,
        )
    except capacity.ReservationNotFoundError:
        # Intenção criada pela API anterior ao deploy da 0006, que não reservava. O upload
        # segue; a reconciliação da manutenção adota o objeto no ciclo seguinte.
        logger.warning(
            "upload sem reserva de capacidade",
            extra={"fields": {"alert": "upload_without_reservation", "upload_id": str(upload_id)}},
        )
    else:
        # Sobra do mínimo por intenção. Se a reserva era só o tamanho real (intenção criada antes
        # do mínimo, ou declarada acima dele), o `transfer` já a encerrou e liberar devolve 0.
        capacity.release(session, holder=capacity.HolderKind.UPLOAD, holder_id=upload_id)


def _fail(
    session: Session,
    storage: FileStorage,
    owner_id: uuid.UUID,
    upload_id: uuid.UUID,
    storage_key: str,
    pool_patience_s: float,
) -> None:
    """Remove o que tiver chegado ao disco e só então faz `receiving → failed` e libera a reserva.

    A reserva cobre o arquivo enquanto ele existir: se a remoção falhar, a exceção sobe com o
    upload ainda `receiving` e reservado, e a retenção leva os dois no vencimento. O objeto segue
    `pending` até a retenção remover linha e objeto.
    """
    storage.delete(storage_key)

    def mark_failed() -> None:
        with session.begin():
            failed = session.execute(
                update(upload)
                .where(
                    upload.c.id == upload_id,
                    upload.c.owner_id == owner_id,
                    upload.c.state == UploadState.RECEIVING,
                )
                .values(state=UploadState.FAILED)
                .returning(upload.c.id)
            ).scalar_one_or_none()
            if failed is not None:
                capacity.release(session, holder=capacity.HolderKind.UPLOAD, holder_id=upload_id)

    retry_on_pool_timeout(mark_failed, patience_s=pool_patience_s)


def _raise_unavailable(session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID) -> NoReturn:
    """Explica por que o upload não aceitou a operação, sem revelar uploads de outra conta."""
    row = session.execute(
        select(upload.c.state, upload.c.deleted_at, upload.c.expires_at <= func.now()).where(
            upload.c.id == upload_id, upload.c.owner_id == owner_id
        )
    ).one_or_none()
    if row is None:
        raise UploadNotFoundError
    state, deleted_at, expired = row
    if deleted_at is not None or expired:
        raise UploadGoneError
    raise UploadStateConflictError(UploadState(state))


def _view(
    row: Row[Any, *tuple[Any, ...]],
    *,
    size_bytes: int | None,
    sha256: bytes | None,
    availability: Availability,
) -> UploadView:
    return UploadView(
        id=row.id,
        original_name=row.original_name,
        expected_size=row.expected_size,
        state=UploadState(row.state),
        size_bytes=size_bytes,
        sha256=sha256,
        created_at=row.created_at,
        ready_at=row.ready_at,
        expires_at=row.expires_at,
        deleted_at=row.deleted_at,
        availability=availability,
    )


class _ReusableArtifact(NamedTuple):
    object_id: uuid.UUID
    file_name: str | None


class _CommittedObject(NamedTuple):
    size_bytes: int
    sha256: bytes


def _reuse_body_hash(artifact_id: uuid.UUID, filename: str | None) -> bytes:
    canonical = json.dumps(
        [REUSE_ARTIFACT_OPERATION, str(artifact_id), filename],
        ensure_ascii=False,
        separators=_CANONICAL_SEPARATORS,
    )
    return hashlib.sha256(canonical.encode()).digest()


def _claim_reuse_idempotency(
    session: Session, owner_id: uuid.UUID, request: IdempotentRequest
) -> UploadView | None:
    """Trava a chave de reuso sem espera e devolve o replay vigente, se houver."""
    acquired = session.execute(
        select(
            func.pg_try_advisory_xact_lock(
                ADVISORY_CLASS_ARTIFACT_REUSE,
                func.hashtext(f"{owner_id}:{REUSE_ARTIFACT_OPERATION}:{request.key}"),
            )
        )
    ).scalar_one()
    if not acquired:
        raise UploadRequestInProgressError
    rows = session.execute(
        select(upload.c.id, upload.c.request_hash)
        .where(
            upload.c.owner_id == owner_id,
            upload.c.request_key == request.key,
            upload.c.created_at > func.now() - UPLOAD_REQUEST_KEY_TTL,
        )
        .order_by(upload.c.request_index)
    ).all()
    if not rows:
        return None
    if len(rows) != 1 or bytes(rows[0].request_hash) != request.body_hash:
        raise UploadRequestKeyReusedError
    return get_upload(session, owner_id, rows[0].id)


def _lock_reusable_artifact(
    session: Session, owner_id: uuid.UUID, artifact_id: uuid.UUID
) -> _ReusableArtifact:
    """Trava (`FOR SHARE`) e valida o artefato `output` do dono para reuso."""
    row = session.execute(
        select(
            artifact.c.object_id,
            artifact.c.role,
            artifact.c.file_name,
            artifact.c.deleted_at,
            (artifact.c.expires_at <= func.now()).label("expired"),
        )
        .where(artifact.c.id == artifact_id, artifact.c.owner_id == owner_id)
        .with_for_update(read=True)
    ).one_or_none()
    if row is None:
        raise ArtifactNotFoundError
    if row.role != ArtifactRole.OUTPUT:
        raise ArtifactReuseConflictError(
            "Apenas artefatos de saída podem ser reutilizados como entrada."
        )
    if row.deleted_at is not None or row.expired:
        raise ArtifactReuseConflictError(
            "O artefato expirou ou foi excluído e não pode ser reutilizado."
        )
    return _ReusableArtifact(row.object_id, row.file_name)


def _lock_committed_object(
    session: Session, owner_id: uuid.UUID, object_id: uuid.UUID
) -> _CommittedObject:
    """Trava (`FOR SHARE`) e garante que o `StoredObject` continua `committed`."""
    row = session.execute(
        select(stored_object.c.state, stored_object.c.size_bytes, stored_object.c.sha256)
        .where(stored_object.c.id == object_id, stored_object.c.owner_id == owner_id)
        .with_for_update(read=True)
    ).one()
    if row.state != ObjectState.COMMITTED:
        raise ArtifactReuseConflictError(
            "O conteúdo do artefato não está disponível para reutilização."
        )
    if row.size_bytes is None or row.sha256 is None:
        raise RuntimeError(f"objeto {object_id} committed sem tamanho ou sha256")
    return _CommittedObject(row.size_bytes, row.sha256)


def _reused_upload_name(artifact_id: uuid.UUID, raw_name: str | None, override: str | None) -> str:
    """Nome seguro para `upload.original_name`, preferindo `override` já validado."""
    if override is not None:
        return override
    fallback = f"output-{artifact_id}"
    candidate = PurePosixPath((raw_name or fallback).replace("\\", "/")).name
    if _name_problem(candidate) is None:
        return candidate
    stem = safe_stem(candidate, fallback)
    ext = extension_of(candidate)
    max_stem = max(1, MAX_NAME_CHARS - len(ext))
    sanitized = f"{stem[:max_stem]}{ext}"
    return sanitized if _name_problem(sanitized) is None else fallback
