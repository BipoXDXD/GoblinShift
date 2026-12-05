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
    if len(offers) != batches:
        problems.append("incomplete_offering")
    for index, offer in enumerate(offers):
        if offer.index != index or abs(offer.scheduled_s - index * slot) > 0.000001:
            problems.append("incorrect_schedule")
        if not 0 <= offer.started_s - offer.scheduled_s <= slot + 0.000001:
            problems.append("late_or_early_offer")
        if not offer.started_s <= offer.finished_s <= window_s:
            problems.append("offering_outside_window")
        if offer.count != batch_size or offer.body_bytes <= 0 or not offer.accepted:
            problems.append("incomplete_or_refused_offer")
    return sorted(set(problems))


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
