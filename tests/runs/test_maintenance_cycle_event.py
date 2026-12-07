"""Span `maintenance.cycle`: um evento amplo por ciclo da manutenção (GoblinShiftPlan.md, 3.7).

Sem banco: os ciclos são funções falsas, e o span vai para um `InMemorySpanExporter`.
"""

import io
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import UTC, datetime

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from goblinshift.entrypoints.maintenance import (
    ACCOUNT_STEPS_FAILED,
    CYCLE_SPAN,
    BacklogTrend,
    WebhookDispatchMonitor,
    _dispatch_until_next_cycle,
    _safe_dispatch_tick,
    run_cycles,
    webhooks_cycle,
)
from goblinshift.entrypoints.shutdown import ShutdownFlag
from goblinshift.platform.settings import Settings
from goblinshift.platform.telemetry import (
    AlertEventCounter,
    MaintenanceOutcome,
    ServiceRole,
    WideEventKind,
)
from goblinshift.runs.maintenance import STEPS_FAILED
from goblinshift.webhooks import store as webhooks_store

logger = logging.getLogger("tests.maintenance_cycle_event")


@pytest.fixture
def exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def provider(exporter: InMemorySpanExporter) -> TracerProvider:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider


def test_um_span_main_com_as_contagens_dos_dois_ciclos(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    run_cycles(
        provider.get_tracer("t"),
        (("execuções", lambda: {"runs_deleted": 3}), ("contas", lambda: {"accounts_purged": 1})),
    )

    [span] = exporter.get_finished_spans()
    assert span.name == CYCLE_SPAN == "maintenance.cycle"
    attributes = dict(span.attributes or {})
    assert attributes["main"] is True
    assert attributes["event.kind"] == WideEventKind.MAINTENANCE_CYCLE.value
    assert attributes["service.role"] == ServiceRole.MAINTENANCE.value
    assert attributes["maintenance.outcome"] == MaintenanceOutcome.OK.value
    assert attributes["maintenance.runs_deleted"] == 3
    assert attributes["maintenance.accounts_purged"] == 1
    assert attributes["maintenance.failed_cycles"] == 0
    assert isinstance(attributes["duration_ms"], int)
    assert span.status.status_code is StatusCode.UNSET


def test_ciclo_que_falha_nao_impede_o_outro_e_marca_o_span(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    def broken() -> dict[str, int]:
        raise RuntimeError("banco fora")

    run_cycles(
        provider.get_tracer("t"),
        (("execuções", broken), ("contas", lambda: {"accounts_purged": 2})),
    )

    [span] = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    assert attributes["maintenance.accounts_purged"] == 2
    assert attributes["maintenance.failed_cycles"] == 1
    assert attributes["maintenance.outcome"] == MaintenanceOutcome.FAILED.value
    assert span.status.status_code is StatusCode.ERROR
    # A mensagem da exceção pode trazer valores do banco: o evento leva só o nome do ciclo.
    assert "banco fora" not in str(span.status.description)
    assert not span.events


def test_ciclo_com_passo_falho_conta_como_falha_e_mantem_as_contagens(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    run_cycles(
        provider.get_tracer("t"),
        (
            ("execuções", lambda: {"deadlines": 2, STEPS_FAILED: 1}),
            ("contas", lambda: {"accounts_purged": 1}),
        ),
    )

    [span] = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    # O mesmo caminho do ciclo que levanta: a causa `gs-causa-ciclos-falhando` lê isto.
    assert attributes["maintenance.failed_cycles"] == 1
    assert attributes["maintenance.steps_failed"] == 1
    assert attributes["maintenance.deadlines"] == 2
    assert span.status.status_code is StatusCode.ERROR


def test_ciclo_com_zero_passos_falhos_nao_conta_como_falha(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    run_cycles(provider.get_tracer("t"), (("execuções", lambda: {STEPS_FAILED: 0}),))

    [span] = exporter.get_finished_spans()
    assert dict(span.attributes or {})["maintenance.failed_cycles"] == 0
    assert span.status.status_code is StatusCode.UNSET


def test_parada_pedida_nao_comeca_o_ciclo_seguinte(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    ran: list[str] = []

    def executions() -> dict[str, int]:
        ran.append("execuções")
        return {"deadlines": 1}

    def accounts() -> dict[str, int]:
        ran.append("contas")
        return {}

    run_cycles(
        provider.get_tracer("t"),
        (("execuções", executions), ("contas", accounts)),
        should_stop=lambda: bool(ran),
    )

    assert ran == ["execuções"]
    [span] = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    assert attributes["maintenance.deadlines"] == 1
    assert attributes["maintenance.failed_cycles"] == 0
    assert attributes["maintenance.outcome"] == MaintenanceOutcome.STOPPED.value


@pytest.fixture
def counting(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # `create_app` deixa outro contador no logger raiz (configure_logging), e quase toda a suíte
    # cria a app: sem cortar a propagação, cada evento seria contado duas vezes.
    monkeypatch.setattr(logger, "propagate", False)
    handler = AlertEventCounter()
    logger.addHandler(handler)
    yield
    logger.removeHandler(handler)


@pytest.mark.usefixtures("counting")
def test_evento_de_alerta_de_um_ciclo_que_depois_falha_chega_ao_span_da_volta(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    def broken() -> dict[str, int]:
        logger.warning("divergente", extra={"fields": {"alert": "capacity_divergence"}})
        raise RuntimeError("banco fora")

    run_cycles(provider.get_tracer("t"), (("execuções", broken),))

    [span] = exporter.get_finished_spans()
    assert dict(span.attributes or {})["alert.capacity_divergence"] == 1


def test_ciclo_de_contas_com_passo_falho_conta_como_falha_sem_apagar_o_de_execucoes(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    run_cycles(
        provider.get_tracer("t"),
        (
            ("execuções", lambda: {STEPS_FAILED: 0}),
            ("contas", lambda: {"login_states_removed": 1, ACCOUNT_STEPS_FAILED: 1}),
        ),
    )

    [span] = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    assert attributes["maintenance.failed_cycles"] == 1
    # Cada ciclo com a própria contagem: a de contas não sobrescreve a de execuções.
    assert attributes["maintenance.steps_failed"] == 0
    assert attributes["maintenance.account_steps_failed"] == 1
    assert attributes["maintenance.login_states_removed"] == 1
    assert span.status.status_code is StatusCode.ERROR


@pytest.mark.parametrize(
    ("series", "expected"),
    [([5, 6, 7], 2), ([5, 6, 7, 8], 3), ([5, 6, 6, 7], 1), ([5, 4, 5, 6], 2), ([], 0)],
)
def test_tendencia_conta_voltas_seguidas_de_crescimento(series: list[int], expected: int) -> None:
    trend = BacklogTrend()
    result = 0
    for value in series:
        result = trend.observe({"runs_to_delete": value})

    assert result == expected


def test_chave_ausente_na_volta_zera_a_sequencia() -> None:
    # Volta sem a contagem (o passo falhou): não dá para dizer que cresceu.
    trend = BacklogTrend()
    for value in (1, 2, 3):
        trend.observe({"runs_to_delete": value})

    assert trend.observe({}) == 0
    assert trend.observe({"runs_to_delete": 4}) == 0


def test_tendencia_devolve_a_maior_sequencia_entre_os_acumulos() -> None:
    trend = BacklogTrend()
    for runs, uploads in ((1, 9), (2, 8), (3, 9)):
        result = trend.observe({"runs_to_delete": runs, "uploads_to_delete": uploads})

    assert result == 2


def _count_step(key: str, value: int) -> Callable[[], dict[str, int]]:
    return lambda: {key: value}


def test_volta_grava_a_tendencia_no_span(
    provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    trend = BacklogTrend()
    for value in (1, 2, 3, 4):
        run_cycles(
            provider.get_tracer("t"),
            (("execuções", _count_step("runs_to_delete", value)),),
            trend=trend,
        )

    spans = exporter.get_finished_spans()
    growing = [
        dict(span.attributes or {})["maintenance.retention_backlog_growing"] for span in spans
    ]
    assert growing == [0, 1, 2, 3]


def test_tres_voltas_de_acumulo_logam_o_alerta_com_a_chave(
    provider: TracerProvider, listen: Callable[[logging.Logger], io.StringIO]
) -> None:
    # A linha formatada pelo JsonFormatter de produção: campo fora da allowlist sairia descartado.
    stream = listen(logging.getLogger("goblinshift.maintenance"))
    trend = BacklogTrend()
    for value in (1, 2, 3, 4):
        run_cycles(
            provider.get_tracer("t"),
            (("execuções", _count_step("uploads_to_delete", value)),),
            trend=trend,
        )

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    [only] = [line for line in lines if line.get("alert") == "retention_backlog_growing"]
    assert only["backlogs"] == ["uploads_to_delete"]
    assert only["cycles"] == 3


def test_janelas_do_limite_de_requisicoes_nao_contam_como_acumulo() -> None:
    # `request_windows` conta as janelas vivas: cresce com o tráfego, não com a retenção atrasada.
    trend = BacklogTrend()
    for value in (10, 20, 30, 40):
        result = trend.observe({"request_windows": value})

    assert result == 0


def _fake_factory() -> object:
    class _FakeSession:
        def __enter__(self) -> _FakeSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def begin(self) -> object:
            return nullcontext()

    return lambda: _FakeSession()


def test_webhook_dispatch_monitor_registra_drena_e_zera_falhas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = WebhookDispatchMonitor()
    assert monitor.drain_failures() == 0

    class FailingOnceDispatcher:
        def __init__(self) -> None:
            self._calls = 0

        def dispatch_due(self, **_kwargs: object) -> None:
            self._calls += 1
            if self._calls == 1:
                raise RuntimeError("falha no sub-tick")

    dispatcher = FailingOnceDispatcher()
    _safe_dispatch_tick(dispatcher, should_stop=lambda: False, monitor=monitor)  # type: ignore[arg-type]
    _safe_dispatch_tick(dispatcher, should_stop=lambda: False, monitor=monitor)  # type: ignore[arg-type]

    assert monitor.drain_failures() == 1
    assert monitor.drain_failures() == 0

    shutdown = ShutdownFlag()
    now_s = [0.0]
    ticks = 0

    def fake_wait(timeout_s: float) -> bool:
        nonlocal ticks
        now_s[0] += timeout_s
        ticks += 1
        if ticks >= 3:
            shutdown.request()
        return shutdown.is_set()

    monkeypatch.setattr(shutdown, "wait", fake_wait)

    class AlwaysFailingDispatcher:
        def dispatch_due(self, **_kwargs: object) -> None:
            raise OSError("sem rede")

    _dispatch_until_next_cycle(
        shutdown,
        Settings(
            environment="test",
            maintenance_interval_s=10.0,
            webhook_dispatch_interval_s=1.0,
        ),
        AlwaysFailingDispatcher(),  # type: ignore[arg-type]
        monitor=monitor,
        monotonic=lambda: now_s[0],
    )
    assert monitor.drain_failures() == 2
    assert monitor.drain_failures() == 0


def test_ciclo_webhooks_grava_contagens_no_span_e_alerta_quando_atrasado(
    provider: TracerProvider,
    exporter: InMemorySpanExporter,
    listen: Callable[[logging.Logger], io.StringIO],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backlog = iter([(7, 0), (9, 3)])
    monkeypatch.setattr(
        webhooks_store,
        "count_delivery_backlog",
        lambda _session, _now: next(backlog),
    )

    monitor = WebhookDispatchMonitor()
    monitor.record_failure()
    monitor.record_failure()

    stream = listen(logging.getLogger("goblinshift.maintenance"))
    factory = _fake_factory()
    fixed_now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    run_cycles(
        provider.get_tracer("t"),
        (("webhooks", lambda: webhooks_cycle(factory, monitor, clock=lambda: fixed_now)),),  # type: ignore[arg-type]
    )
    run_cycles(
        provider.get_tracer("t"),
        (("webhooks", lambda: webhooks_cycle(factory, monitor, clock=lambda: fixed_now)),),  # type: ignore[arg-type]
    )

    spans = exporter.get_finished_spans()
    assert len(spans) == 2
    first_attrs = dict(spans[0].attributes or {})
    assert first_attrs["maintenance.webhooks_pending"] == 7
    assert first_attrs["maintenance.webhooks_overdue"] == 0
    assert first_attrs["maintenance.webhooks_dispatch_failed"] == 2

    second_attrs = dict(spans[1].attributes or {})
    assert second_attrs["maintenance.webhooks_pending"] == 9
    assert second_attrs["maintenance.webhooks_overdue"] == 3
    assert second_attrs["maintenance.webhooks_dispatch_failed"] == 0

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    overdue_logs = [line for line in lines if line.get("alert") == "webhooks_overdue"]
    assert len(overdue_logs) == 1
    assert overdue_logs[0]["events"] == 3
    assert "dropped_fields" not in overdue_logs[0]
