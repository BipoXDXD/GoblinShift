"""Persistência da Run com fencing (docs/GoblinShiftPlan.md, 3.4 e 3.5).

A decisão é da máquina pura (`lifecycle`); aqui só se lê a Run como `RunState`, com o relógio do
banco, e se grava a `Transition` decidida. Toda escrita é condicionada à geração e ao status
lidos: se outra tentativa ou o reconciliador assumiu entre a leitura e a escrita, nenhuma linha
muda e `LostFencing` interrompe quem chamou, que para sem escrever mais nada.

Ordem de locks (ADR 071): Run → Attempt → arquivos. A liberação de usos e da reserva de capacidade
fica para uma transação seguinte (`release_run_holds`), como na publicação e na manutenção: a
publicação só move saldo entre reservas, sem travar pool depois da Run.
"""

import logging
import random
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Row, and_, exists, func, insert, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from goblinshift import capacity
from goblinshift.files.candidates import discard_candidates
from goblinshift.files.objects import release
from goblinshift.files.retention import remove_files_after_commit
from goblinshift.files.states import HolderKind
from goblinshift.files.storage import FileStorage
from goblinshift.files.tables import artifact, stored_object
from goblinshift.platform.db import sqlstate_of
from goblinshift.runs.lifecycle import (
    TERMINAL_STATUSES,
    DiscardCandidates,
    EndAttempt,
    ErrorCode,
    Phase,
    PublishOutputs,
    ReleaseReservations,
    RequestStop,
    RunState,
    StartAttempt,
    Status,
    Transition,
    YieldAttempt,
)
from goblinshift.runs.tables import attempt, run, run_output

logger = logging.getLogger(__name__)

# Deadlock e falha de serialização repetem a transação inteira, com teto (3.4).
RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})
MAX_TRANSACTION_ATTEMPTS = 3
# Backoff linear com "equal jitter": a pausa cai em [teto/2, teto], onde teto = base * tentativa.
# Sem o sorteio, workers que colidem juntos dormem o mesmo tempo e colidem de novo (auditoria L3).
RETRY_BASE_PAUSE_S = 0.05
MIN_PAUSE_FRACTION = 0.5

ACTIVE_STATUSES = frozenset({Status.RUNNING, Status.STOPPING})

# Chamado com o id da Run que acabou de chegar a estado terminal, depois do commit e da
# liberação dos usos: emite o evento de término (goblinshift.runs.finished, 3.7).
RunFinishedHook = Callable[[uuid.UUID], None]


class LostFencing(Exception):  # noqa: N818 - vocabulário do protocolo (3.4: fencing)
    """Outra tentativa ou o reconciliador assumiu a execução; quem recebe para sem escrever."""


def container_name(attempt_id: uuid.UUID) -> str:
    """Nome determinístico do executor da tentativa: repetir o `start` adota o existente."""
    return f"gs-exec-{attempt_id}"


@dataclass(frozen=True)
class Fence:
    """Token de fencing de quem escreve: a geração lida e, para o coordenador, a sua Attempt."""

    run_id: uuid.UUID
    generation: int
    attempt_id: uuid.UUID | None = None


@dataclass(frozen=True)
class LiveAttempt:
    id: uuid.UUID
    generation: int
    number: int
    lease_expires_at: datetime
    executor_started_at: datetime | None


@dataclass(frozen=True)
class LoadedRun:
    """A Run travada (`FOR UPDATE`) e o `now()` da transação, o único relógio das decisões."""

    run_id: uuid.UUID
    owner_id: uuid.UUID
    state: RunState
    live_attempt: LiveAttempt | None
    now: datetime


# Chamado dentro da mesma transação de uma transição para estado terminal (`release_pending`),
# para gravar a outbox de webhooks atomicamente sem que `runs` importe `webhooks` (ADR 076).
RunTerminalHook = Callable[[Session, LoadedRun, RunState, Mapping[str, object] | None], None]


@dataclass(frozen=True)
class Applied:
    """O que sobra fazer depois do commit de uma transição."""

    run_id: uuid.UUID
    state: RunState
    started_attempt_id: uuid.UUID | None
    # O executor precisa receber `stop`; a confirmação vem num evento seguinte.
    stop_requested: bool
    # Usos de objetos a liberar numa transação seguinte (`release_run_holds`).
    release_pending: bool
    # Candidatos pendentes cuja linha saiu: os arquivos são apagados depois do commit.
    discarded_keys: tuple[str, ...]


def retry_pause_s(attempt_number: int, *, draw: Callable[[], float] = random.random) -> float:
    """Pausa antes da próxima retentativa: backoff linear com jitter, sempre dentro do teto.

    `draw` devolve um número em [0, 1); injetável para o teste fixar o sorteio.
    """
    ceiling_s = RETRY_BASE_PAUSE_S * attempt_number
    floor_s = ceiling_s * MIN_PAUSE_FRACTION
    return floor_s + (ceiling_s - floor_s) * draw()


def run_transaction[T](
    factory: sessionmaker[Session],
    work: Callable[[Session], T],
    *,
    draw: Callable[[], float] = random.random,
    sleep: Callable[[float], None] = time.sleep,
    retry_allowed: Callable[[float], bool] | None = None,
) -> T:
    """Roda `work` numa transação; deadlock ou serialização repetem tudo, até o teto.

    `work` precisa ser repetível: lê de novo o que decide, nunca reaproveita leitura anterior.
    A pausa entre tentativas tem jitter (`retry_pause_s`) para workers concorrentes não
    voltarem a colidir em sincronia.
    `retry_allowed` pode limitar a pausa e o início da próxima transação.
    """
    for attempt_number in range(1, MAX_TRANSACTION_ATTEMPTS + 1):
        try:
            with factory() as session, session.begin():
                return work(session)
        except DBAPIError as error:
            sqlstate = sqlstate_of(error)
            if sqlstate not in RETRYABLE_SQLSTATES or attempt_number == MAX_TRANSACTION_ATTEMPTS:
                raise
            delay = retry_pause_s(attempt_number, draw=draw)
            if retry_allowed is not None and not retry_allowed(delay):
                raise
            logger.warning(
                "transação repetida",
                extra={"fields": {"sqlstate": sqlstate, "attempt": attempt_number}},
            )
            sleep(delay)
            if retry_allowed is not None and not retry_allowed(0):
                raise
    raise RuntimeError("laço de retentativa terminou sem resultado")  # inalcançável


def load_owned_run(session: Session, owner_id: uuid.UUID, run_id: uuid.UUID) -> LoadedRun | None:
    """Lê e trava a Run de `owner_id`, para quem atende a requisição de uma conta.

    A Run de outra conta volta `None`, igual à inexistente. As rotas usam só esta.
    """
    return _load_run(session, run_id, owner_id=owner_id, skip_locked=False)


def load_run_any_owner(
    session: Session, run_id: uuid.UUID, *, skip_locked: bool = False
) -> LoadedRun | None:
    """Lê e trava a Run de qualquer conta: só para a manutenção e o worker.

    Nenhuma rota pode chamá-la (`tests/security/test_run_loader_fitness.py`).
    """
    return _load_run(session, run_id, owner_id=None, skip_locked=skip_locked)


def _load_run(
    session: Session,
    run_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None,
    skip_locked: bool,
) -> LoadedRun | None:
    """Lê e trava a Run (`FOR UPDATE`, ou `SKIP LOCKED` na manutenção) como `RunState`.

    `physical_attempts` e `executor_started` saem das Attempts, e `has_published_outputs` dos
    `RunOutput`: são dados derivados, nunca colunas que poderiam divergir. Eles são lidos num
    segundo comando, depois da trava (`_read_attempt_facts`).
    """
    conditions = [run.c.id == run_id]
    if owner_id is not None:
        conditions.append(run.c.owner_id == owner_id)
    row = session.execute(
        select(
            run.c.id,
            run.c.owner_id,
            run.c.status,
            run.c.phase,
            run.c.generation,
            run.c.claim_count,
            run.c.eligible_at,
            run.c.queue_expires_at,
            run.c.deadline_at,
            run.c.cancel_requested_at,
            run.c.stop_reason,
            run.c.error_code,
            func.now().label("now"),
        )
        .where(*conditions)
        .with_for_update(skip_locked=skip_locked)
    ).one_or_none()
    if row is None:
        return None
    derived = _read_attempt_facts(session, run_id)
    live_attempt = (
        LiveAttempt(
            derived.live_id,
            derived.live_generation,
            derived.live_number,
            derived.live_lease,
            derived.live_started,
        )
        if derived.live_id is not None
        else None
    )
    state = RunState(
        status=Status(row.status),
        phase=Phase(row.phase) if row.phase is not None else None,
        generation=row.generation,
        claim_count=row.claim_count,
        physical_attempts=derived.physical_attempts,
        executor_started=live_attempt is not None and live_attempt.executor_started_at is not None,
        eligible_at=row.eligible_at,
        queue_expires_at=row.queue_expires_at,
        deadline_at=row.deadline_at,
        cancel_requested=row.cancel_requested_at is not None,
        stop_reason=ErrorCode(row.stop_reason) if row.stop_reason is not None else None,
        error_code=ErrorCode(row.error_code) if row.error_code is not None else None,
        has_published_outputs=derived.published,
    )
    return LoadedRun(row.id, row.owner_id, state, live_attempt, row.now)


def _read_attempt_facts(session: Session, run_id: uuid.UUID) -> Row[Any]:
    """Attempt viva, tentativas físicas e saídas da Run já travada, num comando próprio.

    Em READ COMMITTED, o comando que espera uma trava recebe a versão nova da linha travada, mas
    as demais tabelas continuam no snapshot de quando ele começou: no mesmo comando do
    `FOR UPDATE`, a Attempt encerrada por quem segurava a trava voltaria viva. Um comando novo
    tem snapshot novo, e a trava impede que esses dados mudem daqui até o commit.
    """
    live = attempt.alias("live")
    physical = (
        select(func.count())
        .where(
            attempt.c.run_id == run.c.id,
            attempt.c.executor_started_at.is_not(None),
            attempt.c.yielded_at.is_(None),
        )
        .scalar_subquery()
    )
    return session.execute(
        select(
            physical.label("physical_attempts"),
            exists().where(run_output.c.run_id == run.c.id).label("published"),
            live.c.id.label("live_id"),
            live.c.generation.label("live_generation"),
            live.c.number.label("live_number"),
            live.c.lease_expires_at.label("live_lease"),
            live.c.executor_started_at.label("live_started"),
        )
        .select_from(run)
        .outerjoin(live, and_(live.c.run_id == run.c.id, live.c.ended_at.is_(None)))
        .where(run.c.id == run_id)
    ).one()


def lock_fenced(session: Session, fence: Fence, statuses: Collection[Status]) -> LoadedRun:
    """Trava a Run só se a geração, o status e a Attempt viva ainda forem os de quem escreve.

    O lock vale até o commit: entre esta leitura e as escritas da mesma transação, nenhum claim
    muda a geração. Qualquer divergência é `LostFencing`.
    """
    loaded = load_run_any_owner(session, fence.run_id)
    if loaded is None:
        raise LostFencing(f"execução {fence.run_id} não existe")
    state = loaded.state
    if state.generation != fence.generation or state.status not in statuses:
        raise LostFencing(
            f"execução {fence.run_id}: geração {state.generation}/{state.status}, "
            f"esperava {fence.generation}"
        )
    if fence.attempt_id is not None and (
        loaded.live_attempt is None or loaded.live_attempt.id != fence.attempt_id
    ):
        raise LostFencing(f"tentativa {fence.attempt_id} não é mais a viva")
    return loaded


def apply_transition(
    session: Session,
    loaded: LoadedRun,
    transition: Transition,
    *,
    lease: timedelta | None = None,
    attempt_error: str | None = None,
    publish: Callable[[Session], None] | None = None,
    summary: Mapping[str, object] | None = None,
    on_terminal: RunTerminalHook | None = None,
) -> Applied:
    """Grava a transição com fencing e aplica os efeitos de banco na ordem decidida.

    O `UPDATE` da Run exige a geração e o status lidos; na publicação, também ausência de
    cancelamento e `now() <= deadline_at` no relógio do banco (3.4). Zero linhas → `LostFencing`.
    """
    _update_run(session, loaded, transition.run, transition, summary)
    old, new = loaded.state, transition.run
    if new.physical_attempts > old.physical_attempts:
        _mark_executor_started(session, loaded)
    started_attempt_id: uuid.UUID | None = None
    stop_requested = release_pending = False
    discarded: list[str] = []
    for effect in transition.effects:
        match effect:
            case StartAttempt():
                started_attempt_id = _insert_attempt(session, loaded.run_id, effect, lease)
            case YieldAttempt():
                _yield_attempt(session, loaded.run_id, effect.generation)
            case EndAttempt():
                _end_attempt(session, loaded.run_id, effect.generation, attempt_error)
            case RequestStop():
                stop_requested = True
            case PublishOutputs():
                if publish is None:
                    raise ValueError("transição de publicação sem a função que publica")
                publish(session)
                _reserve_published_objects(session, loaded.run_id)
            case DiscardCandidates():
                discarded.extend(_discard(session, loaded, effect.generation))
            case ReleaseReservations():
                release_pending = True
    if release_pending and on_terminal is not None:
        on_terminal(session, loaded, new, summary)
    return Applied(
        run_id=loaded.run_id,
        state=new,
        started_attempt_id=started_attempt_id,
        stop_requested=stop_requested,
        release_pending=release_pending,
        discarded_keys=tuple(discarded),
    )


def release_run_holds(session: Session, run_id: uuid.UUID, generation: int) -> None:
    """Libera os usos de objetos e o resto da reserva de saída da execução terminal.

    Repetir é no-op.

    Condicionada à geração, como toda escrita (3.4): um worker atrasado não libera os usos de
    uma tentativa que não é a dele.
    """
    locked = session.execute(
        select(run.c.id)
        .where(
            run.c.id == run_id,
            run.c.generation == generation,
            run.c.status.in_(TERMINAL_STATUSES),
        )
        .with_for_update(read=True)
    ).one_or_none()
    if locked is None:
        raise LostFencing(f"execução {run_id} não está terminal na geração {generation}")
    release(session, HolderKind.RUN, run_id)
    capacity.release(session, holder=capacity.HolderKind.RUN, holder_id=run_id)


def complete_after_commit(
    factory: sessionmaker[Session],
    storage: FileStorage,
    applied: Applied,
    on_finished: RunFinishedHook | None = None,
) -> int:
    """O que a transição deixou para depois do commit: arquivos descartados, usos e o evento.

    `release_pending` só vem de transição para estado terminal (`ReleaseReservations`), então é
    também o sinal de que esta transição terminou a Run e o evento de término sai uma vez.

    Devolve quantos candidatos ficaram no disco, para o evento de quem chamou. Cada um fica
    sob `runs/{run}/g{n}/` até a manutenção repetir a remoção pela outbox (`file_removal`).

    Os usos saem antes da limpeza da outbox: uma falha do banco ao tirar as linhas não deixa os
    usos presos até a manutenção, e a chave que fica na outbox só se repete.
    """
    if applied.release_pending:
        run_transaction(
            factory,
            lambda session: release_run_holds(session, applied.run_id, applied.state.generation),
        )
    left_on_disk: tuple[str, ...] = ()
    if applied.discarded_keys:
        with factory() as session:
            left_on_disk = remove_files_after_commit(session, storage, applied.discarded_keys)
    if applied.release_pending and on_finished is not None:
        on_finished(applied.run_id)
    return len(left_on_disk)


def _reserve_published_objects(session: Session, run_id: uuid.UUID) -> None:
    """Passa da reserva da Run para cada objeto publicado o tamanho dele (ADR 024, D-5).

    Objeto que já tem reserva (a entrada reaproveitada como saída) não é contado de novo. O resto
    do teto continua com a Run até `release_run_holds`.
    """
    published = session.execute(
        select(stored_object.c.id, stored_object.c.size_bytes)
        .join(artifact, artifact.c.object_id == stored_object.c.id)
        .join(run_output, run_output.c.artifact_id == artifact.c.id)
        .where(
            run_output.c.run_id == run_id,
            ~capacity.has_live_reservation(capacity.HolderKind.OBJECT, stored_object.c.id),
        )
        .distinct()
        .order_by(stored_object.c.id)
    ).all()
    for object_id, size in published:
        try:
            capacity.transfer(
                session,
                from_holder=(capacity.HolderKind.RUN, run_id),
                to_holder=(capacity.HolderKind.OBJECT, object_id),
                amount=size,
            )
        except capacity.ReservationNotFoundError:
            # Run aceita pela API anterior ao deploy da 0006, sem reserva de saída: publica
            # assim mesmo, e a reconciliação da manutenção adota os objetos.
            logger.warning(
                "publicação sem reserva de capacidade",
                extra={"fields": {"alert": "run_without_reservation", "run_id": str(run_id)}},
            )
            return


def lease_expired(lease_expires_at: datetime, clock: datetime) -> bool:
    """Vencido é `lease_expires_at < clock`, o mesmo corte da reconciliação (3.4)."""
    return lease_expires_at < clock


def _update_run(
    session: Session,
    loaded: LoadedRun,
    new: RunState,
    transition: Transition,
    summary: Mapping[str, object] | None,
) -> None:
    old = loaded.state
    values: dict[str, object] = {
        "status": new.status,
        "phase": new.phase,
        "generation": new.generation,
        "claim_count": new.claim_count,
        "eligible_at": new.eligible_at,
        "deadline_at": new.deadline_at,
        "stop_reason": new.stop_reason,
        "error_code": new.error_code,
    }
    if new.cancel_requested and not old.cancel_requested:
        values["cancel_requested_at"] = func.now()
    if new.status is Status.STOPPING and old.status is not Status.STOPPING:
        values["stop_requested_at"] = func.now()
    if new.is_terminal:
        values["finished_at"] = func.now()
    if any(isinstance(effect, StartAttempt) for effect in transition.effects):
        values["started_at"] = func.coalesce(run.c.started_at, func.now())
    if summary is not None:
        values["summary"] = dict(summary)
    conditions = [
        run.c.id == loaded.run_id,
        run.c.generation == old.generation,
        run.c.status == old.status,
    ]
    if any(isinstance(effect, PublishOutputs) for effect in transition.effects):
        conditions += [run.c.cancel_requested_at.is_(None), func.now() <= run.c.deadline_at]
    updated = session.execute(
        update(run).where(*conditions).values(**values).returning(run.c.id)
    ).scalar_one_or_none()
    if updated is None:
        raise LostFencing(f"execução {loaded.run_id}: a transição não afetou a linha")


def _mark_executor_started(session: Session, loaded: LoadedRun) -> None:
    if loaded.live_attempt is None:
        raise LostFencing(f"execução {loaded.run_id} sem tentativa viva para contar")
    session.execute(
        update(attempt)
        .where(attempt.c.id == loaded.live_attempt.id, attempt.c.ended_at.is_(None))
        .values(executor_started_at=func.coalesce(attempt.c.executor_started_at, func.now()))
    )


def _insert_attempt(
    session: Session, run_id: uuid.UUID, effect: StartAttempt, lease: timedelta | None
) -> uuid.UUID:
    if lease is None:
        raise ValueError("claim sem a duração do lease")
    attempt_id = uuid.uuid7()
    session.execute(
        insert(attempt).values(
            id=attempt_id,
            run_id=run_id,
            number=effect.number,
            generation=effect.generation,
            container_name=container_name(attempt_id),
            lease_expires_at=func.now() + lease,
        )
    )
    return attempt_id


def _yield_attempt(session: Session, run_id: uuid.UUID, generation: int) -> None:
    yielded = session.execute(
        update(attempt)
        .where(
            attempt.c.run_id == run_id,
            attempt.c.generation == generation,
            attempt.c.ended_at.is_(None),
        )
        .values(yielded_at=func.now())
        .returning(attempt.c.id)
    ).scalar_one_or_none()
    if yielded is None:
        raise LostFencing(f"tentativa da geração {generation} já tinha terminado")


def _end_attempt(
    session: Session, run_id: uuid.UUID, generation: int, error_code: str | None
) -> None:
    ended = session.execute(
        update(attempt)
        .where(
            attempt.c.run_id == run_id,
            attempt.c.generation == generation,
            attempt.c.ended_at.is_(None),
        )
        .values(ended_at=func.now(), error_code=error_code)
        .returning(attempt.c.id)
    ).scalar_one_or_none()
    if ended is None:
        raise LostFencing(f"tentativa da geração {generation} já tinha terminado")


def _discard(session: Session, loaded: LoadedRun, generation: int) -> list[str]:
    attempt_id = session.execute(
        select(attempt.c.id).where(
            attempt.c.run_id == loaded.run_id, attempt.c.generation == generation
        )
    ).scalar_one_or_none()
    if attempt_id is None:
        return []
    return discard_candidates(session, attempt_id)
