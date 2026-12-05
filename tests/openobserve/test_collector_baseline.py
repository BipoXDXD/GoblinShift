"""Política e falhas do baseline; estes testes não iniciam Docker."""

import gc
import hashlib
import json
import platform
import shutil
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from typing import Any, cast

import pytest
from testcontainers.core.container import Reaper

from tests.openobserve import collector_baseline as baseline
from tests.openobserve.collector_harness import CapturedSpan, encode_spans
from tests.openobserve.test_collector_harness import synthetic_span


class _FlowClock:
    """Relógio controlado; workers reais só aguardam eventos, nunca tempo virtual."""

    def __init__(self, profile: str) -> None:
        self.now = 0.0
        self.profile = profile
        self.main = threading.get_ident()
        self.condition = threading.Condition()
        self.futures: dict[int, Any] = {}
        self.requests: dict[int, dict[str, Any]] = {}
        self.captured: list[CapturedSpan] = []
        self.original_pool = ThreadPoolExecutor

    def ready(self) -> None:
        with self.condition:
            assert self.condition.wait_for(
                lambda: all(i in self.requests or f.done() for i, f in self.futures.items()), 5
            )

    def advance(self, target: float) -> None:
        self.ready()
        events = sorted(
            (request[kind], order, index, kind)
            for index, request in self.requests.items()
            for order, kind in enumerate(("wire", "ack"))
            if not request[kind + "_done"] and request[kind] <= target
        )
        for stamp, _order, index, kind in events:
            self.now = stamp
            request = self.requests[index]
            request[kind + "_done"] = True
            if kind == "wire":
                self.captured.extend(request["spans"])
                if request["observer"] is not None:
                    request["observer"](stamp)
            else:
                request["released"].set()
                self.futures[index].result(timeout=5)
        self.now = target

    def sleep(self, seconds: float) -> None:
        assert threading.get_ident() == self.main
        self.advance(self.now + seconds)

    def post(self, spans: list[CapturedSpan], *, on_wire: Any = None) -> int:
        index = (int(spans[0].key[1], 16) - 1_000_000) // 100
        delay = 0.001
        if (self.profile == "mid_ack" and index == 600) or (
            self.profile == "final_ack" and index == 1199
        ):
            delay = 0.1317
        elif self.profile == "final_ack_short" and index == 1199:
            delay = 0.0896
        elif self.profile == "full":
            delay = 0.250
        preparation = 0.550 if self.profile == "prewire" and index == 1199 else 0
        if threading.get_ident() == self.main:  # reproduz o gerador serial anterior
            self.now += preparation
            self.captured.extend(spans)
            if on_wire is not None:
                on_wire(self.now)
            self.now += delay
            return 200
        if self.profile == "failure" and index == 2:
            raise OSError("private detail must not enter report")
        released = threading.Event()
        with self.condition:
            self.requests[index] = {
                "wire": self.now + preparation,
                "ack": self.now + preparation + delay,
                "wire_done": False,
                "ack_done": False,
                "observer": on_wire,
                "spans": spans,
                "released": released,
            }
            self.condition.notify_all()
        assert released.wait(5)
        return 200

    def pool(self, *, max_workers: int) -> Any:
        assert max_workers == 4
        clock = self

        class Pool:
            def __init__(self) -> None:
                self.executor = clock.original_pool(max_workers=max_workers)

            def __enter__(self) -> Any:
                return self

            def submit(self, function: Any, harness: Any, job: Any) -> Any:
                future = self.executor.submit(function, harness, job)
                clock.futures[job.offer.index] = future

                def done(_future: Any) -> None:
                    with clock.condition:
                        clock.condition.notify_all()

                future.add_done_callback(done)
                return future

            def __exit__(self, *_args: object) -> None:
                clock.ready()
                while any(not f.done() for f in clock.futures.values()):
                    pending = [
                        request[kind]
                        for request in clock.requests.values()
                        for kind in ("wire", "ack")
                        if not request[kind + "_done"]
                    ]
                    assert pending
                    clock.advance(min(pending))
                self.executor.shutdown(wait=True)

        return Pool()


@pytest.mark.parametrize("scenario", ["flow_no_aux", "flow_aux", "error_majority"])
@pytest.mark.parametrize("profile", ["fast", "mid_ack", "final_ack_short", "final_ack", "prewire"])
def test_flow_separa_preparacao_wire_e_ack_sem_relaxar_cadencia(
    monkeypatch: Any, scenario: str, profile: str
) -> None:
    clock = _FlowClock(profile)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(baseline, "ThreadPoolExecutor", clock.pool, raising=False)
    row = baseline.RoundResult(scenario, 1)
    expected: list[CapturedSpan] = []
    baseline._execute_scenario(cast(Any, clock), row, expected, base_ns=123_000_000_000)
    assert row.offered_events == 1200
    assert len(expected) == sum(baseline.EXPECTED_COUNTS[scenario])
    assert {s.key for s in clock.captured} == {s.key for s in expected}
    assert encode_spans(clock.captured) == encode_spans(expected)
    if profile == "prewire":
        assert row.max_schedule_lateness_s == pytest.approx(0.550)
        assert not baseline._workload_demonstrated(row)
    else:
        assert row.offered_duration_s == pytest.approx(60)
        assert row.max_schedule_lateness_s == pytest.approx(0)
        assert baseline._workload_demonstrated(row)
    assert row.flow_in_flight_peak <= 4
    assert len(row.flow_offers) == 1200
    assert row.last_ack_completed_s == pytest.approx(max(r["ack"] for r in clock.requests.values()))
    if profile == "final_ack":
        assert row.last_ack_completed_s == pytest.approx(60.0817)
        assert row.offer_closed_s == pytest.approx(60)


@pytest.mark.parametrize("profile", ["full", "failure"])
def test_flow_falta_de_slot_ou_falha_nao_oferece_durante_drenagem(
    monkeypatch: Any, profile: str
) -> None:
    clock = _FlowClock(profile)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(baseline, "ThreadPoolExecutor", clock.pool, raising=False)
    row = baseline.RoundResult("flow_aux", 1)
    with pytest.raises(RuntimeError, match=r"flow_admission_full|flow_job_failed"):
        baseline._execute_scenario(cast(Any, clock), row, [], base_ns=123_000_000_000)
    assert 0 < row.offered_events < 1200
    assert row.flow_in_flight_peak <= 4
    assert not baseline._workload_demonstrated(row)
    assert len(clock.futures) == (4 if profile == "full" else 3)
    assert "private detail" not in json.dumps(asdict(row))


def _flow_fixture(row: baseline.RoundResult, duration: float = 60, lateness: float = 0) -> None:
    row.offer_started_s = 2
    row.offer_closed_s = 2 + duration
    row.offered_events = 1200
    row.offered_duration_s = duration
    row.max_schedule_lateness_s = lateness
    row.flow_in_flight_peak = 2
    row.flow_offers = [
        baseline.FlowOffer(
            index,
            scheduled := 2 + index / 20,
            scheduled,
            scheduled,
            scheduled,
            [
                baseline.FlowAttempt(
                    scheduled, scheduled + lateness, scheduled + lateness + 0.001, 200
                )
            ],
        )
        for index in range(1200)
    ]
    row.last_wire_completed_s = 61.95 + lateness
    row.last_ack_completed_s = 61.951 + lateness
    row.last_ingress_monotonic_s = row.last_ack_completed_s
    row.drain_started_s = row.offer_closed_s


@pytest.mark.parametrize(
    "mutation",
    [
        "wire_missing",
        "ack_missing",
        "wire_late",
        "wire_before_submission",
        "scheduled_nan",
        "index",
        "peak",
        "admission",
    ],
)
def test_guard_confere_timestamps_e_admissao_sem_confiar_so_no_resumo(mutation: str) -> None:
    row = baseline.RoundResult("flow_aux", 1)
    _flow_fixture(row)
    assert baseline._workload_demonstrated(row)
    last = row.flow_offers[-1]
    if mutation == "wire_missing":
        last.attempts[0].wire_completed_s = None
    elif mutation == "ack_missing":
        last.attempts[0].ack_completed_s = None
    elif mutation == "wire_late":
        last.attempts[0].wire_completed_s = last.scheduled_s + 0.080
        last.attempts[0].ack_completed_s = last.scheduled_s + 0.081
        row.offer_closed_s = 62.031
        row.offered_duration_s = 60.031
        # O resumo falsamente saudável não pode ocultar o timestamp wire tardio.
        assert row.max_schedule_lateness_s == 0
    elif mutation == "wire_before_submission":
        last.attempts[0].wire_completed_s = last.scheduled_s - 1
    elif mutation == "scheduled_nan":
        last.scheduled_s = float("nan")
    elif mutation == "index":
        last.index = 0
    elif mutation == "peak":
        row.flow_in_flight_peak = 5
    else:
        row.flow_admission_rejections = 1
    assert not baseline._workload_demonstrated(row)


def test_job_retry_conserva_ids_corpo_intervalo_e_status(monkeypatch: Any) -> None:
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "sleep", sleep)
    bodies: list[bytes] = []
    statuses = iter((503, 429, 200))

    class Harness:
        def post(self, spans: list[CapturedSpan], *, on_wire: Any) -> int:
            bodies.append(encode_spans(spans))
            on_wire(clock[0])
            clock[0] += 0.01
            return next(statuses)

    spans = tuple(baseline.flow_batch(0, auxiliary=16, base_ns=123_000_000_000))
    offer = baseline.FlowOffer(0, 0, 0, 0)
    job = baseline._post_flow_job(cast(Any, Harness()), baseline._FlowJob(offer, spans))
    assert job.accepted and offer.error_code is None
    assert [a.status_code for a in offer.attempts] == [503, 429, 200]
    assert len(bodies) == 3 and len(set(bodies)) == 1
    assert waits == [0.5, 0.5]
    assert all(
        a.wire_completed_s is not None and a.ack_completed_s is not None for a in offer.attempts
    )


@pytest.mark.parametrize("failure", ["missing_wire", "before_wire", "after_wire"])
def test_job_sem_wire_ou_ack_preserva_ausencia_e_fica_inconclusivo(failure: str) -> None:
    class Harness:
        def post(self, _spans: object, *, on_wire: Any) -> int:
            if failure == "missing_wire":
                return 200
            if failure == "after_wire":
                on_wire(time.monotonic())
            raise OSError("private transport error")

    offer = baseline.FlowOffer(0, 0, 0, 0)
    job = baseline._post_flow_job(
        cast(Any, Harness()), baseline._FlowJob(offer, (synthetic_span(),))
    )
    assert offer.error_code == (
        "flow_wire_missing" if failure == "missing_wire" else "flow_post_failed"
    )
    assert (offer.attempts[0].wire_completed_s is not None) is (failure == "after_wire")
    assert (offer.attempts[0].ack_completed_s is None) is (failure != "missing_wire")
    assert "private transport error" not in json.dumps(asdict(offer))
    assert job.accepted is (failure == "missing_wire")


def _complete() -> baseline.BaselineReport:
    observations = {
        name: baseline.Observation("observed", 1, "measured", "test_fixture")
        for name in baseline.REQUIRED_OBSERVATIONS
    }
    observations["queue_trace_size"] = baseline.Observation(
        "observed", 0, "measured", "test_fixture"
    )
    observations["refused_spans"] = baseline.Observation("observed", 0, "measured", "test_fixture")
    report = baseline.BaselineReport(
        state="complete",
        capacity_isolated=True,
        gates={name: baseline.GateEvidence("passed", "a" * 64) for name in baseline.GATES},
    )
    hashes = {"synthetic_source.py": "a" * 64}
    report.source = {
        "file_hashes": hashes,
        "manifest_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        "collector_image": "synthetic@sha256:" + "a" * 64,
        "openobserve_image": "synthetic@sha256:" + "b" * 64,
    }
    for scenario in baseline.SCENARIOS:
        for repetition in range(1, 4):
            result = baseline.RoundResult(scenario, repetition)
            result.state = "complete"
            counts = baseline.EXPECTED_COUNTS.get(scenario, (3, 4096, 0))
            result.expected = dict(zip(baseline.CLASSES, counts, strict=True))
            if scenario == "pressure":
                result.refused_ingress = 2049
            result.received_unique = dict(result.expected)
            result.drain_s = 1
            result.backend_query_latency_s = 0.1
            if scenario == "idle":
                result.filesystem_metrics_observed = True
            result.actual_limits = {"Memory": 268_435_456, "NanoCpus": 250_000_000, "PidsLimit": 64}
            result.effective_platform = "linux/arm64"
            result.collector_image_id = "sha256:" + "a" * 64
            result.consumer_coverage = baseline.ConsumerCoverage(
                state="complete",
                start_barrier_s=1,
                window_started_s=2,
                window_ended_s=200,
                end_barrier_s=201,
                events_seen=2,
                own_container_count=4,
                reader_finished=True,
            )
            if sum(result.expected.values()):
                result.last_ingress_monotonic_s = 62
            if scenario in {"flow_no_aux", "flow_aux", "error_majority"}:
                _flow_fixture(result)
            result.snapshots = [dict(observations), dict(observations)]
            report.rounds.append(result)
    return report


@pytest.mark.parametrize("main", [None, "true", False])
def test_classificacao_conserva_desconhecidos_e_main_invalido(main: object) -> None:
    attrs: dict[str, Any] = {} if main is None else {"main": main}
    span = replace(synthetic_span(), name="client.observation", attributes=attrs)
    assert baseline.classify_span(span) == "unknown"
    assert baseline.classify_span(replace(span, name="ci.run")) == "unknown"


def test_catalogo_sql_fechado_e_precedencia_de_preservacao() -> None:
    sql = replace(
        synthetic_span(),
        name="SELECT",
        scope=baseline.SQL_SCOPE,
        attributes={"db.system": "postgresql", "db.statement": "SELECT 1"},
    )
    assert baseline.classify_span(sql) == "auxiliary"
    assert baseline.classify_span(replace(sql, attributes={**sql.attributes, "main": False})) == (
        "auxiliary"
    )
    for attrs in (
        {**sql.attributes, "main": "true"},
        {**sql.attributes, "sampling.priority": 0},
        {**sql.attributes, "db.statement": 1},
        {**sql.attributes, "new.key": "new"},
        {"db.system": "sqlite"},
    ):
        assert baseline.classify_span(replace(sql, attributes=attrs)) == "unknown"
    assert baseline.classify_span(replace(sql, scope="browser")) == "unknown"
    for protected in (
        replace(sql, attributes={**sql.attributes, "main": True}),
        replace(sql, attributes={**sql.attributes, "alert.anything": 1}),
        replace(sql, attributes={**sql.attributes, "slo.execution.eligible": True}),
        replace(sql, status="ERROR"),
        replace(sql, name="attempt"),
    ):
        assert baseline.classify_span(protected) == "essential"


def test_corpus_fixo_conserva_bytes_ids_e_duracoes_entre_rodadas(monkeypatch: Any) -> None:
    class Harness:
        def post(self, _spans: object) -> int:
            return 200

    def unexpected_clock() -> int:
        raise AssertionError("base temporal fixada não deve consultar relógio por rodada")

    monkeypatch.setattr(time, "time_ns", unexpected_clock)
    first: list[CapturedSpan] = []
    second: list[CapturedSpan] = []
    h: Any = Harness()
    baseline._execute_scenario(h, baseline.RoundResult("mixed", 1), first, base_ns=123_000_000_000)
    baseline._execute_scenario(h, baseline.RoundResult("mixed", 2), second, base_ns=123_000_000_000)
    assert len(first) == len(second) == 30
    assert encode_spans(first) == encode_spans(second)
    assert [s.key for s in first] == [s.key for s in second]
    assert all(s.start_ns == 123_000_000_000 for s in first)
    assert all(s.end_ns - s.start_ns == 6_000_000_000 for s in first)
    assert first[2].links == (first[0].key,)


def test_erro_predominante_nao_habilita_descarte_protegido() -> None:
    spans = baseline.flow_batch(1, auxiliary=16, failed=True, base_ns=1)
    assert len(spans) == 17
    assert {baseline.classify_span(s) for s in spans} == {"essential"}
    report = _complete()
    for result in report.rounds:
        if result.scenario == "error_majority":
            result.refused_ingress = 17
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert decision.sampling_percentage is None
    assert "protected_deficit" in decision.reason_codes


@pytest.mark.parametrize("missing", ["round", "metric", "drain", "gate", "body", "pending"])
def test_decisao_sem_baseline_completo_e_inconclusiva(missing: str) -> None:
    report = _complete()
    if missing == "round":
        report.rounds.pop()
    elif missing == "metric":
        report.rounds[0].snapshots[-1].pop("heap_bytes")
    elif missing == "drain":
        report.rounds[0].drain_s = None
    elif missing == "gate":
        report.gates.pop("T2")
    elif missing == "body":
        report.rounds[0].body_mismatches = 1
    else:
        report.rounds[0].pending_after = 1
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert decision.sampling_percentage is None


def test_baseline_sem_deficit_mantem_todos() -> None:
    decision = baseline.decide_reduction(_complete())
    assert decision.status == "keep_all"
    assert decision.reason_codes == ["within_budget"]
    assert decision.sampling_percentage is None


@pytest.mark.parametrize("scenario", ["flow_no_aux", "flow_aux", "error_majority"])
@pytest.mark.parametrize(
    ("events", "duration", "lateness"),
    [
        (0, 0, 0),
        (1199, 60, 0),
        (1201, 60, 0),
        (1200, 240, 180),
        (1200, 60, 15),
        (1200, float("nan"), 0),
        (1200, 60, float("inf")),
    ],
)
def test_subcarga_ou_oferta_invalida_nao_prova_orcamento(
    scenario: str, events: int, duration: float, lateness: float
) -> None:
    report = _complete()
    row = next(r for r in report.rounds if r.scenario == scenario)
    row.offered_events = events
    row.offered_duration_s = duration
    row.max_schedule_lateness_s = lateness
    row.drain_s = 1
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert "workload_not_demonstrated" in decision.reason_codes
    assert decision.sampling_percentage is None


@pytest.mark.parametrize("scenario", ["flow_no_aux", "flow_aux", "error_majority"])
@pytest.mark.parametrize(
    ("duration", "lateness", "accepted"),
    [
        (60.0, 0.0, True),
        (60.05, 0.05, True),
        (60.05001, 0.05, False),
        (59.99, 0.0, False),
        (60.0, 0.05001, False),
    ],
)
def test_margem_da_oferta_e_um_slot_de_50ms(
    scenario: str, duration: float, lateness: float, accepted: bool
) -> None:
    report = _complete()
    row = next(r for r in report.rounds if r.scenario == scenario)
    _flow_fixture(row, duration, lateness)
    decision = baseline.decide_reduction(report)
    assert (decision.status == "keep_all") is accepted


@pytest.mark.parametrize(
    ("latenesses", "accepted"),
    [
        ([0.184, 0.130, 0.086], True),
        ([0.055] * 11 + [0.500], True),
        ([0.055] * 13, False),
        ([0.501], False),
    ],
)
def test_workload_demonstrated_p99_permite_picos_isolados_ate_um_porcento(
    latenesses: list[float], accepted: bool
) -> None:
    row = baseline.RoundResult("flow_aux", 1)
    _flow_fixture(row, duration=60.0, lateness=0.0)
    for index, item_lateness in enumerate(latenesses):
        offer = row.flow_offers[index]
        offer.attempts[0].wire_completed_s = offer.scheduled_s + item_lateness
        offer.attempts[0].ack_completed_s = offer.scheduled_s + item_lateness + 0.001
    row.max_schedule_lateness_s = max(latenesses)
    assert baseline._workload_demonstrated(row) is accepted


@pytest.mark.parametrize(
    ("profile", "expected_error"),
    [
        ("fast", None),
        ("full", "flow_admission_full"),
        ("failure", "flow_job_failed"),
    ],
)
def test_execute_flow_desabilita_gc_durante_oferta_e_restaura_ao_final(
    monkeypatch: Any, profile: str, expected_error: str | None
) -> None:
    clock = _FlowClock(profile)
    gc_states: list[bool] = []
    original_post = clock.post

    def observed_post(spans: list[CapturedSpan], *, on_wire: Any = None) -> int:
        gc_states.append(gc.isenabled())
        return original_post(spans, on_wire=on_wire)

    monkeypatch.setattr(clock, "post", observed_post)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(baseline, "ThreadPoolExecutor", clock.pool)
    row = baseline.RoundResult("flow_aux", 1)
    was_enabled = gc.isenabled()
    gc.enable()
    try:
        if expected_error is None:
            baseline._execute_flow(cast(Any, clock), row, [], base_ns=123_000_000_000)
        else:
            with pytest.raises(RuntimeError, match=expected_error):
                baseline._execute_flow(cast(Any, clock), row, [], base_ns=123_000_000_000)
        assert gc_states and all(state is False for state in gc_states)
        assert gc.isenabled() is True
    finally:
        if was_enabled:
            gc.enable()
        else:
            gc.disable()


def test_execute_flow_preserva_gc_desabilitado_previamente(monkeypatch: Any) -> None:
    clock = _FlowClock("fast")
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(baseline, "ThreadPoolExecutor", clock.pool)
    row = baseline.RoundResult("flow_no_aux", 1)
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        baseline._execute_flow(cast(Any, clock), row, [], base_ns=123_000_000_000)
        assert gc.isenabled() is False
    finally:
        if was_enabled:
            gc.enable()
        else:
            gc.disable()


def test_drenagem_nao_substitui_tempo_da_oferta() -> None:
    report = _complete()
    for row in report.rounds:
        if row.scenario == "flow_aux":
            row.drain_s = 61
    assert baseline.decide_reduction(report).status == "investigate_auxiliary"
    report.rounds[0].drain_s = 1
    row = next(r for r in report.rounds if r.scenario == "flow_aux")
    row.offered_duration_s = 240
    row.max_schedule_lateness_s = 180
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_post_lento_produz_subcarga_e_decisao_inconclusiva(monkeypatch: Any) -> None:
    clock = _FlowClock("full")
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(baseline, "ThreadPoolExecutor", clock.pool)
    row = baseline.RoundResult("flow_no_aux", 1)
    generated: list[CapturedSpan] = []
    with pytest.raises(RuntimeError, match="flow_admission_full"):
        baseline._execute_scenario(cast(Any, clock), row, generated, base_ns=123_000_000_000)
    assert len(generated) == row.offered_events == 4
    assert len(clock.futures) == 4
    report = _complete()
    target = next(i for i, r in enumerate(report.rounds) if r.scenario == "flow_no_aux")
    report.rounds[target] = row
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_deficit_auxiliar_pede_investigacao_sem_percentual() -> None:
    report = _complete()
    for result in report.rounds:
        if result.scenario == "flow_aux":
            result.refused_ingress = 17
    decision = baseline.decide_reduction(report)
    assert decision.status == "investigate_auxiliary"
    assert decision.reason_codes == ["auxiliary_attributed_deficit"]
    assert decision.sampling_percentage is None
    report.rounds[0].oom = True
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_deficit_sem_cobertura_de_consumidores_nao_atribui_auxiliares() -> None:
    report = _complete()
    for row in report.rounds:
        if row.scenario == "flow_aux":
            row.refused_ingress = 17
    report.rounds[0].consumer_coverage = None
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert "monitoring_incomplete" in decision.reason_codes
    assert decision.sampling_percentage is None


@pytest.mark.parametrize(
    "gap",
    [
        "truncated",
        "reader_failed",
        "late_start",
        "early_end",
        "short_window",
        "no_events",
        "wrong_method",
    ],
)
def test_lacuna_na_monitoracao_impede_atribuicao(gap: str) -> None:
    report = _complete()
    for row in report.rounds:
        if row.scenario == "flow_aux":
            row.refused_ingress = 17
    coverage = report.rounds[0].consumer_coverage
    assert coverage is not None
    if gap == "truncated":
        coverage.state = "truncated"
    elif gap == "reader_failed":
        coverage.reader_finished = False
    elif gap == "late_start":
        coverage.start_barrier_s = 3
    elif gap == "early_end":
        coverage.end_barrier_s = 199
    elif gap == "no_events":
        coverage.events_seen = 0
    elif gap == "wrong_method":
        coverage.method = "snapshots_only"
    else:
        row = next(r for r in report.rounds if r.scenario == "flow_aux")
        assert row.consumer_coverage is not None
        row.consumer_coverage.window_ended_s = 10
        row.consumer_coverage.end_barrier_s = 11
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive" and "monitoring_incomplete" in decision.reason_codes


def test_coleta_saudavel_nao_exige_zero_containers_ou_prova_de_atribuicao() -> None:
    report = _complete()
    report.capacity_isolated = False
    report.rounds[0].consumer_coverage = None
    report.rounds[0].external_consumers = [{"identity_sha256": "e" * 64}]
    assert baseline.decide_reduction(report).status == "keep_all"


class _EventStream(Iterator[dict[str, Any]]):
    def __init__(self) -> None:
        self.items: Queue[dict[str, Any] | Exception | None] = Queue()

    def __next__(self) -> dict[str, Any]:
        value = self.items.get(timeout=2)
        if value is None:
            raise StopIteration
        if isinstance(value, Exception):
            raise value
        return value

    def close(self) -> None:
        self.items.put(None)


class _EventClient:
    def __init__(self) -> None:
        self.stream = _EventStream()
        self.running = ["1" * 64, "2" * 64]
        self.own = list(self.running)
        self.marker_count = 0
        self.suppress_markers = False
        self.fail_connect = False
        self.closed = False
        self.containers: Any = SimpleNamespace(list=self._list)
        self.api: Any = SimpleNamespace(
            exec_create=self._create,
            exec_start=self._start,
            exec_inspect=lambda _identifier: {"Running": False, "ExitCode": 0},
        )

    def _list(self, *, sparse: bool, filters: object = None) -> list[Any]:
        assert sparse is True
        return [SimpleNamespace(id=i) for i in (self.own if filters else self.running)]

    def events(self, *, decode: bool, filters: dict[str, str]) -> _EventStream:
        assert decode is True and filters == {"type": "container"}
        if self.fail_connect:
            raise RuntimeError("PRIVATE_CONNECT_DETAIL")
        return self.stream

    def _create(self, probe: str, command: list[str], **_kwargs: object) -> dict[str, str]:
        assert probe == "2" * 64 and command == ["true"]
        self.marker_count += 1
        return {"Id": f"{self.marker_count:064x}"}

    def _start(self, identifier: str, **_kwargs: object) -> bytes:
        if not self.suppress_markers:
            self.emit("2" * 64, "exec_die", {"execID": identifier})
        return b""

    def emit(self, identity: str, action: str, attrs: dict[str, str] | None = None) -> None:
        self.stream.items.put(
            {
                "Type": "container",
                "Action": action,
                "Actor": {"ID": identity, "Attributes": attrs or {}},
            }
        )

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("phase", ["start", "finish"])
def test_watch_none_transitorio_exige_termino_zero_e_evento(phase: str) -> None:
    client = _EventClient()
    calls: dict[str, int] = {}

    def inspect(identifier: str) -> dict[str, object]:
        calls[identifier] = calls.get(identifier, 0) + 1
        target = 1 if phase == "start" else 2
        pending = int(identifier, 16) == target and calls[identifier] == 1
        return {"Running": pending, "ExitCode": None if pending else 0}

    client.api.exec_inspect = inspect
    watch = baseline.ConsumerWatch(client, set(client.own), "2" * 64, timeout_s=0.2)
    watch.start()
    watch.finish()
    assert baseline._coverage_valid(watch.coverage)
    assert calls[f"{1 if phase == 'start' else 2:064x}"] >= 2
    assert watch.coverage.failure_stage is None and watch.coverage.failure_type is None


@pytest.mark.parametrize(
    "fault",
    [
        "pending",
        "running_zero",
        "boolean_exit",
        "nonzero",
        "missing_event",
        "wrong_event",
        "late_inspect",
    ],
)
def test_watch_barreira_sem_conjuncao_no_deadline_continua_indisponivel(fault: str) -> None:
    client = _EventClient()
    original_start = client.api.exec_start
    watch = baseline.ConsumerWatch(client, set(client.own), "2" * 64, timeout_s=0.03)

    def start(identifier: str, **kwargs: object) -> bytes:
        if int(identifier, 16) == 2 and fault in {"missing_event", "wrong_event"}:
            if fault == "wrong_event":
                client.emit("2" * 64, "exec_die", {"execID": "f" * 64})
            return b""
        return cast(bytes, original_start(identifier, **kwargs))

    def inspect(identifier: str) -> dict[str, object]:
        if int(identifier, 16) == 2:
            if fault == "pending":
                return {"Running": True, "ExitCode": None}
            if fault == "running_zero":
                return {"Running": True, "ExitCode": 0}
            if fault == "boolean_exit":
                return {"Running": False, "ExitCode": False}
            if fault == "nonzero":
                return {"Running": False, "ExitCode": 17}
            if fault == "late_inspect":
                # API retorna só depois do orçamento: não aceitar evento/zero tardios.
                time.sleep(0.04)
        return {"Running": False, "ExitCode": 0}

    client.api.exec_start, client.api.exec_inspect = start, inspect
    watch.start()
    assert watch.coverage.start_barrier_s is not None
    watch.finish()
    assert not baseline._coverage_valid(watch.coverage)
    assert watch.coverage.end_barrier_s is None
    assert watch.coverage.failure_stage in {"finish_marker_inspect", "finish_marker_wait"}
    assert watch.coverage.failure_type is not None
    assert client.closed and watch.coverage.reader_finished


def test_watch_evento_posterior_ao_inspect_zero_ainda_e_necessario() -> None:
    client = _EventClient()
    watch = baseline.ConsumerWatch(client, set(client.own), "2" * 64, timeout_s=0.2)
    watch.start()
    client.suppress_markers = True
    inspected = threading.Event()
    release = threading.Event()

    def inspect(_identifier: str) -> dict[str, object]:
        inspected.set()
        return {"Running": False, "ExitCode": 0}

    def emit_later() -> None:
        assert inspected.wait(0.2)
        client.emit("2" * 64, "exec_die", {"execID": f"{2:064x}"})
        release.set()

    client.api.exec_inspect = inspect
    thread = threading.Thread(target=emit_later)
    thread.start()
    try:
        watch.finish()
    finally:
        thread.join(timeout=1)
    assert release.is_set() and not thread.is_alive()
    assert baseline._coverage_valid(watch.coverage)


@pytest.mark.parametrize("fail_snapshot", [False, True])
def test_watch_finish_idempotente_preserva_primeira_observacao(fail_snapshot: bool) -> None:
    client = _EventClient()
    watch = baseline.ConsumerWatch(client, set(client.own), "2" * 64, timeout_s=0.2)
    watch.start()
    if fail_snapshot:

        def broken(**_kwargs: object) -> object:
            raise RuntimeError("PRIVATE_SNAPSHOT_DETAIL")

        client.containers.list = broken
    watch.finish()
    first = asdict(watch.coverage)
    markers = client.marker_count
    watch.finish()
    assert asdict(watch.coverage) == first and client.marker_count == markers
    if fail_snapshot:
        assert watch.coverage.failure_stage == "finish_snapshot"
        assert watch.coverage.failure_type == "RuntimeError"
    assert "PRIVATE_" not in json.dumps(first)


def test_watch_captura_container_efemero_sem_persistir_args_env_ou_nomes(monkeypatch: Any) -> None:
    client = _EventClient()
    clock = [20.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    watch = baseline.ConsumerWatch(client, set(client.own), "2" * 64, timeout_s=1)
    watch.start()
    try:
        client.emit("1" * 64, "start")  # próprio, excluído por ID inteiro
        attrs = {"name": "PRIVATE_NAME", "args": "PRIVATE_ARGS", "env": "PRIVATE_ENV"}
        client.emit("f" * 64, "start", attrs)
        client.emit("f" * 64, "exec_create: PRIVATE_COMMAND", attrs)
        client.emit("f" * 64, "die", attrs)
        clock[0] = 80
    finally:
        watch.finish()
    assert baseline._coverage_valid(watch.coverage)
    external = watch.external_consumers()
    assert len(external) == 1 and external[0]["observed_states"] == ["activity", "die", "start"]
    assert external[0]["identity_sha256"] == hashlib.sha256(("f" * 64).encode()).hexdigest()
    assert client.closed
    report = _complete()
    for row in report.rounds:
        if row.scenario == "flow_aux":
            row.refused_ingress = 17
    row = next(r for r in report.rounds if r.scenario == "flow_aux")
    row.consumer_coverage = watch.coverage
    row.external_consumers = external
    assert "external_contention" in baseline.decide_reduction(report).reason_codes
    payload = baseline.report_json(report)
    assert "PRIVATE_" not in payload and "f" * 64 not in payload


@pytest.mark.parametrize(
    "failure", ["connect", "stream", "marker", "truncated", "snapshot_truncated", "invalid_event"]
)
def test_watch_incompleto_nao_fabrica_prova_de_isolamento(failure: str) -> None:
    client = _EventClient()
    client.fail_connect = failure == "connect"
    client.suppress_markers = failure == "marker"
    if failure == "snapshot_truncated":
        client.running.extend(["3" * 64, "4" * 64, "5" * 64])
    watch = baseline.ConsumerWatch(
        client,
        set(client.own),
        "2" * 64,
        timeout_s=1,
        event_limit=2 if failure in {"truncated", "snapshot_truncated"} else 4096,
    )
    watch.start()
    try:
        if failure == "stream":
            client.stream.items.put(RuntimeError("PRIVATE_STREAM_DETAIL"))
        elif failure == "truncated":
            client.emit("f" * 64, "start")
            client.emit("f" * 64, "die")
        elif failure == "invalid_event":
            client.stream.items.put({"Type": "container", "Actor": {}})
    finally:
        watch.finish()
    assert not baseline._coverage_valid(watch.coverage)
    assert watch.coverage.reason_codes and client.closed
    if failure in {"truncated", "snapshot_truncated"}:
        assert watch.coverage.state == "truncated"
    report = _complete()
    for row in report.rounds:
        if row.scenario == "flow_aux":
            row.refused_ingress = 17
    report.rounds[0].consumer_coverage = watch.coverage
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive" and "monitoring_incomplete" in decision.reason_codes
    assert "PRIVATE_" not in baseline.report_json(report)


def test_own_ids_incluem_helpers_da_sessao_e_reaper_exato(monkeypatch: Any) -> None:
    client = _EventClient()
    client.own.extend(["3" * 64, "4" * 64])  # OpenObserve e holder de volumes
    client.running = [*client.own, "5" * 64, "6" * 64]
    monkeypatch.setattr(baseline, "from_env", lambda **_kwargs: client)
    monkeypatch.setattr(Reaper, "_container", SimpleNamespace(get_container_id=lambda: "6" * 64))
    harness: Any = SimpleNamespace(
        container=SimpleNamespace(get_container_id=lambda: "1" * 64),
        probe=SimpleNamespace(get_container_id=lambda: "2" * 64),
    )
    row = baseline.RoundResult("mixed", 1)
    watch = baseline._start_consumer_watch(row, harness)
    assert watch is not None
    watch.finish()
    assert watch.coverage.own_container_count == 5
    external = watch.external_consumers()
    assert len(external) == 1
    assert external[0]["identity_sha256"] == hashlib.sha256(("5" * 64).encode()).hexdigest()


def test_monitoracao_do_round_cobre_oferta_e_drenagem(tmp_path: Path, monkeypatch: Any) -> None:
    """Dublês só provam a ligação do monitor ao round; não simulam aceite de capacidade."""
    from tests.openobserve.collector_harness import (
        CollectorSnapshot,
        parse_metric_samples,
        parse_metrics,
    )

    client = _EventClient()
    clock = [20.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(baseline, "from_env", lambda **_kwargs: client)
    monkeypatch.setattr(Reaper, "_container", None)
    closed: list[bool] = []

    class Wrapped:
        def __init__(self) -> None:
            self.attrs = {
                "HostConfig": {"Memory": 268_435_456, "NanoCpus": 250_000_000, "PidsLimit": 64}
            }
            self.image: Any = SimpleNamespace(
                id="sha256:synthetic", attrs={"Os": "linux", "Architecture": "arm64"}
            )

        def reload(self) -> None:
            pass

        def logs(self) -> bytes:
            return b""

    class Harness:
        def __init__(self) -> None:
            self.container: Any = SimpleNamespace(
                get_wrapped_container=Wrapped, get_container_id=lambda: "1" * 64
            )
            self.probe: Any = SimpleNamespace(get_container_id=lambda: "2" * 64)
            self.spans: list[CapturedSpan] = []

        def post(self, spans: list[CapturedSpan]) -> int:
            self.spans.extend(spans)
            return 200

        def received(self) -> list[CapturedSpan]:
            return self.spans

        def set_destination_mode(self, _mode: str) -> None:
            pass

        def snapshot(self) -> CollectorSnapshot:
            text = "\n".join(
                [
                    f"otelcol_receiver_accepted_spans {len(self.spans)}",
                    "otelcol_receiver_refused_spans 0",
                    f"otelcol_exporter_sent_spans {len(self.spans)}",
                    'otelcol_exporter_queue_size{data_type="traces"} 0',
                    'otelcol_exporter_queue_capacity{data_type="traces"} 1000',
                    'otelcol_exporter_in_flight_requests{data_type="traces"} 0',
                    "http_client_request_duration_count 1",
                ]
            )
            return CollectorSnapshot(
                clock[0],
                100,
                268_435_456,
                100,
                100,
                100,
                0,
                0,
                False,
                0,
                parse_metrics(text),
                parse_metric_samples(text),
            )

    @contextmanager
    def runtime(directory: Path, **_kwargs: object) -> Any:
        directory.mkdir()
        (directory / "runtime-resources.json").write_text("{}")
        try:
            yield Harness()
        finally:
            closed.append(True)

    def exercise(
        harness: Any, result: baseline.RoundResult, expected: list[CapturedSpan], _base: object
    ) -> None:
        client.emit("f" * 64, "start")
        result.offer_started_s, result.offer_closed_s = 20, 80
        # O ACK termina depois da janela; ele pertence à drenagem, não à oferta.
        clock[0] = 82
        baseline._send(harness, [synthetic_span()], result, expected)
        result.offered_events, result.offered_duration_s = 1200, 60
        client.emit("f" * 64, "die")

    monkeypatch.setattr(baseline, "collector_runtime", runtime)
    monkeypatch.setattr(baseline, "_execute_scenario", exercise)
    monkeypatch.setattr(baseline, "backend_ids", lambda _h, expected: expected)
    row = baseline.RoundResult("flow_aux", 1)
    baseline._run_round(row, tmp_path / "runtime", base_ns=123_000_000_000)
    assert baseline._round_coverage_valid(row)
    assert row.drain_started_s == 80 and row.drain_s == 2
    assert row.time_to_backend_after_offer_s == 2
    assert row.time_to_backend_after_last_ingress_s == 0
    assert row.external_consumers[0]["observed_states"] == ["die", "start"]
    assert closed == [True] and client.closed


def test_deficit_nao_atribuivel_e_concorrencia_nao_autorizam_t4() -> None:
    report = _complete()
    next(r for r in report.rounds if r.scenario == "flow_aux").refused_ingress = 17
    assert baseline.decide_reduction(report).status == "inconclusive"
    report = _complete()
    report.capacity_isolated = False
    # Ruling do coordenador: 100% saudável sob DB leve permite keep_all, sem extrapolação.
    assert baseline.decide_reduction(report).status == "keep_all"
    for result in report.rounds:
        if result.scenario == "flow_aux":
            result.refused_ingress = 17
    assert "external_contention" in baseline.decide_reduction(report).reason_codes
    report = _complete()
    for result in report.rounds:
        if result.scenario in {"pressure", "destination_503", "ack_lost"}:
            result.refused_ingress += 17
    assert baseline.decide_reduction(report).status == "keep_all"


def test_instrumento_ausente_continua_null_sem_inventar_zero() -> None:
    report = _complete()
    report.rounds[0].snapshots[-1]["send_failed_spans"] = baseline.Observation(
        "not_emitted", None, "known_terminal_semantics", "obs_report_sender.go@v0.162.0"
    )
    payload = json.loads(baseline.report_json(report))
    value = payload["rounds"][0]["snapshots"][-1]["send_failed_spans"]
    assert value["value"] is None and value["state"] == "not_emitted"
    assert payload["decision"]["status"] == "keep_all"
    text = baseline.report_json(report)
    assert "db.statement" not in text and "trace_id" not in text


@pytest.mark.parametrize("field", ["main", "capacity", "queue", "sampling"])
def test_contrato_de_recursos_e_proveniencia_nao_e_inferido(field: str) -> None:
    report = _complete()
    if field == "main":
        report.rounds[0].essential_missing = 1
    elif field == "capacity":
        report.rounds[0].actual_limits["Memory"] *= 2
    elif field == "queue":
        report.rounds[0].snapshots[-1]["queue_trace_size"] = baseline.Observation(
            "observed", 2, "measured", "test_fixture"
        )
    else:
        report.provenance["inclusion_probability"] = 0.5
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_delta_nao_trata_primeira_serie_ausente_como_zero() -> None:
    result = baseline.RoundResult("mixed", 1)
    result.snapshots = [
        {
            "accepted_spans": baseline.Observation("unavailable", None, "missing", "test_fixture"),
            "cpu_ns": baseline.Observation("observed", 10, "measured", "test_fixture"),
        },
        {
            "accepted_spans": baseline.Observation("observed", 30, "measured", "test_fixture"),
            "cpu_ns": baseline.Observation("observed", 12, "measured", "test_fixture"),
        },
    ]
    baseline._deltas(result)
    assert result.metric_deltas["accepted_spans"].value is None
    assert result.metric_deltas["cpu_ns"].value == 2


def test_saida_fora_da_raiz_e_symlink_sao_recusados(tmp_path: Path, monkeypatch: Any) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(baseline, "ROOT", allowed)
    with pytest.raises(ValueError, match="output_outside_root"):
        baseline.run_baseline(rounds=3, output_root=tmp_path / "outside")
    (allowed / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="output_outside_root"):
        baseline.run_baseline(rounds=3, output_root=allowed / "escape" / "outside")
    assert not (tmp_path / "outside").exists()


@pytest.mark.parametrize("failure", [RuntimeError("private detail"), KeyboardInterrupt()])
def test_falha_e_interrupcao_salvam_estado_sem_sobrescrever(
    tmp_path: Path, monkeypatch: Any, failure: BaseException
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(free=100_000_000_000))
    monkeypatch.setattr(baseline, "_preflight", lambda: {"reserve_bytes": 150_000_000_000})
    monkeypatch.setattr(baseline, "_source", lambda: {"manifest_sha256": "a" * 64})
    monkeypatch.setattr(baseline, "_load_gates", lambda: _complete().gates)
    monkeypatch.setattr(baseline, "_external_consumers", lambda: [])
    monkeypatch.setattr(baseline, "_memory_checkpoint", lambda: {})
    cleaned: list[bool] = []

    @contextmanager
    def failed_round(*_args: object, **_kwargs: object) -> Any:
        try:
            raise failure
            yield  # pragma: no cover — conserva o protocolo de contextmanager
        finally:
            cleaned.append(True)

    monkeypatch.setattr(baseline, "collector_runtime", failed_round)
    first = baseline.run_baseline(rounds=3, output_root=tmp_path / "reports")
    before = first.read_bytes()
    second = baseline.run_baseline(rounds=3, output_root=tmp_path / "reports")
    assert first != second and first.read_bytes() == before
    result = json.loads(second.read_text())
    assert result["state"] == ("interrupted" if isinstance(failure, KeyboardInterrupt) else "error")
    assert result["decision"]["status"] == "inconclusive"
    assert "private detail" not in second.read_text()
    assert cleaned == [True, True]


def test_docker_indisponivel_produz_relatorio_e_exit_nao_zero(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(free=100_000_000_000))
    monkeypatch.setattr(baseline, "_preflight", lambda: {"reserve_bytes": 150_000_000_000})
    monkeypatch.setattr(baseline, "_source", lambda: {"manifest_sha256": "a" * 64})
    monkeypatch.setattr(baseline, "_load_gates", lambda: _complete().gates)

    def unavailable() -> list[dict[str, Any]]:
        raise baseline.DockerException("private address/header")

    monkeypatch.setattr(baseline, "_external_consumers", unavailable)
    code = baseline.main(["--output-root", str(tmp_path / "reports"), "--rounds", "3"])
    assert code == 1
    report = next((tmp_path / "reports").glob("**/report.json"))
    result = json.loads(report.read_text())
    assert result["errors"] == ["docker_unavailable"]
    assert "private address" not in report.read_text()


@pytest.mark.parametrize("free_bytes", [100_000_000_000, 162_000_000_000, 162_000_000_001])
def test_cli_preserva_reserva_estrita_140gb_antes_de_docker(
    tmp_path: Path, monkeypatch: Any, free_bytes: int
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(baseline, "_source", lambda: {"manifest_sha256": "a" * 64})
    monkeypatch.setattr(baseline, "_load_gates", lambda: _complete().gates)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(free=free_bytes))
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    called: list[bool] = []

    def docker_stage() -> list[dict[str, Any]]:
        called.append(True)
        raise baseline.DockerException("synthetic failure after preflight")

    monkeypatch.setattr(baseline, "_external_consumers", docker_stage)
    assert baseline.main(["--output-root", str(tmp_path / "reports"), "--rounds", "3"]) == 1
    result = json.loads(next((tmp_path / "reports").glob("**/report.json")).read_text())
    assert result["preflight"]["reserve_bytes"] == free_bytes - 22_000_000_000
    sufficient = free_bytes > 162_000_000_000
    assert bool(called) is sufficient
    assert ("disk_reserve_insufficient" in result["errors"]) is not sufficient
    assert ("docker_unavailable" in result["errors"]) is sufficient


def test_gate_ligado_ao_hash_corrente_e_nao_ao_nome_do_log(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(baseline, "WORK", tmp_path)
    source = tmp_path / "source.py"
    source.write_text("verified source")
    log = tmp_path / "gate.log"
    log.write_text("observed exit zero")
    entry = {
        "T2": {
            "log": "gate.log",
            "exit_code": 0,
            "evidence_sha256": baseline._sha(log),
            "source_hashes": {"source.py": baseline._sha(source)},
        }
    }
    (tmp_path / "t3-gates.json").write_text(json.dumps(entry))
    assert baseline._load_gates()["T2"].status == "passed"
    source.write_text("changed source")
    assert baseline._load_gates()["T2"].status == "failed"


@pytest.mark.parametrize("mode", ["runtime", "interrupt"])
def test_recursos_entregues_ao_cenario_sao_fechados_na_falha(
    tmp_path: Path, monkeypatch: Any, mode: str
) -> None:
    from tests.openobserve.test_collector_harness import _DelayedSnapshots

    closed: list[bool] = []
    modes: list[str] = []

    class Wrapped:
        def __init__(self) -> None:
            self.attrs = {
                "HostConfig": {"Memory": 268_435_456, "NanoCpus": 250_000_000, "PidsLimit": 64}
            }
            self.image: Any = type(
                "Image",
                (),
                {"id": "sha256:synthetic", "attrs": {"Os": "linux", "Architecture": "arm64"}},
            )()

        def reload(self) -> None:
            pass

        def get_wrapped_container(self) -> Any:
            return self

    class Harness(_DelayedSnapshots):
        container: Any = Wrapped()

        def set_destination_mode(self, mode: str) -> None:
            modes.append(mode)

    @contextmanager
    def runtime(directory: Path, **_kwargs: object) -> Any:
        directory.mkdir()
        (directory / "runtime-resources.json").write_text("{}")
        try:
            yield Harness([1])
        finally:
            closed.append(True)

    def fail(*_args: object) -> None:
        if mode == "interrupt":
            raise KeyboardInterrupt
        raise RuntimeError("private data")

    monkeypatch.setattr(baseline, "collector_runtime", runtime)
    monkeypatch.setattr(baseline, "_execute_scenario", fail)
    with pytest.raises(KeyboardInterrupt if mode == "interrupt" else RuntimeError):
        baseline._run_round(baseline.RoundResult("mixed", 1), tmp_path / "runtime")
    assert closed == [True] and modes == ["ok"]


def test_paginacao_backend_reconcilia_ids_e_nao_somente_contagem() -> None:
    spans = [replace(synthetic_span(i), name="attempt") for i in range(1, 1202)]
    expected = {s.key for s in spans}
    queries: list[str] = []

    class API:
        def search(self, sql: str, *_args: object) -> list[dict[str, str]]:
            queries.append(sql)
            return [
                {"trace_id": trace, "span_id": span}
                for trace, span in expected
                if f"'{span}'" in sql
            ]

    harness: Any = type("Harness", (), {"api": API(), "stream": "exclusive"})()
    assert baseline.backend_ids(harness, expected) == expected
    assert len(queries) == 3
    assert all(sql.count(",") < 514 for sql in queries)
