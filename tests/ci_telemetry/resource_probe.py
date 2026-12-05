"""Stdlib-only workload, executed inside the production app image by the resource gate."""

import json
import resource
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from goblinshift.entrypoints.ci_telemetry.github import (
    MAX_BODY,
    ROOT,
    GitHubClient,
    HttpReply,
    decode_metadata,
)
from goblinshift.entrypoints.ci_telemetry.loop import run_round
from goblinshift.entrypoints.ci_telemetry.model import (
    REPOSITORY_ID,
    AttemptMeta,
    CiError,
    CiEvent,
    project_attempt,
)
from goblinshift.entrypoints.ci_telemetry.otlp import OtlpClient
from goblinshift.entrypoints.ci_telemetry.state import (
    DEFAULT_LIMITS,
    DISK_RESERVE_BYTES,
    RunCandidate,
    ScanState,
    State,
)

NOW = datetime(2026, 12, 4, tzinfo=UTC)
RSS_LIMIT_BYTES = 42 * 1024 * 1024


def event(run: int) -> CiEvent:
    return project_attempt(
        AttemptMeta(REPOSITORY_ID, 22, run, 1, "a" * 40, "success", NOW), [], 123
    )[0]


def adversarial_decode() -> None:
    prefix = b'{"padding":"'
    suffix = b'"}'
    # Almost all ASCII plus a non-BMP scalar forces CPython's wide string representation.
    wide = (
        prefix + b"a" * (MAX_BODY - len(prefix) - len(suffix) - 4) + "\U0001f600".encode() + suffix
    )
    assert len(wide) == MAX_BODY
    decoded = decode_metadata(wide)
    assert isinstance(decoded["padding"], str) and decoded["padding"][-1] == "\U0001f600"
    del decoded, wide
    decode_metadata(b'{"x":' + b"[" * 31 + b"0" + b"]" * 31 + b"}")
    decode_metadata(b'{"x":[' + b"0," * 24997 + b"0]}")
    for raw in (
        b'{"x":' + b"[" * 33 + b"0" + b"]" * 33 + b"}",
        b'{"x":[' + b"0," * 50001 + b"0]}",
        b"{" + b"a" * MAX_BODY,
    ):
        try:
            decode_metadata(raw)
        except CiError:
            pass
        else:
            raise AssertionError("adversarial JSON accepted")


def main() -> None:
    assert sys.platform == "linux", "ru_maxrss conversion below is Linux-specific"
    directory = Path(sys.argv[1])
    token = directory / "synthetic-token"
    token.write_text("SYNTHETIC-TEST-ONLY")
    token.chmod(0o600)
    calls = exports = disk_peak = 0
    db = directory / "state.sqlite"

    def sample_disk() -> None:
        nonlocal disk_peak
        disk_peak = max(
            disk_peak, sum(path.stat().st_size for path in directory.glob("state.sqlite*"))
        )

    def github(path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        nonlocal calls
        calls += 1
        if path == ROOT:
            payload: object = {
                "id": REPOSITORY_ID,
                "private": False,
                "visibility": "public",
                "default_branch": "main",
            }
        elif path.endswith("/workflows/ci.yml"):
            payload = {"id": 22, "path": ".github/workflows/ci.yml"}
        else:
            payload = {"total_count": 0, "workflow_runs": []}
        return HttpReply(200, {}, json.dumps(payload).encode())

    def collector(_body: bytes, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        nonlocal exports
        exports += 1
        return HttpReply(200, {"content-type": "application/json"}, b"{}")

    client, exporter = (
        GitHubClient(lambda: False, transport=github),
        OtlpClient(token, transport=collector),
    )
    try:
        with State(db, clock=lambda: NOW) as state:
            # This callback sees actual SQLite rollback journals before every COMMIT.
            state._connection.set_trace_callback(
                lambda sql: sample_disk() if sql == "COMMIT" else None
            )
            # Warm both worker clients through production helpers and poller.
            state.enqueue([event(run) for run in range(1, 33)])
            for _ in range(100):
                report = run_round(client, state, exporter, NOW, time.monotonic() + 30)
                assert report.github_requests <= 4
            assert calls == 30 and exports == 1
            adversarial_decode()
            # Fill dedupe + outbox to their shared admission cap using the durable API.
            acknowledged = DEFAULT_LIMITS.max_delivered - DEFAULT_LIMITS.max_events
            for start in range(33, acknowledged + 1, 512):
                events = [event(run) for run in range(start, min(start + 512, acknowledged + 1))]
                state.enqueue(events)
                state.ack([item.event_id for item in events])
            assert state.stats().delivered == acknowledged
            for start in range(acknowledged + 1, DEFAULT_LIMITS.max_delivered + 1, 512):
                state.enqueue(
                    [
                        event(run)
                        for run in range(start, min(start + 512, DEFAULT_LIMITS.max_delivered + 1))
                    ]
                )
            state.record_page(
                ScanState(NOW - timedelta(days=7), NOW, 2, False),
                [
                    RunCandidate(200000 + run, 1, NOW)
                    for run in range(DEFAULT_LIMITS.max_candidates)
                ],
            )
            state.set_retry("otlp", NOW + timedelta(hours=1))
            before = (calls, exports)
            for _ in range(100):
                report = run_round(client, state, exporter, NOW, time.monotonic() + 30)
                assert report.reason == "outbox_full" and report.coverage_incomplete
                assert report.pending == DEFAULT_LIMITS.max_events
                assert report.candidates == DEFAULT_LIMITS.max_candidates
            assert before == (calls, exports)
            stats = state.stats()
            # Exercise the largest outbox ACK and expiry of the full dedupe table too.
            state.ack(
                [
                    event(run).event_id
                    for run in range(acknowledged + 1, DEFAULT_LIMITS.max_delivered + 1)
                ]
            )
            state.clock = lambda: NOW + timedelta(days=31)
            state.maintain()
            assert state.stats().delivered == 0
            assert state.reserve_request(NOW + timedelta(days=31))
            assert state.stats().delivered == 0
            sample_disk()
    finally:
        client.close()
        exporter.close()
    blocked = (
        "goblinshift.platform",
        "goblinshift.application",
        "goblinshift.domains",
        "fastapi",
        "sqlalchemy",
        "pydantic",
        "opentelemetry",
        "PIL",
        "numpy",
        "httpx",
    )
    assert not [
        name for name in sys.modules if any(name == p or name.startswith(p + ".") for p in blocked)
    ]
    peak_rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    cgroup_peak = next(
        (
            path
            for path in (
                Path("/sys/fs/cgroup/memory.peak"),
                Path("/sys/fs/cgroup/memory/memory.max_usage_in_bytes"),
            )
            if path.exists()
        ),
        None,
    )
    assert cgroup_peak is not None, "cgroup peak accounting is required"
    result = {
        "peak_rss_bytes": peak_rss_bytes,
        "rss_limit_bytes": RSS_LIMIT_BYTES,
        "cgroup_peak_bytes": int(cgroup_peak.read_text()),
        "disk_peak_bytes": disk_peak,
        "disk_reserve_bytes": DISK_RESERVE_BYTES,
        "database_bytes": db.stat().st_size,
        "github_requests": calls,
        "exports": exports,
        "active_rounds": 100,
        "full_rounds": 100,
        "pending": stats.pending,
        "delivered": stats.delivered,
        "candidates": stats.candidates,
        "max_body_bytes": MAX_BODY,
        "isolated_imports": True,
    }
    print(json.dumps(result), flush=True)
    assert peak_rss_bytes <= RSS_LIMIT_BYTES, result
    assert disk_peak <= DISK_RESERVE_BYTES and db.stat().st_size <= 32 * 1024 * 1024, result


if __name__ == "__main__":
    main()
