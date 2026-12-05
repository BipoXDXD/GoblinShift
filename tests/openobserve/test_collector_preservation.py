"""Preservação observada pelo Collector real; resposta de ingresso sozinha não aprova."""

import json
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from opentelemetry.util.types import AttributeValue

from openobserve.catalog import alerts
from openobserve.provision import declare_columns
from tests.openobserve.collector_harness import (
    MAX_BODY,
    CapturedSpan,
    CollectorHarness,
    CollectorSnapshot,
    encode_spans,
)
from tests.openobserve.conftest import DOWNLOAD_ROUTE, RUNS_ROUTE, now_us, wait_until
from tests.openobserve.test_collector_harness import synthetic_span

pytestmark = pytest.mark.openobserve


def test_collector_entrega_span_autenticado(collector_sink: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_sink.post([span]) == 200
    assert collector_sink.wait_for_ids({span.key}) == [span]


def test_sem_token_nao_entrega_span(collector_sink: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_sink.post([span], authenticated=False) == 401
    assert collector_sink.received() == []


def test_limites_reais_e_limiter(collector_sink: CollectorHarness, tmp_path: Path) -> None:
    container = collector_sink.container.get_wrapped_container()
    container.reload()
    host = container.attrs["HostConfig"]
    assert (host["Memory"], host["NanoCpus"], host["PidsLimit"]) == (
        268_435_456,
        250_000_000,
        64,
    )
    assert "8888/tcp" not in (host["PortBindings"] or {})
    assert collector_sink.config["processors"]["memory_limiter"] == {
        "check_interval": "1s",
        "limit_mib": 180,
        "spike_limit_mib": 40,
    }
    span = synthetic_span()
    assert collector_sink.post([span]) == 200
    collector_sink.wait_for_ids({span.key})
    snapshot = collector_sink.snapshot()
    assert snapshot.memory_limit_bytes == 268_435_456
    assert snapshot.memory_current_bytes is not None
    assert snapshot.rss_bytes is not None
    assert snapshot.heap_alloc_bytes is not None
    assert snapshot.metric("otelcol_receiver_accepted_spans") is not None
    assert snapshot.metric("otelcol_exporter_sent_spans") is not None
    assert snapshot.oom_killed is False
    assert snapshot.restart_count == 0
    (tmp_path / "observed-limits.json").write_text(
        json.dumps(
            {
                "limits": {key: host[key] for key in ("Memory", "NanoCpus", "PidsLimit")},
                "snapshot": asdict(snapshot),
            },
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )


def test_collector_entrega_ao_openobserve(collector_openobserve: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_openobserve.post([span]) == 200
    assert collector_openobserve.wait_for_ids({span.key}) == [span]
    assert span.key in collector_openobserve.backend_ids()


def _span(
    index: int,
    name: str,
    attributes: Mapping[str, AttributeValue],
    *,
    duration_ms: float = 50,
    trace_id: str | None = None,
    parent: str | None = None,
    links: tuple[tuple[str, str], ...] = (),
    status: str = "OK",
) -> CapturedSpan:
    base = synthetic_span(index)
    return replace(
        base,
        key=(trace_id or base.key[0], base.key[1]),
        parent_span_id=parent,
        name=name,
        end_ns=base.start_ns + int(duration_ms * 1_000_000),
        attributes=attributes,
        links=links,
        status="ERROR" if status == "ERROR" else "OK",
        scope="opentelemetry.instrumentation.sqlalchemy" if name == "SELECT" else base.scope,
    )


def _exact(actual: Sequence[CapturedSpan], expected: Sequence[CapturedSpan]) -> None:
    # Um multiconjunto de corpos completos também confere atributos, links, duração e tipos.
    assert Counter(encode_spans([span]) for span in actual) == Counter(
        encode_spans([span]) for span in expected
    )


def _send(harness: CollectorHarness, spans: Sequence[CapturedSpan]) -> list[CapturedSpan]:
    assert harness.post(spans) == 200
    return harness.wait_for_ids({span.key for span in spans})


def _health(snapshot: CollectorSnapshot) -> dict[str, int | float | bool | None]:
    return {
        "at": snapshot.monotonic_s,
        "cgroup": snapshot.memory_current_bytes,
        "rss": snapshot.rss_bytes,
        "heap": snapshot.heap_alloc_bytes,
        "cpu_ns": snapshot.cpu_usage_ns,
        "throttled_ns": snapshot.throttled_ns,
        "oom": snapshot.oom_killed,
        "restarts": snapshot.restart_count,
        **{
            name: snapshot.metric(f"otelcol_{name}")
            for name in (
                "receiver_accepted_spans",
                "receiver_refused_spans",
                "exporter_sent_spans",
                "exporter_send_failed_spans",
                "exporter_enqueue_failed_spans",
                "exporter_queue_size",
                "exporter_queue_capacity",
                "exporter_in_flight_requests",
            )
        },
        "trace_queue": snapshot.metric("otelcol_exporter_queue_size", data_type="traces"),
        "http_client_requests": snapshot.metric("http_client_request_duration_count"),
    }


def _receipt(path: Path, **values: object) -> None:
    path.write_text(json.dumps(values, indent=2, allow_nan=False), encoding="utf-8")


def _live(snapshot: CollectorSnapshot) -> None:
    assert not snapshot.oom_killed
    assert snapshot.restart_count == 0
    assert snapshot.memory_current_bytes is not None
    assert snapshot.memory_limit_bytes == 268_435_456
    assert snapshot.memory_current_bytes <= snapshot.memory_limit_bytes


def test_todos_produtores_main_preservam_identidade(collector_sink: CollectorHarness) -> None:
    acceptance = _span(10, f"POST {RUNS_ROUTE}", {"main": True, "http.status_code": 202})
    spans = [
        acceptance,
        _span(11, "api.saturation", {"main": True, "api.saturation.rejected": 7}),
        _span(
            12, "attempt", {"main": True, "alert.executor_start_failed": 1}, links=(acceptance.key,)
        ),
        _span(
            13,
            "run.finished",
            {"main": True, "slo.execution.eligible": True, "run.duration_ms": 3000},
        ),
        _span(14, "maintenance.cycle", {"main": True, "maintenance.failed_cycles": 1}),
        _span(
            15,
            "SELECT",
            {"db.system": "postgresql", "db.statement": "SELECT 1"},
            trace_id=acceptance.key[0],
            parent=acceptance.key[1],
        ),
    ]
    _exact(_send(collector_sink, spans), spans)
    assert spans[2].parent_span_id is None
    assert spans[2].links == (acceptance.key,)


def test_download_e_attempt_longos_e_atrasados(
    collector_sink: CollectorHarness,
    tmp_path: Path,
) -> None:
    acceptance = _span(20, f"POST {RUNS_ROUTE}", {"main": True})
    download = _span(
        21, f"GET {DOWNLOAD_ROUTE}", {"main": True, "duration_ms": 6000}, duration_ms=6000
    )
    attempt = _span(
        22,
        "attempt",
        {"main": True, "duration_ms": 6000},
        duration_ms=6000,
        links=(acceptance.key,),
    )
    children = [
        _span(
            23 + i,
            "SELECT",
            {"db.system": "postgresql", "db.statement": "SELECT 1"},
            trace_id=parent.key[0],
            parent=parent.key[1],
        )
        for i, parent in enumerate((download, attempt))
    ]
    _send(collector_sink, [acceptance, *children])
    children_arrived = time.monotonic()
    time.sleep(5.05)
    posted = time.monotonic()
    assert posted - children_arrived > 5
    received = _send(collector_sink, [download, attempt])
    _exact(received, [acceptance, *children, download, attempt])
    for parent in (download, attempt):
        assert parent.end_ns - parent.start_ns == 6_000_000_000
    assert attempt.parent_span_id is None and attempt.links == (acceptance.key,)
    _receipt(
        tmp_path / "late-main.json",
        synthetic_duration_ms=6000,
        arrival_delay_s=posted - children_arrived,
        expected=5,
        received=len(received),
    )


def test_503_retentativa_e_recuperacao(collector_sink: CollectorHarness, tmp_path: Path) -> None:
    warmup = _span(30, "attempt", {"main": True})
    _send(collector_sink, [warmup])
    before = collector_sink.wait_for_sent(1, timeout_s=30)
    sent_baseline = before.metric("otelcol_exporter_sent_spans")
    assert sent_baseline is not None and sent_baseline == 1
    baseline_attempts = len(collector_sink.sink.attempts())
    spans = [_span(31, "attempt", {"main": True}), _span(32, "SELECT", {"db.system": "postgresql"})]
    collector_sink.set_destination_mode("unavailable")
    try:
        assert collector_sink.post(spans) == 200
        collector_sink.wait_for_attempts(baseline_attempts + 2)
        during = collector_sink.snapshot()
        received_during = collector_sink.received()
        attempts = collector_sink.sink.attempts()[baseline_attempts:]
    finally:
        collector_sink.set_destination_mode("ok")
    # Em 0.162.0, ObsReport envolve RetrySender: send_failed só é acrescentado ao
    # terminar uma operação com erro. Tentativas transitórias ficam observáveis
    # no sink e no cliente HTTP, sem transformar o instrumento ausente em zero.
    assert {span.key for span in received_during} == {warmup.key}
    sent_during = during.metric("otelcol_exporter_sent_spans")
    assert sent_during is not None
    assert sent_during == sent_baseline
    assert during.metric("otelcol_exporter_queue_size") is not None
    in_flight = during.metric("otelcol_exporter_in_flight_requests", data_type="traces")
    assert in_flight is not None and in_flight >= 1
    requests_before = before.metric("http_client_request_duration_count")
    requests_during = during.metric("http_client_request_duration_count")
    assert requests_before is not None and requests_during is not None
    assert requests_during >= requests_before + 2
    assert all(attempt.status_code == 503 for attempt in attempts)
    assert all(attempt.completed_monotonic_s is not None for attempt in attempts)
    actual = collector_sink.wait_for_ids({span.key for span in spans})
    _exact(actual, [warmup, *spans])
    after = collector_sink.wait_for_sent(3, timeout_s=30)
    assert after.metric("otelcol_exporter_sent_spans") == 3
    _live(after)
    _receipt(
        tmp_path / "503-recovery.json",
        before=_health(before),
        during=_health(during),
        after=_health(after),
        completed_503_attempts=len(attempts),
        delivery_delay_s=after.monotonic_s - before.monotonic_s,
    )


def test_ack_perdido_nao_e_confundido_com_perda(
    collector_sink: CollectorHarness,
    tmp_path: Path,
) -> None:
    spans = [_span(40, "attempt", {"main": True}), _span(41, "SELECT", {"db.system": "postgresql"})]
    collector_sink.set_destination_mode("ack_lost")
    assert collector_sink.post(spans) == 200
    collector_sink.wait_for_attempts(1)
    assert {span.key for span in collector_sink.received()} == {span.key for span in spans}
    collector_sink.set_destination_mode("ok")
    collector_sink.wait_for_attempts(2)
    wait_until(
        lambda: (
            True
            if all(
                Counter(span.key for span in collector_sink.received())[s.key] >= 2 for s in spans
            )
            else None
        ),
        "retransmissão após perda de ACK",
    )
    counts = Counter(span.key for span in collector_sink.received())
    assert set(counts) == {span.key for span in spans}
    expected_by_key = {span.key: encode_spans([span]) for span in spans}
    assert all(
        encode_spans([span]) == expected_by_key[span.key] for span in collector_sink.received()
    )
    _receipt(
        tmp_path / "ack-lost.json",
        unique_received=len(counts),
        transport_duplicates=sum(counts.values()) - len(counts),
        exactly_once=False,
    )


def test_pressao_auxiliar_e_recuperacao(collector_sink: CollectorHarness, tmp_path: Path) -> None:
    warmup = _span(50, "attempt", {"main": True})
    _send(collector_sink, [warmup])
    started = time.monotonic()
    deadline = started + 90
    accepted: list[CapturedSpan] = [warmup]
    refused: list[CapturedSpan] = []
    snapshots = [collector_sink.snapshot()]
    collector_sink.set_destination_mode("blocked")
    status = 200
    batch_index = 0
    try:
        while time.monotonic() < deadline - 30:
            offset = 100_000 + batch_index * 3000
            spans = [
                _span(offset, "attempt", {"main": True}),
                *[
                    _span(
                        offset + i + 1,
                        "SELECT",
                        {
                            "db.system": "postgresql",
                            "db.operation": "SELECT",
                            "db.statement": "SELECT 1 " + "x" * 2048,
                        },
                    )
                    for i in range(2048)
                ],
            ]
            assert len(encode_spans(spans)) < MAX_BODY
            status = collector_sink.post(spans)
            snapshot = collector_sink.snapshot()
            snapshots.append(snapshot)
            _live(snapshot)
            if status in {429, 503}:
                refused = spans
                break
            assert status == 200
            accepted.extend(spans)
            refused_counter = snapshot.metric("otelcol_receiver_refused_spans")
            assert refused_counter == 0, "recusa não reconciliada ao status do envio"
            batch_index += 1
        assert refused, "cenário terminou sem backpressure observável"
        assert status in {429, 503}
        observed_refusals = snapshots[-1].metric("otelcol_receiver_refused_spans")
        assert observed_refusals is not None and observed_refusals >= len(refused)
    finally:
        collector_sink.set_destination_mode("ok")
    # Só o lote explicitamente recusado volta ao ingresso; os já aceitos ficam na fila.
    while time.monotonic() < deadline:
        status = collector_sink.post(refused)
        if status == 200:
            break
        assert status in {429, 503}
        time.sleep(0.5)
    assert status == 200
    expected = [*accepted, *refused]
    actual = collector_sink.wait_for_ids(
        {s.key for s in expected}, timeout_s=max(0.1, deadline - time.monotonic())
    )
    after = collector_sink.snapshot()
    snapshots.append(after)
    _live(after)
    counts = Counter(span.key for span in actual)
    essential = {s.key for s in expected if s.attributes.get("main") is True}
    assert essential.issubset(counts)
    essential_bodies = {s.key: encode_spans([s]) for s in expected if s.key in essential}
    assert all(
        encode_spans([span]) == essential_bodies[span.key]
        for span in actual
        if span.key in essential
    )
    assert {s.key for s in expected} == set(counts), "perda sem sampler não é amostragem"
    assert after.metric("otelcol_exporter_queue_size") == 0
    assert time.monotonic() - started < 90
    _receipt(
        tmp_path / "pressure-recovery.json",
        accepted=len(accepted),
        explicitly_refused=len(refused),
        received_unique=len(counts),
        essential_expected=len(essential),
        essential_received=len(essential & counts.keys()),
        duplicates=sum(counts.values()) - len(counts),
        deliberate_sampling=0,
        duration_s=time.monotonic() - started,
        snapshots=[_health(s) for s in snapshots],
    )


def test_saude_pipeline_distingue_recusa_de_amostragem(
    collector_sink: CollectorHarness,
    tmp_path: Path,
) -> None:
    spans = [_span(60, "attempt", {"main": True}), _span(61, "SELECT", {"db.system": "postgresql"})]
    collector_sink.set_destination_mode("unavailable")
    try:
        assert collector_sink.post(spans) == 200
        collector_sink.wait_for_attempts(1)
        during = collector_sink.snapshot()
        received_during = collector_sink.received()
        attempts = collector_sink.sink.attempts()
    finally:
        collector_sink.set_destination_mode("ok")
    assert during.metric("otelcol_receiver_accepted_spans") == len(spans)
    assert attempts and attempts[0].status_code == 503
    assert attempts[0].completed_monotonic_s is not None
    in_flight = during.metric("otelcol_exporter_in_flight_requests", data_type="traces")
    assert in_flight is not None and in_flight >= 1
    requests = during.metric("http_client_request_duration_count")
    assert requests is not None and requests >= 1
    assert received_during == []
    assert all("sampl" not in key for key in collector_sink.config["processors"])
    assert during.metric("metric_not_emitted") is None
    _exact(collector_sink.wait_for_ids({s.key for s in spans}), spans)
    _receipt(
        tmp_path / "pipeline-health.json",
        pending_during_failure=len(spans),
        deliberately_sampled=0,
        unaccounted_after_recovery=0,
        during=_health(during),
        after=_health(collector_sink.snapshot()),
        absent_metric=None,
    )


def _sli_spans(case: str) -> list[CapturedSpan]:
    attributes: list[dict[str, AttributeValue]] = []
    if case == "aceitacao":
        attributes = [
            {
                "http.status_code": code,
                "duration_ms": duration,
                **({"error.code": error} if error else {}),
            }
            for code, duration, error in (
                (202, 120, None),
                (202, 499.9, None),
                (202, 500, None),
                (202, 1500, None),
                (500, 50, "INTERNAL_ERROR"),
                (503, 50, "SERVICE_UNAVAILABLE"),
                (503, 50, "QUEUE_FULL"),
                (429, 50, "RATE_LIMITED"),
                (429, 50, "QUOTA_EXCEEDED"),
                (409, 50, "ACTIVE_RUN_LIMIT"),
                (422, 50, "VALIDATION_FAILED"),
                (401, 50, "AUTHENTICATION_REQUIRED"),
                (200, 50, None),
            )
        ]
        for row in attributes:
            row.update({"main": True, "http.method": "POST", "http.route": RUNS_ROUTE})
        attributes.extend(
            [
                {
                    "main": True,
                    "http.method": "GET",
                    "http.route": RUNS_ROUTE,
                    "http.status_code": 500,
                },
                {
                    "main": False,
                    "http.method": "POST",
                    "http.route": RUNS_ROUTE,
                    "http.status_code": 202,
                },
                {"db.system": "postgresql"},
            ]
        )
    elif case == "download":
        attributes = [
            {
                "main": True,
                "http.method": "GET",
                "http.route": DOWNLOAD_ROUTE,
                "http.status_code": status,
                "http.response.first_byte_ms": first,
                "http.response.completed": completed,
            }
            for status, first, completed in (
                (200, 10, True),
                (200, 999.9, True),
                (206, 10, True),
                (200, 1000, True),
                (200, 20, False),
                (500, 20, False),
                (404, 20, True),
                (410, 20, True),
                (429, 20, True),
            )
        ]
        attributes.append(
            {
                "main": True,
                "http.method": "GET",
                "http.route": "/api/v1/artifacts/{artifact_id}",
                "http.status_code": 500,
            }
        )
    else:
        rows = (
            [
                (1000, None, True, True),
                (1000, "INFRA_POISON", True, True),
                (1000, "INPUT_TAMPERED", True, True),
                (None, "INPUT_TAMPERED", True, True),
                (300001, "INPUT_TAMPERED", True, True),
            ]
            if case == "adulterada"
            else [
                (1000, None, True, True),
                (300000, None, True, True),
                (2000, "NO_VALID_OUTPUTS", True, True),
                (300001, None, True, True),
                (1000, "EXECUTOR_UNAVAILABLE", True, True),
                (1000, "INFRA_POISON", True, True),
                (1000, "DEADLINE_EXCEEDED", True, True),
                (None, "QUEUE_EXPIRED", True, True),
                (1000, "CANCELED", False, True),
                (1000, None, False, True),
                (1000, None, True, False),
            ]
        )
        attributes = [
            {
                "main": main,
                "slo.execution.eligible": eligible,
                "run.state": "failed" if error else "succeeded",
                **({"run.duration_ms": duration} if duration is not None else {}),
                **({"error.code": error} if error else {}),
            }
            for duration, error, eligible, main in rows
        ]
    name = "run.finished" if case in {"execucao", "adulterada"} else "HTTP request"
    return [_span(1000 + i, name, row) for i, row in enumerate(attributes)]


@pytest.mark.parametrize(
    ("case", "slo", "expected"),
    [
        ("aceitacao", "aceitacao", (6, 2)),
        ("download", "download", (6, 3)),
        ("execucao", "execucao", (8, 3)),
        ("adulterada", "execucao", (2, 1)),
    ],
)
def test_slos_iguais_apos_collector(
    collector_openobserve: CollectorHarness,
    case: str,
    slo: str,
    expected: tuple[int, int],
) -> None:
    spans = _sli_spans(case)
    _exact(_send(collector_openobserve, spans), spans)
    assert collector_openobserve.api is not None
    declare_columns(collector_openobserve.api, collector_openobserve.stream)
    assert collector_openobserve.query_sli(slo) == expected


@pytest.mark.parametrize(
    ("cause", "name", "attribute", "count", "fires"),
    [
        (cause, name, attribute, count, count >= 3)
        for cause, name, attribute in (
            ("causa-executor-nao-iniciou", "attempt", "alert.executor_start_failed"),
            ("causa-ciclos-falhando", "maintenance.cycle", "maintenance.failed_cycles"),
        )
        for count in (2, 3)
    ],
)
def test_causas_preservam_seletores_pelo_collector(
    collector_openobserve: CollectorHarness,
    cause: str,
    name: str,
    attribute: str,
    count: int,
    fires: bool,
) -> None:
    spans = [_span(2000 + i, name, {"main": True, attribute: 1}) for i in range(count)]
    spans += [
        _span(2100, name, {"main": True, attribute: 0}),
        _span(2101, name, {"main": False, attribute: 1}),
    ]
    _send(collector_openobserve, spans)
    assert collector_openobserve.api is not None
    declare_columns(collector_openobserve.api, collector_openobserve.stream)
    alert = next(
        a
        for a in alerts(stream=collector_openobserve.stream, prefix="t-")
        if a.name == f"t-{cause}"
    )
    rows = collector_openobserve.api.search(
        alert.sql,
        alert.stream_type,
        now_us() - alert.period_minutes * 60 * 1_000_000,
        now_us() + 60 * 1_000_000,
    )
    assert bool(rows) is fires
    if fires:
        assert int(rows[0]["attempts" if name == "attempt" else "cycles"]) == count
