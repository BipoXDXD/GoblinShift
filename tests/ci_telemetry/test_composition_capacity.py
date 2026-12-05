"""Additional, paired synthetic capacity assay; does not replace the ten T3 scenarios.

Light contract tests run without Docker. Three ``openobserve`` pairs use real SDK,
CI leaf, authenticated Collector and OpenObserve, with separate offer/drain windows.
"""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from docker.client import from_env  # type: ignore[import-not-found]
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans as sdk_encode
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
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
    MAIN_BATCHES,
    WINDOW_S,
    Offer,
    cadence_problems,
    ci_events,
    write_json,
)
from tests.openobserve.collector_baseline import ConsumerWatch, backend_ids, flow_batch
from tests.openobserve.collector_harness import (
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


class ObservedExporter(SpanExporter):
    """Observe SDK export results while delegating actual serialization/HTTP/retry."""

    def __init__(self, address: tuple[str, int]) -> None:
        self.delegate = OTLPSpanExporter(
            endpoint=f"http://{address[0]}:{address[1]}/v1/traces",
            headers={"Authorization": f"Bearer {OTLP_TOKEN}"},
            timeout=5,
        )
        self.results: list[dict[str, Any]] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        started = time.monotonic()
        result = self.delegate.export(spans)
        self.results.append(
            {
                "started_monotonic_s": started,
                "finished_monotonic_s": time.monotonic(),
                "count": len(spans),
                "body_bytes": len(sdk_encode(spans).SerializeToString()),
                "result": result.name,
            }
        )
        return result

    def shutdown(self) -> None:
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
        for name in ("memory_current_bytes", "rss_bytes", "heap_alloc_bytes", "cpu_usage_ns"):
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
        .with_kwargs(
            user="10001:10001",
            mem_limit="64m",
            nano_cpus=100_000_000,
            pids_limit=32,
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            tmpfs={"/tmp": "size=16m,mode=1777"},  # noqa: S108 - production container tmpfs.
            extra_hosts={"host.docker.internal": "host-gateway"},
        )
    )


def run_cohort(directory: Path, *, composed: bool, base_ns: int, image: str) -> dict[str, Any]:
    directory.mkdir(parents=True)
    receipt: dict[str, Any] = {
        "composed": composed,
        "status": "inconclusive",
        "acceptance_semantics": {
            "server": "Collector HTTP 200; persistence reconciled separately",
            "client": "emitter returned; SDK exports and Collector counts reconciled separately",
            "ci": "OTLP ACK; persistence reconciled separately",
        },
        "client_sdk_queue": asdict(API_SPAN_QUEUE),
    }
    offers: dict[str, list[Offer]] = {"server": [], "client": []}
    samples: list[dict[str, Any]] = []
    server: list[CapturedSpan] = []
    errors: list[str] = []
    stopped = threading.Event()
    provider = TracerProvider(resource=Resource.create({"service.name": "goblinshift-api"}))
    memory = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    ci: DockerContainer | None = None
    watch: ConsumerWatch | None = None
    try:
        with collector_runtime(directory / "collector", with_openobserve=True) as harness:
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
            watch.start()
            start_utc = time.time() + 1
            start = time.monotonic() + start_utc - time.time()
            receipt["start_utc_s"] = start_utc
            receipt["offering_deadline_utc_s"] = start_utc + WINDOW_S
            if composed:
                write_json(directory / "ci/start.json", {"start_utc_s": start_utc})

            def sample() -> None:
                while not stopped.is_set():
                    try:
                        samples.append(pipeline_snapshot(harness.snapshot()))
                    except Exception as error:
                        errors.append("collector_sample_" + type(error).__name__)
                    stopped.wait(1)

            sampler = threading.Thread(target=sample, daemon=True)
            sampler.start()

            def produce(client: bool) -> None:
                try:
                    tracer = provider.get_tracer("goblinshift.composition.client")
                    for index in range(MAIN_BATCHES):
                        scheduled = index * WINDOW_S / MAIN_BATCHES
                        time.sleep(max(0, start + scheduled - time.monotonic()))
                        if time.monotonic() >= start + WINDOW_S:
                            break
                        began = time.monotonic() - start
                        if client:
                            batch = client_batch(index)
                            parent = flow_batch(index, auxiliary=0, base_ns=base_ns)[0]
                            context = trace.SpanContext(
                                int(parent.key[0], 16),
                                int(parent.key[1], 16),
                                False,
                                trace.TraceFlags(trace.TraceFlags.SAMPLED),
                            )
                            with trace.use_span(trace.NonRecordingSpan(context)):
                                emit_client_observations(
                                    tracer,
                                    batch,
                                    user_hash=hashlib.sha256(
                                        f"synthetic-account-{index % ACCOUNTS}".encode()
                                    ).hexdigest(),
                                )
                            count, size, accepted = 3, len(batch.model_dump_json().encode()), True
                        else:
                            spans = server_batch(index, base_ns)
                            size = len(encode_spans(spans))
                            accepted = harness.post(spans) == 200
                            server.extend(spans)
                            count = len(spans)
                        offers["client" if client else "server"].append(
                            Offer(
                                index,
                                scheduled,
                                began,
                                time.monotonic() - start,
                                count,
                                size,
                                accepted,
                            )
                        )
                except Exception as error:
                    errors.append(("client_" if client else "server_") + type(error).__name__)

            with observe_logs(harness) as captured_logs:
                producers = [threading.Thread(target=produce, args=(False,))]
                if composed:
                    producers.append(threading.Thread(target=produce, args=(True,)))
                for producer in producers:
                    producer.start()
                for producer in producers:
                    producer.join(timeout=WINDOW_S + 15)
                    assert not producer.is_alive(), "producer did not finish"
                time.sleep(max(0, start + WINDOW_S - time.monotonic()))
                receipt["drain_started_utc_s"] = time.time()
                receipt["sdk_flush_completed"] = provider.force_flush(timeout_millis=30000)
                client_spans = decode_spans(
                    sdk_encode(memory.get_finished_spans()).SerializeToString()
                )
                expected = {span.key for span in [*server, *client_spans]}
                wait_until(
                    lambda: True if expected <= {span.key for span in harness.received()} else None,
                    "composition captured trace IDs",
                    90,
                )
                wait_until(
                    lambda: True if backend_ids(harness, expected) == expected else None,
                    "composition persisted trace IDs",
                    120,
                )
                ci_receipt: dict[str, Any] = {}
                if composed:
                    wait_until(
                        lambda: True if (directory / "ci/ci-receipt.json").exists() else None,
                        "CI process receipt",
                        30,
                    )
                    ci_receipt = json.loads((directory / "ci/ci-receipt.json").read_text())
                    expected_logs = ci_receipt["expected_ids"]
                    wait_until(
                        lambda: (
                            True
                            if set(backend_counts(harness, expected_logs, logs=True))
                            == set(expected_logs)
                            else None
                        ),
                        "composition persisted CI log IDs",
                        120,
                    )
                else:
                    expected_logs = []
                harness.wait_for_sent(len(expected), timeout_s=30)
                samples.append(pipeline_snapshot(harness.snapshot()))
                receipt["drain_finished_utc_s"] = time.time()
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
                slis = {}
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
                receipt["server_corpus_sha256"] = hashlib.sha256(encode_spans(server)).hexdigest()
                receipt["ci"] = ci_receipt
                receipt["sdk_exports"] = exporter.results
                assert receipt["sdk_flush_completed"] is True
                assert all(result["result"] == "SUCCESS" for result in exporter.results)
                assert not snapshot_problems(samples, composed=composed)
                for signal, count in (("traces", len(expected)), ("logs", len(expected_logs))):
                    if count:
                        observed = samples[-1]["signals"][signal]
                        assert observed["accepted"] == observed["sent"] == count
                # Variable-sized server sentinels are checked separately from the 1200 cadence.
                normalized = [replace(offer, count=1) for offer in offers["server"]]
                assert not cadence_problems(
                    normalized, batches=MAIN_BATCHES, batch_size=1, window_s=WINDOW_S
                )
                if composed:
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
                        value["memory_events"]["oom_kill"] == 0 for value in ci_receipt["samples"]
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
                    assert details["State"]["OOMKilled"] is False and details["RestartCount"] == 0
                    assert details["State"]["ExitCode"] == 0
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
                watch.finish()
                receipt["consumer_coverage"] = asdict(watch.coverage)
                receipt["external_consumers"] = watch.external_consumers()
                assert watch.coverage.state == "complete"
                watch = None
                receipt["status"] = "passed_synthetic_envelope"
    except BaseException as error:
        receipt["failure_type"] = type(error).__name__
        raise
    finally:
        stopped.set()
        if "sampler" in locals():
            sampler.join(timeout=5)
        if watch is not None:
            watch.finish()
            receipt["consumer_coverage"] = asdict(watch.coverage)
            receipt["external_consumers"] = watch.external_consumers()
        provider.shutdown()
        if ci is not None:
            wrapped = ci.get_wrapped_container()
            logs = wrapped.logs()
            (directory / "ci-process.log").write_bytes(logs)
            ci.stop()
        receipt["offers"] = {
            name: [asdict(offer) for offer in values] for name, values in offers.items()
        }
        receipt["collector_samples"] = samples
        receipt["errors"] = errors
        write_json(directory / "receipt.json", receipt)
    return receipt


def test_envelope_respects_account_quota_and_real_ci_codec() -> None:
    assert MAIN_BATCHES / ACCOUNTS == 30
    assert sum(len(client_batch(index).events) for index in range(MAIN_BATCHES)) == 3600
    from goblinshift.entrypoints.ci_telemetry.otlp import encode_batch

    events = ci_events(datetime.now(UTC))
    assert len(events) == len({event.event_id for event in events}) == CI_EVENTS
    assert all(len(encode_batch(events[i : i + 32])) <= 65536 for i in range(0, CI_EVENTS, 32))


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


def test_missing_pipeline_evidence_is_not_zero() -> None:
    assert snapshot_problems([], composed=True) == ["missing_collector_samples"]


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
