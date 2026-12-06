"""Retenção de arquivos para o processo `maintenance` (docs/GoblinShiftPlan.md, 1.7 e 3.4).

Cada função processa um lote numa transação própria e curta, travando com
`FOR UPDATE SKIP LOCKED` para não esperar por API ou worker. O laço que as repete é da fatia da
manutenção.

Ordem entre banco e disco: o estado é confirmado no banco primeiro e o arquivo é apagado depois
do commit; a ordem inversa poderia deixar uma linha apontando para um arquivo que já não existe
caso o commit falhasse, e quem confiasse na linha leria um objeto sumido. Para o arquivo não ficar
órfão quando o processo cai ou o disco recusa no meio, a chave entra na outbox `file_removal` na
mesma transação que o tira de uso, e só sai dela depois que o arquivo deixa o disco
(`remove_files_after_commit`). A manutenção repete o que ficou (`retry_file_removals`). As falhas
de remoção vão para o relatório e para o log, com a chave, e não interrompem o lote.
"""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Row,
    Text,
    and_,
    bindparam,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from goblinshift import capacity
from goblinshift.files.limits import (
    EXPIRY_BATCH_SIZE,
    PURGE_MAX_BYTES,
    PURGE_MAX_OBJECTS,
    UPLOAD_MAX_LIFETIME,
    UPLOAD_REQUEST_KEY_TTL,
)
from goblinshift.files.objects import (
    has_valid_reference,
    request_deletion_of_unreferenced,
    select_purgeable,
)
from goblinshift.files.states import ObjectState, UploadState
from goblinshift.files.storage import FileStorage, ObjectTamperedError
from goblinshift.files.tables import artifact, file_removal, object_use, stored_object, upload
from goblinshift.platform.sql import skip_locked_batch
from goblinshift.platform.telemetry import exception_fields

logger = logging.getLogger(__name__)

# Retenção longa (1.7): o nome do upload sai até 30 dias depois da criação (ou logo após o fim
# do uso se excluído pelo dono); linhas de arquivos já removidos do disco, aos 90.
NAME_AFTER = UPLOAD_MAX_LIFETIME
FILE_ROWS_AFTER = timedelta(days=90)
_GONE_FROM_DISK = (ObjectState.DELETED, ObjectState.MISSING)
# Os filtros de `state` que casam com um índice parcial (migração 0024) saem como literal no SQL,
# não como parâmetro: o psycopg prepara a consulta depois de 5 execuções, e o plano genérico só
# prova o predicado do índice com o valor à vista.
_NOT_READY = upload.c.state != literal(UploadState.READY.value, Text, literal_execute=True)
_GONE = stored_object.c.state.in_(
    bindparam(
        "gone_states", [s.value for s in _GONE_FROM_DISK], expanding=True, literal_execute=True
    )
)

# (id, storage_key, size_bytes), como devolvido por `select_purgeable`.
type _Candidate = Row[tuple[uuid.UUID, str, int]]


@dataclass(frozen=True)
class PurgeReport:
    objects: int
    bytes: int
    # Havia mais objetos a remover do que o limitador permite num ciclo: a manutenção alerta.
    limit_reached: bool
    # Linhas já `deleted` cujo arquivo não saiu do disco (órfãos a investigar).
    failed_keys: tuple[str, ...]


@dataclass(frozen=True)
class IncompleteUploadsExpiry:
    uploads: int
    # As linhas já saíram: estas chaves só existem aqui, e os arquivos delas ficaram no disco.
    failed_keys: tuple[str, ...]


@dataclass(frozen=True)
class FileRemovalRetry:
    removed: int
    # Seguem na outbox: a próxima volta tenta de novo.
    failed_keys: tuple[str, ...]


def remove_file_after_commit(storage: FileStorage, key: str) -> bool:
    """Apaga um arquivo que nenhuma linha da outbox registra; `False` se ele ficou no disco.

    Para chaves fora da outbox, como as reservadas pelo worker antes de existir linha: nada repete
    a remoção, e a falha vira alerta com a chave. Um diretório adulterado no caminho é uma dessas
    falhas. O que saiu do banco usa `remove_files_after_commit`, que a manutenção repete.
    """
    return _delete_from_disk(storage, key, alert=True)


def enqueue_file_removals(session: Session, keys: Sequence[str]) -> None:
    """Registra na outbox, na transação de quem chama, as chaves que acabam de sair de uso."""
    if keys:
        session.execute(
            pg_insert(file_removal)
            .values([{"storage_key": key} for key in keys])
            .on_conflict_do_nothing()
        )


def remove_files_after_commit(
    session: Session, storage: FileStorage, keys: Sequence[str]
) -> tuple[str, ...]:
    """Apaga do disco as chaves já na outbox e tira dela as que saíram; devolve as que ficaram.

    Numa transação própria, depois do commit de quem registrou as chaves. A que fica no disco
    segue na outbox, e `retry_file_removals` a repete: a falha vai ao log com a chave, sem alerta,
    porque o alerta de causa lê as que continuam pendentes depois de várias voltas.
    """
    failed = tuple(key for key in keys if not _delete_from_disk(storage, key, alert=False))
    _forget_removed(session, [key for key in keys if key not in failed])
    return failed


def retry_file_removals(
    session: Session, storage: FileStorage, *, older_than: timedelta, limit: int
) -> FileRemovalRetry:
    """Repete a remoção das chaves que ficaram na outbox há `older_than` ou mais.

    `older_than` deixa de fora a remoção em curso, entre o commit de quem registrou e o `unlink`.
    O lote fica travado (`SKIP LOCKED`) até a linha sair, para duas manutenções não repetirem a
    mesma chave. Arquivo que já não existe é sucesso: o estado final é o mesmo.
    """
    with session.begin():
        keys = list(
            session.execute(
                select(file_removal.c.storage_key)
                .where(file_removal.c.requested_at <= func.now() - older_than)
                .order_by(file_removal.c.requested_at, file_removal.c.storage_key)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).scalars()
        )
        failed = tuple(key for key in keys if not _delete_from_disk(storage, key, alert=False))
        removed = [key for key in keys if key not in failed]
        if removed:
            session.execute(delete(file_removal).where(file_removal.c.storage_key.in_(removed)))
    return FileRemovalRetry(removed=len(removed), failed_keys=failed)


def file_removals_pending(session: Session) -> int:
    """Chaves que ainda esperam sair do disco: o medidor que o alerta de causa lê."""
    pending: int = session.execute(select(func.count()).select_from(file_removal)).scalar_one()
    return pending


def _forget_removed(session: Session, keys: Sequence[str]) -> None:
    if keys:
        with session.begin():
            session.execute(delete(file_removal).where(file_removal.c.storage_key.in_(keys)))


def _delete_from_disk(storage: FileStorage, key: str, *, alert: bool) -> bool:
    """Apaga do disco; `alert` marca a falha que nada repete, a única que pede alguém."""
    try:
        storage.delete(key)
    except (OSError, ObjectTamperedError) as error:
        fields: dict[str, object] = {"storage_key": key, **exception_fields(error)}
        if alert:
            fields |= {"alert": "purge_file_not_removed"}
        logger.warning("arquivo não removido do disco", exc_info=True, extra={"fields": fields})
        return False
    return True


def expire_incomplete_uploads(session: Session, storage: FileStorage) -> IncompleteUploadsExpiry:
    """Remove linha e objeto de uploads incompletos vencidos ou excluídos (1.7: "1 hora").

    Upload incompleto nunca chegou a uma execução nem tem conteúdo confirmado, então não há
    histórico a preservar. A reserva da intenção é liberada na mesma transação. Upload
    `receiving` excluído não sai antes do vencimento: o arquivo do escritor ainda ocupa disco, e
    liberar a reserva deixaria a conta reservar de novo esse espaço. O escritor perde a vez na
    conclusão condicional, apaga o próprio arquivo e só então libera a reserva (`failed`).
    """
    with session.begin():
        rows = session.execute(
            select(upload.c.id, upload.c.object_id, stored_object.c.storage_key)
            .join(stored_object, stored_object.c.id == upload.c.object_id)
            .where(
                _NOT_READY,
                or_(
                    upload.c.expires_at <= func.now(),
                    and_(
                        upload.c.deleted_at.is_not(None),
                        upload.c.state != UploadState.RECEIVING,
                    ),
                ),
            )
            .order_by(upload.c.expires_at, upload.c.id)
            .limit(EXPIRY_BATCH_SIZE)
            .with_for_update(skip_locked=True, of=upload)
        ).all()
        if rows:
            upload_ids = [r.id for r in rows]
            session.execute(delete(upload).where(upload.c.id.in_(upload_ids)))
            capacity.release_many(session, holder=capacity.HolderKind.UPLOAD, holder_ids=upload_ids)
            session.execute(
                delete(stored_object).where(
                    stored_object.c.id.in_([r.object_id for r in rows]),
                    stored_object.c.state == ObjectState.PENDING,
                )
            )
            enqueue_file_removals(session, [row.storage_key for row in rows])
    failed_keys = remove_files_after_commit(session, storage, [row.storage_key for row in rows])
    return IncompleteUploadsExpiry(uploads=len(rows), failed_keys=failed_keys)


def expire_unused_uploads(session: Session) -> int:
    """Exclui uploads prontos vencidos sem uso aberto (1.7: "24 horas").

    Upload em uso por uma execução segue válido; o `release` da execução o estende para 48 h
    depois do término (`objects.release`), e só então volta a valer o prazo.
    A linha permanece com `deleted_at`, porque o histórico das execuções a referencia.
    """
    open_use = exists().where(
        object_use.c.object_id == upload.c.object_id, object_use.c.ended_at.is_(None)
    )
    with session.begin():
        rows = session.execute(
            select(upload.c.id, upload.c.object_id)
            .where(
                upload.c.state == UploadState.READY,
                upload.c.deleted_at.is_(None),
                upload.c.expires_at <= func.now(),
                ~open_use,
            )
            .order_by(upload.c.expires_at, upload.c.id)
            .limit(EXPIRY_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).all()
        if rows:
            session.execute(
                update(upload)
                .where(upload.c.id.in_([r.id for r in rows]))
                .values(deleted_at=func.now())
            )
            request_deletion_of_unreferenced(session, [r.object_id for r in rows])
    return len(rows)


def expire_artifacts(session: Session) -> int:
    """Exclui artefatos vencidos (1.7: "48 horas"); downloads abertos seguram só o arquivo."""
    with session.begin():
        rows = session.execute(
            select(artifact.c.id, artifact.c.object_id)
            .where(artifact.c.deleted_at.is_(None), artifact.c.expires_at <= func.now())
            .order_by(artifact.c.expires_at, artifact.c.id)
            .limit(EXPIRY_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).all()
        if rows:
            session.execute(
                update(artifact)
                .where(artifact.c.id.in_([r.id for r in rows]))
                .values(deleted_at=func.now())
            )
            request_deletion_of_unreferenced(session, [r.object_id for r in rows])
    return len(rows)


def purge_deleted_objects(session: Session, storage: FileStorage) -> PurgeReport:
    """Remove fisicamente objetos pedidos para exclusão, sem uso nem referência válida.

    Limitador de 3.4: no máximo `PURGE_MAX_OBJECTS` objetos ou `PURGE_MAX_BYTES` por ciclo.
    Busca um candidato a mais para saber se o limite cortou o lote. A reserva de cada objeto
    removido é liberada na mesma transação que o marca `deleted`.
    """
    with session.begin():
        candidates = session.execute(select_purgeable(limit=PURGE_MAX_OBJECTS + 1)).all()
        chosen = _within_governor(candidates)
        if chosen:
            object_ids = [c.id for c in chosen]
            session.execute(
                update(stored_object)
                .where(stored_object.c.id.in_(object_ids))
                .values(state=ObjectState.DELETED)
            )
            capacity.release_many(session, holder=capacity.HolderKind.OBJECT, holder_ids=object_ids)
            enqueue_file_removals(session, [c.storage_key for c in chosen])
    failed_keys = remove_files_after_commit(session, storage, [c.storage_key for c in chosen])
    return PurgeReport(
        objects=len(chosen),
        bytes=sum(c.size_bytes for c in chosen),
        limit_reached=len(chosen) < len(candidates),
        failed_keys=failed_keys,
    )


def anonymize_deleted_uploads(session: Session, now: datetime, limit: int) -> int:
    """Anula o nome dos uploads excluídos quando o prazo ou a exclusão pelo dono permitem.

    Upload vivo, reaproveitado por execuções seguidas, ainda é lido; e um uso aberto é uma
    execução que ainda vai copiar o nome para o `job.json`. Os dois esperam.
    """
    chosen = list(
        session.execute(
            select(upload.c.id)
            .where(
                upload.c.original_name.is_not(None),
                upload.c.deleted_at.is_not(None),
                ~_open_use_of(upload.c.object_id),
                _upload_name_due(now),
            )
            .order_by(upload.c.created_at, upload.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    if chosen:
        session.execute(update(upload).where(upload.c.id.in_(chosen)).values(original_name=None))
    return len(chosen)


def forget_upload_request_keys(session: Session, now: datetime, limit: int) -> int:
    """Anula a chave de idempotência dos lotes criados há `UPLOAD_REQUEST_KEY_TTL` ou mais.

    As três colunas saem juntas, como o CHECK `upload_request` exige. O replay só alcança o lote
    vigente (1 h), então anular depois de 24 h não muda resposta nenhuma; o índice parcial
    `upload_request_created_at_idx` limita a varredura às linhas que ainda têm chave.
    """
    chosen = list(
        session.execute(
            select(upload.c.id)
            .where(
                upload.c.request_key.is_not(None),
                upload.c.created_at <= now - UPLOAD_REQUEST_KEY_TTL,
            )
            .order_by(upload.c.created_at, upload.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    if chosen:
        session.execute(
            update(upload)
            .where(upload.c.id.in_(chosen))
            .values(request_key=None, request_hash=None, request_index=None)
        )
    return len(chosen)


@dataclass(frozen=True)
class HistoryReferences:
    """Como `runs` diz se o histórico ainda aponta para um upload ou artefato.

    `files` fica abaixo de `runs` nas camadas e não lê as tabelas dela: quem chama passa os
    predicados (`EXISTS` correlacionado sobre `run_input` e `run_output`). O de upload recebe o
    dono e o id do upload, as colunas que quem chama usa (inclusive sob alias), e não assume a
    tabela `upload`.
    """

    upload: Callable[[ColumnElement[uuid.UUID], ColumnElement[uuid.UUID]], ColumnElement[bool]]
    artifact: Callable[[ColumnElement[uuid.UUID]], ColumnElement[bool]]


def delete_old_file_rows(
    session: Session, now: datetime, limit: int, history: HistoryReferences
) -> int:
    """Apaga as linhas de objetos que já saíram do disco e que o histórico não usa mais.

    Ordem segura: a linha só sai depois do arquivo (`deleted` ou `missing`), nunca antes, para
    nenhum arquivo ficar no disco sem registro. Upload e artefato saem aos 90 dias da criação e só
    sem `run_input`/`run_output` apontando para eles, isto é, depois da remoção da Run
    (`runs.retention.delete_old_runs`); o objeto também precisa ter 90 dias. Usos encerrados há
    90 dias saem no mesmo lote. Devolve quantos objetos foram apagados.
    """
    cutoff = now - FILE_ROWS_AFTER
    _delete_old_ended_uses(session, cutoff, limit)
    blocking_upload = exists().where(
        upload.c.object_id == stored_object.c.id,
        or_(
            upload.c.deleted_at.is_(None),
            upload.c.created_at > cutoff,
            history.upload(upload.c.owner_id, upload.c.id),
        ),
    )
    blocking_artifact = exists().where(
        artifact.c.object_id == stored_object.c.id,
        or_(
            artifact.c.deleted_at.is_(None),
            artifact.c.created_at > cutoff,
            history.artifact(artifact.c.id),
        ),
    )
    any_use = exists().where(object_use.c.object_id == stored_object.c.id)
    chosen = list(
        session.execute(
            select(stored_object.c.id)
            .where(
                _GONE,
                # Também o candidato que nunca virou artefato fica os 90 dias, como o resto.
                stored_object.c.created_at <= cutoff,
                ~any_use,
                ~blocking_upload,
                ~blocking_artifact,
            )
            .order_by(stored_object.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    if chosen:
        session.execute(delete(upload).where(upload.c.object_id.in_(chosen)))
        session.execute(delete(artifact).where(artifact.c.object_id.in_(chosen)))
        session.execute(delete(stored_object).where(stored_object.c.id.in_(chosen)))
    return len(chosen)


def file_backlog(session: Session, now: datetime) -> dict[str, int]:
    """O que ainda falta anular, expirar ou apagar em `files`: a métrica do tamanho do acúmulo.

    Os vencidos usam o mesmo predicado dos passos que os expiram; o que sobra depois do ciclo é o
    que o lote não alcançou. `objects_to_purge` conta todo pedido de exclusão, inclusive o que um
    download aberto ainda segura.
    """
    deleted_before = (upload.c.deleted_at.is_not(None),)
    to_anonymize: int = session.execute(
        select(func.count()).where(
            *deleted_before,
            upload.c.original_name.is_not(None),
            _upload_name_due(now),
        )
    ).scalar_one()
    to_delete: int = session.execute(
        select(func.count()).where(*deleted_before, upload.c.created_at <= now - FILE_ROWS_AFTER)
    ).scalar_one()
    incomplete: int = session.execute(
        select(func.count()).where(
            upload.c.state != UploadState.READY,
            or_(upload.c.expires_at <= now, upload.c.deleted_at.is_not(None)),
        )
    ).scalar_one()
    artifacts: int = session.execute(
        select(func.count()).where(artifact.c.deleted_at.is_(None), artifact.c.expires_at <= now)
    ).scalar_one()
    to_purge: int = session.execute(
        select(func.count()).where(stored_object.c.state == ObjectState.DELETE_REQUESTED)
    ).scalar_one()
    return {
        "uploads_to_anonymize": to_anonymize,
        "uploads_to_delete": to_delete,
        "incomplete_uploads_to_expire": incomplete,
        "artifacts_to_expire": artifacts,
        "objects_to_purge": to_purge,
    }


def has_unsettled_candidate(attempt_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    """A tentativa tem candidato que o descarte ainda precisa achar por ela.

    Pendente (sem conteúdo confirmado) ou confirmado sem upload nem artefato válido. Quem já foi
    pedido para exclusão segue pelo expurgo, que não depende da tentativa. É um predicado, e não
    uma consulta, para quem escolhe o lote filtrar no próprio SELECT.
    """
    unsettled = or_(
        stored_object.c.state == ObjectState.PENDING,
        (stored_object.c.state == ObjectState.COMMITTED) & ~has_valid_reference(),
    )
    return exists().where(stored_object.c.attempt_id == attempt_id, unsettled)


def next_storage_release_in(session: Session, owner_id: uuid.UUID) -> timedelta | None:
    """Tempo até o próximo upload ou artefato válido da conta vencer; `None` se não houver.

    Base do `Retry-After` da cota de armazenamento: é a próxima liberação que se sabe prever.
    """
    pending = union_all(
        select(upload.c.expires_at.label("expires_at")).where(
            upload.c.owner_id == owner_id, upload.c.deleted_at.is_(None)
        ),
        select(artifact.c.expires_at.label("expires_at")).where(
            artifact.c.owner_id == owner_id, artifact.c.deleted_at.is_(None)
        ),
    ).subquery()
    # O piso fica aqui e não num GREATEST: no PostgreSQL ele ignora NULL e apagaria o `None`.
    wait: timedelta | None = session.execute(
        select(func.min(pending.c.expires_at) - func.now())
    ).scalar_one()
    return None if wait is None else max(wait, timedelta(0))


def reconcile_capacity(session: Session, *, limit: int) -> capacity.ReconcileReport:
    """Reconcilia os pools e adota objetos que ocupam espaço sem reserva (plano da fatia 6, 3.3).

    Durante o deploy da 0006, a API anterior cria uploads e o worker anterior publica artefatos
    sem reserva. Candidatos de uma tentativa ainda sem artefato ficam de fora: a reserva da Run
    os cobre. Numa transação própria e curta.

    Os órfãos ficam travados até a adoção: sem isso, o expurgo (`deleted`) ou a varredura
    (`missing`) confirmariam entre a leitura e o INSERT, e a reserva nova ficaria presa a um
    objeto removido. Ordem de travas (ADR 071): objetos, depois pools, a mesma do expurgo. Com
    `SKIP LOCKED`, um objeto que outro já travou fica para o próximo ciclo; e a releitura do
    READ COMMITTED depois da trava descarta o que mudou de estado entrementes.
    """
    with session.begin():
        orphans = session.execute(
            select(stored_object.c.id, stored_object.c.owner_id, stored_object.c.size_bytes)
            .where(
                stored_object.c.state.in_([ObjectState.COMMITTED, ObjectState.DELETE_REQUESTED]),
                or_(stored_object.c.attempt_id.is_(None), _published_as_artifact()),
                ~capacity.has_live_reservation(capacity.HolderKind.OBJECT, stored_object.c.id),
            )
            .order_by(stored_object.c.id)
            .limit(limit)
            .with_for_update(of=stored_object, skip_locked=True)
        ).all()
        return capacity.reconcile(
            session,
            limit=limit,
            unreserved=[
                capacity.Unreserved(o.owner_id, capacity.HolderKind.OBJECT, o.id, o.size_bytes)
                for o in orphans
            ],
        )


def _open_use_of(object_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    return exists().where(object_use.c.object_id == object_id, object_use.c.ended_at.is_(None))


def _upload_name_due(now: datetime) -> ColumnElement[bool]:
    """Prazo vencido (30 d) ou exclusão pelo dono antes do vencimento."""
    return or_(
        upload.c.created_at <= now - NAME_AFTER,
        upload.c.deleted_at < upload.c.expires_at,
    )


def _delete_old_ended_uses(session: Session, cutoff: datetime, limit: int) -> None:
    chosen = skip_locked_batch(
        select(object_use.c.id).where(object_use.c.ended_at <= cutoff), limit
    )
    session.execute(delete(object_use).where(object_use.c.id.in_(select(chosen.c.id))))


def _published_as_artifact() -> ColumnElement[bool]:
    return exists().where(artifact.c.object_id == stored_object.c.id)


def _within_governor(
    candidates: Sequence[_Candidate],
) -> list[_Candidate]:
    """Prefixo dos candidatos que cabe no teto de objetos e de bytes do ciclo.

    O primeiro candidato sempre entra: um objeto maior que o teto de bytes, sozinho na frente
    da fila, travaria a remoção para sempre, e apagar um único objeto não é a remoção em massa
    que o limitador existe para conter.
    """
    chosen: list[_Candidate] = []
    total_bytes = 0
    for candidate in candidates:
        over_bytes = bool(chosen) and total_bytes + candidate.size_bytes > PURGE_MAX_BYTES
        if len(chosen) == PURGE_MAX_OBJECTS or over_bytes:
            break
        chosen.append(candidate)
        total_bytes += candidate.size_bytes
    return chosen
