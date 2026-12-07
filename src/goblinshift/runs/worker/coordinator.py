"""Coordenador de uma tentativa, do claim à publicação (docs/GoblinShiftPlan.md, 3.4 a 3.6).

Roda depois do commit do claim. Nenhuma transação fica aberta durante cópia, subprocesso ou
espera: cada escrita é uma transação curta que começa travando a Run com o token de fencing
(`Fence`: geração e Attempt viva). Se a trava falhar, outra tentativa ou o reconciliador assumiu;
o coordenador recebe `LostFencing`, registra e para sem escrever mais nada.

Passos:
1. `prepare`: o Runner cria a área vazia; as entradas do storage são copiadas para `inputs/`,
   conferindo SHA-256 e tamanho, `job.json` recebe os parâmetros fixados na aceitação e
   `context.json`, a imagem do executor fixada na Run (para o manifesto, ADR 021). Erro de E/S
   aqui (disco cheio, storage ilegível) é infraestrutura: falha transitória na hora.
2. `start`: confere que ninguém pediu parada, chama `runner.start` com a imagem fixada na Run e
   registra `ExecutorStarted` (a partir daqui a tentativa conta como física) e a fase
   `processing`. O `start` pode passar do lease (prazo do executor-ctl): enquanto ele bloqueia,
   uma thread renova (`BackgroundRenewal`), e o fencing perdido nela leva ao abandono.
3. `supervise`: renova o lease a cada terço do prazo, grava o progresso, aplica o prazo vencido
   e, se a Run foi para `stopping` (cancelamento ou prazo) ou a tentativa passou do teto de
   duração, pede `stop` ao Runner: no máximo um por volta, com o lease renovado numa thread
   enquanto ele bloqueia (o pior caso do executor-ctl passa do lease). Runner fora do ar não
   interrompe a espera: o lease segue renovado e a consulta se repete (3.5: execuções aguardam
   dentro dos prazos). Falha transitória do banco na renovação também não: a renovação é
   repetida logo, e o fencing decide, quando o banco voltar, se a tentativa ainda é desta
   instância.
4. `finish`: pelo código de saída, publica (0), falha de forma determinística (3, ou memória
   estourada) ou transitória (demais, inclusive o teto de 10 min). A publicação condiciona o
   `UPDATE` à geração, a `running`, à ausência de cancelamento e a `now() <= deadline_at`; se não
   afetar a linha, o motivo é relido e os candidatos são descartados. Coleta e gravação dos
   candidatos renovam o lease como o `supervise` (`_LeaseKeeper`), e erro de E/S nelas (disco do
   storage cheio, área ilegível) é infraestrutura: falha transitória na hora, sem esperar o lease
   vencer. A cópia da entrada em `prepare` renova o lease do mesmo modo, com um keeper só para
   todas as entradas. Disco cheio aqui não é o limite de recurso de 1.6, que é o do sandbox do
   executor.
5. `remove`: só depois de o desfecho estar no banco. Se o Runner falhar aqui, a área fica para a
   limpeza da manutenção.
"""

import hashlib
import json
import logging
import os
import random
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import BinaryIO

from opentelemetry.context import Context
from opentelemetry.trace import NoOpTracer, Tracer
from opentelemetry.util.types import AttributeValue
from sqlalchemy import insert, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.files.artifacts import publish_artifact
from goblinshift.files.candidates import HeldContent, HeldContentMissingError, held_input_contents
from goblinshift.files.errors import ObjectNotAvailableError
from goblinshift.files.storage import FileStorage, ObjectTamperedError, StorageError
from goblinshift.platform.db import db_wall_clock, sqlstate_of
from goblinshift.platform.telemetry import ServiceRole, UserHasher, WideEventKind, exception_fields
from goblinshift.runs.comparison import comparison_as_json
from goblinshift.runs.lifecycle import (
    DETERMINISTIC_CODES,
    MAX_RETRY_JITTER,
    MIN_RETRY_JITTER,
    DeadlineExceeded,
    DeterministicFailure,
    ErrorCode,
    Event,
    ExecutorStarted,
    ExecutorStopped,
    ExecutorYielded,
    Phase,
    PhaseReached,
    Published,
    RefusalReason,
    Refused,
    Status,
    TransientFailure,
    Transition,
    decide_transition,
)
from goblinshift.runs.store import (
    ACTIVE_STATUSES,
    Applied,
    Fence,
    LoadedRun,
    LostFencing,
    RunFinishedHook,
    RunTerminalHook,
    apply_transition,
    complete_after_commit,
    lease_expired,
    lock_fenced,
    run_transaction,
)
from goblinshift.runs.tables import attempt, run, run_input, run_output
from goblinshift.runs.worker import attempt_event
from goblinshift.runs.worker.background_renewal import BackgroundRenewal, next_renewal_wait
from goblinshift.runs.worker.candidate_writer import CandidateWriter, StoredCandidate
from goblinshift.runs.worker.claim import ClaimedAttempt
from goblinshift.runs.worker.collection import (
    Collected,
    CollectionError,
    OutputLimitError,
    collect_outputs,
)
from goblinshift.runs.worker.runner import STOP_GRACE, ExecutorStatus, Runner, RunnerError
from goblinshift.runs.worker.strict_json import parse_strict_json

logger = logging.getLogger(__name__)

EXIT_SUCCEEDED = 0
EXIT_RECIPE_FAILURE = 3
# `ExitCode.NO_SPACE` do executor: o disco da área de trabalho encheu (limite de recurso, 1.6). O
# worker não importa o laço do executor, que carrega todas as receitas.
EXIT_NO_SPACE = 6
_MILLISECOND = timedelta(milliseconds=1)
COPY_CHUNK_BYTES = 1024 * 1024
FAILURE_MAX_BYTES = 64 * 1024
# Uma linha `{"position": n}` por entrada avaliada: 1 MiB sobra para qualquer lote de 1.7.
PROGRESS_MAX_BYTES = 1024 * 1024
# Arquivos que o worker escreve para o executor, que os lê pelo grupo (contrato da fatia 4).
WORKER_FILE_MODE = 0o640
# Teto de cada tentativa (1.7, "Duração"); é duração, medida com o relógio monotônico.
DEFAULT_ATTEMPT_TIMEOUT = timedelta(minutes=10)
# Espelho do `stop_grace_period` do serviço `worker` em `compose.yaml`: se falta no máximo isto
# para o teto da tentativa, ceder não evitaria o SIGKILL e só descartaria o trabalho quase pronto.
SHUTDOWN_GRACE = timedelta(seconds=30)


def should_yield(remaining: timedelta, grace: timedelta) -> bool:
    """Só cede a tentativa no SIGTERM se o restante do teto passar da carência do container."""
    return remaining > grace


def _never() -> bool:
    return False


# Erro gravado na Attempt que termina por infraestrutura (catálogo de 1.6).
TRANSIENT_ATTEMPT_ERROR = ErrorCode.EXECUTOR_UNAVAILABLE
# Evento `alert=` do executor que não chega a iniciar: start recusado, área de trabalho não criada
# ou falha de escrita nela. `gs-causa-executor-nao-iniciou` o lê no span `attempt`.
EXECUTOR_START_FAILED = "executor_start_failed"
# Evento `alert=` da entrada que o storage devolve adulterada (symlink no lugar do objeto): sinal
# de segurança, não de infraestrutura, então fica fora do alerta do executor que não iniciou.
INPUT_TAMPERED_ALERT = "input_tampered"
# Erros que não encerram a supervisão. Conexão caída, `lock_timeout`, `statement_timeout` e pool
# esgotado passam sozinhos. `OperationalError` também traz os que pedem ação de fora: senha recusada
# (28P01), disco cheio (53100), E/S (58030), limite do servidor (54000). A lista os inclui de
# propósito: desistir abandonaria um executor vivo, e repetir só custa um aviso, porque o teto da
# tentativa e o fencing encerram a espera. Erro de SQL ou de constraint é defeito, e sobe.
TRANSIENT_DATABASE_ERRORS = (OperationalError, PoolTimeoutError)
# Reserva tempo entre a última tentativa de renovação e o vencimento observado do lease.
LEASE_RETRY_MARGIN_S = 1.0


def random_retry_jitter() -> timedelta:
    """Espera da retentativa sorteada em [5 s, 30 s] (3.4), para não sincronizar retries."""
    low, high = MIN_RETRY_JITTER.total_seconds(), MAX_RETRY_JITTER.total_seconds()
    return timedelta(seconds=random.uniform(low, high))  # noqa: S311 - jitter, não segredo


@dataclass(frozen=True)
class CoordinatorConfig:
    lease: timedelta
    status_poll: timedelta = timedelta(seconds=0.2)
    stop_grace: timedelta = STOP_GRACE
    shutdown_grace: timedelta = SHUTDOWN_GRACE
    attempt_timeout: timedelta = DEFAULT_ATTEMPT_TIMEOUT
    jitter: Callable[[], timedelta] = field(default=random_retry_jitter)

    @property
    def renew_every(self) -> timedelta:
        return self.lease / 3

    @property
    def renew_retry_every(self) -> timedelta:
        """Espera depois de uma renovação que falhou: cabem várias tentativas antes de vencer."""
        return self.renew_every / 10


class PreparationError(Exception):
    """A área de trabalho não pôde ser montada (entrada sumida ou divergente): infraestrutura.

    `alert` é o evento `alert=` que o log da falha leva; `None` deixa o log sem alerta. `errno` é o
    da `OSError` de origem, que o log leva pelo nome: a mensagem dela traz o caminho e fica de fora.
    """

    def __init__(self, message: str, *, alert: str | None = None, errno: int | None = None) -> None:
        super().__init__(message)
        self.alert = alert
        self.errno = errno


class InputTamperedError(Exception):
    """O storage devolveu uma entrada adulterada: a Run termina `INPUT_TAMPERED`, sem retentativa.

    Não é `PreparationError`: aquela é infraestrutura e reagenda. Guarda só a posição da entrada,
    nunca a mensagem do storage, para o log não depender do texto do erro de origem.
    """

    def __init__(self, position: int) -> None:
        super().__init__(f"entrada {position} adulterada")
        self.position = position


class _AreaFile:
    """Arquivo novo da área de trabalho: toda `OSError` local (criar, gravar, fechar) vira alerta.

    Disco cheio ou `EIO` na escrita é persistente e perde Runs em `INFRA_POISON` como a área não
    criada: conta no mesmo alerta. A `OSError` da leitura do storage não passa por aqui, e o
    fechamento que falha com outra exceção em curso só é registrado, sem substituí-la.
    """

    def __init__(self, path: Path) -> None:
        try:
            self._file = _create_for_executor(path)
        except OSError as error:
            raise _area_write_failed(error) from error

    def __enter__(self) -> _AreaFile:
        return self

    def __exit__(self, exc_type: object, *_exc: object) -> None:
        try:
            self._file.close()
        except OSError as error:
            if exc_type is not None:
                # O corpo já levantou (parada pedida, fencing perdido, leitura do storage): essa é a
                # exceção que decide o desfecho da Run, e o fechamento falho não a substitui.
                logger.warning(
                    "fechamento da área de trabalho falhou",
                    extra={"fields": exception_fields(error)},
                )
                return
            raise _area_write_failed(error) from error

    def write(self, data: bytes) -> None:
        try:
            self._file.write(data)
        except OSError as error:
            raise _area_write_failed(error) from error


def _area_write_failed(error: OSError) -> PreparationError:
    return PreparationError(
        f"área de trabalho: {error}", alert=EXECUTOR_START_FAILED, errno=error.errno
    )


class _StopRequested(Exception):  # noqa: N818 - sinal interno de controle, não erro
    """A Run foi para `stopping` no meio de um trabalho longo: conclui pela parada."""


class _LeaseKeeper:
    """Renova o lease em trabalho longo fora do `supervise`, a cada `every`, entre blocos.

    Cobre a cópia da entrada, a coleta e a gravação dos candidatos; um keeper só por etapa, então
    a cadência vale para a etapa inteira, não por arquivo.

    O primeiro bloco já renova: a última renovação do `supervise` pode estar perto de vencer.
    Run em `stopping` (cancelamento, ou prazo vencido aplicado na renovação) levanta
    `_StopRequested`; fencing perdido, `LostFencing`.
    Na coleta e na gravação de candidatos, o vencimento observado sob fencing limita o retry.
    """

    def __init__(
        self,
        renew: Callable[[Callable[[float], bool] | None], Status],
        config: CoordinatorConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._renew = renew
        self._clock = clock
        self._sleep = sleep
        self._lease_s = config.lease.total_seconds()
        self._every_s = config.renew_every.total_seconds()
        self._retry_s = config.renew_retry_every.total_seconds()
        self._last = float("-inf")
        self._lease_deadline: float | None = None

    def set_lease_deadline(self, deadline: float) -> None:
        self._lease_deadline = deadline

    def beating(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        for chunk in chunks:
            self.beat()
            yield chunk

    def beat(self) -> None:
        started = self._clock()
        if started - self._last < self._every_s:
            return
        self._last, status = self._renew_with_retry(started)
        if self._lease_deadline is not None:
            # Só um retorno depois do commit confirma o novo prazo. Usa o início da chamada,
            # pois o relógio do banco pode ter sido lido antes de a resposta chegar.
            self._lease_deadline = self._last + self._lease_s
        if status is Status.STOPPING:
            raise _StopRequested

    def _renew_with_retry(self, started: float) -> tuple[float, Status]:
        retry_allowed = self._can_retry if self._lease_deadline is not None else None
        while True:
            try:
                return started, self._renew(retry_allowed)
            except TRANSIENT_DATABASE_ERRORS:
                if not self._can_retry(self._retry_s):
                    raise
                self._sleep(self._retry_s)
                started = self._clock()
                if not self._can_retry(0):
                    raise

    def _can_retry(self, delay: float) -> bool:
        return (
            self._lease_deadline is not None
            and self._clock() + delay < self._lease_deadline - LEASE_RETRY_MARGIN_S
        )


def _lease_deadline(loaded: LoadedRun, observed_at: float) -> float:
    live = loaded.live_attempt
    if live is None:
        raise LostFencing(f"execução {loaded.run_id} sem tentativa viva")
    # Mede a folga pelo relógio do banco e desconta, por segurança, a ida até a transação.
    return observed_at + (live.lease_expires_at - loaded.now).total_seconds()


class Coordinator:
    def __init__(
        self,
        factory: sessionmaker[Session],
        storage: FileStorage,
        runner: Runner,
        config: CoordinatorConfig,
        *,
        on_finished: RunFinishedHook | None = None,
        on_terminal: RunTerminalHook | None = None,
        tracer: Tracer | None = None,
        user_hasher: UserHasher | None = None,
        yield_requested: Callable[[], bool] = _never,
    ) -> None:
        self._factory = factory
        self._storage = storage
        self._runner = runner
        self._config = config
        self._on_finished = on_finished
        self._on_terminal = on_terminal
        self._candidates = CandidateWriter(factory, storage)
        self._tracer: Tracer = tracer if tracer is not None else NoOpTracer()
        self._user_hasher = user_hasher
        self._yield_requested = yield_requested

    def run(self, claimed: ClaimedAttempt) -> Applied | None:
        """Leva a tentativa até um estado decidido; `None` se o fencing foi perdido.

        Tudo acontece dentro do span `attempt` (3.7): raiz do próprio trace (`Context()` vazio),
        com link para a aceitação. Os passos acrescentam atributos ao span em curso.
        """
        with self._tracer.start_as_current_span(
            attempt_event.SPAN_NAME,
            context=Context(),
            links=attempt_event.links_to_acceptance(claimed.traceparent),
            attributes=self._identity_attributes(claimed),
        ):
            return self._run_traced(claimed)

    def _run_traced(self, claimed: ClaimedAttempt) -> Applied | None:
        started = time.monotonic()
        try:
            applied = self._drive(claimed)
        except LostFencing:
            _record_end(started, "lost_fencing", error=None)
            _log_attempt(claimed, "lost_fencing", started)
            self._abandon(claimed)
            return None
        left_on_disk = complete_after_commit(
            self._factory, self._storage, applied, self._on_finished
        )
        if left_on_disk:
            attempt_event.record({"attempt.candidates_left_on_disk": left_on_disk})
        self.remove_work(claimed)
        _record_end(started, applied.state.status, error=applied.state.error_code)
        _log_attempt(claimed, applied.state.status, started, error=applied.state.error_code)
        return applied

    def _identity_attributes(self, claimed: ClaimedAttempt) -> dict[str, AttributeValue]:
        attributes: dict[str, AttributeValue] = {
            "main": True,
            "event.kind": WideEventKind.RUN_ATTEMPT.value,
            "service.role": ServiceRole.WORKER.value,
            "run_id": str(claimed.run_id),
            "attempt_id": str(claimed.attempt_id),
            "attempt.number": claimed.number,
            "attempt.generation": claimed.generation,
            "attempt.is_retry": claimed.number > 1,
            "recipe_id": claimed.recipe_id,
            "recipe_version": claimed.recipe_version,
            "attempt.inputs": len(claimed.input_upload_ids),
            "queue_wait_ms": claimed.queue_wait_ms,
        }
        if self._user_hasher is not None:
            attributes["user.hash"] = self._user_hasher.hash(claimed.owner_id)
        return attributes

    def _drive(self, claimed: ClaimedAttempt) -> Applied:
        try:
            self.prepare(claimed)
        except InputTamperedError as error:
            logger.warning(
                "entrada adulterada no storage",
                extra={
                    "fields": {
                        **_ids(claimed),
                        "position": error.position,
                        "alert": INPUT_TAMPERED_ALERT,
                    }
                },
            )
            return self.fail_input_tampered(claimed)
        except PreparationError as error:
            fields = {**_ids(claimed), **exception_fields(error)}
            if error.alert is not None:
                fields["alert"] = error.alert
            logger.warning("área de trabalho falhou", extra={"fields": fields})
            return self.fail_transiently(claimed)
        except _StopRequested:
            # Cancelamento ou prazo percebido na renovação da cópia: o executor nunca iniciou.
            return self.conclude_stop(claimed)
        if not self.may_start(claimed):
            return self.conclude_stop(claimed)
        try:
            self.start_executor(claimed)
        except RunnerError as error:
            # Toda recusa do start é de infraestrutura, inclusive imagem fora da allowlist do
            # host: não é culpa da receita nem da entrada, e o deploy pode corrigi-la a tempo.
            logger.warning(
                "executor não iniciou",
                extra={
                    "fields": {
                        **_ids(claimed),
                        **exception_fields(error),
                        "alert": EXECUTOR_START_FAILED,
                    }
                },
            )
            return self.fail_transiently(claimed)
        self.record_start(claimed)
        return self.finish(claimed, self.supervise(claimed))

    # 1. Área de trabalho ---------------------------------------------------------------

    def prepare(self, claimed: ClaimedAttempt) -> None:
        try:
            with self._factory() as session, session.begin():
                contents = held_input_contents(session, claimed.owner_id, claimed.input_upload_ids)
        except HeldContentMissingError as error:
            raise PreparationError(str(error)) from error
        try:
            work_dir = self._runner.create_work_dir(claimed.attempt_id)
        except OSError as error:
            # A área do host que não aceita a tentativa (montagem perdida, sem escrita) perde a Run
            # como o start recusado, e nenhuma outra causa avisa: conta no mesmo alerta.
            raise PreparationError(
                f"área de trabalho: {error}", alert=EXECUTOR_START_FAILED, errno=error.errno
            ) from error
        try:
            self._fill_work_area(work_dir, claimed, contents, self._lease_keeper(claimed))
        except OSError as error:
            # Só chega aqui a `OSError` da leitura do storage, que não é a área do host e fica sem
            # alerta: a escrita local vira `PreparationError` com alerta em `_AreaFile`.
            raise PreparationError(f"área de trabalho: {error}", errno=error.errno) from error

    def _fill_work_area(
        self,
        work_dir: Path,
        claimed: ClaimedAttempt,
        contents: list[HeldContent],
        keeper: _LeaseKeeper,
    ) -> None:
        inputs_dir = work_dir / "inputs"
        entries = [
            self._copy_input(content, position, inputs_dir, keeper)
            for position, content in enumerate(contents)
        ]
        job = {
            "recipe_id": claimed.recipe_id,
            "recipe_version": claimed.recipe_version,
            "parameters": claimed.parameters,
            "inputs": entries,
        }
        with _AreaFile(work_dir / "job.json") as target:
            target.write(json.dumps(job, ensure_ascii=False).encode("utf-8"))
        # Num arquivo à parte, o executor anterior à fatia 5, que recusa chaves desconhecidas no
        # job.json, continua aceitando o job (ADR 021). Os uploads, na ordem das posições, são
        # como o select do PDF Press cita as páginas (ADR 035); executores anteriores os ignoram.
        context = {
            "executor_image": claimed.executor_image,
            "input_upload_ids": [str(upload_id) for upload_id in claimed.input_upload_ids],
        }
        with _AreaFile(work_dir / "context.json") as target:
            target.write(json.dumps(context, ensure_ascii=False).encode("utf-8"))

    def _copy_input(
        self, content: HeldContent, position: int, inputs_dir: Path, keeper: _LeaseKeeper
    ) -> dict[str, object]:
        name = f"{position:04}.bin"
        digest = hashlib.sha256()
        size = 0
        try:
            with (
                self._storage.open(content.storage_key) as source,
                _AreaFile(inputs_dir / name) as target,
            ):
                for chunk in keeper.beating(_chunks(source)):
                    size += len(chunk)
                    # Objeto adulterado maior que o registro não chega a encher a área de trabalho.
                    if size > content.size_bytes:
                        raise PreparationError(f"entrada {position} passa do tamanho registrado")
                    digest.update(chunk)
                    target.write(chunk)
        except ObjectTamperedError:
            raise InputTamperedError(position) from None
        except StorageError as error:
            raise PreparationError(f"entrada {position}: {error}") from error
        if digest.digest() != content.sha256 or size != content.size_bytes:
            raise PreparationError(f"entrada {position} diverge do hash ou tamanho registrado")
        return {
            "position": position,
            "path": name,
            "original_name": content.original_name,
            "size": size,
            "sha256": digest.hexdigest(),
        }

    # 2. Início -------------------------------------------------------------------------

    def may_start(self, claimed: ClaimedAttempt) -> bool:
        """Cancelamento ou prazo podem ter chegado durante a preparação: não iniciar."""

        def check(session: Session) -> bool:
            loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
            return loaded.state.status is Status.RUNNING

        return run_transaction(self._factory, check)

    def start_executor(self, claimed: ClaimedAttempt) -> None:
        """Inicia o executor com o lease renovado em paralelo: o `start` pode passar do lease."""
        with self._background_renewal(claimed):
            self._runner.start(claimed.attempt_id, claimed.executor_image)

    def _background_renewal(self, claimed: ClaimedAttempt) -> BackgroundRenewal:
        return BackgroundRenewal(
            partial(self._try_renew, claimed),
            every=self._config.renew_every,
            retry_every=self._config.renew_retry_every,
        )

    def record_start(self, claimed: ClaimedAttempt) -> None:
        def record(session: Session) -> None:
            loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
            self._apply_event(session, loaded, ExecutorStarted(claimed.generation))
            if loaded.state.status is Status.RUNNING:
                self.reach_phase_in(session, claimed, Phase.PROCESSING)

        run_transaction(self._factory, record)

    # 3. Acompanhamento -----------------------------------------------------------------

    def supervise(self, claimed: ClaimedAttempt) -> ExecutorStatus:
        """Espera o executor terminar, renovando o lease; pede `stop` se a Run vai parar."""
        started = time.monotonic()
        next_renewal = float("-inf")
        next_stop = float("-inf")
        while True:
            status = self._observe(claimed)
            if status is not None and not status.is_running:
                return status
            # Um `stop` por volta: cada um pode levar o pior caso do executor-ctl, e um segundo na
            # mesma volta abriria uma parada concorrente à primeira.
            stop_attempted = False
            now = time.monotonic()
            if now >= next_renewal:
                renewed = self._try_renew(claimed)
                wait = next_renewal_wait(
                    renewed,
                    every=self._config.renew_every,
                    retry_every=self._config.renew_retry_every,
                )
                next_renewal = now + wait.total_seconds()
                if renewed is Status.STOPPING:
                    stop_attempted = True
                    stopped = self._try_stop(claimed)
                    # Sem confirmação de término não há desfecho: o lease segue renovado. Um `stop`
                    # falho também adia o do teto (mesmo intervalo curto, logo abaixo).
                    if stopped is None:
                        next_stop = now + self._config.renew_retry_every.total_seconds()
                    elif not stopped.is_running:
                        return stopped
            now = time.monotonic()
            remaining = self._config.attempt_timeout - timedelta(seconds=now - started)
            timed_out = remaining <= timedelta(0)
            yielding = self._yield_requested() and should_yield(
                remaining, self._config.shutdown_grace
            )
            if (timed_out or yielding) and not stop_attempted and now >= next_stop:
                stopped = self._try_stop(claimed)
                # `stop` falho espera `renew_retry_every`: repeti-lo a cada `status_poll` abriria
                # uma thread de renovação, e uma transação no banco, por volta com o ctl fora.
                if stopped is None:
                    next_stop = now + self._config.renew_retry_every.total_seconds()
                elif not stopped.is_running:
                    if timed_out:
                        # Sem executor (`absent`, contêiner que nunca iniciou), não houve estouro do
                        # usuário: o `finish` trata a falta de código de saída como transitória.
                        return replace(stopped, timed_out=True) if stopped.ran else stopped
                    return replace(stopped, yielded=True)
            time.sleep(self._config.status_poll.total_seconds())

    def _try_renew(self, claimed: ClaimedAttempt) -> Status | None:
        """Renova o lease; `None` se o banco falhou de forma transitória (a espera continua)."""
        try:
            return self.renew_lease(claimed)
        except TRANSIENT_DATABASE_ERRORS as error:
            # Só o tipo e o SQLSTATE: a mensagem do banco traz host, porta e usuário.
            sqlstate = sqlstate_of(error)
            fields = {**_ids(claimed), "error_type": type(error).__name__, "sqlstate": sqlstate}
            logger.warning("lease não renovado", extra={"fields": fields})
            return None

    def _observe(self, claimed: ClaimedAttempt) -> ExecutorStatus | None:
        """Estado do executor; `None` se o Runner não respondeu (a espera continua)."""
        try:
            return self._runner.status(claimed.attempt_id)
        except RunnerError as error:
            logger.warning(
                "executor sem estado",
                extra={"fields": {**_ids(claimed), **exception_fields(error)}},
            )
            return None

    def _try_stop(self, claimed: ClaimedAttempt, *, renewing: bool = True) -> ExecutorStatus | None:
        """Pede `stop`; `None` se o Runner falhou (quem chamou decide se repete).

        O `stop` pode passar do lease (pior caso do executor-ctl): com `renewing`, uma thread
        renova enquanto ele bloqueia, e o fencing perdido nela sai daqui como `LostFencing`. Se o
        próprio `stop` levanta `RunnerError`, o erro dele vence e a resposta é `None`: o
        `LostFencing` reaparece na renovação seguinte.
        """
        renewal = self._background_renewal(claimed) if renewing else nullcontext()
        try:
            with renewal:
                return self._runner.stop(claimed.attempt_id, self._config.stop_grace)
        except RunnerError as error:
            logger.warning(
                "executor não parou", extra={"fields": {**_ids(claimed), **exception_fields(error)}}
            )
            return None

    def renew_lease(
        self, claimed: ClaimedAttempt, *, retry_allowed: Callable[[float], bool] | None = None
    ) -> Status:
        """Renova o lease e grava o progresso; aplica o prazo vencido. Devolve o status.

        Lease já vencido no relógio do banco não se renova: `LostFencing`, e o worker abandona.
        """
        processed = self._processed_count(claimed)

        def renew(session: Session) -> Status:
            loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
            live = loaded.live_attempt
            # Vencido é definitivo (3.4): a manutenção pode já ter parado o executor e só decidir
            # depois; renovar agora tiraria a decisão dela e deixaria a tentativa perdida. O
            # relógio é lido depois da trava: `loaded.now` (o `now()` da transação) não vê a
            # espera pelo `FOR UPDATE`, e um lease vencido nela passaria por vivo.
            if live is not None and lease_expired(live.lease_expires_at, db_wall_clock(session)):
                raise LostFencing(f"lease vencido em {live.lease_expires_at.isoformat()}")
            session.execute(
                update(attempt)
                .where(attempt.c.id == claimed.attempt_id, attempt.c.ended_at.is_(None))
                .values(lease_expires_at=loaded.now + self._config.lease)
            )
            if loaded.state.status is not Status.RUNNING:
                return loaded.state.status
            deadline = loaded.state.deadline_at
            if deadline is not None and loaded.now > deadline:
                applied = self._apply_event(session, loaded, DeadlineExceeded(loaded.now))
                return applied.state.status
            progress = {
                "progress": {"processed": processed, "total": len(claimed.input_upload_ids)}
            }
            session.execute(
                update(run)
                .where(
                    run.c.id == claimed.run_id,
                    run.c.generation == claimed.generation,
                    run.c.status == Status.RUNNING,
                )
                .values(summary=progress)
            )
            return Status.RUNNING

        return run_transaction(self._factory, renew, retry_allowed=retry_allowed)

    def reach_phase(self, claimed: ClaimedAttempt, phase: Phase) -> LoadedRun:
        def reach(session: Session) -> LoadedRun:
            return self.reach_phase_in(session, claimed, phase)

        return run_transaction(self._factory, reach)

    def reach_phase_in(self, session: Session, claimed: ClaimedAttempt, phase: Phase) -> LoadedRun:
        loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
        if loaded.state.status is Status.STOPPING:
            raise _StopRequested
        self._apply_event(session, loaded, PhaseReached(claimed.generation, phase))
        return loaded

    def _processed_count(self, claimed: ClaimedAttempt) -> int:
        """Linhas de `progress.jsonl`, até o total de entradas.

        O arquivo é escrito pelo sandbox: não segue symlink (para `/dev/zero`, seria leitura sem
        fim), só lê arquivo regular (um FIFO travaria o worker) e lê no máximo um teto de bytes.
        """
        total = len(claimed.input_upload_ids)
        progress = self._runner.work_dir(claimed.attempt_id) / "progress.jsonl"
        data = attempt_event.read_regular_prefix(progress, PROGRESS_MAX_BYTES)
        if data is None:
            # O progresso é informativo: sem leitura, conta zero.
            return 0
        return min(data.count(b"\n"), total)

    # 4. Desfecho -----------------------------------------------------------------------

    def finish(self, claimed: ClaimedAttempt, status: ExecutorStatus) -> Applied:
        self._record_executor(claimed, status)
        if status.yielded:
            return self._conclude(
                claimed,
                lambda loaded: ExecutorYielded(
                    claimed.generation, loaded.now, self._config.jitter()
                ),
                attempt_error=None,
            )
        if status.oom_killed or status.timed_out or status.exit_code == EXIT_NO_SPACE:
            # 1.6: memória estourada, disco cheio e os 10 min da tentativa são limite de
            # recurso; repetir daria o mesmo resultado.
            return self._conclude(
                claimed,
                lambda _loaded: DeterministicFailure(
                    claimed.generation, ErrorCode.RESOURCE_LIMIT_EXCEEDED
                ),
                attempt_error=ErrorCode.RESOURCE_LIMIT_EXCEEDED,
            )
        if status.exit_code not in (EXIT_SUCCEEDED, EXIT_RECIPE_FAILURE):
            return self.fail_transiently(claimed)
        if status.exit_code == EXIT_RECIPE_FAILURE:
            code = self._failure_code(claimed)
            if code is None:
                return self.fail_transiently(claimed)
            return self._conclude(
                claimed,
                lambda _loaded: DeterministicFailure(claimed.generation, code),
                attempt_error=code,
            )
        try:
            return self._package_and_publish(claimed)
        except _StopRequested:
            return self.conclude_stop(claimed)

    def _record_executor(self, claimed: ClaimedAttempt, status: ExecutorStatus) -> None:
        attributes: dict[str, AttributeValue] = {
            "executor.oom_killed": status.oom_killed,
            "executor.timed_out": status.timed_out,
            "executor.enospc": status.exit_code == EXIT_NO_SPACE,
        }
        if status.exit_code is not None:
            attributes["executor.exit_code"] = status.exit_code
        timings_path = self._runner.work_dir(claimed.attempt_id) / attempt_event.TIMINGS_FILE
        attributes.update(attempt_event.read_executor_timings(timings_path))
        attempt_event.record(attributes)

    def _package_and_publish(self, claimed: ClaimedAttempt) -> Applied:
        observed_at = time.monotonic()
        loaded = self.reach_phase(claimed, Phase.PACKAGING)
        out_dir = self._runner.work_dir(claimed.attempt_id) / "out"
        keeper = self._lease_keeper(claimed)
        keeper.set_lease_deadline(_lease_deadline(loaded, observed_at))
        collect_started = time.monotonic()
        try:
            collected = collect_outputs(
                out_dir,
                len(claimed.input_upload_ids),
                recipe_id=claimed.recipe_id,
                heartbeat=keeper.beat,
            )
        except OutputLimitError as limit:
            code = limit.code
            return self._conclude(
                claimed,
                lambda _loaded: DeterministicFailure(claimed.generation, code),
                attempt_error=code,
            )
        except (CollectionError, OSError) as error:
            logger.warning(
                "coleta recusada", extra={"fields": {**_ids(claimed), **exception_fields(error)}}
            )
            return self.fail_transiently(claimed)
        try:
            stored = self.store_candidates(claimed, collected)
        except (StorageError, OSError, CollectionError) as error:
            logger.warning(
                "candidatos não gravados",
                extra={"fields": {**_ids(claimed), **exception_fields(error)}},
            )
            return self.fail_transiently(claimed)
        attempt_event.record(
            {"collect_ms": _elapsed_ms(collect_started), **_output_attributes(collected)}
        )
        self.reach_phase(claimed, Phase.FINALIZING)
        publish_started = time.monotonic()
        try:
            applied = self.publish(claimed, collected, stored)
        except ObjectNotAvailableError:
            # O dono excluiu uma entrada reaproveitada depois da gravação dos candidatos; a
            # retentativa a encontra `delete_requested` e grava a cópia (ADR 020).
            logger.warning("objeto reaproveitado indisponível", extra={"fields": _ids(claimed)})
            return self.fail_transiently(claimed)
        attempt_event.record({"publish_ms": _elapsed_ms(publish_started)})
        return applied

    def store_candidates(
        self, claimed: ClaimedAttempt, collected: Collected
    ) -> list[StoredCandidate]:
        """Grava as saídas como candidatos da geração, fora de transação (`CandidateWriter`).

        Cada transação trava a Run com fencing, e a cópia renova o lease a cada terço do prazo;
        parada pedida no meio levanta `_StopRequested`.
        """
        keeper = self._lease_keeper(claimed)

        def lock_running(session: Session) -> None:
            observed_at = time.monotonic()
            loaded = self._lock_running(session, claimed)
            keeper.set_lease_deadline(_lease_deadline(loaded, observed_at))

        return self._candidates.store(
            claimed,
            collected,
            lock_running=lock_running,
            beating=keeper.beating,
        )

    def publish(
        self, claimed: ClaimedAttempt, collected: Collected, stored: list[StoredCandidate]
    ) -> Applied:
        report = collected.report

        def publish_outputs(session: Session) -> None:
            published: dict[str, uuid.UUID] = {}
            for position, candidate in enumerate(stored):
                source = None if candidate.preview_of is None else published[candidate.preview_of]
                artifact = publish_artifact(
                    session,
                    claimed.owner_id,
                    candidate.object_id,
                    candidate.role,
                    candidate.name,
                    source_artifact_id=source,
                )
                published[candidate.name] = artifact.id
                session.execute(
                    insert(run_output).values(
                        run_id=claimed.run_id,
                        position=position,
                        owner_id=claimed.owner_id,
                        artifact_id=artifact.id,
                        logical_name=candidate.name,
                    )
                )
            for item in report.items:
                session.execute(
                    update(run_input)
                    .where(
                        run_input.c.run_id == claimed.run_id, run_input.c.position == item.position
                    )
                    .values(
                        outcome="ok" if item.accepted else "rejected",
                        error_code=item.code,
                        details={
                            "warnings": [code.value for code in item.warnings],
                            "notices": [code.value for code in item.notices],
                            "counts": dict(item.counts),
                            "duplicate_of": item.duplicate_of,
                            "formula_cells": (
                                item.formula_cells.as_json()
                                if item.formula_cells is not None
                                else None
                            ),
                            "comparison": (
                                comparison_as_json(item.comparison)
                                if item.comparison is not None
                                else None
                            ),
                        },
                    )
                )

        return self._conclude(
            claimed,
            lambda loaded: Published(claimed.generation, report.outcome, loaded.now),
            attempt_error=None,
            publish=publish_outputs,
            summary=report.summary.as_json(),
        )

    def fail_transiently(self, claimed: ClaimedAttempt) -> Applied:
        return self._conclude(
            claimed,
            lambda loaded: TransientFailure(claimed.generation, loaded.now, self._config.jitter()),
            attempt_error=TRANSIENT_ATTEMPT_ERROR,
        )

    def fail_input_tampered(self, claimed: ClaimedAttempt) -> Applied:
        return self._conclude(
            claimed,
            lambda _loaded: DeterministicFailure(claimed.generation, ErrorCode.INPUT_TAMPERED),
            attempt_error=ErrorCode.INPUT_TAMPERED,
        )

    def conclude_stop(self, claimed: ClaimedAttempt) -> Applied:
        """O executor não roda mais e a Run está parando: confirma o término."""
        return self._conclude(
            claimed,
            lambda _loaded: ExecutorStopped(claimed.generation),
            attempt_error=None,
        )

    def _abandon(self, claimed: ClaimedAttempt) -> None:
        """Sem fencing, a tentativa não é mais desta instância: só o próprio executor é parado.

        Nada vai para o banco. O executor tem o nome desta Attempt, que nenhuma tentativa nova
        reutiliza, então pará-lo nunca atinge o trabalho de quem assumiu. Se o Runner falhar, a
        manutenção encontra a área da tentativa encerrada e termina o serviço. Sem renovação
        durante o `stop`: o fencing já foi perdido.
        """
        stopped = self._try_stop(claimed, renewing=False)
        if stopped is not None and not stopped.is_running:
            self._try_remove(claimed)

    def remove_work(self, claimed: ClaimedAttempt) -> None:
        """Remove executor e área; chamado só depois de o desfecho estar no banco."""
        status = self._observe(claimed)
        if status is not None and not status.is_running:
            self._try_remove(claimed)

    def _try_remove(self, claimed: ClaimedAttempt) -> None:
        try:
            self._runner.remove(claimed.attempt_id)
        except RunnerError as error:
            logger.warning(
                "área de trabalho não removida",
                extra={"fields": {**_ids(claimed), **exception_fields(error)}},
            )

    def _conclude(
        self,
        claimed: ClaimedAttempt,
        event_for: Callable[[LoadedRun], Event],
        *,
        attempt_error: str | None,
        publish: Callable[[Session], None] | None = None,
        summary: Mapping[str, object] | None = None,
    ) -> Applied:
        """Aplica o desfecho com o executor já terminado, numa transação curta.

        Se a Run foi para `stopping` (cancelamento ou prazo persistidos antes), o desfecho vira
        a confirmação da parada, e os candidatos são descartados. Prazo vencido na publicação
        vira parada pelo prazo, confirmada na mesma transação.
        """

        def conclude(session: Session) -> Applied:
            loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
            if loaded.state.status is Status.STOPPING:
                return self._confirm_stopped(session, loaded, claimed)
            decision = decide_transition(loaded.state, event_for(loaded))
            if isinstance(decision, Refused):
                decision = _deadline_instead(loaded, decision)
            applied = apply_transition(
                session,
                loaded,
                decision,
                attempt_error=attempt_error,
                publish=publish,
                summary=summary,
                on_terminal=self._on_terminal,
            )
            if not applied.stop_requested:
                return applied
            stopped = self._confirm_stopped(
                session, lock_fenced(session, _fence(claimed), ACTIVE_STATUSES), claimed
            )
            return replace(stopped, discarded_keys=applied.discarded_keys + stopped.discarded_keys)

        return run_transaction(self._factory, conclude)

    def _confirm_stopped(
        self, session: Session, loaded: LoadedRun, claimed: ClaimedAttempt
    ) -> Applied:
        decision = decide_transition(loaded.state, ExecutorStopped(claimed.generation))
        if isinstance(decision, Refused):
            raise LostFencing(f"parada não confirmada: {decision.reason}")
        reason = loaded.state.stop_reason
        _record_stop(session, loaded, reason)
        return apply_transition(
            session, loaded, decision, attempt_error=reason, on_terminal=self._on_terminal
        )

    def _apply_event(self, session: Session, loaded: LoadedRun, event: Event) -> Applied:
        decision = decide_transition(loaded.state, event)
        if isinstance(decision, Refused):
            raise LostFencing(f"{type(event).__name__} recusado: {decision.reason}")
        return apply_transition(session, loaded, decision, on_terminal=self._on_terminal)

    def _lease_keeper(self, claimed: ClaimedAttempt) -> _LeaseKeeper:
        return _LeaseKeeper(
            lambda retry_allowed: self.renew_lease(claimed, retry_allowed=retry_allowed),
            self._config,
        )

    def _lock_running(self, session: Session, claimed: ClaimedAttempt) -> LoadedRun:
        loaded = lock_fenced(session, _fence(claimed), ACTIVE_STATUSES)
        if loaded.state.status is Status.STOPPING:
            raise _StopRequested
        return loaded

    def _failure_code(self, claimed: ClaimedAttempt) -> ErrorCode | None:
        """Código de `failure.json`; fora do catálogo de falhas determinísticas → `None`."""
        return read_failure_code(self._runner.work_dir(claimed.attempt_id) / "failure.json")


def read_failure_code(path: Path) -> ErrorCode | None:
    """Código de `failure.json`; fora do catálogo de falhas determinísticas → `None`."""
    data = attempt_event.read_regular_file(path, FAILURE_MAX_BYTES)
    if data is None:
        return None
    try:
        document = parse_strict_json(data)
    except ValueError:
        return None
    code = document.get("code") if isinstance(document, dict) else None
    if not isinstance(code, str) or code not in {c.value for c in DETERMINISTIC_CODES}:
        return None
    return ErrorCode(code)


def _create_for_executor(path: Path) -> BinaryIO:
    """Cria o arquivo novo, legível pelo grupo do executor (o modo não depende do umask)."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, WORKER_FILE_MODE), "wb")


def _deadline_instead(loaded: LoadedRun, refused: Refused) -> Transition:
    """Publicação recusada pelo prazo: o prazo vira a razão de parada (3.5)."""
    if refused.reason is not RefusalReason.DEADLINE_PASSED:
        raise LostFencing(f"desfecho recusado: {refused.reason}")
    decision = decide_transition(loaded.state, DeadlineExceeded(loaded.now))
    if isinstance(decision, Refused):
        raise LostFencing(f"prazo recusado: {decision.reason}")
    return decision


def _fence(claimed: ClaimedAttempt) -> Fence:
    return Fence(claimed.run_id, claimed.generation, claimed.attempt_id)


def _chunks(source: BinaryIO) -> Iterator[bytes]:
    while chunk := source.read(COPY_CHUNK_BYTES):
        yield chunk


def _ids(claimed: ClaimedAttempt) -> dict[str, object]:
    return {
        "run_id": str(claimed.run_id),
        "attempt_id": str(claimed.attempt_id),
        "generation": claimed.generation,
        "attempt.number": claimed.number,
    }


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _output_attributes(collected: Collected) -> dict[str, AttributeValue]:
    """Quantidade e bytes das saídas de conteúdo e rejeições; nunca os nomes."""
    attributes: dict[str, AttributeValue] = {
        "attempt.outputs": len(collected.outputs),
        "attempt.output_bytes": sum(output.size for output in collected.outputs),
        "attempt.rejected": collected.report.summary.rejected,
    }
    # Um atributo por código: a coleta só aceita códigos do catálogo fechado `ItemRejectionCode`,
    # então a cardinalidade é a do catálogo.
    codes = Counter(item.code for item in collected.report.items if item.code is not None)
    for code, count in sorted(codes.items()):
        attributes[f"attempt.rejected.{code.value}"] = count
    return attributes


def _record_stop(session: Session, loaded: LoadedRun, reason: ErrorCode | None) -> None:
    """Razão da parada e, no cancelamento, a latência até esta confirmação (relógio do banco)."""
    if reason is None:
        return
    attributes: dict[str, AttributeValue] = {"attempt.stop_reason": reason.value}
    if reason is ErrorCode.CANCELED:
        requested_at = session.execute(
            select(run.c.cancel_requested_at).where(run.c.id == loaded.run_id)
        ).scalar_one()
        if requested_at is not None:
            attributes["attempt.cancel_latency_ms"] = (loaded.now - requested_at) // _MILLISECOND
    attempt_event.record(attributes)


def _record_end(started: float, outcome: str, *, error: str | None) -> None:
    attributes: dict[str, AttributeValue] = {
        "attempt.outcome": outcome,
        "duration_ms": _elapsed_ms(started),
    }
    if error is not None:
        attributes["error.code"] = error
    attempt_event.record(attributes)


def _log_attempt(
    claimed: ClaimedAttempt,
    outcome: str,
    started: float,
    *,
    error: ErrorCode | None = None,
) -> None:
    fields = _ids(claimed)
    fields |= {
        "main": True,
        "outcome": outcome,
        "error.code": error,
        "duration_ms": round((time.monotonic() - started) * 1000),
    }
    logger.info("tentativa encerrada", extra={"fields": fields})
