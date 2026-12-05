"""Synthetic composition schedule and stdlib-only CI process; never contacts GitHub."""

import hashlib
import http.client
import json
import resource
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from goblinshift.entrypoints.ci_telemetry.model import CiEvent

WINDOW_S = 60.0
MAIN_BATCHES = 1200
ACCOUNTS = 40
CLIENT_EVENTS_PER_BATCH = 3
CI_EVENTS = 4096
CI_BATCH_SIZE = 32
CI_BATCHES = CI_EVENTS // CI_BATCH_SIZE
CI_WINDOW_S = 30.0
DIAGNOSTIC_MAX_BYTES = 8192
DIAGNOSTIC_PREFIX = "I1_DIAGNOSTIC "
MAX_SINGLE_OFFER_LATENESS_S = 0.5
MAX_OVER_SLOT_RATIO = 0.01


@dataclass(frozen=True)
class Offer:
    index: int
    scheduled_s: float
    started_s: float
    finished_s: float
    count: int
    body_bytes: int
    accepted: bool


def write_json(path: Path, value: object) -> None:
    temporary = path.with_suffix(".writing")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def cadence_problems(
    offers: Sequence[Offer], *, batches: int, batch_size: int, window_s: float
) -> list[str]:
    """Missing/late offers cannot be repaired by a subsequent drain."""
    problems: list[str] = []
    slot = window_s / batches
    max_single_lateness = max(slot, min(MAX_SINGLE_OFFER_LATENESS_S, window_s / 2))
    allowed_over_slot = int(batches * MAX_OVER_SLOT_RATIO)
    over_slot = 0
    if len(offers) != batches:
        problems.append("incomplete_offering")
    for index, offer in enumerate(offers):
        if offer.index != index or abs(offer.scheduled_s - index * slot) > 0.000001:
            problems.append("incorrect_schedule")
        lateness = offer.started_s - offer.scheduled_s
        if lateness < 0 or lateness > max_single_lateness + 0.000001:
            problems.append("late_or_early_offer")
        elif lateness > slot + 0.000001:
            over_slot += 1
        if not offer.started_s <= offer.finished_s <= window_s:
            problems.append("offering_outside_window")
        if offer.count != batch_size or offer.body_bytes <= 0 or not offer.accepted:
            problems.append("incomplete_or_refused_offer")
    if over_slot > allowed_over_slot:
        problems.append("late_or_early_offer")
    return sorted(set(problems))


def composition_diagnostic_line(receipt: Mapping[str, Any]) -> str:
    """Closed, bounded diagnostic schema; never serialize arbitrary receipt fields."""

    def number(value: object) -> int | float | None:
        if type(value) is int and abs(value) <= 2**63:
            return value
        if type(value) is float and value == value and abs(value) < float("inf"):
            return value
        return None

    def mapping(value: object) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    truncated: dict[str, dict[str, int]] = {}

    def sample(values: object, name: str, *, identities: bool) -> list[str] | None:
        if not isinstance(values, list):
            return None
        allowed_reasons = {
            "connect_failed",
            "watch_start_failed",
            "event_stream_failed",
            "unexpected_eof",
            "barrier_timeout",
            "watch_finish_failed",
            "stream_close_failed",
            "reader_not_stopped",
            "client_close_failed",
            "event_limit_reached",
            "consumer_limit_reached",
            "invalid_event",
            "window_not_bracketed",
        }
        selected = []
        for value in values[:8]:
            if not isinstance(value, str):
                continue
            parts = value.split(":")
            trace_id = (
                len(parts) == 2
                and [len(p) for p in parts] == [32, 16]
                and all(char in "0123456789abcdef" for part in parts for char in part)
            )
            log_id = (
                len(parts) == 4
                and all(p.isascii() and p.isdigit() for p in parts[:3])
                and (parts[3] == "workflow" or (parts[3].isascii() and parts[3].isdigit()))
            )
            if identities:
                if (trace_id or log_id) and len(value) <= 80:
                    selected.append(value)
            else:
                selected.append(value if value in allowed_reasons else "unrecognized_code")
        if len(selected) != len(values):
            truncated[name] = {"total": len(values), "kept": len(selected)}
        return selected

    def offer_summary(rows: object, expected_batches: int | None, window: float) -> dict[str, Any]:
        result: dict[str, Any] = {
            "scheduled_batches": expected_batches,
            "window_s": window,
            "recorded_batches": None,
            "recorded_events": None,
            "accepted_events": None,
            "max_lateness_s": None,
        }
        if not isinstance(rows, list):
            return result
        result["recorded_batches"] = len(rows)
        counts = [number(mapping(row).get("count")) for row in rows]
        if all(count is not None for count in counts):
            result["recorded_events"] = sum(count for count in counts if count is not None)
            result["accepted_events"] = sum(
                count
                for row, count in zip(rows, counts, strict=True)
                if mapping(row).get("accepted") is True and count is not None
            )
        lateness = [
            row["started_s"] - row["scheduled_s"]
            for row in rows
            if isinstance(row, Mapping)
            and number(row.get("started_s")) is not None
            and number(row.get("scheduled_s")) is not None
        ]
        result["max_lateness_s"] = max(lateness) if lateness else None
        return result

    coverage = mapping(receipt.get("consumer_coverage"))
    offers = mapping(receipt.get("offers"))
    ci = mapping(receipt.get("ci"))
    summary: dict[str, Any] = {
        "cohort": "composition"
        if receipt.get("composed") is True
        else "control"
        if receipt.get("composed") is False
        else "unavailable",
        "status": receipt.get("status")
        if receipt.get("status") in {"inconclusive", "passed_synthetic_envelope"}
        else "unavailable",
        "phase": None,
        "failure_type": None,
        "producer_error_count": None,
        "coverage": {
            key: number(coverage.get(key))
            for key in (
                "start_barrier_s",
                "window_started_s",
                "window_ended_s",
                "end_barrier_s",
                "events_seen",
                "own_container_count",
                "running_external_peak_count",
            )
        },
        "coverage_finalized_with_runtime": receipt.get("coverage_finalized_with_runtime")
        if type(receipt.get("coverage_finalized_with_runtime")) is bool
        else None,
        "offers": {
            "server": offer_summary(offers.get("server"), MAIN_BATCHES, WINDOW_S),
            "client": offer_summary(
                offers.get("client"),
                MAIN_BATCHES
                if receipt.get("composed") is True
                else 0
                if receipt.get("composed") is False
                else None,
                WINDOW_S,
            ),
            "ci": offer_summary(
                ci.get("offers"),
                CI_BATCHES
                if receipt.get("composed") is True
                else 0
                if receipt.get("composed") is False
                else None,
                CI_WINDOW_S,
            ),
        },
    }
    state = coverage.get("state")
    summary["coverage"]["state"] = (
        state if state in ("complete", "unavailable", "truncated") else "unavailable"
    )
    summary["coverage"]["reader_finished"] = (
        coverage.get("reader_finished") if type(coverage.get("reader_finished")) is bool else None
    )
    summary["coverage"]["reason_codes"] = sample(
        coverage.get("reason_codes"), "coverage.reason_codes", identities=False
    )
    known_coverage_stages = {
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
    }
    known_coverage_failure_types = {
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
    }
    coverage_stage = coverage.get("failure_stage")
    summary["coverage"]["failure_stage"] = (
        coverage_stage
        if isinstance(coverage_stage, str) and coverage_stage in known_coverage_stages
        else ("unrecognized_stage" if coverage_stage is not None else None)
    )
    coverage_failure = coverage.get("failure_type")
    summary["coverage"]["failure_type"] = (
        coverage_failure
        if isinstance(coverage_failure, str) and coverage_failure in known_coverage_failure_types
        else ("unrecognized_exception_type" if coverage_failure is not None else None)
    )
    phase = receipt.get("failure_phase", receipt.get("phase"))
    known_phases = {
        "runtime_start",
        "producer_setup",
        "ci_start",
        "coverage_start",
        "offering",
        "sdk_drain",
        "capture_wait",
        "backend_wait",
        "ci_receipt",
        "backend_log_wait",
        "identity_check",
        "sli_check",
        "health_check",
        "cadence_check",
        "ci_budget_check",
        "coverage_finish",
        "runtime_exit",
        "cleanup",
    }
    summary["phase"] = phase if isinstance(phase, str) and phase in known_phases else "unavailable"
    failure = receipt.get("failure_type")
    known_failures = {
        "AssertionError",
        "TypeError",
        "ValueError",
        "RuntimeError",
        "TimeoutError",
        "OSError",
        "ConnectionError",
        "KeyError",
        "IndexError",
        "AttributeError",
        "ContainerStartException",
        "DockerException",
        "APIError",
        "HTTPException",
        "FileNotFoundError",
        "PermissionError",
        "JSONDecodeError",
        "IntegrityError",
        "ProtocolError",
        "ReadTimeout",
        "ConnectTimeout",
        "KeyboardInterrupt",
        "SystemExit",
    }
    summary["failure_type"] = (
        failure
        if isinstance(failure, str) and failure in known_failures
        else ("unrecognized_exception_type" if failure is not None else None)
    )
    if isinstance(receipt.get("errors"), list):
        summary["producer_error_count"] = len(receipt["errors"])
    identities = mapping(receipt.get("diagnostic_reconciliation"))
    summary["identities"] = {}
    for signal in ("traces", "logs"):
        evidence = mapping(identities.get(signal))
        summary["identities"][signal] = {
            key: number(evidence.get(key))
            for key in (
                "expected",
                "captured_unique",
                "missing",
                "extra",
                "duplicate_copies",
                "backend_unique",
                "missing_backend",
                "backend_duplicate_copies",
            )
        }
        for key in ("missing_sample", "extra_sample", "duplicate_sample"):
            summary["identities"][signal][key] = sample(
                evidence.get(key), signal + "." + key, identities=True
            )
    samples = receipt.get("collector_samples")
    final = mapping(samples[-1]) if isinstance(samples, list) and samples else {}
    summary["resources"] = {
        key: number(final.get(key))
        for key in (
            "memory_current_bytes",
            "rss_bytes",
            "heap_alloc_bytes",
            "cpu_usage_ns",
            "throttled_ns",
            "throttled_periods",
            "restart_count",
        )
    }
    summary["resources"]["oom_killed"] = (
        final.get("oom_killed") if type(final.get("oom_killed")) is bool else None
    )
    summary["http_timing"] = {
        key: number(mapping(receipt.get("diagnostic_http_timing")).get(key))
        for key in (
            "max_submission_lateness_s",
            "max_admission_delay_s",
            "max_wire_delay_s",
            "max_ack_wait_s",
        )
    }
    global_slis = mapping(receipt.get("global_slis"))
    summary["slis"] = {
        name: [number(value) for value in global_slis[name]]
        if isinstance(global_slis.get(name), list) and len(global_slis[name]) == 2
        else None
        for name in ("aceitacao", "download", "execucao")
    }
    cases = mapping(receipt.get("slis"))
    summary["sli_cases"] = {
        name: [number(value) for value in cases[name]]
        if isinstance(cases.get(name), list) and len(cases[name]) == 2
        else None
        for name in ("aceitacao", "download", "execucao", "adulterada")
    }
    summary["signals"] = {
        signal: {
            key: number(mapping(mapping(final.get("signals")).get(signal)).get(key))
            for key in (
                "accepted",
                "refused",
                "sent",
                "send_failed",
                "enqueue_failed",
                "queue_size",
                "queue_capacity",
                "in_flight",
            )
        }
        for signal in ("traces", "logs")
    }
    summary["truncated_lists"] = truncated
    line = DIAGNOSTIC_PREFIX + json.dumps(summary, separators=(",", ":"), allow_nan=False)
    if len(line.encode("utf-8")) + 1 > DIAGNOSTIC_MAX_BYTES:
        raise ValueError("diagnostic_scalar_oversize")
    return line


def emit_composition_diagnostic(receipt: dict[str, Any]) -> None:
    try:
        print(composition_diagnostic_line(receipt), file=sys.stderr)
    except Exception as error:
        # Diagnostics are best-effort and cannot replace the original test exception.
        receipt["diagnostic_emission_error_type"] = type(error).__name__


def ci_events(base: datetime) -> tuple[CiEvent, ...]:
    # Import only the production stdlib leaf inside the limited process.
    from goblinshift.entrypoints.ci_telemetry.model import (
        REPOSITORY_ID,
        AttemptMeta,
        project_attempt,
        unix_ns,
    )

    result: list[CiEvent] = []
    start = base - timedelta(seconds=2)
    for index in range(CI_EVENTS // 2):
        run_id = 10_000_000 + index
        meta = AttemptMeta(REPOSITORY_ID, 22, run_id, 1, "a" * 40, "success", start)
        job: dict[str, object] = {
            "id": 20_000_000 + index,
            "run_id": run_id,
            "run_attempt": 1,
            "head_sha": meta.sha,
            "head_branch": "main",
            "status": "completed",
            "conclusion": "success",
            "name": "Verificações",
            "started_at": start.isoformat(),
            "completed_at": (start + timedelta(seconds=1)).isoformat(),
        }
        result.extend(project_attempt(meta, [job], unix_ns(base)))
    return tuple(result)


def linux_sample() -> dict[str, Any]:
    def number(name: str) -> int | None:
        path = Path("/sys/fs/cgroup") / name
        return int(path.read_text().strip()) if path.exists() else None

    def counters(name: str) -> dict[str, int] | None:
        path = Path("/sys/fs/cgroup") / name
        return (
            {
                key: int(value)
                for key, value in (line.split() for line in path.read_text().splitlines())
            }
            if path.exists()
            else None
        )

    return {
        "utc_s": time.time(),
        "memory_current_bytes": number("memory.current"),
        "memory_peak_bytes": number("memory.peak"),
        "pids": number("pids.current"),
        "memory_events": counters("memory.events"),
        "cpu": counters("cpu.stat"),
        "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
    }


def run_ci(work: Path, port: int) -> None:
    from goblinshift.entrypoints.ci_telemetry.github import HttpReply
    from goblinshift.entrypoints.ci_telemetry.otlp import (
        ExportDisposition,
        OtlpClient,
        encode_batch,
    )
    from goblinshift.entrypoints.ci_telemetry.state import State

    def transport(body: bytes, headers: Mapping[str, str], timeout: float) -> HttpReply:
        connection = http.client.HTTPConnection("host.docker.internal", port, timeout=timeout)
        try:
            connection.request("POST", "/v1/logs", body, dict(headers))
            response = connection.getresponse()
            return HttpReply(
                response.status,
                {key.lower(): value for key, value in response.getheaders()},
                response.read(65537),
            )
        finally:
            connection.close()

    private = work / "private"
    private.mkdir(mode=0o700)
    samples: list[dict[str, Any]] = []
    stopped = threading.Event()

    def sample() -> None:
        while not stopped.is_set():
            samples.append(linux_sample())
            stopped.wait(0.2)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    receipt: dict[str, Any] = {"github_calls": 0, "offers": [], "acknowledged_ids": []}
    try:
        with State(private / "state.sqlite") as state:
            events = ci_events(datetime.now(UTC))
            state.enqueue(events)
            receipt["expected_ids"] = [event.event_id for event in events]
            receipt["prefill"] = asdict(state.stats())
            write_json(work / "ready.json", {"prefilled": len(events)})
            wait_deadline = time.monotonic() + 120
            while not (work / "start.json").exists():
                if time.monotonic() >= wait_deadline:
                    raise TimeoutError("composition_start")
                time.sleep(0.01)
            start_utc = float(json.loads((work / "start.json").read_text())["start_utc_s"])
            start = time.monotonic() + start_utc - time.time()
            deadline = start + CI_WINDOW_S
            receipt["start_utc_s"] = start_utc

            def with_timeout() -> float:
                return min(5.0, max(0.000001, deadline - time.monotonic()))

            exporter = OtlpClient(work / "otlp-token", transport=transport)
            try:
                with exporter.scoped_timeout(with_timeout):
                    for index in range(CI_BATCHES):
                        scheduled = index * CI_WINDOW_S / CI_BATCHES
                        time.sleep(max(0, start + scheduled - time.monotonic()))
                        if time.monotonic() >= deadline:
                            break
                        batch = state.pending(32, 65536)
                        if not batch:
                            break
                        body_bytes = len(encode_batch(batch))
                        began = time.monotonic() - start
                        result = exporter.export(batch)
                        accepted = result.disposition is ExportDisposition.ACCEPTED
                        receipt["offers"].append(
                            asdict(
                                Offer(
                                    index,
                                    scheduled,
                                    began,
                                    time.monotonic() - start,
                                    len(batch),
                                    body_bytes,
                                    accepted,
                                )
                            )
                        )
                        if not accepted:
                            receipt["export_error"] = result.reason
                            break
                        ids = [event.event_id for event in batch]
                        state.ack(ids)
                        receipt["acknowledged_ids"].extend(ids)
            finally:
                exporter.close()
            receipt["after_offering"] = asdict(state.stats())
            receipt["offering_finished_utc_s"] = time.time()
            source_file = sys.modules[State.__module__].__file__
            assert source_file is not None
            receipt["source_hashes"] = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(Path(source_file).parent.glob("*.py"))
            }
    except BaseException as error:
        receipt["error_type"] = type(error).__name__
        raise
    finally:
        stopped.set()
        sampler.join(timeout=2)
        samples.append(linux_sample())
        receipt["samples"] = samples
        write_json(work / "ci-receipt.json", receipt)


if __name__ == "__main__":
    run_ci(Path(sys.argv[1]), int(sys.argv[2]))
