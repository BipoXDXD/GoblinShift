"""Baseline local integral: corpus sintético, recursos fixos e decisão auditável.

Executar da raiz: ``uv run --no-sync python -m tests.openobserve.collector_baseline``.
Não instala dependências, muda o Collector, escolhe percentual ou contém dados de produção.
"""

import argparse
import gc
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any, Literal

# O CLI usa também o pacote de operação do host; pytest já inclui deploy/ no pythonpath.
ROOT = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "deploy"))

from docker.client import from_env  # type: ignore[import-not-found]  # noqa: E402
from docker.errors import DockerException as DockerException  # type: ignore[import-not-found]  # noqa: E402
from testcontainers.core.container import Reaper  # noqa: E402
from testcontainers.core.labels import LABEL_SESSION_ID, SESSION_ID  # noqa: E402

from openobserve.catalog import DISK_STREAM  # noqa: E402
from tests.openobserve.collector_harness import (  # noqa: E402
    MAX_BODY,
    CapturedSpan,
    CollectorHarness,
    CollectorSnapshot,
    SpanKey,
    collector_runtime,
    encode_spans,
)
from tests.openobserve.conftest import (  # noqa: E402
    COLLECTOR_CONFIG,
    CREDENTIALS,
    DOWNLOAD_ROUTE,
    OTLP_TOKEN,
    RUNS_ROUTE,
    compose_image,
    now_us,
    wait_until,
)

type SpanClass = Literal["essential", "auxiliary", "unknown"]
type State = Literal["complete", "error", "interrupted"]
SQL_SCOPE = "opentelemetry.instrumentation.sqlalchemy"
# Catálogo SINTÉTICO capturado em T2, não inventário completo do SDK PostgreSQL.
SQL_ATTRIBUTES = {"main": bool, "db.system": str, "db.statement": str, "db.operation": str}
ESSENTIAL_NAMES = frozenset(
    {
        f"POST {RUNS_ROUTE}",
        f"GET {DOWNLOAD_ROUTE}",
        "api.saturation",
        "attempt",
        "run.finished",
        "maintenance.cycle",
    }
)
SCENARIOS = (
    "idle",
    "mixed",
    "flow_no_aux",
    "flow_aux",
    "error_majority",
    "large_batch",
    "late_main",
    "pressure",
    "destination_503",
    "ack_lost",
)
GATES = ("T1", "T2", "openobserve_full", "ruff", "format", "mypy", "lint_imports")
CLASSES: tuple[SpanClass, ...] = ("essential", "auxiliary", "unknown")
REQUIRED_OBSERVATIONS = (
    "cgroup_bytes",
    "rss_bytes",
    "heap_bytes",
    "cpu_ns",
    "throttled_ns",
    "queue_trace_size",
    "queue_trace_capacity",
    "accepted_spans",
    "refused_spans",
    "sent_spans",
    "trace_in_flight",
    "http_requests",
)
FAULT_SCENARIOS = {"pressure", "destination_503", "ack_lost"}
FLOW_SCENARIOS = {"flow_no_aux", "flow_aux", "error_majority"}
FLOW_RATE_HZ = 20
FLOW_WINDOW_S = 60.0
FLOW_EVENTS = 1200
FLOW_MAX_IN_FLIGHT = 4
# Um slot de oferta (50 ms), ~0,083% da janela; não é uma taxa menor substituta.
FLOW_SLOT_S = 1 / FLOW_RATE_HZ
FLOW_MAX_SINGLE_LATENESS_S = 0.5
FLOW_MAX_OVER_SLOT_RATIO = 0.01
FLOW_NUMERIC_EPSILON_S = 1e-6
EXPECTED_COUNTS = {
    "idle": (0, 0, 0),
    "mixed": (10, 20, 0),
    "flow_no_aux": (1200, 0, 0),
    "flow_aux": (1200, 19200, 0),
    "error_majority": (20400, 0, 20),
    "large_batch": (0, 2048, 0),
    "late_main": (3, 2, 0),
    "destination_503": (2, 1, 0),
    "ack_lost": (1, 1, 0),
}
WORK = ROOT / ".superpowers/sdd/2026-12-04-observabilidade/collector-work"


def _counts() -> dict[SpanClass, int]:
    return dict.fromkeys(CLASSES, 0)


@dataclass(frozen=True)
class Observation:
    state: Literal["observed", "not_emitted", "unavailable"]
    value: int | float | None
    reason_code: str
    source_ref: str


@dataclass(frozen=True)
class GateEvidence:
    status: str
    evidence_sha256: str | None


@dataclass
class ConsumerCoverage:
    state: Literal["complete", "unavailable", "truncated"] = "unavailable"
    method: str = "docker_event_stream_probe_barriers"
    window_started_s: float | None = None
    window_ended_s: float | None = None
    start_barrier_s: float | None = None
    end_barrier_s: float | None = None
    events_seen: int = 0
    event_limit: int = 4096
    own_container_count: int = 0
    running_external_peak_count: int = 0
    reader_finished: bool = False
    reason_codes: list[str] = field(default_factory=list)
    failure_stage: str | None = None
    failure_type: str | None = None


@dataclass
class FlowAttempt:
    submission_started_s: float
    wire_completed_s: float | None = None
    ack_completed_s: float | None = None
    status_code: int | None = None


@dataclass
class FlowOffer:
    index: int
    scheduled_s: float
    prepared_s: float
    submitted_s: float
    started_s: float | None = None
    attempts: list[FlowAttempt] = field(default_factory=list)
    error_code: str | None = None


@dataclass
class _FlowJob:
    offer: FlowOffer
    spans: tuple[CapturedSpan, ...]
    accepted: bool = False
    body_bytes: int = 0


@dataclass
class RoundResult:
    scenario: str
    round: int
    state: State = "error"
    duration_s: float = 0
    expected: dict[SpanClass, int] = field(default_factory=_counts)
    received_unique: dict[SpanClass, int] = field(default_factory=_counts)
    serialized_bytes: dict[SpanClass, int] = field(default_factory=_counts)
    corpus_sha256: str | None = None
    drain_s: float | None = None
    backend_query_latency_s: float | None = None
    essential_missing: int = 0
    unknown_missing: int = 0
    body_mismatches: int = 0
    unaccounted: int = 0
    duplicates: int = 0
    refused_ingress: int = 0
    refused_requests: int = 0
    pending_after: int = 0
    deliberately_sampled: int = 0
    oom: bool = False
    restarts: int = 0
    snapshots: list[dict[str, Observation]] = field(default_factory=list)
    snapshot_elapsed_s: list[float] = field(default_factory=list)
    missing_observations: list[str] = field(default_factory=list)
    completed_503_attempts: int = 0
    ack_lost_attempts: int = 0
    offered_events: int = 0
    offered_duration_s: float = 0
    max_schedule_lateness_s: float = 0
    flow_offers: list[FlowOffer] = field(default_factory=list)
    flow_in_flight_peak: int = 0
    flow_admission_rejections: int = 0
    offer_started_s: float | None = None
    offer_closed_s: float | None = None
    last_wire_completed_s: float | None = None
    last_ack_completed_s: float | None = None
    drain_started_s: float | None = None
    time_to_backend_after_offer_s: float | None = None
    late_arrival_s: float | None = None
    filesystem_metrics_observed: bool | None = None
    actual_limits: dict[str, int] = field(default_factory=dict)
    resource_receipt_sha256: str | None = None
    ingress_serialized_bytes: int = 0
    metric_deltas: dict[str, Observation] = field(default_factory=dict)
    external_consumers: list[dict[str, Any]] = field(default_factory=list)
    last_ingress_monotonic_s: float | None = None
    time_to_backend_after_last_ingress_s: float | None = None
    memory_preflight: dict[str, Any] = field(default_factory=dict)
    effective_platform: str | None = None
    collector_image_id: str | None = None
    consumer_coverage: ConsumerCoverage | None = None


@dataclass(frozen=True)
class SamplingDecision:
    status: Literal["keep_all", "investigate_auxiliary", "inconclusive"]
    reason_codes: list[str]
    sampling_percentage: None = None


@dataclass
class BaselineReport:
    schema_version: int = 2
    state: State = "error"
    started_at_utc: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    source: dict[str, Any] = field(default_factory=dict)
    requested_rounds: int = 3
    corpus_base_ns: int = field(default_factory=lambda: time.time_ns() - 60_000_000_000)
    capacity_isolated: bool = False
    external_consumers: list[dict[str, Any]] = field(default_factory=list)
    gates: dict[str, GateEvidence] = field(default_factory=dict)
    rounds: list[RoundResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    preflight: dict[str, Any] = field(default_factory=dict)
    failure_site: dict[str, str | int] = field(default_factory=dict)
    provenance: dict[str, Any] = field(
        default_factory=lambda: {
            "synthetic": True,
            "source_sampling": "ALWAYS_ON",
            "sampler": "none",
            "inclusion_probability": 1.0,
            "catalog": "synthetic_T2_closed",
        }
    )


def classify_span(span: CapturedSpan) -> SpanClass:
    attrs = span.attributes
    if (
        attrs.get("main") is True
        or span.name in ESSENTIAL_NAMES
        or span.status == "ERROR"
        or any(k.startswith(("alert.", "slo.")) for k in attrs)
    ):
        return "essential"
    if (
        span.scope == SQL_SCOPE
        and attrs.get("db.system") == "postgresql"
        and ("main" not in attrs or attrs["main"] is False)
        and all(k in SQL_ATTRIBUTES and type(v) is SQL_ATTRIBUTES[k] for k, v in attrs.items())
    ):
        return "auxiliary"
    return "unknown"


def _missing(result: RoundResult) -> list[str]:
    missing = list(result.missing_observations)
    if not result.snapshots:
        return [*missing, "snapshots"]
    required: Sequence[str] = REQUIRED_OBSERVATIONS
    if result.scenario == "idle":
        required = required[:7]  # sem traces de carga, contadores de spans podem não existir
    for name in required:
        observation = result.snapshots[-1].get(name)
        if observation is None or observation.state != "observed" or observation.value is None:
            missing.append(name)
    if result.drain_s is None or (
        result.scenario != "idle" and result.backend_query_latency_s is None
    ):
        missing.append("delivery_timing")
    if result.scenario == "idle" and result.filesystem_metrics_observed is not True:
        missing.append("filesystem_metrics")
    return missing


def _deficit(result: RoundResult) -> bool:
    enqueue = result.snapshots[-1].get("enqueue_failed_spans") if result.snapshots else None
    refused = result.snapshots[-1].get("refused_spans") if result.snapshots else None
    return (
        result.refused_ingress > 0
        or (refused is not None and refused.value is not None and refused.value > 0)
        or (enqueue is not None and enqueue.value is not None and enqueue.value > 0)
        or (result.drain_s is not None and result.drain_s > 60)
    )


def _workload_demonstrated(result: RoundResult) -> bool:
    duration, lateness = result.offered_duration_s, result.max_schedule_lateness_s
    if not (
        result.offered_events == FLOW_EVENTS
        and isfinite(duration)
        and isfinite(lateness)
        and FLOW_WINDOW_S - FLOW_NUMERIC_EPSILON_S
        <= duration
        <= FLOW_WINDOW_S + FLOW_SLOT_S + FLOW_NUMERIC_EPSILON_S
        and 0 <= lateness <= FLOW_MAX_SINGLE_LATENESS_S + FLOW_NUMERIC_EPSILON_S
        and result.flow_admission_rejections == 0
        and 1 <= result.flow_in_flight_peak <= FLOW_MAX_IN_FLIGHT
        and len(result.flow_offers) == FLOW_EVENTS
    ):
        return False
    start, closed = result.offer_started_s, result.offer_closed_s
    if (
        start is None
        or closed is None
        or not isfinite(start)
        or not isfinite(closed)
        or abs(closed - start - duration) > FLOW_NUMERIC_EPSILON_S
    ):
        return False
    measured = []
    for index, offer in enumerate(result.flow_offers):
        if (
            offer.index != index
            or offer.error_code is not None
            or offer.started_s is None
            or not isfinite(offer.scheduled_s)
            or not offer.attempts
            or offer.attempts[-1].status_code != 200
            or any(a.status_code not in {429, 503} for a in offer.attempts[:-1])
            or abs(offer.scheduled_s - (start + index / FLOW_RATE_HZ)) > FLOW_NUMERIC_EPSILON_S
        ):
            return False
        previous = offer.scheduled_s
        for stamp in (offer.prepared_s, offer.submitted_s, offer.started_s):
            if not isfinite(stamp) or stamp + FLOW_NUMERIC_EPSILON_S < previous:
                return False
            previous = stamp
        for attempt in offer.attempts:
            if attempt.status_code not in {200, 429, 503}:
                return False
            for observed in (
                attempt.submission_started_s,
                attempt.wire_completed_s,
                attempt.ack_completed_s,
            ):
                if (
                    observed is None
                    or not isfinite(observed)
                    or observed + FLOW_NUMERIC_EPSILON_S < previous
                ):
                    return False
                previous = observed
        first_wire = offer.attempts[0].wire_completed_s
        assert first_wire is not None
        if first_wire > closed + FLOW_NUMERIC_EPSILON_S:
            return False
        measured.append(max(0, first_wire - offer.scheduled_s))
    over_slot = sum(1 for item in measured if item > FLOW_SLOT_S + FLOW_NUMERIC_EPSILON_S)
    if over_slot > int(FLOW_EVENTS * FLOW_MAX_OVER_SLOT_RATIO):
        return False
    return abs(max(measured) - lateness) <= FLOW_NUMERIC_EPSILON_S


def _coverage_valid(coverage: ConsumerCoverage | None) -> bool:
    if coverage is None:
        return False
    times = (
        coverage.start_barrier_s,
        coverage.window_started_s,
        coverage.window_ended_s,
        coverage.end_barrier_s,
    )
    return (
        coverage.state == "complete"
        and coverage.method == "docker_event_stream_probe_barriers"
        and not coverage.reason_codes
        and coverage.failure_stage is None
        and coverage.failure_type is None
        and coverage.reader_finished
        and coverage.own_container_count >= 2
        and coverage.event_limit > 0
        and 2 <= coverage.events_seen <= coverage.event_limit
        and all(t is not None and isfinite(t) for t in times)
        and coverage.start_barrier_s is not None
        and coverage.window_started_s is not None
        and coverage.window_ended_s is not None
        and coverage.end_barrier_s is not None
        and coverage.start_barrier_s
        <= coverage.window_started_s
        <= coverage.window_ended_s
        <= coverage.end_barrier_s
    )


def _round_coverage_valid(result: RoundResult) -> bool:
    coverage = result.consumer_coverage
    if not _coverage_valid(coverage) or coverage is None:
        return False
    start, end = coverage.window_started_s, coverage.window_ended_s
    if start is None or end is None or result.drain_s is None:
        return False
    required = result.offered_duration_s if result.scenario in FLOW_SCENARIOS else 0
    if end - start + FLOW_NUMERIC_EPSILON_S < max(required, result.drain_s):
        return False
    if sum(result.expected.values()):
        last = result.drain_started_s
        if last is None:
            last = result.last_ingress_monotonic_s
        return (
            last is not None
            and start <= last <= end
            and last + result.drain_s <= end + FLOW_NUMERIC_EPSILON_S
        )
    return True


def decide_reduction(report: BaselineReport) -> SamplingDecision:
    reasons = set(report.errors)
    hashes = report.source.get("file_hashes", {})
    if (
        not hashes
        or report.source.get("manifest_sha256")
        != hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        or not report.source.get("collector_image")
        or not report.source.get("openobserve_image")
    ):
        reasons.add("source_mismatch")
    if (
        report.provenance.get("source_sampling") != "ALWAYS_ON"
        or report.provenance.get("sampler") != "none"
        or report.provenance.get("inclusion_probability") != 1.0
    ):
        reasons.add("source_mismatch")
    if report.state != "complete":
        reasons.add("incomplete_report")
    coverage = Counter((r.scenario, r.round) for r in report.rounds)
    if coverage != Counter((s, n) for s in SCENARIOS for n in range(1, 4)):
        reasons.add("missing_round")
    if set(report.gates) != set(GATES) or any(
        g.status != "passed" or not g.evidence_sha256 for g in report.gates.values()
    ):
        reasons.add("gate_failed")
    for result in report.rounds:
        if result.scenario in FLOW_SCENARIOS and not _workload_demonstrated(result):
            reasons.add("workload_not_demonstrated")
        prescribed = EXPECTED_COUNTS.get(result.scenario)
        if prescribed is not None and tuple(result.expected.get(c) for c in CLASSES) != prescribed:
            reasons.add("matrix_count_mismatch")
        if result.scenario == "pressure" and (
            result.expected["essential"] < 2
            or result.expected["unknown"] != 0
            or result.expected["auxiliary"] != (result.expected["essential"] - 1) * 2048
            or result.refused_ingress < 2049
        ):
            reasons.add("matrix_count_mismatch")
        if result.state != "complete":
            reasons.add("incomplete_report")
        if _missing(result):
            reasons.add("missing_observation")
        if result.oom or result.restarts:
            reasons.add("oom_or_restart")
        if result.actual_limits != {
            "Memory": 268_435_456,
            "NanoCpus": 250_000_000,
            "PidsLimit": 64,
        }:
            reasons.add("resource_mismatch")
        if (
            result.effective_platform not in {"linux/arm64", "linux/amd64"}
            or not result.collector_image_id
        ):
            reasons.add("missing_observation")
        if result.snapshots:
            queue = result.snapshots[-1].get("queue_trace_size")
            if queue is not None and queue.value is not None and queue.value != 0:
                reasons.add("undrained_queue")
        if result.essential_missing or result.unknown_missing:
            reasons.add("protected_loss")
        if (
            result.unaccounted
            or result.pending_after
            or result.body_mismatches
            or result.expected != result.received_unique
            or result.deliberately_sampled
        ):
            reasons.add("unaccounted")
        if result.scenario == "error_majority" and _deficit(result):
            reasons.add("protected_deficit")
        if result.scenario not in {*FAULT_SCENARIOS, "flow_aux", "error_majority"} and _deficit(
            result
        ):
            reasons.add("unattributed_deficit")
    if reasons:
        return SamplingDecision("inconclusive", sorted(reasons))
    auxiliary = [r for r in report.rounds if r.scenario == "flow_aux"]
    if all(_deficit(r) for r in auxiliary):
        if not all(_round_coverage_valid(r) for r in report.rounds):
            return SamplingDecision("inconclusive", ["monitoring_incomplete"])
        if (
            not report.capacity_isolated
            or report.external_consumers
            or any(r.external_consumers for r in report.rounds)
        ):
            return SamplingDecision("inconclusive", ["external_contention", "unattributed_deficit"])
        return SamplingDecision("investigate_auxiliary", ["auxiliary_attributed_deficit"])
    if any(_deficit(r) for r in auxiliary):
        return SamplingDecision("inconclusive", ["unattributed_deficit"])
    return SamplingDecision("keep_all", ["within_budget"])


def report_json(report: BaselineReport) -> str:
    return (
        json.dumps(
            {**asdict(report), "decision": asdict(decide_reduction(report))},
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preflight() -> dict[str, Any]:
    free = shutil.disk_usage(ROOT).free
    peak, margin = 10_000_000_000, 12_000_000_000
    swap = "unavailable"
    if platform.system() == "Darwin":
        swap = subprocess.run(
            ["/usr/sbin/sysctl", "vm.swapusage"], check=True, capture_output=True, text=True
        ).stdout.strip()
    return {
        "at_utc": datetime.now(UTC).isoformat(),
        "free_bytes": free,
        "phase_peak_bytes": peak,
        "margin_bytes": margin,
        "reserve_bytes": free - peak - margin,
        "swap": swap,
        "basis": "cached_images_T2_observed_plus_ingestion_temporary_swap_uncertainty",
    }


def _memory_checkpoint() -> dict[str, Any]:
    """Nenhum runtime novo sob baixa memória; monitor autorizado pertence ao root."""
    path = WORK.parent / "memory-samples.jsonl"
    deadline = time.monotonic() + 60
    while True:
        if not path.exists():
            raise RuntimeError("memory_monitor_unavailable")
        # O arquivo é append-only; uma última linha em escrita não é amostra válida.
        rows = path.read_text().splitlines()
        sample = None
        for line in reversed(rows):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("docker_vm_kib"):
                sample = row
                break
        if sample is not None:
            age = (datetime.now(UTC) - datetime.fromisoformat(sample["at"])).total_seconds()
            available = int(sample["docker_vm_kib"]["MemAvailable"]) * 1024
            # 800 MiB de caps OO/Collector/probe, mais 512 MiB de folga na VM de 3 GiB.
            if age <= 45 and available >= 1312 * 1024 * 1024:
                return {
                    "at_utc": sample["at"],
                    "vm_available_bytes": available,
                    "required_bytes": 1312 * 1024 * 1024,
                    "host_swap": sample["swap"],
                    "source": "root_memory_monitor",
                }
        if time.monotonic() >= deadline:
            raise RuntimeError("memory_headroom_not_observed")
        time.sleep(1)


def _source() -> dict[str, Any]:
    names = [
        "compose.yaml",
        "deploy/coolify/infra.json",
        "docker/otel-collector/config.yaml",
        "src/goblinshift/platform/telemetry.py",
        "uv.lock",
        "tests/openobserve/collector_harness.py",
        "tests/openobserve/conftest.py",
        "tests/openobserve/collector_baseline.py",
        "tests/openobserve/test_collector_baseline.py",
        "tests/openobserve/test_collector_preservation.py",
        "tests/test_ci_host_python.py",
    ]
    hashes = {name: _sha(ROOT / name) for name in names}
    requested_arch = "arm64" if platform.machine() == "arm64" else "amd64"
    return {
        "identity_kind": "source_manifest_sha256",
        "head_sha": None,
        "manifest_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        "file_hashes": hashes,
        "collector_image": compose_image("otel-collector"),
        "openobserve_image": compose_image("openobserve"),
        "config_sha256": _sha(COLLECTOR_CONFIG),
        "requested_platform_from_host": f"linux/{requested_arch}",
        "corpus_recipe_sha256": hashlib.sha256(
            json.dumps(
                {
                    "scenarios": SCENARIOS,
                    "rounds": 3,
                    "rate": 20,
                    "seconds": 60,
                    "auxiliary": [0, 16],
                    "generator_sha256": hashes["tests/openobserve/collector_baseline.py"],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest(),
    }


def _load_gates() -> dict[str, GateEvidence]:
    path = WORK / "t3-gates.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    result = {}
    for name, entry in raw.items():
        log = (ROOT / entry["log"]).resolve()
        valid = (
            log.is_relative_to(ROOT)
            and log.is_file()
            and _sha(log) == entry["evidence_sha256"]
            and entry["exit_code"] == 0
            and bool(entry["source_hashes"])
            and all(
                (ROOT / p).resolve().is_relative_to(ROOT) and _sha(ROOT / p) == digest
                for p, digest in entry["source_hashes"].items()
            )
        )
        result[name] = GateEvidence("passed" if valid else "failed", entry["evidence_sha256"])
    return result


def _own_container_ids(client: Any) -> set[str]:
    # A sessão é deste processo Python; depois disso a exclusão usa somente IDs completos.
    own = {
        str(c.id)
        for c in client.containers.list(
            sparse=True, filters={"label": f"{LABEL_SESSION_ID}={SESSION_ID}"}
        )
    }
    if Reaper._container is not None:
        own.add(Reaper._container.get_container_id())
    return own


def _running_ids(client: Any) -> set[str]:
    # sparse evita inspect de Args/env de consumidores alheios.
    identities = {str(c.id) for c in client.containers.list(sparse=True)}
    if any(len(i) != 64 or any(c not in "0123456789abcdef" for c in i) for i in identities):
        raise ValueError("invalid_container_identity")
    return identities


def _external_consumers() -> list[dict[str, Any]]:
    client = from_env(timeout=5)
    try:
        return [
            {
                "identity_sha256": hashlib.sha256(identity.encode()).hexdigest(),
                "observed_states": ["snapshot_running"],
            }
            for identity in sorted(_running_ids(client) - _own_container_ids(client))
        ]
    finally:
        client.close()


class ConsumerWatch:
    """Feed ao vivo delimitado por eventos de exec no probe próprio, sem payload persistido."""

    def __init__(
        self,
        client: Any,
        own_ids: set[str],
        probe_id: str,
        *,
        timeout_s: float = 5,
        event_limit: int = 4096,
    ) -> None:
        self.client, self.own_ids, self.probe_id = client, own_ids, probe_id
        self.timeout_s = timeout_s
        self.coverage = ConsumerCoverage(event_limit=event_limit, own_container_count=len(own_ids))
        self._stream: Any = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._finish_lock = threading.Lock()
        self._finished = False
        self._phase = "start"
        self._errors: set[str] = set()
        self._signals: dict[str, threading.Event] = {}
        self._marks: dict[str, float] = {}
        self._external: dict[str, set[str]] = {}
        self._thread = threading.Thread(target=self._read, daemon=True)

    def _failure(self, stage: str, error: Exception | str) -> None:
        # Campos fechados: nunca persistir mensagem, traceback ou nome de tipo arbitrário.
        kind = error if isinstance(error, str) else type(error).__name__
        if kind not in {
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
        }:
            kind = "unrecognized_exception_type"
        with self._lock:
            if self.coverage.failure_stage is None:
                self.coverage.failure_stage, self.coverage.failure_type = stage, kind

    def _snapshot(self) -> None:
        identities = _running_ids(self.client) - self.own_ids
        with self._lock:
            self.coverage.running_external_peak_count = max(
                self.coverage.running_external_peak_count, len(identities)
            )
            for identity in identities:
                self._add_external(identity, "snapshot_running")

    def _add_external(self, identity: str, state: str) -> None:
        # Chamado sob _lock; cap global de identidades, incluindo os dois snapshots.
        digest = hashlib.sha256(identity.encode()).hexdigest()
        if digest not in self._external and len(self._external) >= self.coverage.event_limit:
            self._errors.add("consumer_limit_reached")
            return
        self._external.setdefault(digest, set()).add(state)

    def _observe(self, event: Any) -> None:
        with self._lock:
            self.coverage.events_seen += 1
            if self.coverage.events_seen > self.coverage.event_limit:
                self._errors.add("event_limit_reached")
        if not isinstance(event, dict) or event.get("Type") != "container":
            self._errors.add("invalid_event")
            return
        actor = event.get("Actor", {})
        identity, raw_action = actor.get("ID"), event.get("Action")
        if (
            not isinstance(identity, str)
            or len(identity) != 64
            or any(c not in "0123456789abcdef" for c in identity)
            or not isinstance(raw_action, str)
        ):
            self._errors.add("invalid_event")
            return
        action = raw_action.partition(":")[0]
        # Não guardar o Action cru: exec_create/exec_start podem incluir o comando.
        state = (
            action
            if action
            in {
                "start",
                "die",
                "stop",
                "destroy",
                "create",
                "pause",
                "unpause",
                "restart",
                "kill",
                "oom",
                "update",
            }
            else "activity"
        )
        with self._lock:
            if identity == self.probe_id and action == "exec_die":
                marker = actor.get("Attributes", {}).get("execID")
                if isinstance(marker, str) and marker in self._signals:
                    self._marks[marker] = time.monotonic()
                    self._signals[marker].set()
            if self.coverage.events_seen > self.coverage.event_limit:
                self._errors.add("event_limit_reached")
                return
            if identity not in self.own_ids:
                self._add_external(identity, state)

    def _read(self) -> None:
        stage = "event_stream_open"
        try:
            # Sem consulta retrospectiva: o Docker conserva somente os últimos 256 eventos.
            self._stream = self.client.events(decode=True, filters={"type": "container"})
            self._ready.set()
            stage = "event_stream_read"
            if self._stop.is_set():
                self._stream.close()
                return
            for event in self._stream:
                if self._stop.is_set():
                    break
                self._observe(event)
        except Exception as error:
            self._failure(stage, error)
            self._errors.add("event_stream_failed")
        finally:
            if not self._stop.is_set():
                self._failure(stage, "stream_incomplete")
                self._errors.add("unexpected_eof")
            self._ready.set()

    def _marker(self) -> float | None:
        # Um único orçamento inclui criação, start, inspect e evento; None não é término.
        deadline = time.monotonic() + self.timeout_s
        stage = f"{self._phase}_marker_create"
        try:
            identifier = self.client.api.exec_create(
                self.probe_id, ["true"], stdout=False, stderr=False
            )["Id"]
            if not isinstance(identifier, str):
                raise ValueError("invalid_marker")
            signal = threading.Event()
            with self._lock:
                self._signals[identifier] = signal
            stage = f"{self._phase}_marker_start"
            if time.monotonic() < deadline:
                self.client.api.exec_start(identifier, detach=True)
            terminal = False
            while time.monotonic() < deadline:
                stage = f"{self._phase}_marker_inspect"
                status = self.client.api.exec_inspect(identifier)
                code, running = status.get("ExitCode"), status.get("Running")
                if code is not None and (type(code) is not int or type(running) is not bool):
                    self._failure(stage, "marker_invalid_exit")
                    raise RuntimeError("marker_failed")
                terminal = code is not None and running is False
                if terminal and code != 0:
                    self._failure(stage, "marker_nonzero_exit")
                    raise RuntimeError("marker_failed")
                with self._lock:
                    mark, errors = self._marks.get(identifier), bool(self._errors)
                if errors:
                    return None
                now = time.monotonic()
                if terminal and mark is not None and now < deadline and mark < deadline:
                    return mark
                stage = f"{self._phase}_marker_wait"
                remaining = deadline - now
                if remaining > 0:
                    # Um evento já recebido não pode transformar inspect pendente em busy loop.
                    (self._stop if signal.is_set() else signal).wait(min(0.01, remaining))
            self._failure(stage, "marker_event_timeout" if terminal else "marker_pending_timeout")
            self._errors.add("barrier_timeout")
            return None
        except Exception as error:
            self._failure(stage, error)
            raise

    def start(self) -> None:
        self._thread.start()
        stage = "start_connect"
        try:
            if not self._ready.wait(self.timeout_s) or self._stream is None:
                self._errors.add("connect_failed")
            else:
                stage = "start_snapshot"
                self._snapshot()
                stage = "start_marker_create"
                self.coverage.start_barrier_s = self._marker()
        except Exception as error:
            self._failure(stage, error)
            self._errors.add("watch_start_failed")
        self.coverage.window_started_s = time.monotonic()

    def finish(self) -> None:
        # Serializa só o encerramento; nenhuma segunda chamada altera o primeiro recibo.
        with self._finish_lock:
            if self._finished:
                return
            self._finished = True
            self._finish()

    def _finish(self) -> None:
        self._phase = "finish"
        self.coverage.window_ended_s = time.monotonic()
        stage = "finish_snapshot"
        try:
            self._snapshot()
            if self.coverage.start_barrier_s is not None:
                stage = "finish_marker_create"
                self.coverage.end_barrier_s = self._marker()
        except Exception as error:
            self._failure(stage, error)
            self._errors.add("watch_finish_failed")
        self._stop.set()
        try:
            if self._stream is not None:
                self._stream.close()
        except Exception as error:
            self._failure("stream_close", error)
            self._errors.add("stream_close_failed")
        self._thread.join(timeout=self.timeout_s)
        self.coverage.reader_finished = not self._thread.is_alive()
        if not self.coverage.reader_finished:
            self._failure("reader_join", "stream_incomplete")
            self._errors.add("reader_not_stopped")
        try:
            self.client.close()
        except Exception as error:
            self._failure("client_close", error)
            self._errors.add("client_close_failed")
        errors = self._errors.copy()
        self.coverage.reason_codes = sorted(errors)
        if errors & {"event_limit_reached", "consumer_limit_reached"}:
            self.coverage.state = "truncated"
        elif not errors:
            self.coverage.state = "complete"
            if not _coverage_valid(self.coverage):
                self.coverage.state = "unavailable"
                self.coverage.reason_codes = ["window_not_bracketed"]

    def external_consumers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"identity_sha256": digest, "observed_states": sorted(states)}
                for digest, states in sorted(self._external.items())
            ]


def _start_consumer_watch(result: RoundResult, harness: CollectorHarness) -> ConsumerWatch | None:
    result.consumer_coverage = ConsumerCoverage(reason_codes=["watch_setup_failed"])
    client: Any = None
    try:
        # Resolver recursos próprios antes de conectar; dublês leves não precisam de Docker.
        probe_id = harness.probe.get_container_id()
        collector_id = harness.container.get_container_id()
        client = from_env(timeout=5)
        own_ids = _own_container_ids(client) | {probe_id, collector_id}
        watch = ConsumerWatch(client, own_ids, probe_id)
        watch.start()
        result.consumer_coverage = watch.coverage
        return watch
    except Exception:
        if client is not None:
            try:
                client.close()
            except Exception:
                result.consumer_coverage.reason_codes.append("client_close_failed")
        return None


def _deltas(result: RoundResult) -> None:
    if not result.snapshots:
        return
    first, last = result.snapshots[0], result.snapshots[-1]
    for name in (
        "cpu_ns",
        "throttled_ns",
        "accepted_spans",
        "refused_spans",
        "sent_spans",
        "send_failed_spans",
        "enqueue_failed_spans",
        "http_requests",
        "http_body_bytes_all_signals",
    ):
        before, after = first.get(name), last.get(name)
        if (
            before is not None
            and after is not None
            and before.value is not None
            and after.value is not None
            and after.value >= before.value
        ):
            result.metric_deltas[name] = Observation(
                "observed", after.value - before.value, "measured_delta", after.source_ref
            )
        else:
            result.metric_deltas[name] = Observation(
                "unavailable", None, "counter_not_observed_at_both_endpoints", "collector_metrics"
            )


def _span(
    index: int,
    name: str,
    attrs: Mapping[str, Any],
    *,
    base_ns: int,
    trace: str | None = None,
    parent: str | None = None,
    failed: bool = False,
    links: tuple[SpanKey, ...] = (),
) -> CapturedSpan:
    return CapturedSpan(
        (trace or f"{index:032x}", f"{index:016x}"),
        parent,
        name,
        base_ns,
        base_ns + 6_000_000_000,
        "ERROR" if failed else "OK",
        SQL_SCOPE if name == "SELECT" else "goblinshift.baseline.synthetic",
        attrs,
        {"service.name": "goblinshift-api", "deployment.environment": "test"},
        links,
    )


def flow_batch(
    index: int, *, auxiliary: int, failed: bool = False, base_ns: int
) -> list[CapturedSpan]:
    root = _span(
        1_000_000 + index * 100,
        f"POST {RUNS_ROUTE}",
        {"main": True, "http.status_code": 500 if failed else 202},
        base_ns=base_ns,
        failed=failed,
    )
    return [
        root,
        *[
            _span(
                1_000_001 + index * 100 + i,
                "SELECT",
                {"db.system": "postgresql", "db.statement": "SELECT 1", "db.operation": "SELECT"},
                base_ns=base_ns,
                trace=root.key[0],
                parent=root.key[1],
                failed=failed,
            )
            for i in range(auxiliary)
        ],
    ]


def backend_ids(harness: CollectorHarness, expected: set[SpanKey]) -> set[SpanKey]:
    if harness.api is None:
        raise RuntimeError("backend_unavailable")
    ordered = sorted(expected)
    actual: set[SpanKey] = set()
    for start in range(0, len(ordered), 512):
        group = ordered[start : start + 512]
        # IDs só vêm do corpus, em hexadecimal; não entram no relatório final.
        ids = ",".join(f"'{span_id}'" for _, span_id in group)
        rows = harness.api.search(
            f'SELECT trace_id, span_id FROM "{harness.stream}" WHERE span_id IN ({ids})',
            "traces",
            now_us() - 6 * 3600 * 1_000_000,
            now_us() + 60 * 1_000_000,
        )
        actual.update((str(row["trace_id"]), str(row["span_id"])) for row in rows)
    return actual


def _observations(snapshot: CollectorSnapshot) -> dict[str, Observation]:
    values: dict[str, int | float | None] = {
        "cgroup_bytes": snapshot.memory_current_bytes,
        "rss_bytes": snapshot.rss_bytes,
        "heap_bytes": snapshot.heap_alloc_bytes,
        "cpu_ns": snapshot.cpu_usage_ns,
        "throttled_ns": snapshot.throttled_ns,
        "queue_trace_size": snapshot.metric("otelcol_exporter_queue_size", data_type="traces"),
        "queue_trace_capacity": snapshot.metric(
            "otelcol_exporter_queue_capacity", data_type="traces"
        ),
        "trace_in_flight": snapshot.metric(
            "otelcol_exporter_in_flight_requests", data_type="traces"
        ),
        "http_requests": snapshot.metric("http_client_request_duration_count"),
        "http_body_bytes_all_signals": snapshot.metric("http_client_request_body_size_sum"),
        **{
            name: snapshot.metric(f"otelcol_{instrument}")
            for name, instrument in {
                "accepted_spans": "receiver_accepted_spans",
                "refused_spans": "receiver_refused_spans",
                "sent_spans": "exporter_sent_spans",
                "send_failed_spans": "exporter_send_failed_spans",
                "enqueue_failed_spans": "exporter_enqueue_failed_spans",
            }.items()
        },
    }
    result = {}
    for name, value in values.items():
        if value is not None:
            result[name] = Observation(
                "observed",
                value,
                "measured",
                "docker_stats"
                if name in {"cgroup_bytes", "cpu_ns", "throttled_ns"}
                else "collector_metrics",
            )
        elif name in {"send_failed_spans", "enqueue_failed_spans"} and snapshot.metrics:
            result[name] = Observation(
                "not_emitted",
                None,
                "known_terminal_semantics",
                "obs_report_sender.go@v0.162.0"
                if name == "send_failed_spans"
                else "queue/obs_queue.go@v0.162.0",
            )
        else:
            result[name] = Observation(
                "unavailable", None, "required_series_missing", "collector_metrics"
            )
    return result


def _record_snapshot(result: RoundResult, snapshot: CollectorSnapshot, started: float) -> None:
    result.snapshots.append(_observations(snapshot))
    result.snapshot_elapsed_s.append(snapshot.monotonic_s - started)
    result.oom |= snapshot.oom_killed
    result.restarts = max(result.restarts, snapshot.restart_count)
    if (
        snapshot.memory_limit_bytes != 268_435_456
        or snapshot.memory_current_bytes is None
        or snapshot.memory_current_bytes > 268_435_456
    ):
        result.missing_observations.append("memory_limit_or_usage")


def _send(
    harness: CollectorHarness,
    spans: Sequence[CapturedSpan],
    result: RoundResult,
    expected: list[CapturedSpan],
    *,
    deadline: float | None = None,
) -> None:
    body_bytes = len(encode_spans(spans))
    assert body_bytes < MAX_BODY
    limit = deadline if deadline is not None else time.monotonic() + 60
    while True:
        result.ingress_serialized_bytes += body_bytes
        status = harness.post(spans)
        if status == 200:
            result.last_ingress_monotonic_s = time.monotonic()
            expected.extend(spans)
            return
        assert status in {429, 503}, "unexpected_ingress_status"
        result.refused_ingress += len(spans)
        result.refused_requests += 1
        if time.monotonic() >= limit:
            raise TimeoutError("ingress_backpressure_timeout")
        time.sleep(0.5)


def _post_flow_job(harness: CollectorHarness, job: _FlowJob) -> _FlowJob:
    """Estado restrito a um job; retries conservam IDs e a política de _send."""
    offer = job.offer
    offer.started_s = time.monotonic()
    try:
        job.body_bytes = len(encode_spans(job.spans))
        if job.body_bytes >= MAX_BODY:
            offer.error_code = "flow_body_invalid"
            return job
        deadline = time.monotonic() + 60
        while True:
            attempt = FlowAttempt(time.monotonic())
            offer.attempts.append(attempt)

            def written(stamp: float, current: FlowAttempt = attempt) -> None:
                if current.wire_completed_s is not None:
                    raise RuntimeError("duplicate_wire_callback")
                current.wire_completed_s = stamp

            status = harness.post(job.spans, on_wire=written)
            attempt.ack_completed_s = time.monotonic()
            attempt.status_code = status
            job.accepted = status == 200
            if attempt.wire_completed_s is None:
                offer.error_code = "flow_wire_missing"
                return job
            if status == 200:
                return job
            if status not in {429, 503}:
                offer.error_code = "flow_unexpected_status"
                return job
            if time.monotonic() >= deadline:
                offer.error_code = "ingress_backpressure_timeout"
                return job
            time.sleep(0.5)
    except Exception:
        # Mensagens arbitrárias podem conter credenciais ou corpo HTTP.
        offer.error_code = "flow_post_failed"
        return job


def _execute_flow(
    harness: CollectorHarness, result: RoundResult, expected: list[CapturedSpan], base_ns: int
) -> None:
    failed = result.scenario == "error_majority"
    auxiliary = 0 if result.scenario == "flow_no_aux" else 16
    prepared_batches: list[tuple[CapturedSpan, ...]] = []
    for index in range(FLOW_EVENTS):
        spans = flow_batch(index, auxiliary=auxiliary, failed=failed, base_ns=base_ns)
        if failed and index % 60 == 0:
            spans.append(
                _span(9_000_000 + index, "future.producer", {"main": False}, base_ns=base_ns)
            )
        prepared_batches.append(tuple(spans))
    pending: set[Future[_FlowJob]] = set()
    completed: list[_FlowJob] = []
    admission_error = False
    gc_was_enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        started = time.monotonic()
        result.offer_started_s = started
        # O limite inclui jobs esperando worker: nunca há mais de quatro submissões
        # pendentes, apesar da fila interna do executor não impor um cap próprio.
        with ThreadPoolExecutor(max_workers=FLOW_MAX_IN_FLIGHT) as executor:
            for index in range(FLOW_EVENTS):
                scheduled = started + index / FLOW_RATE_HZ
                time.sleep(max(0, scheduled - time.monotonic()))
                done = {future for future in pending if future.done()}
                pending.difference_update(done)
                completed.extend(future.result() for future in done)
                if any(job.offer.error_code for job in completed):
                    break
                if len(pending) == FLOW_MAX_IN_FLIGHT:
                    result.flow_admission_rejections += 1
                    admission_error = True
                    break
                prepared = time.monotonic()
                offer = FlowOffer(index, scheduled, prepared, time.monotonic())
                pending.add(
                    executor.submit(
                        _post_flow_job, harness, _FlowJob(offer, prepared_batches[index])
                    )
                )
                result.flow_in_flight_peak = max(result.flow_in_flight_peak, len(pending))
            else:
                time.sleep(max(0, started + FLOW_WINDOW_S - time.monotonic()))
            # Registrar antes de join/ACK: jobs tardios não prolongam a janela pelo ACK.
            closed = time.monotonic()
        completed.extend(future.result() for future in pending)
    finally:
        if gc_was_enabled:
            gc.enable()
    completed.sort(key=lambda job: job.offer.index)
    result.flow_offers = [job.offer for job in completed]
    first_wires = [
        (job.offer, job.offer.attempts[0].wire_completed_s)
        for job in completed
        if job.offer.attempts and job.offer.attempts[0].wire_completed_s is not None
    ]
    all_wires = [
        attempt.wire_completed_s
        for job in completed
        for attempt in job.offer.attempts
        if attempt.wire_completed_s is not None
    ]
    all_acks = [
        attempt.ack_completed_s
        for job in completed
        for attempt in job.offer.attempts
        if attempt.ack_completed_s is not None
    ]
    result.offered_events = len(first_wires)
    result.offer_closed_s = max([closed, *(stamp for _, stamp in first_wires)])
    result.offered_duration_s = result.offer_closed_s - started
    result.max_schedule_lateness_s = max(
        (max(0, stamp - offer.scheduled_s) for offer, stamp in first_wires), default=0
    )
    result.last_wire_completed_s = max(all_wires, default=None)
    result.last_ack_completed_s = max(all_acks, default=None)
    result.last_ingress_monotonic_s = result.last_ack_completed_s
    for job in completed:
        result.ingress_serialized_bytes += job.body_bytes * len(job.offer.attempts)
        for attempt in job.offer.attempts:
            if attempt.status_code in {429, 503}:
                result.refused_ingress += len(job.spans)
                result.refused_requests += 1
        if job.accepted:
            expected.extend(job.spans)
    result.expected = _counts() | dict(Counter(classify_span(span) for span in expected))
    if admission_error:
        raise RuntimeError("flow_admission_full")
    if any(job.offer.error_code for job in completed):
        raise RuntimeError("flow_job_failed")


def _execute_scenario(
    h: CollectorHarness, r: RoundResult, expected: list[CapturedSpan], base_ns: int | None = None
) -> None:
    if base_ns is None:
        base_ns = time.time_ns() - 60_000_000_000
    if r.scenario == "idle":
        time.sleep(30)
        assert h.api is not None
        wait_until(
            lambda: True if h.api and h.api.stream_fields(DISK_STREAM, "metrics") else None,
            "filesystem metrics no baseline",
            30,
        )
        r.filesystem_metrics_observed = True
    elif r.scenario == "mixed":
        names = [
            f"POST {RUNS_ROUTE}",
            "api.saturation",
            "attempt",
            "run.finished",
            "maintenance.cycle",
        ]
        spans = [
            _span(i + 1, name, {"main": True}, base_ns=base_ns) for i, name in enumerate(names * 2)
        ]
        spans[2] = replace(spans[2], links=(spans[0].key,))
        spans.extend(
            _span(
                100 + i,
                "SELECT",
                {"db.system": "postgresql", "db.statement": "SELECT 1"},
                base_ns=base_ns,
                trace=spans[0].key[0],
                parent=spans[0].key[1],
            )
            for i in range(20)
        )
        _send(h, spans, r, expected)
    elif r.scenario in FLOW_SCENARIOS:
        _execute_flow(h, r, expected, base_ns)
    elif r.scenario == "large_batch":
        spans = [
            _span(
                20_000 + i,
                "SELECT",
                {"db.system": "postgresql", "db.statement": "SELECT 1 " + "x" * 2048},
                base_ns=base_ns,
            )
            for i in range(2048)
        ]
        _send(h, spans, r, expected)
    elif r.scenario == "late_main":
        acceptance = _span(1, f"POST {RUNS_ROUTE}", {"main": True}, base_ns=base_ns)
        parents = [
            _span(2, f"GET {DOWNLOAD_ROUTE}", {"main": True}, base_ns=base_ns),
            _span(3, "attempt", {"main": True}, base_ns=base_ns, links=(acceptance.key,)),
        ]
        children = [
            _span(
                4 + i,
                "SELECT",
                {"db.system": "postgresql"},
                base_ns=base_ns,
                trace=p.key[0],
                parent=p.key[1],
            )
            for i, p in enumerate(parents)
        ]
        _send(h, [acceptance, *children], r, expected)
        wait_until(lambda: True if len(h.received()) >= 3 else None, "filhos antes dos principais")
        arrived = time.monotonic()
        time.sleep(5.05)
        r.late_arrival_s = time.monotonic() - arrived
        assert r.late_arrival_s > 5
        _send(h, parents, r, expected)
    elif r.scenario == "pressure":
        _send(h, [_span(1, "attempt", {"main": True}, base_ns=base_ns)], r, expected)
        h.wait_for_sent(1)
        deadline = time.monotonic() + 90
        h.set_destination_mode("blocked")
        refused: list[CapturedSpan] = []
        try:
            index = 0
            while time.monotonic() < deadline - 30:
                offset = 100_000 + index * 3000
                spans = [
                    _span(offset, "attempt", {"main": True}, base_ns=base_ns),
                    *[
                        _span(
                            offset + i + 1,
                            "SELECT",
                            {
                                "db.system": "postgresql",
                                "db.operation": "SELECT",
                                "db.statement": "SELECT 1 " + "x" * 2048,
                            },
                            base_ns=base_ns,
                        )
                        for i in range(2048)
                    ],
                ]
                body_bytes = len(encode_spans(spans))
                assert body_bytes < MAX_BODY
                r.ingress_serialized_bytes += body_bytes
                status = h.post(spans)
                if status in {429, 503}:
                    r.refused_ingress += len(spans)
                    r.refused_requests += 1
                    refused = spans
                    break
                assert status == 200
                r.last_ingress_monotonic_s = time.monotonic()
                expected.extend(spans)
                snapshot = h.snapshot()
                assert not snapshot.oom_killed and snapshot.restart_count == 0
                index += 1
            assert refused, "pressure_not_observed"
        finally:
            h.set_destination_mode("ok")
        _send(h, refused, r, expected, deadline=deadline)
        wait_until(
            lambda: (
                True if {s.key for s in expected}.issubset({s.key for s in h.received()}) else None
            ),
            "recuperacao da pressao",
            max(0.1, deadline - time.monotonic()),
        )
        assert time.monotonic() < deadline
    elif r.scenario == "destination_503":
        warm = _span(1, "attempt", {"main": True}, base_ns=base_ns)
        _send(h, [warm], r, expected)
        h.wait_for_sent(1)
        attempts = len(h.sink.attempts())
        h.set_destination_mode("unavailable")
        try:
            _send(
                h,
                [
                    _span(2, "attempt", {"main": True}, base_ns=base_ns),
                    _span(3, "SELECT", {"db.system": "postgresql"}, base_ns=base_ns),
                ],
                r,
                expected,
            )
            h.wait_for_attempts(attempts + 2)
            r.completed_503_attempts = sum(
                a.status_code == 503 and a.completed_monotonic_s is not None
                for a in h.sink.attempts()[attempts:]
            )
            assert r.completed_503_attempts >= 2
            assert {s.key for s in h.received()} == {warm.key}
        finally:
            h.set_destination_mode("ok")
    elif r.scenario == "ack_lost":
        h.set_destination_mode("ack_lost")
        try:
            _send(
                h,
                [
                    _span(1, "attempt", {"main": True}, base_ns=base_ns),
                    _span(2, "SELECT", {"db.system": "postgresql"}, base_ns=base_ns),
                ],
                r,
                expected,
            )
            h.wait_for_attempts(1)
        finally:
            h.set_destination_mode("ok")
        h.wait_for_attempts(2)
        wait_until(
            lambda: (
                True
                if all(Counter(s.key for s in h.received())[e.key] >= 2 for e in expected)
                else None
            ),
            "ACK perdido retransmitido",
        )
        r.ack_lost_attempts = sum(
            a.status_code is None and a.completed_monotonic_s is not None for a in h.sink.attempts()
        )
    else:
        raise ValueError("unknown_scenario")


def _run_round(result: RoundResult, directory: Path, *, base_ns: int | None = None) -> None:
    started = time.monotonic()
    expected: list[CapturedSpan] = []
    with collector_runtime(directory, with_openobserve=True) as harness:
        wrapped = harness.container.get_wrapped_container()
        wrapped.reload()
        image = wrapped.image
        result.collector_image_id = str(image.id)
        result.effective_platform = f"{image.attrs['Os']}/{image.attrs['Architecture']}"
        host = wrapped.attrs["HostConfig"]
        result.actual_limits = {k: int(host[k]) for k in ("Memory", "NanoCpus", "PidsLimit")}
        assert result.actual_limits == {
            "Memory": 268_435_456,
            "NanoCpus": 250_000_000,
            "PidsLimit": 64,
        }
        receipt = directory / "runtime-resources.json"
        result.resource_receipt_sha256 = _sha(receipt)
        stopped = threading.Event()

        def sample() -> None:
            while not stopped.is_set():
                try:
                    _record_snapshot(result, harness.snapshot(), started)
                except Exception:
                    result.missing_observations.append("snapshot_failed")
                    return
                stopped.wait(1)

        sampler = threading.Thread(target=sample, daemon=True)
        _record_snapshot(result, harness.snapshot(), started)
        sampler.start()
        watch = _start_consumer_watch(result, harness)
        try:
            _execute_scenario(harness, result, expected, base_ns)
            result.expected = _counts() | dict(Counter(classify_span(s) for s in expected))
            generated = {s.key: s for s in expected}
            drain_started = (
                result.offer_closed_s
                if result.scenario in FLOW_SCENARIOS and result.offer_closed_s is not None
                else result.last_ingress_monotonic_s
            )
            if drain_started is None:
                drain_started = time.monotonic()
            result.drain_started_s = drain_started
            wait_until(
                lambda: (
                    True if set(generated).issubset({s.key for s in harness.received()}) else None
                ),
                "IDs no sink do baseline",
                90,
            )
            wait_until(
                lambda: (
                    True
                    if (s := harness.snapshot()).metric(
                        "otelcol_exporter_queue_size", data_type="traces"
                    )
                    == 0
                    and (
                        result.scenario == "idle"
                        or s.metric("otelcol_exporter_in_flight_requests", data_type="traces") == 0
                    )
                    else None
                ),
                "fila e operacoes de traces drenadas",
                90,
            )
            result.drain_s = time.monotonic() - drain_started
            query_started = time.monotonic()
            actual_backend = set()
            if generated:
                actual_backend = wait_until(
                    lambda: (
                        ids
                        if set(generated).issubset(ids := backend_ids(harness, set(generated)))
                        else None
                    ),
                    "IDs no backend do baseline",
                    90,
                )
                result.backend_query_latency_s = time.monotonic() - query_started
            backend_observed = time.monotonic()
            if result.last_ingress_monotonic_s is not None:
                result.time_to_backend_after_last_ingress_s = (
                    backend_observed - result.last_ingress_monotonic_s
                )
            if result.offer_closed_s is not None:
                result.time_to_backend_after_offer_s = backend_observed - result.offer_closed_s
            actual = harness.received()
            unique = {s.key: s for s in actual}
            for key, span in generated.items():
                category = classify_span(span)
                if key in unique and key in actual_backend:
                    result.received_unique[category] += 1
                elif category == "essential":
                    result.essential_missing += 1
                elif category == "unknown":
                    result.unknown_missing += 1
            result.body_mismatches = sum(
                s.key not in generated or s != generated[s.key] for s in actual
            )
            result.duplicates = len(actual) - len(unique)
            result.unaccounted = len(set(generated) - (unique.keys() & actual_backend))
            result.pending_after = len(set(generated) - unique.keys())
            digest = hashlib.sha256()
            for span in expected:
                body = encode_spans([span])
                digest.update(body)
                result.serialized_bytes[classify_span(span)] += len(body)
            result.corpus_sha256 = digest.hexdigest()
            stopped.set()
            sampler.join(timeout=15)
            _record_snapshot(result, harness.snapshot(), started)
            _deltas(result)
            result.missing_observations.extend(_missing(result))
            result.state = "complete"
        finally:
            harness.set_destination_mode("ok")
            stopped.set()
            sampler.join(timeout=15)
            if sampler.is_alive():
                result.missing_observations.append("sampler_not_stopped")
            try:
                log = wrapped.logs().decode("utf-8", "replace")
                for secret in (
                    OTLP_TOKEN,
                    CREDENTIALS.password,
                    CREDENTIALS.basic_auth(),
                    CREDENTIALS.basic_auth().removeprefix("Basic "),
                ):
                    log = log.replace(secret, "[redacted]")
                (directory / "collector.log").write_text(log, encoding="utf-8")
            except Exception:
                result.missing_observations.append("collector_log_unavailable")
            if watch is not None:
                watch.finish()
                result.external_consumers = watch.external_consumers()
            result.duration_s = time.monotonic() - started


def run_baseline(*, rounds: int, output_root: Path) -> Path:
    output = output_root.resolve()
    if not output.is_relative_to(ROOT.resolve()):
        raise ValueError("output_outside_root")
    if rounds != 3:
        raise ValueError("baseline_requires_three_rounds")
    source = _source()
    instant = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = output / str(source["manifest_sha256"]) / instant
    directory.mkdir(parents=True, exist_ok=False)
    report = BaselineReport(source=source, requested_rounds=rounds)
    try:
        report.gates = _load_gates()
        if set(report.gates) != set(GATES) or any(
            g.status != "passed" for g in report.gates.values()
        ):
            report.errors.append("gate_failed")
            raise RuntimeError("required_gate_not_verified")
        report.preflight = _preflight()
        if report.preflight["reserve_bytes"] <= 140_000_000_000:
            report.errors.append("disk_reserve_insufficient")
            raise RuntimeError("disk_reserve_insufficient")
        report.external_consumers = _external_consumers()
        report.capacity_isolated = not report.external_consumers
        for scenario in SCENARIOS:
            for repetition in range(1, rounds + 1):
                result = RoundResult(scenario, repetition)
                report.rounds.append(result)
                result.memory_preflight = _memory_checkpoint()
                print(f"baseline {scenario} {repetition}/{rounds}", flush=True)
                _run_round(
                    result, directory / f"{scenario}-{repetition}", base_ns=report.corpus_base_ns
                )
                report.external_consumers.extend(result.external_consumers)
                report.capacity_isolated &= (
                    _round_coverage_valid(result) and not result.external_consumers
                )
                consumers = _external_consumers()
                report.external_consumers.extend(consumers)
                report.capacity_isolated &= not consumers
                (directory / "progress.json").write_text(report_json(report), encoding="utf-8")
        report.state = "complete"
        report.external_consumers.extend(_external_consumers())
        report.capacity_isolated &= not report.external_consumers
        if source != _source():
            report.errors.append("source_mismatch")
    except KeyboardInterrupt:
        report.state = "interrupted"
        report.errors.append("interrupted")
        if report.rounds:
            report.rounds[-1].state = "interrupted"
    except DockerException:
        report.state = "error"
        report.errors.append("docker_unavailable")
    except Exception as error:
        # Não escrever mensagem arbitrária: erros de HTTP podem conter payload/SQL/credenciais.
        report.state = "error"
        code = str(error)
        report.errors.append(
            code
            if code
            in {
                "memory_monitor_unavailable",
                "memory_headroom_not_observed",
                "ingress_backpressure_timeout",
                "pressure_not_observed",
            }
            else "runtime_failure"
        )
        site = error.__traceback__
        if site is not None:
            while site.tb_next is not None:
                site = site.tb_next
            report.failure_site = {
                "type": type(error).__name__,
                "line": site.tb_lineno,
                "file": Path(site.tb_frame.f_code.co_filename).name,
            }
    path = directory / "report.json"
    with path.open("x", encoding="utf-8") as handle:
        handle.write(report_json(report))
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=ROOT / "relatorios/observabilidade")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        path = run_baseline(rounds=args.rounds, output_root=args.output_root)
    except ValueError:
        print("baseline: invalid_output_or_rounds", file=sys.stderr)
        return 2
    report = json.loads(path.read_text())
    print(path)
    print(f"baseline: {report['state']} / {report['decision']['status']}")
    if report["state"] == "interrupted":
        return 130
    return (
        0 if report["state"] == "complete" and report["decision"]["status"] != "inconclusive" else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
