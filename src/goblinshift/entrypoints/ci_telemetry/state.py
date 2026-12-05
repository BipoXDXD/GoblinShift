"""Transactional local outbox. Discovery progress never acknowledges remote delivery."""

import json
import os
import sqlite3
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .model import EPOCH, CiError, CiEvent, identifier, unix_ns

SCHEMA_VERSION = 1
PAGE_SIZE = 4096
DISK_RESERVE_BYTES = 96 * 1024 * 1024
QUARANTINE_REASONS = frozenset(
    {
        "partial_success",
        "invalid_response",
        "response_too_large",
        "rejected",
        "invalid_batch",
    }
)
SCHEMA = (
    "CREATE TABLE outbox (event_id TEXT PRIMARY KEY, payload TEXT NOT NULL, "
    "payload_bytes INTEGER NOT NULL, "
    "status TEXT NOT NULL CHECK(status IN ('pending','quarantined')), "
    "reason TEXT)",
    "CREATE TABLE delivered (event_id TEXT PRIMARY KEY, delivered_ns INTEGER NOT NULL)",
    "CREATE INDEX delivered_time ON delivered(delivered_ns)",
    "CREATE TABLE candidates (run_id INTEGER NOT NULL, attempt INTEGER NOT NULL, "
    "created_ns INTEGER NOT NULL, PRIMARY KEY(run_id, attempt))",
    "CREATE TABLE scan (id INTEGER PRIMARY KEY CHECK(id=1), start_ns INTEGER NOT NULL, "
    "end_ns INTEGER NOT NULL, next_page INTEGER NOT NULL, incomplete INTEGER NOT NULL)",
    "CREATE TABLE request_budget (id INTEGER PRIMARY KEY, at_ns INTEGER NOT NULL)",
    "CREATE TABLE control (name TEXT PRIMARY KEY, value INTEGER NOT NULL)",
)
TABLES = {"outbox", "delivered", "candidates", "scan", "request_budget", "control"}
COUNT_SQL = {
    "outbox": "SELECT COUNT(*) FROM outbox",
    "delivered": "SELECT COUNT(*) FROM delivered",
    "candidates": "SELECT COUNT(*) FROM candidates",
    "request_budget": "SELECT COUNT(*) FROM request_budget",
}


class StateError(CiError):
    """A closed storage failure code without SQL, paths, payloads or exception messages."""


@dataclass(frozen=True, slots=True)
class StateLimits:
    max_pages: int = 8192
    max_events: int = 4096
    max_payload_bytes: int = 16 * 1024 * 1024
    max_candidates: int = 256
    max_delivered: int = 100000
    retention_seconds: int = 30 * 86400
    requests_per_window: int = 30
    request_window_seconds: int = 3600

    def __post_init__(self) -> None:
        if any(type(value) is not int or value <= 0 for value in asdict(self).values()):
            raise StateError("invalid_limits")


DEFAULT_LIMITS = StateLimits()


@dataclass(frozen=True, slots=True)
class RunCandidate:
    run_id: int
    attempt: int
    created_at: datetime

    def __post_init__(self) -> None:
        identifier(self.run_id)
        if identifier(self.attempt) > 100:
            raise StateError("attempt_limit")
        _instant(self.created_at)


@dataclass(frozen=True, slots=True)
class ScanState:
    start: datetime
    end: datetime
    next_page: int
    incomplete: bool

    def __post_init__(self) -> None:
        if (
            _instant(self.start) > _instant(self.end)
            or type(self.next_page) is not int
            or not 0 <= self.next_page <= 11
            or type(self.incomplete) is not bool
        ):
            raise StateError("invalid_scan")


@dataclass(frozen=True, slots=True)
class StateStats:
    pending: int
    quarantined: int
    payload_bytes: int
    delivered: int
    candidates: int
    coverage_incomplete: bool


@dataclass(frozen=True, slots=True)
class SourceValidation:
    workflow_id: int
    validated_at: datetime


def _instant(value: datetime) -> int:
    if value.tzinfo is None:
        raise StateError("invalid_clock")
    result = unix_ns(value.astimezone(UTC))
    if not 0 <= result <= 2**63 - 1:
        raise StateError("invalid_clock")
    return result


def _datetime(value: int) -> datetime:
    return EPOCH + timedelta(microseconds=value // 1000)


def _storage_error(error: sqlite3.Error) -> StateError:
    code = (getattr(error, "sqlite_errorcode", 0) or 0) & 255
    reason = {
        sqlite3.SQLITE_FULL: "state_full",
        sqlite3.SQLITE_BUSY: "state_busy",
        sqlite3.SQLITE_LOCKED: "state_busy",
        sqlite3.SQLITE_CORRUPT: "state_corrupt",
        sqlite3.SQLITE_NOTADB: "state_corrupt",
        sqlite3.SQLITE_READONLY: "state_readonly",
    }.get(code, "state_sqlite")
    return StateError(reason)


class State:
    def __init__(
        self,
        path: Path,
        *,
        limits: StateLimits = DEFAULT_LIMITS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.path = path
        self.limits = limits
        self.clock = clock
        self._connection: sqlite3.Connection
        try:
            if not path.parent.is_dir() or path.parent.stat().st_mode & 0o077:
                raise StateError("directory_permissions")
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                    raise StateError("database_permissions")
            finally:
                os.close(descriptor)
            self._connection = sqlite3.connect(path, timeout=2, autocommit=True)
            self._connection.execute("PRAGMA page_size=4096")
            if self._connection.execute("PRAGMA page_size").fetchone()[0] != PAGE_SIZE:
                raise StateError("page_size_changed")
            if self._connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise StateError("journal_mode_changed")
            self._connection.execute("PRAGMA synchronous=FULL")
            self._connection.execute("PRAGMA cache_size=-1024")
            self._connection.execute("PRAGMA mmap_size=0")
            self._connection.execute("PRAGMA trusted_schema=OFF")
            maximum = self._connection.execute(
                f"PRAGMA max_page_count={limits.max_pages}"
            ).fetchone()[0]
            if maximum != limits.max_pages:
                raise StateError("database_exceeds_cap")
            version = self._connection.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                row[0]
                for row in self._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if version == 0 and not tables:
                with self._transaction():
                    for statement in SCHEMA:
                        self._connection.execute(statement)
                    self._connection.execute("PRAGMA user_version=1")
            elif version != SCHEMA_VERSION or tables != TABLES:
                raise StateError("schema_incompatible")
        except sqlite3.Error as error:
            self._close_failed()
            raise _storage_error(error) from None
        except OSError:
            self._close_failed()
            raise StateError("state_io") from None
        except StateError:
            self._close_failed()
            raise

    def _close_failed(self) -> None:
        if hasattr(self, "_connection"):
            self._connection.close()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> State:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            yield
            self._connection.execute("COMMIT")
        except BaseException as error:
            try:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
            except sqlite3.Error as rollback_error:
                raise _storage_error(rollback_error) from None
            if isinstance(error, sqlite3.Error):
                raise _storage_error(error) from None
            raise

    def _count(self, table: str) -> int:
        # Every call site supplies one of these constants, never remote input.
        if table not in COUNT_SQL:
            raise StateError("invalid_table")
        return int(self._connection.execute(COUNT_SQL[table]).fetchone()[0])

    def _expire(self, now_ns: int) -> None:
        cutoff = now_ns - self.limits.retention_seconds * 1_000_000_000
        self._connection.execute("DELETE FROM delivered WHERE delivered_ns < ?", (cutoff,))

    def maintain(self) -> None:
        """Durably release expired dedupe IDs, without changing outbox or request budget."""
        with self._transaction():
            self._expire(_instant(self.clock()))

    def _check_capacity(self) -> None:
        events, payload_bytes = self._connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(payload_bytes),0) FROM outbox"
        ).fetchone()
        if events > self.limits.max_events or payload_bytes > self.limits.max_payload_bytes:
            raise StateError("outbox_full")
        # Reserve dedupe space for all pending/quarantined records before export.
        if self._count("delivered") + events > self.limits.max_delivered:
            raise StateError("dedupe_full")
        if self._count("candidates") > self.limits.max_candidates:
            raise StateError("candidates_full")

    def enqueue(self, events: Sequence[CiEvent]) -> None:
        if len(events) > self.limits.max_events:
            raise StateError("outbox_full")
        with self._transaction():
            self._expire(_instant(self.clock()))
            for event in events:
                payload = json.dumps(asdict(event), separators=(",", ":"), allow_nan=False)
                self._connection.execute(
                    "INSERT OR IGNORE INTO outbox(event_id,payload,payload_bytes,status) "
                    "SELECT ?,?,?,'pending' WHERE NOT EXISTS "
                    "(SELECT 1 FROM delivered WHERE event_id=?)",
                    (event.event_id, payload, len(payload.encode("utf-8")), event.event_id),
                )
            self._check_capacity()

    def pending(self, limit: int, max_bytes: int) -> tuple[CiEvent, ...]:
        if type(limit) is not int or not 1 <= limit <= 32 or not 1 <= max_bytes <= 65536:
            raise StateError("invalid_batch_limit")
        result: list[CiEvent] = []
        size = 0
        try:
            rows = self._connection.execute(
                "SELECT payload,payload_bytes FROM outbox WHERE status='pending' "
                "ORDER BY rowid LIMIT ?",
                (limit,),
            )
            for payload, length in rows:
                if size + length > max_bytes:
                    break
                result.append(CiEvent(**json.loads(payload)))
                size += length
            return tuple(result)
        except sqlite3.Error as error:
            raise _storage_error(error) from None
        except ValueError, TypeError, KeyError:
            raise StateError("state_payload_invalid") from None

    def ack(self, event_ids: Sequence[str]) -> None:
        with self._transaction():
            now = _instant(self.clock())
            self._expire(now)
            for event_id in event_ids:
                self._connection.execute(
                    "INSERT OR IGNORE INTO delivered(event_id,delivered_ns) "
                    "SELECT event_id,? FROM outbox WHERE event_id=? AND status='pending'",
                    (now, event_id),
                )
                self._connection.execute(
                    "DELETE FROM outbox WHERE event_id=? AND status='pending'", (event_id,)
                )
            self._check_capacity()

    def quarantine(self, event_ids: Sequence[str], reason: str) -> None:
        if reason not in QUARANTINE_REASONS:
            raise StateError("invalid_quarantine_reason")
        with self._transaction():
            self._connection.executemany(
                "UPDATE outbox SET status='quarantined',reason=? WHERE event_id=?",
                [(reason, event_id) for event_id in event_ids],
            )

    def reserve_request(self, now: datetime) -> bool:
        value = _instant(now)
        with self._transaction():
            last = self._control("last_request_clock")
            if last is not None and value < last:
                return False
            self._set_control("last_request_clock", value)
            self._connection.execute(
                "DELETE FROM request_budget WHERE at_ns<=?",
                (value - self.limits.request_window_seconds * 1_000_000_000,),
            )
            if self._count("request_budget") >= self.limits.requests_per_window:
                return False
            self._connection.execute("INSERT INTO request_budget(at_ns) VALUES(?)", (value,))
            return True

    def _control(self, name: str) -> int | None:
        row = self._connection.execute("SELECT value FROM control WHERE name=?", (name,)).fetchone()
        return int(row[0]) if row else None

    def _set_control(self, name: str, value: int) -> None:
        self._connection.execute(
            "INSERT INTO control(name,value) VALUES(?,?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
            (name, value),
        )

    def save_scan(self, scan: ScanState) -> None:
        with self._transaction():
            self._save_scan(scan)

    def _save_scan(self, scan: ScanState) -> None:
        self._connection.execute(
            "INSERT OR REPLACE INTO scan VALUES(1,?,?,?,?)",
            (_instant(scan.start), _instant(scan.end), scan.next_page, int(scan.incomplete)),
        )

    def load_scan(self) -> ScanState | None:
        try:
            row = self._connection.execute(
                "SELECT start_ns,end_ns,next_page,incomplete FROM scan"
            ).fetchone()
            return (
                ScanState(_datetime(row[0]), _datetime(row[1]), row[2], bool(row[3]))
                if row
                else None
            )
        except sqlite3.Error as error:
            raise _storage_error(error) from None

    def record_page(self, scan: ScanState, items: Sequence[RunCandidate]) -> None:
        if len(items) > self.limits.max_candidates:
            raise StateError("candidates_full")
        with self._transaction():
            for item in items:
                workflow_id = f"1416763346:{item.run_id}:{item.attempt}:workflow"
                known = self._connection.execute(
                    "SELECT 1 FROM outbox WHERE event_id=? UNION ALL "
                    "SELECT 1 FROM delivered WHERE event_id=? LIMIT 1",
                    (workflow_id, workflow_id),
                ).fetchone()
                if not known:
                    self._connection.execute(
                        "INSERT OR IGNORE INTO candidates VALUES(?,?,?)",
                        (item.run_id, item.attempt, _instant(item.created_at)),
                    )
            self._check_capacity()
            self._save_scan(scan)

    def next_candidate(self) -> RunCandidate | None:
        try:
            row = self._connection.execute(
                "SELECT c.run_id,c.attempt,c.created_ns FROM candidates c "
                "LEFT JOIN control r ON r.name='candidate_retry:'||c.run_id||':'||c.attempt "
                "WHERE r.value IS NULL OR r.value<=? "
                "ORDER BY c.created_ns,c.run_id,c.attempt LIMIT 1",
                (_instant(self.clock()),),
            ).fetchone()
            return RunCandidate(row[0], row[1], _datetime(row[2])) if row else None
        except sqlite3.Error as error:
            raise _storage_error(error) from None

    def complete_candidate(self, run_id: int, attempt: int) -> None:
        identifier(run_id)
        identifier(attempt)
        workflow_id = f"1416763346:{run_id}:{attempt}:workflow"
        with self._transaction():
            if not self._connection.execute(
                "SELECT 1 FROM outbox WHERE event_id=? UNION ALL "
                "SELECT 1 FROM delivered WHERE event_id=? LIMIT 1",
                (workflow_id, workflow_id),
            ).fetchone():
                raise StateError("candidate_not_materialized")
            self._connection.execute(
                "DELETE FROM candidates WHERE run_id=? AND attempt=?", (run_id, attempt)
            )
            self._connection.execute(
                "DELETE FROM control WHERE name=?", (f"candidate_retry:{run_id}:{attempt}",)
            )

    def known_attempt(self, run_id: int, attempt: int) -> bool:
        identifier(run_id)
        identifier(attempt)
        key = f"1416763346:{run_id}:{attempt}:workflow"
        try:
            return (
                self._connection.execute(
                    "SELECT 1 FROM candidates WHERE run_id=? AND attempt=? UNION ALL "
                    "SELECT 1 FROM outbox WHERE event_id=? UNION ALL "
                    "SELECT 1 FROM delivered WHERE event_id=? LIMIT 1",
                    (run_id, attempt, key, key),
                ).fetchone()
                is not None
            )
        except sqlite3.Error as error:
            raise _storage_error(error) from None

    def defer_candidate(self, run_id: int, attempt: int, retry_at: datetime) -> None:
        identifier(run_id)
        identifier(attempt)
        with self._transaction():
            if not self._connection.execute(
                "SELECT 1 FROM candidates WHERE run_id=? AND attempt=?",
                (run_id, attempt),
            ).fetchone():
                raise StateError("candidate_unknown")
            self._set_control(f"candidate_retry:{run_id}:{attempt}", _instant(retry_at))

    def source_validation(self) -> SourceValidation | None:
        try:
            workflow_id = self._control("validated_workflow")
            validated_ns = self._control("source_validated_at")
            if workflow_id is None or validated_ns is None:
                return None
            return SourceValidation(identifier(workflow_id), _datetime(validated_ns))
        except sqlite3.Error as error:
            raise _storage_error(error) from None

    def save_source_validation(self, workflow_id: int, now: datetime) -> None:
        identifier(workflow_id)
        with self._transaction():
            self._set_control("validated_workflow", workflow_id)
            self._set_control("source_validated_at", _instant(now))

    def note_gap(self) -> None:
        with self._transaction():
            self._set_control("coverage_gap", 1)

    def record_failure(self, scope: str) -> int:
        if scope not in {"github", "otlp"}:
            raise StateError("invalid_retry_scope")
        with self._transaction():
            count = min(4, (self._control("failures_" + scope) or 0) + 1)
            self._set_control("failures_" + scope, count)
            return count

    def clear_failures(self, scope: str) -> None:
        if scope not in {"github", "otlp"}:
            raise StateError("invalid_retry_scope")
        with self._transaction():
            self._set_control("failures_" + scope, 0)

    def set_retry(self, scope: str, retry_at: datetime) -> None:
        if scope not in {"github", "otlp"}:
            raise StateError("invalid_retry_scope")
        with self._transaction():
            self._set_control("retry_" + scope, _instant(retry_at))

    def retry_at(self, scope: str) -> datetime | None:
        if scope not in {"github", "otlp"}:
            raise StateError("invalid_retry_scope")
        try:
            value = self._control("retry_" + scope)
            return _datetime(value) if value is not None else None
        except sqlite3.Error as error:
            raise _storage_error(error) from None

    def stats(self) -> StateStats:
        try:
            counts = dict(
                self._connection.execute("SELECT status,COUNT(*) FROM outbox GROUP BY status")
            )
            payload = self._connection.execute(
                "SELECT COALESCE(SUM(payload_bytes),0) FROM outbox"
            ).fetchone()[0]
            scan = self.load_scan()
            candidates = self._count("candidates")
            pending = counts.get("pending", 0)
            quarantined = counts.get("quarantined", 0)
            return StateStats(
                pending,
                quarantined,
                payload,
                self._count("delivered"),
                candidates,
                scan is None
                or scan.incomplete
                or scan.next_page != 0
                or bool(self._control("coverage_gap"))
                or bool(pending or quarantined or candidates),
            )
        except sqlite3.Error as error:
            raise _storage_error(error) from None
