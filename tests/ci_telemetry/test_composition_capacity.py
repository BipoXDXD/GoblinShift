"""Additional, paired synthetic capacity assay; does not replace the ten T3 scenarios.

Light contract tests run without Docker. Three ``openobserve`` pairs use real SDK,
CI leaf, authenticated Collector and OpenObserve, with separate offer/drain windows.
"""

import gc
import hashlib
import http.client
import json
import os
import re
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from docker.client import from_env  # type: ignore[import-not-found]
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans as sdk_encode
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.util.types import AttributeValue
from testcontainers.core.container import DockerContainer
from testcontainers.core.exceptions import ContainerStartException

from goblinshift.entrypoints.api.telemetry_client import (
    ClientTelemetryBatch,
    emit_client_observations,
)
from goblinshift.platform.telemetry import API_SPAN_QUEUE
from openobserve.catalog import slo_named
from openobserve.provision import declare_columns
from tests.ci_telemetry.composition_capacity import (
    ACCOUNTS,
    CI_BATCHES,
    CI_EVENTS,
    CI_WINDOW_S,
    DIAGNOSTIC_MAX_BYTES,
    DIAGNOSTIC_PREFIX,
    MAIN_BATCHES,
    WINDOW_S,
    Offer,
    cadence_problems,
    ci_events,
    composition_diagnostic_line,
    emit_composition_diagnostic,
    write_json,
)
from tests.openobserve.collector_baseline import (
    ConsumerCoverage,
    ConsumerWatch,
    backend_ids,
    flow_batch,
)
from tests.openobserve.collector_harness import (
    MAX_BODY,
    CapturedSpan,
    CollectorHarness,
    CollectorSnapshot,
    SpanKey,
    collector_runtime,
    decode_spans,
    encode_spans,
)
from tests.openobserve.conftest import (
    DOWNLOAD_ROUTE,
    OTLP_TOKEN,
    RUNS_ROUTE,
    now_us,
    wait_until,
)

ROOT = Path(__file__).resolve().parents[2]
SLI_CASES = {
    "aceitacao": ("aceitacao", (6, 2)),
    "download": ("download", (6, 3)),
    "execucao": ("execucao", (8, 3)),
    "adulterada": ("execucao", (2, 1)),
}
MAX_PREPARED_TRACE_BYTES = 8 * 1024 * 1024
MAX_PREPARED_CLIENT_JSON_BYTES = 1024 * 1024
COMPARISON_FIELDS = ("status", "server_corpus_sha256", "slis", "global_slis")


def client_batch(index: int) -> ClientTelemetryBatch:
    batch = ClientTelemetryBatch.model_validate(
        {
            "version": 1,
            "events": [
                {
                    "stage": stage,
                    "outcome": "success",
                    "duration_ms": 100 + index % 20,
                    "observation": "complete",
                    "request_id": str(UUID(int=index + 1)),
                }
                for stage in ("upload", "processing", "result")
            ],
        }
    )
    assert len(batch.model_dump_json().encode()) <= 4096
    return batch


def synthetic_span(
    index: int,
    name: str,
    attrs: Mapping[str, AttributeValue],
    base_ns: int,
    *,
    trace_id: str | None = None,
    parent: str | None = None,
    links: tuple[SpanKey, ...] = (),
) -> CapturedSpan:
    return CapturedSpan(
        (trace_id or f"{index:032x}", f"{index:016x}"),
        parent,
        name,
        base_ns,
        base_ns + 6_000_000_000,
        "OK",
        "goblinshift.composition.synthetic",
        attrs,
        {"service.name": "goblinshift-api", "deployment.environment": "test"},
        links,
    )


def sli_fixture(case: str, base_ns: int) -> list[CapturedSpan]:
    """Same four semantic cases/counts as T2, separated by trace for proprietary SQL."""
    attrs: list[dict[str, AttributeValue]]
    if case == "aceitacao":
        attrs = [
            {
                "main": True,
                "http.method": "POST",
                "http.route": RUNS_ROUTE,
                "http.status_code": status,
                "duration_ms": duration,
                **({"error.code": error} if error else {}),
            }
            for status, duration, error in (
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
    elif case == "download":
        attrs = [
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
        attrs = [
            {
                "main": main,
                "slo.execution.eligible": eligible,
                "run.state": "failed" if error else "succeeded",
                **({"run.duration_ms": duration} if duration is not None else {}),
                **({"error.code": error} if error else {}),
            }
            for duration, error, eligible, main in rows
        ]
    offset = 90_000_000 + list(SLI_CASES).index(case) * 100
    name = "run.finished" if case in {"execucao", "adulterada"} else "HTTP request"
    return [
        synthetic_span(offset + index, name, row, base_ns, trace_id=f"{offset:032x}")
        for index, row in enumerate(attrs)
    ]


def server_batch(index: int, base_ns: int) -> list[CapturedSpan]:
    spans = flow_batch(index, auxiliary=16, base_ns=base_ns)
    if index == 0:
        acceptance = spans[0]
        late = [
            synthetic_span(80_000_001, "attempt", {"main": True}, base_ns, links=(acceptance.key,)),
            synthetic_span(80_000_002, f"GET {DOWNLOAD_ROUTE}", {"main": True}, base_ns),
        ]
        spans.extend(
            synthetic_span(
                80_000_010 + i,
                "SELECT",
                {"db.system": "postgresql"},
                base_ns,
                trace_id=parent.key[0],
                parent=parent.key[1],
            )
            for i, parent in enumerate(late)
        )
        for case in SLI_CASES:
            spans.extend(sli_fixture(case, base_ns))
        spans.extend(
            [
                synthetic_span(80_000_003, "api.saturation", {"main": True}, base_ns),
                synthetic_span(80_000_004, "run.finished", {"main": True}, base_ns),
                synthetic_span(80_000_005, "maintenance.cycle", {"main": True}, base_ns),
            ]
        )
    if index == 110:  # 5.5 s after auxiliary children; duration is separately 6 s.
        acceptance = flow_batch(0, auxiliary=0, base_ns=base_ns)[0]
        spans.extend(
            [
                synthetic_span(
                    80_000_001, "attempt", {"main": True}, base_ns, links=(acceptance.key,)
                ),
                synthetic_span(80_000_002, f"GET {DOWNLOAD_ROUTE}", {"main": True}, base_ns),
            ]
        )
    return spans


@dataclass(frozen=True)
class PreparedClient:
    batch: ClientTelemetryBatch
    user_hash: str
    body_bytes: int


@dataclass(frozen=True)
class PreparedWorkload:
    batches: tuple[tuple[CapturedSpan, ...], ...]
    bodies: tuple[bytes, ...]
    clients: tuple[PreparedClient, ...]
    trace_bytes: int
    client_json_bytes: int


def prepare_workload(base_ns: int, *, composed: bool) -> PreparedWorkload:
    """Bounded fixture work before the barrier; no span emission or export."""
    batches = tuple(tuple(server_batch(index, base_ns)) for index in range(MAIN_BATCHES))
    bodies: list[bytes] = []
    total = 0
    for batch in batches:
        body = encode_spans(batch)
        total += len(body)
        if len(body) > MAX_BODY or total > MAX_PREPARED_TRACE_BYTES:
            raise ValueError("prepared_trace_buffer_limit")
        bodies.append(body)
    clients: list[PreparedClient] = []
    json_total = 0
    hashes = (
        tuple(
            hashlib.sha256(f"synthetic-account-{index}".encode()).hexdigest()
            for index in range(ACCOUNTS)
        )
        if composed
        else ()
    )
    if composed:
        for index in range(MAIN_BATCHES):
            client_dto = client_batch(index)
            size = len(client_dto.model_dump_json().encode())
            json_total += size
            if json_total > MAX_PREPARED_CLIENT_JSON_BYTES:
                raise ValueError("prepared_client_buffer_limit")
            clients.append(PreparedClient(client_dto, hashes[index % ACCOUNTS], size))
    return PreparedWorkload(batches, tuple(bodies), tuple(clients), total, json_total)


def emit_prepared_client(
    tracer: trace.Tracer, client: PreparedClient, parent: CapturedSpan
) -> None:
    context = trace.SpanContext(
        int(parent.key[0], 16),
        int(parent.key[1], 16),
        False,
        trace.TraceFlags(trace.TraceFlags.SAMPLED),
    )
    with trace.use_span(trace.NonRecordingSpan(context)):
        emit_client_observations(tracer, client.batch, user_hash=client.user_hash)


class ObservedExporter(SpanExporter):
    """Observe SDK export results while delegating actual serialization/HTTP/retry."""

    def __init__(self, address: tuple[str, int]) -> None:
        self.delegate = OTLPSpanExporter(
            endpoint=f"http://{address[0]}:{address[1]}/v1/traces",
            headers={"Authorization": f"Bearer {OTLP_TOKEN}"},
            timeout=5,
        )
        self.results: list[dict[str, Any]] = []
        self._measurements: list[tuple[dict[str, Any], tuple[ReadableSpan, ...]]] = []
        self._observed_spans = 0
        self._observed_batches = 0
        self._measurement_lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        with self._measurement_lock:
            if (
                self._observed_spans + len(spans) > MAIN_BATCHES * 3
                or self._observed_batches >= MAIN_BATCHES * 3
            ):
                raise ValueError("sdk_observer_buffer_limit")
            self._observed_spans += len(spans)
            self._observed_batches += 1
        started = time.monotonic()
        result = self.delegate.export(spans)
        record: dict[str, Any] = {
            "started_monotonic_s": started,
            "finished_monotonic_s": time.monotonic(),
            "count": len(spans),
            "body_bytes": None,
            "result": result.name,
        }
        with self._measurement_lock:
            self.results.append(record)
            # ReadableSpan objects are already held by InMemorySpanExporter; retain references only.
            self._measurements.append((record, tuple(spans)))
        return result

    def finish_measurements(self) -> None:
        """Only the diagnostic second encoding is deferred until after offering/flush."""
        with self._measurement_lock:
            pending, self._measurements = self._measurements, []
        while pending:
            record, spans = pending.pop()
            record["body_bytes"] = len(sdk_encode(spans).SerializeToString())

    def shutdown(self) -> None:
        with self._measurement_lock:
            self._measurements.clear()
        self.delegate.shutdown()  # type: ignore[no-untyped-call]  # SDK method lacks annotation.


@contextmanager
def observe_logs(harness: CollectorHarness) -> Iterator[list[dict[str, Any]]]:
    """Observe real Collector egress; original forward/backend remain in the path."""
    original = harness.sink.forward
    records: list[dict[str, Any]] = []

    def forward(path: str, body: bytes) -> tuple[int, bytes]:
        response = original(path, body)
        if path.endswith("/v1/logs"):
            request = ExportLogsServiceRequest.FromString(body)
            for resource_logs in request.resource_logs:
                for scope in resource_logs.scope_logs:
                    for record in scope.log_records:
                        attributes = {
                            attr.key: getattr(attr.value, attr.value.WhichOneof("value"))
                            for attr in record.attributes
                        }
                        records.append(
                            {
                                "event_id": attributes.get("event_id"),
                                "attributes": attributes,
                                "status": response[0],
                                "monotonic_s": time.monotonic(),
                            }
                        )
        return response

    with patch.object(harness.sink, "forward", forward):
        yield records


def pipeline_snapshot(snapshot: CollectorSnapshot) -> dict[str, Any]:
    result = asdict(snapshot)
    result["signals"] = {
        signal: {
            "queue_size": snapshot.metric("otelcol_exporter_queue_size", data_type=signal),
            "queue_capacity": snapshot.metric("otelcol_exporter_queue_capacity", data_type=signal),
            "in_flight": snapshot.metric("otelcol_exporter_in_flight_requests", data_type=signal),
            **{
                name: snapshot.metric(f"otelcol_{instrument}_{suffix}")
                for name, instrument in (
                    ("accepted", "receiver_accepted"),
                    ("refused", "receiver_refused"),
                    ("sent", "exporter_sent"),
                    ("send_failed", "exporter_send_failed"),
                    ("enqueue_failed", "exporter_enqueue_failed"),
                )
            },
        }
        for signal, suffix in (("traces", "spans"), ("logs", "log_records"))
    }
    return result


class WireConnection(http.client.HTTPConnection):
    """Measure actual socket writes after connect, independently of response/ACK wait."""

    def __init__(self, address: tuple[str, int], start: float, deadline: float) -> None:
        super().__init__(*address, timeout=10)
        self.start, self.deadline = start, deadline
        self.http_started_s: float | None = None
        self.body_written_s: float | None = None

    def send(self, data: Any) -> None:
        if self.sock is None:
            self.connect()
        now = time.monotonic()
        if self.http_started_s is None:
            if now >= self.deadline:
                raise TimeoutError("offer_window_closed")
            self.http_started_s = now - self.start
        super().send(data)
        self.body_written_s = time.monotonic() - self.start


def send_server_request(
    address: tuple[str, int],
    body: bytes,
    *,
    count: int,
    index: int,
    scheduled_s: float,
    submitted_s: float,
    start: float,
    window_s: float,
) -> tuple[Offer, dict[str, Any]]:
    admitted_s = time.monotonic() - start
    connection = WireConnection(address, start, start + window_s)
    record: dict[str, Any] = {
        "index": index,
        "scheduled_s": scheduled_s,
        "submitted_s": submitted_s,
        "admitted_s": admitted_s,
        "ack_s": None,
        "error_type": None,
    }
    accepted = False
    try:
        connection.request(
            "POST",
            "/v1/traces",
            body,
            {
                "Content-Type": "application/x-protobuf",
                "Authorization": f"Bearer {OTLP_TOKEN}",
            },
        )
        response = connection.getresponse()
        payload = response.read()
        record["ack_s"] = time.monotonic() - start
        accepted = response.status == 200
        if accepted and payload:
            ack = ExportTraceServiceResponse.FromString(payload)
            accepted = ack.partial_success.rejected_spans == 0
    except Exception as error:
        record["error_type"] = type(error).__name__
    finally:
        connection.close()
    record["http_started_s"] = connection.http_started_s
    record["body_written_s"] = connection.body_written_s
    # Offer timestamps end at actual socket write, not at response/ACK completion.
    began = connection.http_started_s if connection.http_started_s is not None else admitted_s
    written = connection.body_written_s if connection.body_written_s is not None else began
    return Offer(index, scheduled_s, began, written, count, len(body), accepted), record


def query_rows(harness: CollectorHarness, sql: str, signal: str) -> list[dict[str, Any]]:
    assert harness.api is not None
    return harness.api.search(sql, signal, now_us() - 6 * 3600_000_000, now_us() + 60_000_000)


def backend_counts(harness: CollectorHarness, ids: Sequence[str], *, logs: bool) -> dict[str, int]:
    key = "event_id" if logs else "span_id"
    assert re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", harness.stream)
    pattern = r"[0-9]+:[0-9]+:[0-9]+:(?:workflow|[0-9]+)" if logs else r"[0-9a-f]{16}"
    assert all(re.fullmatch(pattern, identity) for identity in ids)
    counts: dict[str, int] = {}
    for offset in range(0, len(ids), 256):
        group = ",".join(f"'{identity}'" for identity in ids[offset : offset + 256])
        rows = query_rows(
            harness,
            f'SELECT {key}, COUNT(*) AS copies FROM "{harness.stream}" '  # noqa: S608 - validated IDs.
            f"WHERE {key} IN ({group}) GROUP BY {key}",
            "logs" if logs else "traces",
        )
        counts.update({str(row[key]): int(row["copies"]) for row in rows})
    return counts


def snapshot_problems(samples: Sequence[dict[str, Any]], *, composed: bool) -> list[str]:
    if not samples:
        return ["missing_collector_samples"]
    problems = []
    for sample in samples:
        if sample["oom_killed"] or sample["restart_count"]:
            problems.append("collector_oom_or_restart")
        for name in (
            "memory_current_bytes",
            "rss_bytes",
            "heap_alloc_bytes",
            "cpu_usage_ns",
            "throttled_ns",
            "throttled_periods",
        ):
            if sample[name] is None:
                problems.append("missing_" + name)
        if sample["memory_limit_bytes"] != 256 * 1024 * 1024:
            problems.append("collector_memory_limit")
    for signal in ("traces", "logs") if composed else ("traces",):
        final = samples[-1]["signals"][signal]
        for name in ("accepted", "refused", "sent", "queue_size", "queue_capacity", "in_flight"):
            if final[name] is None:
                problems.append(f"missing_{signal}_{name}")
        if final["queue_size"] != 0 or final["in_flight"] != 0:
            problems.append(f"undrained_{signal}")
        if final["refused"] not in (None, 0):
            problems.append(f"refused_{signal}")
        # Absent terminal instruments remain None; never reported as observed zero.
        for name in ("send_failed", "enqueue_failed"):
            if final[name] is not None and final[name] > 0:
                problems.append(f"failed_{signal}_{name}")
    return sorted(set(problems))


def ci_process(directory: Path, harness: CollectorHarness, image: str) -> DockerContainer:
    work = directory / "ci"
    work.mkdir(mode=0o777)
    work.chmod(0o777)  # Test-owned exchange; state itself is created UID10001/mode0700.
    token = work / "otlp-token"
    token.write_text(OTLP_TOKEN)
    token.chmod(0o444)
    service = json.loads((ROOT / "deploy/coolify/app.json").read_text())["services"]["ci-telemetry"]
    assert service["environment"] == {"MALLOC_MMAP_THRESHOLD_": "131072"}
    return (
        DockerContainer(image)
        .with_command(
            ["python", "-B", "/probe/composition_capacity.py", "/work", str(harness.address[1])]
        )
        .with_volume_mapping(str(work), "/work", "rw")
        .with_volume_mapping(
            str(Path(__file__).with_name("composition_capacity.py")),
            "/probe/composition_capacity.py",
            "ro",
        )
        .with_env("MALLOC_MMAP_THRESHOLD_", "131072")
        .with_tmpfs_mount("/tmp", "size=16m,mode=1777")  # noqa: S108 - bounded container tmpfs.
        .with_kwargs(
            user="10001:10001",
            mem_limit="64m",
            nano_cpus=100_000_000,
            pids_limit=32,
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            extra_hosts={"host.docker.internal": "host-gateway"},
        )
    )


@contextmanager
def cohort_receipt(path: Path, receipt: dict[str, Any]) -> Iterator[None]:
    receipt["status"] = "inconclusive"
    failure: BaseException | None = None
    try:
        yield
    except BaseException as error:
        failure = error
        receipt["status"] = "inconclusive"
        receipt["failure_type"] = type(error).__name__
        raise
    else:
        receipt["status"] = "passed_synthetic_envelope"
    finally:
        try:
            try:
                write_json(path, receipt)
            except BaseException as error:
                receipt["status"] = "inconclusive"
                if failure is None:
                    receipt["failure_type"] = type(error).__name__
                    raise
                failure.add_note("receipt_write_failed:" + type(error).__name__)
        finally:
            emit_composition_diagnostic(receipt)


def cleanup_steps(
    actions: Sequence[Callable[[], object]],
    receipt: dict[str, Any],
    primary_failure: BaseException | None,
) -> None:
    failures = []
    for action in actions:
        try:
            action()
        except BaseException as error:
            failures.append(error)
    if failures:
        receipt.setdefault("cleanup_failure_types", []).extend(
            type(error).__name__ for error in failures
        )
        if primary_failure is None:
            raise failures[0]


def identity_diagnostics(
    expected: Sequence[str] | None, captured: Sequence[str] | None
) -> dict[str, Any]:
    intended = set(expected) if expected is not None else None
    copies = Counter(captured) if captured is not None else None
    actual = set(copies) if copies is not None else None
    missing = sorted(intended - actual) if intended is not None and actual is not None else None
    extra = sorted(actual - intended) if intended is not None and actual is not None else None
    return {
        "expected": len(intended) if intended is not None else None,
        "captured_unique": len(actual) if actual is not None else None,
        "missing": len(missing) if missing is not None else None,
        "extra": len(extra) if extra is not None else None,
        "duplicate_copies": sum(value - 1 for value in copies.values())
        if copies is not None
        else None,
        "missing_sample": missing,
        "extra_sample": extra,
        "duplicate_sample": sorted(key for key, value in copies.items() if value > 1)
        if copies is not None
        else None,
    }


def collect_diagnostic_evidence(
    receipt: dict[str, Any],
    server: Sequence[CapturedSpan],
    memory: InMemorySpanExporter,
    harness: CollectorHarness | None,
    captured_logs: Sequence[dict[str, Any]] | None,
    directory: Path,
) -> None:
    """Read in-memory evidence even after a timeout; make no new backend/network request."""
    client = decode_spans(sdk_encode(memory.get_finished_spans()).SerializeToString())
    expected = [":".join(span.key) for span in [*server, *client]]
    captured = [":".join(span.key) for span in harness.received()] if harness is not None else None
    ci_path = directory / "ci/ci-receipt.json"
    if receipt.get("composed") is True and ci_path.exists():
        receipt["ci"] = json.loads(ci_path.read_text())
    ci_receipt = receipt.get("ci") or {}
    expected_logs = ci_receipt.get("expected_ids") if receipt.get("composed") is True else []
    captured_ids = (
        [str(row["event_id"]) for row in captured_logs if row["status"] == 200]
        if captured_logs is not None
        else None
    )
    evidence = {
        "traces": identity_diagnostics(expected, captured),
        "logs": identity_diagnostics(expected_logs, captured_ids),
    }
    reconciliation = receipt.get("reconciliation") or {}
    for signal, ids_key, count_key in (
        ("traces", "diagnostic_backend_trace_ids", "backend_trace_copies"),
        ("logs", "diagnostic_backend_log_ids", "backend_log_copies"),
    ):
        known_ids = receipt.get(ids_key)
        counts = reconciliation.get(count_key)
        intended: set[str] | None
        if signal == "traces":
            intended = set(expected)
        elif expected_logs is not None:
            intended = set(expected_logs)
        else:
            intended = None
        evidence[signal]["backend_unique"] = len(set(known_ids)) if known_ids is not None else None
        evidence[signal]["missing_backend"] = (
            len(intended - set(known_ids))
            if intended is not None and known_ids is not None
            else None
        )
        evidence[signal]["backend_duplicate_copies"] = (
            sum(value - 1 for value in counts.values()) if counts is not None else None
        )
    receipt["diagnostic_reconciliation"] = evidence
    http = receipt.get("server_http") or []
    receipt["diagnostic_http_timing"] = {}
    for name, left, right in (
        ("max_submission_lateness_s", "submitted_s", "scheduled_s"),
        ("max_admission_delay_s", "admitted_s", "submitted_s"),
        ("max_wire_delay_s", "http_started_s", "admitted_s"),
        ("max_ack_wait_s", "ack_s", "body_written_s"),
    ):
        values = [
            row[left] - row[right]
            for row in http
            if isinstance(row.get(left), (int, float)) and isinstance(row.get(right), (int, float))
        ]
        receipt["diagnostic_http_timing"][name] = max(values) if values else None


def run_cohort(directory: Path, *, composed: bool, base_ns: int, image: str) -> dict[str, Any]:
    directory.mkdir(parents=True)
    receipt: dict[str, Any] = {
        "composed": composed,
        "status": "inconclusive",
        "phase": "runtime_start",
        "acceptance_semantics": {
            "server": "Collector HTTP 200; persistence reconciled separately",
            "client": "emitter returned; SDK exports and Collector counts reconciled separately",
            "ci": "OTLP ACK; persistence reconciled separately",
        },
        "client_sdk_queue": asdict(API_SPAN_QUEUE),
    }
    with cohort_receipt(directory / "receipt.json", receipt):
        exercise_cohort(directory, composed=composed, base_ns=base_ns, image=image, receipt=receipt)
    return receipt


def exercise_cohort(
    directory: Path, *, composed: bool, base_ns: int, image: str, receipt: dict[str, Any]
) -> None:
    offers: dict[str, list[Offer]] = {"server": [], "client": []}
    samples: list[dict[str, Any]] = []
    prepared = prepare_workload(base_ns, composed=composed)
    batches, bodies, clients = prepared.batches, prepared.bodies, prepared.clients
    receipt["preparation"] = {
        "server_frames": len(bodies),
        "server_bytes": prepared.trace_bytes,
        "server_buffer_limit_bytes": MAX_PREPARED_TRACE_BYTES,
        "client_batches": len(clients),
        "client_json_bytes": prepared.client_json_bytes,
        "client_json_limit_bytes": MAX_PREPARED_CLIENT_JSON_BYTES,
    }
    del prepared
    server = [span for batch in batches for span in batch]
    receipt["server_concurrency_limit"] = 4
    receipt["server_http"] = []
    receipt["server_dropped_slots"] = []
    errors: list[str] = []
    stopped = threading.Event()
    provider = TracerProvider(resource=Resource.create({"service.name": "goblinshift-api"}))
    memory = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    ci: DockerContainer | None = None
    watch: ConsumerWatch | None = None
    harness: CollectorHarness | None = None
    captured_logs: list[dict[str, Any]] | None = None
    primary_failure: BaseException | None = None
    try:
        with collector_runtime(directory / "collector", with_openobserve=True) as harness:
            receipt["phase"] = "producer_setup"
            container = harness.container.get_wrapped_container()
            container.reload()
            receipt["collector_id"] = container.id
            receipt["stream"] = harness.stream
            receipt["collector_limits"] = {
                key: container.attrs["HostConfig"][key]
                for key in ("Memory", "NanoCpus", "PidsLimit")
            }
            assert list(receipt["collector_limits"].values()) == [268435456, 250000000, 64]
            assert harness.config["processors"]["memory_limiter"] == {
                "check_interval": "1s",
                "limit_mib": 180,
                "spike_limit_mib": 40,
            }
            exporter = ObservedExporter(harness.address)
            provider.add_span_processor(
                BatchSpanProcessor(
                    exporter,
                    max_queue_size=API_SPAN_QUEUE.max_queue_size,
                    max_export_batch_size=API_SPAN_QUEUE.max_export_batch_size,
                )
            )
            if composed:
                receipt["phase"] = "ci_start"
                ci = ci_process(directory, harness, image)
                ci.start()
                wait_until(
                    lambda: True if (directory / "ci/ready.json").exists() else None,
                    "CI4096 prefill before offering",
                    90,
                )
            resources = json.loads((directory / "collector/runtime-resources.json").read_text())
            docker_client = from_env()
            own_ids = {container.id, resources["probe_id"]}
            if ci is not None:
                own_ids.add(ci.get_wrapped_container().id)
            for candidate in docker_client.containers.list():
                networks = candidate.attrs["NetworkSettings"]["Networks"].values()
                mounts = candidate.attrs.get("Mounts", [])
                if any(item["NetworkID"] in resources["network_ids"] for item in networks) or any(
                    item.get("Name") in resources["exclusive_volumes"] for item in mounts
                ):
                    own_ids.add(candidate.id)
            watch = ConsumerWatch(docker_client, own_ids, resources["probe_id"])
            receipt["phase"] = "coverage_start"
            watch.start()

            def sample() -> None:
                while not stopped.is_set():
                    try:
                        samples.append(pipeline_snapshot(harness.snapshot()))
                    except Exception as error:
                        errors.append("collector_sample_" + type(error).__name__)
                    stopped.wait(1)

            sampler = threading.Thread(target=sample, daemon=True)
            sampler.start()
            gc_was_enabled = gc.isenabled()
            inner_failure: BaseException | None = None
            try:
                gc.collect()
                gc.disable()
                start_utc = time.time() + 1
                start = time.monotonic() + start_utc - time.time()
                receipt["start_utc_s"] = start_utc
                receipt["start_monotonic_s"] = start
                receipt["offering_deadline_utc_s"] = start_utc + WINDOW_S
                if composed:
                    write_json(directory / "ci/start.json", {"start_utc_s": start_utc})

                def produce_client() -> None:
                    try:
                        tracer = provider.get_tracer("goblinshift.composition.client")
                        for index in range(MAIN_BATCHES):
                            scheduled = index * WINDOW_S / MAIN_BATCHES
                            time.sleep(max(0, start + scheduled - time.monotonic()))
                            if time.monotonic() >= start + WINDOW_S:
                                break
                            began = time.monotonic() - start
                            client = clients[index]
                            emit_prepared_client(tracer, client, batches[index][0])
                            offers["client"].append(
                                Offer(
                                    index,
                                    scheduled,
                                    began,
                                    time.monotonic() - start,
                                    3,
                                    client.body_bytes,
                                    True,
                                )
                            )
                    except Exception as error:
                        errors.append("client_" + type(error).__name__)

                def produce_server() -> None:
                    admission = threading.BoundedSemaphore(4)

                    def send(
                        index: int, scheduled: float, submitted: float
                    ) -> tuple[Offer, dict[str, Any]]:
                        try:
                            return send_server_request(
                                harness.address,
                                bodies[index],
                                count=len(batches[index]),
                                index=index,
                                scheduled_s=scheduled,
                                submitted_s=submitted,
                                start=start,
                                window_s=WINDOW_S,
                            )
                        finally:
                            admission.release()

                    try:
                        with ThreadPoolExecutor(max_workers=4) as requests:
                            pending = []
                            for index in range(MAIN_BATCHES):
                                scheduled = index * WINDOW_S / MAIN_BATCHES
                                time.sleep(max(0, start + scheduled - time.monotonic()))
                                if time.monotonic() >= start + WINDOW_S:
                                    break
                                if not admission.acquire(blocking=False):
                                    receipt["server_dropped_slots"].append(index)
                                    continue
                                pending.append(
                                    requests.submit(
                                        send, index, scheduled, time.monotonic() - start
                                    )
                                )
                            # ACKs can finish after the offer window; no new offer is made here.
                            for future in pending:
                                offer, record = future.result()
                                offers["server"].append(offer)
                                receipt["server_http"].append(record)
                    except Exception as error:
                        errors.append("server_" + type(error).__name__)

                with observe_logs(harness) as captured_logs:
                    receipt["phase"] = "offering"
                    producers = [threading.Thread(target=produce_server)]
                    if composed:
                        producers.append(threading.Thread(target=produce_client))
                    for producer in producers:
                        producer.start()
                    for producer in producers:
                        producer.join(timeout=WINDOW_S + 25)
                        assert not producer.is_alive(), "producer did not finish"
                    if gc_was_enabled:
                        gc.enable()
                    # All producer futures are joined; release bounded preparation before drain.
                    bodies, clients = (), ()
                    time.sleep(max(0, start + WINDOW_S - time.monotonic()))
                    receipt["drain_started_utc_s"] = time.time()
                    receipt["phase"] = "sdk_drain"
                    receipt["sdk_flush_completed"] = provider.force_flush(timeout_millis=30000)
                    exporter.finish_measurements()
                    client_spans = decode_spans(
                        sdk_encode(memory.get_finished_spans()).SerializeToString()
                    )
                    expected = {span.key for span in [*server, *client_spans]}
                    cohort = "composition" if composed else "control"
                    receipt["phase"] = "capture_wait"
                    wait_until(
                        lambda: (
                            True if expected <= {span.key for span in harness.received()} else None
                        ),
                        cohort + " captured trace IDs",
                        90,
                    )

                    def backend_complete() -> bool | None:
                        actual_ids = backend_ids(harness, expected)
                        receipt["diagnostic_backend_trace_ids"] = sorted(
                            ":".join(key) for key in actual_ids
                        )
                        return True if actual_ids == expected else None

                    receipt["phase"] = "backend_wait"
                    wait_until(backend_complete, cohort + " persisted trace IDs", 120)
                    ci_receipt: dict[str, Any] = {}
                    if composed:
                        receipt["phase"] = "ci_receipt"
                        wait_until(
                            lambda: True if (directory / "ci/ci-receipt.json").exists() else None,
                            "CI process receipt",
                            30,
                        )
                        ci_receipt = json.loads((directory / "ci/ci-receipt.json").read_text())
                        expected_logs = ci_receipt["expected_ids"]

                        def logs_complete() -> bool | None:
                            actual_logs = backend_counts(harness, expected_logs, logs=True)
                            receipt["diagnostic_backend_log_ids"] = sorted(actual_logs)
                            return True if set(actual_logs) == set(expected_logs) else None

                        receipt["phase"] = "backend_log_wait"
                        wait_until(logs_complete, "composition persisted CI log IDs", 120)
                    else:
                        expected_logs = []
                    harness.wait_for_sent(len(expected), timeout_s=30)
                    samples.append(pipeline_snapshot(harness.snapshot()))
                    receipt["drain_finished_utc_s"] = time.time()
                    receipt["phase"] = "identity_check"
                    captured = harness.received()
                    assert {span.key: span for span in captured} == {
                        span.key: span for span in [*server, *client_spans]
                    }
                    assert all(
                        span.attributes["main"] is False and span.parent_span_id is not None
                        for span in client_spans
                    )
                    trace_counts = Counter(span.key[1] for span in captured)
                    log_counts = Counter(
                        str(row["event_id"]) for row in captured_logs if row["status"] == 200
                    )
                    persisted_traces = backend_counts(
                        harness, sorted(key[1] for key in expected), logs=False
                    )
                    persisted_logs = (
                        backend_counts(harness, expected_logs, logs=True) if composed else {}
                    )
                    assert set(trace_counts) == {key[1] for key in expected}
                    assert set(log_counts) == set(expected_logs)
                    receipt["reconciliation"] = {
                        "expected_trace_ids": sorted([list(key) for key in expected]),
                        "captured_trace_copies": dict(trace_counts),
                        "backend_trace_copies": persisted_traces,
                        "expected_log_ids": expected_logs,
                        "captured_log_copies": dict(log_counts),
                        "backend_log_copies": persisted_logs,
                        "trace_duplicate_copies": sum(count - 1 for count in trace_counts.values()),
                        "log_duplicate_copies": sum(count - 1 for count in log_counts.values()),
                    }
                    assert trace_counts == Counter(persisted_traces)
                    assert log_counts == Counter(persisted_logs)
                    assert harness.api is not None
                    declare_columns(harness.api, harness.stream)
                    slis: dict[str, list[int]] = {}
                    receipt["slis"] = slis
                    receipt["phase"] = "sli_check"
                    for case, (slo, expected_sli) in SLI_CASES.items():
                        fixture_trace = sli_fixture(case, base_ns)[0].key[0]
                        sql = slo_named(slo).sli_sql(harness.stream)
                        assert sql.count("WHERE main =") == 1
                        sql = sql.replace(
                            "WHERE main =", f"WHERE trace_id = '{fixture_trace}' AND main =", 1
                        )
                        rows = query_rows(harness, sql, "traces")
                        slis[case] = [int(rows[0]["eligible"]), int(rows[0]["good"])]
                        assert tuple(slis[case]) == expected_sli
                    receipt["slis"] = slis
                    receipt["global_slis"] = {
                        slo: list(harness.query_sli(slo))
                        for slo in ("aceitacao", "download", "execucao")
                    }
                    assert receipt["global_slis"] == {
                        "aceitacao": [6, 2],
                        "download": [6, 3],
                        "execucao": [10, 4],
                    }
                    receipt["server_corpus_sha256"] = hashlib.sha256(
                        encode_spans(server)
                    ).hexdigest()
                    receipt["ci"] = ci_receipt
                    receipt["sdk_exports"] = exporter.results
                    receipt["phase"] = "health_check"
                    assert receipt["sdk_flush_completed"] is True
                    assert all(result["result"] == "SUCCESS" for result in exporter.results)
                    assert not snapshot_problems(samples, composed=composed)
                    for signal, count in (("traces", len(expected)), ("logs", len(expected_logs))):
                        if count:
                            observed = samples[-1]["signals"][signal]
                            assert observed["accepted"] == observed["sent"] == count
                    # Variable-sized server sentinels are checked separately from the 1200 cadence.
                    normalized = [replace(offer, count=1) for offer in offers["server"]]
                    receipt["phase"] = "cadence_check"
                    assert not cadence_problems(
                        normalized,
                        batches=MAIN_BATCHES,
                        batch_size=1,
                        window_s=WINDOW_S,
                    )
                    assert not receipt["server_dropped_slots"]
                    assert all(
                        row["http_started_s"] is not None
                        and row["ack_s"] is not None
                        and row["error_type"] is None
                        for row in receipt["server_http"]
                    )
                    timeline = sorted(
                        event
                        for row in receipt["server_http"]
                        for event in ((row["submitted_s"], 1), (row["ack_s"], -1))
                    )
                    in_flight = peak = 0
                    for _, change in timeline:
                        in_flight += change
                        peak = max(peak, in_flight)
                    receipt["server_peak_admitted"] = peak
                    assert 0 < peak <= 4
                    if composed:
                        receipt["phase"] = "ci_budget_check"
                        assert not cadence_problems(
                            offers["client"], batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S
                        )
                        assert len(client_spans) == MAIN_BATCHES * 3
                        assert not cadence_problems(
                            [Offer(**offer) for offer in ci_receipt["offers"]],
                            batches=CI_BATCHES,
                            batch_size=32,
                            window_s=CI_WINDOW_S,
                        )
                        assert ci_receipt["prefill"]["pending"] == CI_EVENTS
                        assert ci_receipt["after_offering"]["pending"] == 0
                        assert ci_receipt["after_offering"]["quarantined"] == 0
                        assert ci_receipt["after_offering"]["delivered"] == CI_EVENTS
                        assert set(ci_receipt["acknowledged_ids"]) == set(expected_logs)
                        assert ci_receipt["github_calls"] == 0
                        assert all(row["attributes"]["main"] is True for row in captured_logs)
                        assert all(
                            0 < value["peak_rss_bytes"] <= 42 * 1024 * 1024
                            for value in ci_receipt["samples"]
                        )
                        assert all(
                            0 < value["memory_peak_bytes"] <= 64 * 1024 * 1024
                            for value in ci_receipt["samples"]
                        )
                        assert all(
                            value["memory_events"]["oom_kill"] == 0
                            for value in ci_receipt["samples"]
                        )
                        assert ci is not None
                        wrapped = ci.get_wrapped_container()
                        wrapped.reload()
                        details = wrapped.attrs
                        receipt["ci_runtime"] = {
                            "id": wrapped.id,
                            "image_id": details["Image"],
                            "state": details["State"],
                            "restarts": details["RestartCount"],
                            "limits": {
                                key: details["HostConfig"][key]
                                for key in ("Memory", "NanoCpus", "PidsLimit")
                            },
                        }
                        assert (
                            details["State"]["OOMKilled"] is False and details["RestartCount"] == 0
                        )
                        assert details["State"]["ExitCode"] == 0
                        assert details["HostConfig"]["Tmpfs"] == {"/tmp": "size=16m,mode=1777"}  # noqa: S108
                        assert list(receipt["ci_runtime"]["limits"].values()) == [
                            67108864,
                            100000000,
                            32,
                        ]
                        sources = ROOT / "src/goblinshift/entrypoints/ci_telemetry"
                        assert ci_receipt["source_hashes"] == {
                            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in sorted(sources.glob("*.py"))
                        }
                    stopped.set()
                    sampler.join(timeout=5)
                    assert not errors
                    receipt["phase"] = "coverage_finish"
                    receipt["coverage_finalized_with_runtime"] = True
                    watch.finish()
                    receipt["consumer_coverage"] = asdict(watch.coverage)
                    receipt["external_consumers"] = watch.external_consumers()
                    assert watch.coverage.state == "complete"
                    watch = None
                    receipt["phase"] = "runtime_exit"
            except BaseException as error:
                inner_failure = error
                primary_failure = error
                receipt["failure_phase"] = receipt.get("phase")
                raise
            finally:
                if gc_was_enabled:
                    gc.enable()
                stopped.set()
                inner_actions: list[Callable[[], object]] = [lambda: sampler.join(timeout=5)]
                if watch is not None:

                    def close_watch_with_runtime() -> None:
                        nonlocal watch
                        active_watch = watch
                        assert active_watch is not None
                        watch = None
                        try:
                            active_watch.finish()
                        finally:
                            receipt["coverage_finalized_with_runtime"] = True
                            receipt["consumer_coverage"] = asdict(active_watch.coverage)
                            receipt["external_consumers"] = active_watch.external_consumers()

                    inner_actions.append(close_watch_with_runtime)
                cleanup_steps(inner_actions, receipt, inner_failure)
    except BaseException as error:
        primary_failure = error
        receipt["failure_phase"] = receipt.get("phase")
        raise
    finally:
        stopped.set()
        actions: list[Callable[[], object]] = []
        if "sampler" in locals():
            actions.append(lambda: sampler.join(timeout=5))
        if watch is not None:

            def close_watch() -> None:
                assert watch is not None
                watch.finish()
                receipt["coverage_finalized_with_runtime"] = False
                receipt["consumer_coverage"] = asdict(watch.coverage)
                receipt["external_consumers"] = watch.external_consumers()

            actions.append(close_watch)
        actions.append(provider.shutdown)
        if ci is not None:

            def save_ci_logs() -> None:
                assert ci is not None
                wrapped = ci.get_wrapped_container()
                (directory / "ci-process.log").write_bytes(wrapped.logs())

            actions.append(save_ci_logs)
            actions.append(ci.stop)
        receipt["offers"] = {
            name: [asdict(offer) for offer in values] for name, values in offers.items()
        }
        receipt["collector_samples"] = samples
        receipt["errors"] = errors
        try:
            collect_diagnostic_evidence(receipt, server, memory, harness, captured_logs, directory)
        except Exception as error:
            receipt["diagnostic_collection_error_type"] = type(error).__name__
        cleanup_steps(actions, receipt, primary_failure)


def test_envelope_respects_account_quota_and_real_ci_codec() -> None:
    assert MAIN_BATCHES / ACCOUNTS == 30
    assert sum(len(client_batch(index).events) for index in range(MAIN_BATCHES)) == 3600
    from goblinshift.entrypoints.ci_telemetry.otlp import encode_batch

    events = ci_events(datetime.now(UTC))
    assert len(events) == len({event.event_id for event in events}) == CI_EVENTS
    assert all(len(encode_batch(events[i : i + 32])) <= 65536 for i in range(0, CI_EVENTS, 32))


@pytest.mark.parametrize("composed", [False, True])
def test_prepared_workload_preserves_corpus_dtos_and_bounded_size(composed: bool) -> None:
    base_ns = 1_800_000_000_000_000_000
    with (
        patch(__name__ + ".emit_client_observations", side_effect=AssertionError("early_emit")),
        patch.object(OTLPSpanExporter, "export", side_effect=AssertionError("early_export")),
    ):
        prepared = prepare_workload(base_ns, composed=composed)
    assert len(prepared.batches) == len(prepared.bodies) == MAIN_BATCHES == 1200
    assert len(prepared.clients) == (MAIN_BATCHES if composed else 0)
    assert prepared.trace_bytes == sum(map(len, prepared.bodies)) <= MAX_PREPARED_TRACE_BYTES
    assert max(map(len, prepared.bodies)) <= MAX_BODY
    for index, (batch, body) in enumerate(zip(prepared.batches, prepared.bodies, strict=True)):
        original = server_batch(index, base_ns)
        assert batch == tuple(original)
        assert body == encode_spans(original)
        if composed:
            client = prepared.clients[index]
            original_client = client_batch(index)
            assert client.batch == original_client
            assert client.body_bytes == len(original_client.model_dump_json().encode()) <= 4096
            assert (
                client.user_hash
                == hashlib.sha256(f"synthetic-account-{index % ACCOUNTS}".encode()).hexdigest()
            )
    assert prepared.client_json_bytes == sum(client.body_bytes for client in prepared.clients)
    assert prepared.client_json_bytes <= MAX_PREPARED_CLIENT_JSON_BYTES
    assert sum(len(client.batch.events) for client in prepared.clients) == (3600 if composed else 0)


@pytest.mark.parametrize(
    ("limit", "reason"),
    [
        ("MAX_PREPARED_TRACE_BYTES", "prepared_trace_buffer_limit"),
        ("MAX_PREPARED_CLIENT_JSON_BYTES", "prepared_client_buffer_limit"),
    ],
)
def test_preparation_rejects_buffer_overflow_before_emission(
    limit: str, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(__name__ + "." + limit, 0)
    with (
        patch(__name__ + ".emit_client_observations", side_effect=AssertionError("early_emit")),
        patch.object(OTLPSpanExporter, "export", side_effect=AssertionError("early_export")),
        pytest.raises(ValueError, match=reason),
    ):
        prepare_workload(1_800_000_000_000_000_000, composed=True)


def test_prepared_client_uses_real_sdk_wire_and_defers_only_observer_codec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", "none")
    bodies: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            pass

        def do_POST(self) -> None:
            bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    batch = client_batch(1)
    client = PreparedClient(
        batch,
        hashlib.sha256(b"synthetic-account-1").hexdigest(),
        len(batch.model_dump_json().encode()),
    )
    parent = server_batch(1, time.time_ns())[0]
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        exporter = ObservedExporter(("127.0.0.1", server.server_port))
        provider = TracerProvider(resource=Resource({"service.name": "goblinshift-api"}))
        memory = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(memory))
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        try:
            with (
                patch(__name__ + ".encode_spans", side_effect=AssertionError("fixture_codec")),
                patch(__name__ + ".client_batch", side_effect=AssertionError("late_dto")),
                patch(__name__ + ".sdk_encode", side_effect=AssertionError("observer_codec")),
                patch.object(
                    ClientTelemetryBatch, "model_dump_json", side_effect=AssertionError("late_json")
                ),
            ):
                emit_prepared_client(provider.get_tracer("composition.unit"), client, parent)
                assert provider.force_flush()
            spans = memory.get_finished_spans()
            assert len(spans) == len(bodies) == len(exporter.results) == 3
            # Real SDK serialization/HTTP worked while the observer codec was forbidden.
            assert bodies == [sdk_encode([span]).SerializeToString() for span in spans]
            captured = [span for body in bodies for span in decode_spans(body)]
            assert all(
                span.name == "client.observation"
                and span.parent_span_id == parent.key[1]
                and span.attributes["main"] is False
                and span.attributes["user.hash"] == client.user_hash
                for span in captured
            )
            assert all(row["body_bytes"] is None for row in exporter.results)
            assert all(row["result"] == "SUCCESS" for row in exporter.results)
            with patch(__name__ + ".sdk_encode", wraps=sdk_encode) as diagnostic_codec:
                exporter.finish_measurements()
            assert diagnostic_codec.call_count == 3
            assert [row["body_bytes"] for row in exporter.results] == list(map(len, bodies))
            with pytest.raises(ValueError, match="sdk_observer_buffer_limit"):
                exporter.export([spans[0]] * (MAIN_BATCHES * 3 + 1))
            assert len(bodies) == 3
        finally:
            provider.shutdown()
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    "fault", ["missing", "late", "refused", "drain", "bad_schedule", "wrong_count"]
)
def test_cadence_rejects_underload_and_drain_compensation(fault: str) -> None:
    offers = [
        Offer(index, index * 0.25, index * 0.25, index * 0.25 + 0.1, 32, 400, True)
        for index in range(4)
    ]
    assert cadence_problems(offers, batches=4, batch_size=32, window_s=1) == []
    if fault == "missing":
        offers.pop()
    else:
        updates: dict[str, dict[str, Any]] = {
            "late": {"started_s": 0.6, "finished_s": 0.7},
            "refused": {"accepted": False},
            "drain": {"finished_s": 1.1},
            "bad_schedule": {"scheduled_s": 0.1},
            "wrong_count": {"count": 1},
        }
        offers[0] = replace(offers[0], **updates[fault])
    assert cadence_problems(offers, batches=4, batch_size=32, window_s=1)


def _nominal_main_offers() -> list[Offer]:
    slot = WINDOW_S / MAIN_BATCHES
    return [
        Offer(index, index * slot, index * slot, index * slot + 0.01, 3, 400, True)
        for index in range(MAIN_BATCHES)
    ]


def test_cadence_allows_up_to_one_percent_over_slot_and_rejects_excess_or_spikes() -> None:
    slot = WINDOW_S / MAIN_BATCHES

    accepted = _nominal_main_offers()
    accepted[0] = replace(accepted[0], started_s=0.054, finished_s=0.064)
    accepted[1] = replace(accepted[1], started_s=slot + 0.262, finished_s=slot + 0.272)
    for index in range(2, 12):
        scheduled = index * slot
        accepted[index] = replace(
            accepted[index], started_s=scheduled + 0.06, finished_s=scheduled + 0.07
        )
    assert cadence_problems(accepted, batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S) == []

    too_many_over_slot = list(accepted)
    too_many_over_slot[12] = replace(
        too_many_over_slot[12],
        started_s=12 * slot + 0.06,
        finished_s=12 * slot + 0.07,
    )
    assert cadence_problems(
        too_many_over_slot, batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S
    ) == ["late_or_early_offer"]

    single_spike = _nominal_main_offers()
    single_spike[0] = replace(single_spike[0], started_s=0.51, finished_s=0.52)
    assert cadence_problems(
        single_spike, batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S
    ) == ["late_or_early_offer"]

    early_offer = _nominal_main_offers()
    early_offer[10] = replace(early_offer[10], started_s=10 * slot - 0.001, finished_s=10 * slot)
    assert cadence_problems(early_offer, batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S) == [
        "late_or_early_offer"
    ]

    outside_window = _nominal_main_offers()
    outside_window[-1] = replace(outside_window[-1], finished_s=WINDOW_S + 0.001)
    assert cadence_problems(
        outside_window, batches=MAIN_BATCHES, batch_size=3, window_s=WINDOW_S
    ) == ["offering_outside_window"]


@pytest.mark.parametrize("watch_finish_fails", [False, True])
def test_inner_teardown_on_failure_stops_sampler_and_finishes_watch_with_runtime(
    watch_finish_fails: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[str, bool]] = []
    sampler_alive_at_finish: list[bool] = []
    runtime_active = False
    sampled = threading.Event()
    sampler_threads: list[threading.Thread] = []
    real_thread_cls = threading.Thread

    def track_thread(*args: Any, **kwargs: Any) -> threading.Thread:
        thread = real_thread_cls(*args, **kwargs)
        if kwargs.get("target") is not None and kwargs["target"].__name__ == "sample":
            sampler_threads.append(thread)
        return thread

    @contextmanager
    def fake_runtime(runtime_dir: Path, *_args: object, **_kwargs: object) -> Iterator[Any]:
        nonlocal runtime_active
        runtime_dir.mkdir(parents=True, exist_ok=True)
        write_json(
            runtime_dir / "runtime-resources.json",
            {"probe_id": "probe-1", "network_ids": [], "exclusive_volumes": []},
        )
        wrapped = SimpleNamespace(
            id="collector-1",
            reload=lambda: None,
            attrs={"HostConfig": {"Memory": 268435456, "NanoCpus": 250000000, "PidsLimit": 64}},
        )

        def snapshot() -> CollectorSnapshot:
            events.append(("snapshot", runtime_active))
            sampled.set()
            return CollectorSnapshot(
                monotonic_s=time.monotonic(),
                memory_current_bytes=1,
                memory_limit_bytes=268435456,
                rss_bytes=1.0,
                heap_alloc_bytes=1.0,
                cpu_usage_ns=0,
                throttled_periods=0,
                throttled_ns=0,
                oom_killed=False,
                restart_count=0,
                metrics={},
            )

        runtime_active = True
        try:
            yield SimpleNamespace(
                container=SimpleNamespace(get_wrapped_container=lambda: wrapped),
                stream="synthetic",
                address=("127.0.0.1", 1),
                config={
                    "processors": {
                        "memory_limiter": {
                            "check_interval": "1s",
                            "limit_mib": 180,
                            "spike_limit_mib": 40,
                        }
                    }
                },
                snapshot=snapshot,
                received=lambda: [],
            )
        finally:
            runtime_active = False
            events.append(("runtime_exit", runtime_active))

    class FakeWatch:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.coverage = ConsumerCoverage(own_container_count=2)

        def start(self) -> None:
            events.append(("watch_start", runtime_active))

        def finish(self) -> None:
            events.append(("watch_finish", runtime_active))
            sampler_alive_at_finish.append(any(thread.is_alive() for thread in sampler_threads))
            if watch_finish_fails:
                raise OSError("synthetic_watch_finish_failure")
            self.coverage.state = "complete"
            self.coverage.reader_finished = True

        def external_consumers(self) -> list[dict[str, Any]]:
            return []

    @contextmanager
    def failing_observe_logs(_harness: object) -> Iterator[list[dict[str, Any]]]:
        assert sampled.wait(timeout=2)
        events.append(("gc_during_offering", gc.isenabled()))
        raise RuntimeError("synthetic_inner_failure")

    gc_initial = gc.isenabled()
    monkeypatch.setattr(__name__ + ".collector_runtime", fake_runtime)
    monkeypatch.setattr(__name__ + ".ConsumerWatch", FakeWatch)
    monkeypatch.setattr(__name__ + ".observe_logs", failing_observe_logs)
    monkeypatch.setattr(
        __name__ + ".from_env",
        lambda: SimpleNamespace(containers=SimpleNamespace(list=lambda: [])),
    )
    monkeypatch.setattr(
        __name__ + ".prepare_workload",
        lambda *_args, **_kwargs: PreparedWorkload((), (), (), 0, 0),
    )
    monkeypatch.setattr(__name__ + ".threading.Thread", track_thread)

    directory = tmp_path / "inner-teardown"
    try:
        with pytest.raises(RuntimeError, match="synthetic_inner_failure"):
            run_cohort(directory, composed=False, base_ns=time.time_ns(), image="synthetic")
        assert gc.isenabled() is gc_initial
    finally:
        if gc_initial:
            gc.enable()
    receipt = json.loads((directory / "receipt.json").read_text())
    assert receipt["status"] == "inconclusive"
    assert receipt["failure_type"] == "RuntimeError"
    assert receipt["coverage_finalized_with_runtime"] is True
    assert receipt["errors"] == []
    assert ("gc_during_offering", False) in events
    assert ("watch_finish", True) in events
    assert sampler_alive_at_finish == [False]
    assert events.index(("watch_finish", True)) < events.index(("runtime_exit", False))
    assert all(active for name, active in events if name == "snapshot")
    if watch_finish_fails:
        assert receipt["cleanup_failure_types"] == ["OSError"]
    else:
        assert receipt["consumer_coverage"]["state"] == "complete"


def test_missing_pipeline_evidence_is_not_zero() -> None:
    assert snapshot_problems([], composed=True) == ["missing_collector_samples"]


def test_capture_timeout_retains_identity_evidence_and_unknown_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    span = synthetic_span(123, "attempt", {"main": True}, time.time_ns())
    memory = InMemorySpanExporter()
    harness = cast(CollectorHarness, SimpleNamespace(received=lambda: []))
    receipt: dict[str, Any] = {
        "composed": False,
        "phase": "capture_wait",
        "offers": {"server": [], "client": []},
    }
    target = tmp_path / "receipt.json"
    try:
        with pytest.raises(TimeoutError), cohort_receipt(target, receipt):
            try:
                wait_until(lambda: None, "synthetic captured IDs", timeout_s=0)
            finally:
                collect_diagnostic_evidence(receipt, [span], memory, harness, [], tmp_path)
    finally:
        memory.shutdown()
    saved = json.loads(target.read_text())
    facts = saved["diagnostic_reconciliation"]["traces"]
    assert saved["status"] == "inconclusive" and saved["failure_type"] == "TimeoutError"
    assert (facts["expected"], facts["captured_unique"], facts["missing"]) == (1, 0, 1)
    assert facts["backend_unique"] is None and facts["missing_backend"] is None
    lines = [
        line for line in capsys.readouterr().err.splitlines() if line.startswith(DIAGNOSTIC_PREFIX)
    ]
    assert len(lines) == 1
    diagnostic = json.loads(lines[0].removeprefix(DIAGNOSTIC_PREFIX))
    assert diagnostic["phase"] == "capture_wait"
    assert diagnostic["identities"]["traces"]["missing"] == 1
    assert diagnostic["signals"]["traces"]["accepted"] is None
    assert diagnostic["coverage"]["reason_codes"] is None
    assert diagnostic["coverage"]["failure_stage"] is None
    assert diagnostic["coverage"]["failure_type"] is None


def test_diagnostic_projects_consumer_watch_failure_allowlist() -> None:
    clean = json.loads(
        composition_diagnostic_line({"consumer_coverage": asdict(ConsumerCoverage())}).removeprefix(
            DIAGNOSTIC_PREFIX
        )
    )
    assert clean["coverage"]["failure_stage"] is None
    assert clean["coverage"]["failure_type"] is None

    stages = (
        "event_stream_open",
        "event_stream_read",
        "start_connect",
        "start_snapshot",
        "start_marker_create",
        "start_marker_start",
        "start_marker_inspect",
        "start_marker_wait",
        "finish_snapshot",
        "finish_marker_create",
        "finish_marker_start",
        "finish_marker_inspect",
        "finish_marker_wait",
        "stream_close",
        "reader_join",
        "client_close",
    )
    failure_types = (
        "RuntimeError",
        "ValueError",
        "TypeError",
        "KeyError",
        "OSError",
        "TimeoutError",
        "ConnectionError",
        "APIError",
        "DockerException",
        "ReadTimeout",
        "ConnectionResetError",
        "marker_pending_timeout",
        "marker_event_timeout",
        "marker_nonzero_exit",
        "marker_invalid_exit",
        "stream_incomplete",
        "unrecognized_exception_type",
    )
    for index, failure_type in enumerate(failure_types):
        stage = stages[index % len(stages)]
        coverage = ConsumerCoverage(failure_stage=stage, failure_type=failure_type)
        line = composition_diagnostic_line({"consumer_coverage": asdict(coverage)})
        assert len(line.encode("utf-8")) + 1 <= DIAGNOSTIC_MAX_BYTES
        diagnostic = json.loads(line.removeprefix(DIAGNOSTIC_PREFIX))
        assert diagnostic["coverage"]["failure_stage"] == stage
        assert diagnostic["coverage"]["failure_type"] == failure_type

    canary = "PRIVATE_CANARY_MUST_NOT_REACH_DIAGNOSTIC"
    for bad_stage, bad_failure in (
        (canary, canary),
        (123, ["x"]),
        ({"k": canary}, {"v": canary}),
    ):
        line = composition_diagnostic_line(
            {
                "consumer_coverage": {
                    "failure_stage": bad_stage,
                    "failure_type": bad_failure,
                }
            }
        )
        assert len(line.encode("utf-8")) + 1 <= DIAGNOSTIC_MAX_BYTES
        assert canary not in line
        diagnostic = json.loads(line.removeprefix(DIAGNOSTIC_PREFIX))
        assert diagnostic["coverage"]["failure_stage"] == "unrecognized_stage"
        assert diagnostic["coverage"]["failure_type"] == "unrecognized_exception_type"


def test_diagnostic_caps_lists_and_excludes_private_fields() -> None:
    canary = "PRIVATE_CANARY_MUST_NOT_REACH_DIAGNOSTIC"
    identities = [f"{index:032x}:{index:016x}" for index in range(1, 2001)]
    receipt: dict[str, Any] = {
        "status": "inconclusive",
        "composed": True,
        "phase": "capture_wait",
        "failure_type": "TimeoutError",
        "headers": {"Authorization": canary},
        "url": canary,
        "user.hash": canary,
        "payload": canary,
        "canary": canary,
        "consumer_coverage": {
            "state": "unavailable",
            "reason_codes": ["barrier_timeout"] * 1000,
            "failure_stage": canary,
            "failure_type": canary,
            "reader_finished": False,
            "env": canary,
        },
        "diagnostic_reconciliation": {
            "traces": {
                "expected": 2000,
                "captured_unique": 0,
                "missing": 2000,
                "extra": 0,
                "duplicate_copies": 0,
                "missing_sample": identities,
            }
        },
        "collector_samples": [{"rss_bytes": None, "metrics": {"private_label": canary}}],
        "offers": {
            "server": [
                {
                    "count": 17,
                    "accepted": True,
                    "started_s": 0.01,
                    "scheduled_s": 0,
                    "payload": canary,
                }
            ]
        },
    }
    line = composition_diagnostic_line(receipt)
    assert len(line.encode()) + 1 <= DIAGNOSTIC_MAX_BYTES
    assert canary not in line
    diagnostic = json.loads(line.removeprefix(DIAGNOSTIC_PREFIX))
    assert diagnostic["identities"]["traces"]["expected"] == 2000
    assert diagnostic["identities"]["traces"]["missing"] == 2000
    assert diagnostic["offers"]["server"]["recorded_events"] == 17
    assert len(diagnostic["identities"]["traces"]["missing_sample"]) == 8
    assert diagnostic["truncated_lists"]["traces.missing_sample"] == {"total": 2000, "kept": 8}
    assert diagnostic["truncated_lists"]["coverage.reason_codes"] == {"total": 1000, "kept": 8}
    assert diagnostic["coverage"]["failure_stage"] == "unrecognized_stage"
    assert diagnostic["coverage"]["failure_type"] == "unrecognized_exception_type"
    assert diagnostic["resources"]["rss_bytes"] is None


def test_diagnostic_emission_failure_cannot_mask_original(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def failed_print(*_args: object, **_kwargs: object) -> None:
        raise OSError("controlled diagnostic sink unavailable")

    monkeypatch.setattr(
        composition_diagnostic_line.__module__ + ".print", failed_print, raising=False
    )
    receipt: dict[str, Any] = {"phase": "cleanup"}
    with (
        pytest.raises(ValueError, match="original"),
        cohort_receipt(tmp_path / "receipt.json", receipt),
    ):
        raise ValueError("original")
    assert receipt["failure_type"] == "ValueError"
    assert receipt["status"] == "inconclusive"
    assert receipt["diagnostic_emission_error_type"] == "OSError"


def test_context_exit_failure_cannot_publish_passed_receipt(tmp_path: Path) -> None:
    @contextmanager
    def failing_exit() -> Iterator[None]:
        yield
        raise RuntimeError("synthetic context exit")

    receipt: dict[str, Any] = {}
    target = tmp_path / "receipt.json"
    with (
        pytest.raises(RuntimeError, match="context exit"),
        cohort_receipt(target, receipt),
        failing_exit(),
    ):
        receipt["all_assertions_completed"] = True
    saved = json.loads(target.read_text())
    assert saved["status"] == "inconclusive"
    assert saved["failure_type"] == "RuntimeError"


def test_failed_ci_start_preserves_primary_and_still_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stopped = []

    class Unstarted:
        def start(self) -> None:
            raise TypeError("synthetic duplicate container argument")

        def get_wrapped_container(self) -> None:
            raise ContainerStartException("Container is not started")

        def stop(self) -> None:
            stopped.append(True)

    @contextmanager
    def runtime(*_args: object, **_kwargs: object) -> Iterator[Any]:
        wrapped = SimpleNamespace(
            id="synthetic",
            reload=lambda: None,
            attrs={"HostConfig": {"Memory": 268435456, "NanoCpus": 250000000, "PidsLimit": 64}},
        )
        yield SimpleNamespace(
            container=SimpleNamespace(get_wrapped_container=lambda: wrapped),
            stream="synthetic",
            address=("127.0.0.1", 1),
            config={
                "processors": {
                    "memory_limiter": {
                        "check_interval": "1s",
                        "limit_mib": 180,
                        "spike_limit_mib": 40,
                    }
                }
            },
        )

    monkeypatch.setattr(__name__ + ".collector_runtime", runtime)
    monkeypatch.setattr(__name__ + ".ci_process", lambda *_args: Unstarted())
    directory = tmp_path / "start-failed"
    with pytest.raises(TypeError, match="duplicate"):
        run_cohort(directory, composed=True, base_ns=time.time_ns(), image="synthetic")
    receipt = json.loads((directory / "receipt.json").read_text())
    assert stopped == [True]
    assert receipt["status"] == "inconclusive" and receipt["failure_type"] == "TypeError"
    assert receipt["cleanup_failure_types"] == ["ContainerStartException"]


@pytest.mark.parametrize("primary_fails", [False, True])
def test_cleanup_failure_is_recorded_without_masking_primary(
    primary_fails: bool, tmp_path: Path
) -> None:
    receipt: dict[str, Any] = {}
    completed = []

    def cleanup_failure() -> None:
        raise RuntimeError("synthetic cleanup")

    primary = ValueError("synthetic primary") if primary_fails else None
    expected = ValueError if primary_fails else RuntimeError
    target = tmp_path / "receipt.json"
    with pytest.raises(expected), cohort_receipt(target, receipt):
        try:
            if primary is not None:
                raise primary
        finally:
            cleanup_steps([cleanup_failure, lambda: completed.append(True)], receipt, primary)
    saved = json.loads(target.read_text())
    assert completed == [True]
    assert saved["status"] == "inconclusive"
    assert saved["failure_type"] == expected.__name__
    assert saved["cleanup_failure_types"] == ["RuntimeError"]


def test_receipt_write_failure_does_not_mask_original(tmp_path: Path) -> None:
    with (
        pytest.raises(ValueError, match="original") as captured,
        cohort_receipt(tmp_path / "missing" / "receipt.json", {}),
    ):
        raise ValueError("original")
    assert captured.value.__notes__ == ["receipt_write_failed:FileNotFoundError"]


@pytest.mark.parametrize("missing", ["throttled_ns", "throttled_periods"])
def test_missing_throttling_is_inconclusive_while_measured_zero_is_valid(missing: str) -> None:
    sample: dict[str, Any] = {
        "oom_killed": False,
        "restart_count": 0,
        "memory_limit_bytes": 268435456,
        "memory_current_bytes": 1,
        "rss_bytes": 1,
        "heap_alloc_bytes": 1,
        "cpu_usage_ns": 0,
        "throttled_ns": 0,
        "throttled_periods": 0,
        "signals": {
            "traces": {
                "accepted": 0,
                "refused": 0,
                "sent": 0,
                "queue_size": 0,
                "queue_capacity": 1024,
                "in_flight": 0,
                "send_failed": None,
                "enqueue_failed": None,
            }
        },
    }
    assert snapshot_problems([sample], composed=False) == []
    sample[missing] = None
    assert snapshot_problems([sample], composed=False) == ["missing_" + missing]


def test_offer_window_is_distinct_from_real_http_ack_wait() -> None:
    received: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            pass

        def do_POST(self) -> None:
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            time.sleep(0.2)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            spans = server_batch(1, time.time_ns())
            body = encode_spans(spans)
            start = time.monotonic()
            with patch(__name__ + ".encode_spans", side_effect=AssertionError("late_codec")):
                offer, record = send_server_request(
                    ("127.0.0.1", server.server_port),
                    body,
                    count=len(spans),
                    index=0,
                    scheduled_s=0,
                    submitted_s=0,
                    start=start,
                    window_s=0.1,
                )
            assert received == [body]
            assert cadence_problems([offer], batches=1, batch_size=17, window_s=0.1) == []
            assert 0 <= record["submitted_s"] <= record["admitted_s"] <= record["http_started_s"]
            assert record["body_written_s"] < 0.1 < record["ack_s"]
            closed, refused = send_server_request(
                ("127.0.0.1", server.server_port),
                body,
                count=len(spans),
                index=1,
                scheduled_s=0.1,
                submitted_s=0.2,
                start=start,
                window_s=0.1,
            )
            assert not closed.accepted and refused["http_started_s"] is None
        finally:
            server.shutdown()
            thread.join(timeout=2)


@pytest.fixture(scope="session")
def composition_image(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Canonical CI builds current sources; local coordinated runs reuse an admitted ID."""
    directory = tmp_path_factory.mktemp("composition-image")
    image = os.environ.get("GS_CI_RESOURCE_IMAGE")
    if image is None:
        image = "gs-composition-" + uuid4().hex[:12] + ":app"
        result = subprocess.run(  # noqa: S603 - repository build script, fixed argv, no shell.
            [
                "/bin/sh",
                "scripts/docker-build.sh",
                "local",
                "-t",
                image,
                "-f",
                "docker/app.Dockerfile",
                ".",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=1200,
            check=False,
        )
        (directory / "build.stdout").write_text(result.stdout)
        (directory / "build.stderr").write_text(result.stderr)
        assert result.returncode == 0, result.stderr[-4000:]
    client = DockerContainer(image).get_docker_client().client
    identity: str = client.images.get(image).id
    write_json(directory / "image.json", {"requested": image, "immutable_id": identity})
    return identity


@pytest.mark.openobserve
@pytest.mark.parametrize("round_index", range(3))
def test_composition_capacity_preserves_control(
    round_index: int, tmp_path: Path, composition_image: str
) -> None:
    memory_mib = 0
    for manifest in ("app.json", "infra.json"):
        for service in json.loads((ROOT / "deploy/coolify" / manifest).read_text())[
            "services"
        ].values():
            if service["restart"] == "no":
                continue
            limit = service.get("deploy", {}).get("resources", {}).get("limits", {}).get("memory")
            if limit:
                assert limit.endswith("M")
                memory_mib += int(limit[:-1])
    assert memory_mib == 2560
    base_ns = time.time_ns() - 120_000_000_000
    directory = tmp_path / f"pair-{round_index}"
    control = run_cohort(
        directory / "control", composed=False, base_ns=base_ns, image=composition_image
    )
    # The full control receipt is persisted; retain only comparison fields between cohorts.
    control = {key: control[key] for key in COMPARISON_FIELDS}
    composed = run_cohort(
        directory / "composition", composed=True, base_ns=base_ns, image=composition_image
    )
    assert control["status"] == composed["status"] == "passed_synthetic_envelope"
    assert control["server_corpus_sha256"] == composed["server_corpus_sha256"]
    assert control["slis"] == composed["slis"]
    assert control["global_slis"] == composed["global_slis"]
    write_json(
        directory / "pair.json",
        {
            "status": "passed_synthetic_envelope",
            "round": round_index,
            "same_server_corpus": True,
            "same_slis": True,
            "control": str(directory / "control/receipt.json"),
            "composition": str(directory / "composition/receipt.json"),
        },
    )
