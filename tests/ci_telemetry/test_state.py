import json
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry.model import (
    REPOSITORY_ID,
    AttemptMeta,
    CiEvent,
    project_attempt,
)
from goblinshift.entrypoints.ci_telemetry.state import (
    DISK_RESERVE_BYTES,
    PAGE_SIZE,
    RunCandidate,
    ScanState,
    State,
    StateError,
    StateLimits,
)

NOW = datetime(2026, 12, 4, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]


def event(run: int = 1, attempt: int = 1) -> CiEvent:
    meta = AttemptMeta(REPOSITORY_ID, 22, run, attempt, "a" * 40, "success", NOW)
    return project_attempt(meta, [], 123)[0]


def test_maintenance_expires_only_old_delivered_and_preserves_budget_and_outbox(
    tmp_path: Path,
) -> None:
    path = tmp_path / "state.sqlite"
    current = NOW
    limits = StateLimits(max_delivered=4)
    with State(path, limits=limits, clock=lambda: current) as state:
        state.enqueue([event(1), event(3), event(4)])
        state.ack([event(1).event_id])
        state.quarantine([event(4).event_id], "partial_success")
        current = NOW + timedelta(days=15)
        state.enqueue([event(2)])
        state.ack([event(2).event_id])
        state.record_page(ScanState(NOW, current, 2, True), [RunCandidate(99, 1, NOW)])
        state.set_retry("otlp", NOW + timedelta(days=40))
        current = NOW + timedelta(days=31)
        for _ in range(30):
            assert state.reserve_request(current)
        assert state.stats().delivered == 2
        state.maintain()
        assert not state.reserve_request(current)
    with State(path, limits=limits, clock=lambda: current) as state:
        stats = state.stats()
        assert stats.delivered == stats.pending == stats.quarantined == stats.candidates == 1
        assert state.pending(32, 65536) == (event(3),)
        assert not state.known_attempt(1, 1) and state.known_attempt(2, 1)
        assert state.known_attempt(4, 1)
        assert state.retry_at("otlp") == NOW + timedelta(days=40)
        assert state.load_scan() == ScanState(NOW, NOW + timedelta(days=15), 2, True)
        assert not state.reserve_request(current - timedelta(seconds=1))


def test_failed_maintenance_does_not_advance_retention_or_discard_data(tmp_path: Path) -> None:
    current = NOW
    with State(tmp_path / "state.sqlite", clock=lambda: current) as state:
        state.enqueue([event()])
        state.ack([event().event_id])
        current = NOW + timedelta(days=31)
        state._connection.set_authorizer(
            lambda action, table, *_rest: (
                sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_DELETE and table == "delivered"
                else sqlite3.SQLITE_OK
            )
        )
        with pytest.raises(StateError):
            state.maintain()
        state._connection.set_authorizer(None)
        assert state.stats().delivered == 1


@pytest.fixture
def state(tmp_path: Path) -> Iterator[State]:
    with State(tmp_path / "state.sqlite", clock=lambda: NOW) as value:
        yield value


def test_durable_enqueue_and_ack_are_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    with State(path, clock=lambda: NOW) as one:
        one.enqueue([event(), event()])
        assert one.stats().pending == 1 and one.stats().delivered == 0
    with State(path, clock=lambda: NOW) as two:
        assert two.pending(32, 65536) == (event(),)
        two.ack([event().event_id])
        two.enqueue([event()])
        assert two.pending(32, 65536) == ()
        assert two.stats().delivered == 1
        two.enqueue([event(attempt=2)])
        assert two.stats().pending == 1


def test_quarantine_is_not_ack_or_automatic_retry(state: State) -> None:
    state.enqueue([event()])
    state.quarantine([event().event_id], "partial_success")
    state.ack([event().event_id])
    state.enqueue([event()])
    assert state.pending(32, 65536) == ()
    assert state.stats().quarantined == 1 and state.stats().delivered == 0
    assert state.stats().coverage_incomplete


@pytest.mark.parametrize(
    "limits,reason",
    [
        (StateLimits(max_events=1), "outbox_full"),
        (StateLimits(max_payload_bytes=1), "outbox_full"),
        (StateLimits(max_delivered=1), "dedupe_full"),
    ],
)
def test_capacity_rolls_back_whole_enqueue(
    tmp_path: Path, limits: StateLimits, reason: str
) -> None:
    with State(tmp_path / "state.sqlite", limits=limits, clock=lambda: NOW) as value:
        with pytest.raises(StateError, match=reason):
            value.enqueue([event(1), event(2)])
        assert value.stats().pending == value.stats().delivered == 0


def test_saturated_dedupe_does_not_evict_recent_ids(tmp_path: Path) -> None:
    clock = [NOW]
    with State(
        tmp_path / "state.sqlite", limits=StateLimits(max_delivered=1), clock=lambda: clock[0]
    ) as value:
        value.enqueue([event()])
        value.ack([event().event_id])
        with pytest.raises(StateError, match="dedupe_full"):
            value.enqueue([event(2)])
        assert value.stats().delivered == 1
        clock[0] += timedelta(days=31)
        value.enqueue([event(2)])
        assert value.stats().delivered == 0 and value.stats().pending == 1


def test_retention_expires_only_delivered_not_old_pending(tmp_path: Path) -> None:
    clock = [NOW]
    with State(tmp_path / "state.sqlite", clock=lambda: clock[0]) as value:
        value.enqueue([event(1), event(2)])
        value.ack([event(1).event_id])
        clock[0] += timedelta(days=31)
        value.enqueue([event(3)])
        assert {item.run_id for item in value.pending(32, 65536)} == {2, 3}
        assert value.stats().delivered == 0


def test_request_budget_survives_restart_and_clock_regression(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    with State(path) as value:
        assert all(value.reserve_request(NOW) for _ in range(30))
        assert not value.reserve_request(NOW)
    with State(path) as value:
        assert not value.reserve_request(NOW - timedelta(hours=1))
        assert not value.reserve_request(NOW)
        assert value.reserve_request(NOW + timedelta(hours=1))


def test_scan_and_candidates_commit_together(tmp_path: Path) -> None:
    start = NOW - timedelta(days=7)
    initial = ScanState(start, NOW, 1, False)
    advanced = replace(initial, next_page=2)
    with State(tmp_path / "state.sqlite", limits=StateLimits(max_candidates=1)) as value:
        value.save_scan(initial)
        with pytest.raises(StateError, match="candidates_full"):
            value.record_page(advanced, [RunCandidate(1, 1, NOW), RunCandidate(2, 1, NOW)])
        assert value.load_scan() == initial and value.next_candidate() is None
        value.record_page(advanced, [RunCandidate(1, 1, NOW)])
        assert value.load_scan() == advanced
        with pytest.raises(StateError, match="candidate_not_materialized"):
            value.complete_candidate(1, 1)
        value.enqueue([event()])
        value.complete_candidate(1, 1)
        value.record_page(advanced, [RunCandidate(1, 1, NOW)])
        assert value.next_candidate() is None
        assert value.stats().delivered == 0


def test_retry_timestamps_and_unknown_coverage_survive_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    with State(path) as value:
        assert value.stats().coverage_incomplete
        value.set_retry("otlp", NOW + timedelta(minutes=20))
    with State(path) as value:
        assert value.retry_at("otlp") == NOW + timedelta(minutes=20)
        assert value.retry_at("github") is None
        with pytest.raises(StateError, match="invalid_retry_scope"):
            value.set_retry("CANARY", NOW)


def test_sqlite_settings_permissions_and_physical_cap(state: State) -> None:
    assert state.path.stat().st_mode & 0o777 == 0o600
    for pragma, expected in [
        ("page_size", 4096),
        ("max_page_count", 8192),
        ("journal_mode", "delete"),
        ("synchronous", 2),
    ]:
        assert state._connection.execute("PRAGMA " + pragma).fetchone()[0] == expected


def test_sqlite_full_preserves_previous_outbox(tmp_path: Path) -> None:
    with State(
        tmp_path / "state.sqlite", limits=StateLimits(max_pages=32), clock=lambda: NOW
    ) as value:
        value.enqueue([event()])
        with pytest.raises(StateError, match="state_full"):
            value.enqueue([event(n) for n in range(2, 1000)])
        assert value.pending(32, 65536) == (event(),)
        assert value.path.stat().st_size <= 32 * PAGE_SIZE


def test_corrupt_or_unknown_schema_is_not_reset(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    path.write_bytes(b"CORRUPT_CANARY")
    path.chmod(0o600)
    with pytest.raises(StateError, match="state_corrupt") as error:
        State(path)
    assert "CANARY" not in str(error.value) and path.read_bytes() == b"CORRUPT_CANARY"
    path.unlink()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE preserved(value TEXT)")
        connection.execute("INSERT INTO preserved VALUES('unique')")
        connection.execute("PRAGMA user_version=2")
        connection.commit()
    path.chmod(0o600)
    with pytest.raises(StateError, match="schema_incompatible"):
        State(path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT value FROM preserved").fetchone() == ("unique",)


def test_permissions_and_symlink_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    target = tmp_path / "target"
    target.write_bytes(b"UNIQUE")
    path.symlink_to(target)
    with pytest.raises(StateError, match="state_io"):
        State(path)
    assert target.read_bytes() == b"UNIQUE"
    path.unlink()
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    public.chmod(0o755)
    with pytest.raises(StateError, match="directory_permissions"):
        State(public / "state.sqlite")


def _child(script: str, path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (fixed interpreter, inline fixture, no shell)
        [sys.executable, "-B", "-c", script, str(path)],
        env={"PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def test_crash_after_enqueue_preserves_durable_pending(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    script = """
import os, signal, sys
from pathlib import Path
from datetime import UTC, datetime
from goblinshift.entrypoints.ci_telemetry.model import AttemptMeta, project_attempt
from goblinshift.entrypoints.ci_telemetry.state import State
with State(Path(sys.argv[1])) as state:
    meta = AttemptMeta(1416763346,22,1,1,'a'*40,'success',datetime.now(UTC))
    event = project_attempt(meta,[],123)[0]
    state.enqueue([event])
    os.kill(os.getpid(), signal.SIGKILL)
"""
    result = _child(script, path)
    assert result.returncode == -signal.SIGKILL, result.stderr
    with State(path) as value:
        assert value.stats().pending == 1 and value.stats().delivered == 0


@pytest.mark.parametrize("phase", ["before_ack", "inside_ack"])
def test_crash_around_ack_keeps_checkpoint_atomic(tmp_path: Path, phase: str) -> None:
    path = tmp_path / "state.sqlite"
    with State(path, clock=lambda: NOW) as value:
        value.enqueue([event()])
    script = """
import os, signal, sqlite3, sys
from pathlib import Path
from goblinshift.entrypoints.ci_telemetry.state import State
from goblinshift.entrypoints.ci_telemetry.github import HttpReply
from goblinshift.entrypoints.ci_telemetry.otlp import OtlpClient, ExportDisposition
path = Path(sys.argv[1])
phase = PHASE
original = sqlite3.connect
class CrashConnection(sqlite3.Connection):
    crash = False
    def execute(self, sql, parameters=()):
        if self.crash and sql == 'COMMIT':
            os.kill(os.getpid(), signal.SIGKILL)
        return super().execute(sql, parameters)
sqlite3.connect = lambda *a, **kw: original(*a, **kw, factory=CrashConnection)
with State(path) as state:
    pending = state.pending(32,65536)
    token = path.with_suffix('.synthetic-token')
    token.write_text('SYNTHETIC')
    transport = lambda *_args: HttpReply(200, {'content-type':'application/json'}, b'{}')
    exported = OtlpClient(token,transport=transport).export(pending)
    assert exported.disposition == ExportDisposition.ACCEPTED
    ids = [item.event_id for item in pending]
    path.with_suffix('.accepted').write_text(ids[0])
    if phase == 'before_ack':
        os.kill(os.getpid(), signal.SIGKILL)
    state._connection.crash = True
    state.ack(ids)
""".replace("PHASE", repr(phase))
    result = _child(script, path)
    assert result.returncode == -signal.SIGKILL, result.stderr
    assert path.with_suffix(".accepted").read_text() == event().event_id
    with State(path, clock=lambda: NOW) as value:
        assert value.pending(32, 65536) == (event(),)
        assert value.stats().delivered == 0


def test_full_outbox_transaction_journal_fits_reserved_budget(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    with State(path, clock=lambda: NOW) as value:
        value.enqueue([event(n) for n in range(1, 4097)])
    script = """
import json, sqlite3, sys
from pathlib import Path
from goblinshift.entrypoints.ci_telemetry.state import State
path = Path(sys.argv[1])
original = sqlite3.connect
class MeasureConnection(sqlite3.Connection):
    measure = False
    def execute(self, sql, parameters=()):
        if self.measure and sql == 'COMMIT':
            journal = Path(str(path)+'-journal')
            size = path.stat().st_size + (journal.stat().st_size if journal.exists() else 0)
            path.with_suffix('.peak').write_text(json.dumps({'db_journal_bytes':size}))
        return super().execute(sql, parameters)
sqlite3.connect = lambda *a, **kw: original(*a, **kw, factory=MeasureConnection)
with State(path) as state:
    ids = [row[0] for row in state._connection.execute('SELECT event_id FROM outbox')]
    state._connection.measure = True
    state.ack(ids)
"""
    result = _child(script, path)
    assert result.returncode == 0, result.stderr
    assert (
        json.loads(path.with_suffix(".peak").read_text())["db_journal_bytes"] < DISK_RESERVE_BYTES
    )
    with State(path) as value:
        assert value.stats().delivered == 4096 and value.stats().pending == 0
