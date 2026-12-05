"""Finite polling rounds, persistent progress and fail-open analytical delivery."""

import fcntl
import json
import os
import stat
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .deadline import wall_deadline
from .github import GitHubClient, GitHubError
from .model import CiError, project_attempt, unix_ns
from .otlp import ExportDisposition, OtlpClient, _retry_after
from .state import RunCandidate, ScanState, State, StateError

POLL_SECONDS = 300
ROUND_SECONDS = 30
MAX_REQUESTS = 4
RETRO_WINDOW = timedelta(days=7)
DEFAULT_STATE = Path("/var/lib/goblinshift/ci-telemetry/state.sqlite")
GITHUB_TOKEN = Path("/run/secrets/ci_github_token")
OTLP_TOKEN = Path("/run/secrets/otlp_token")


class RoundStopError(CiError):
    pass


@dataclass(frozen=True, slots=True)
class RoundReport:
    github_requests: int
    collected: int
    exported: int
    pending: int
    quarantined: int
    candidates: int
    coverage_incomplete: bool
    reason: str


@dataclass
class _Round:
    github: GitHubClient
    state: State
    exporter: OtlpClient
    deadline: float
    monotonic: Callable[[], float]
    now: Callable[[], datetime]
    stop: Callable[[], bool]
    requests: int = 0
    collected: int = 0
    exported: int = 0
    reason: str = "ok"

    def check(self) -> None:
        if self.stop():
            raise RoundStopError("stopped")
        if self.monotonic() >= self.deadline:
            raise RoundStopError("round_deadline")

    def timeout(self) -> float:
        self.check()
        return min(5.0, self.deadline - self.monotonic())

    def reserve(self) -> bool:
        self.check()
        if self.requests >= MAX_REQUESTS:
            raise RoundStopError("round_request_limit")
        retry_at = self.state.retry_at("github")
        if retry_at is not None and retry_at > self.now():
            raise RoundStopError("github_backoff")
        headers = self.github.last_headers
        remaining = headers.get("x-ratelimit-remaining", "")
        if remaining.isascii() and remaining.isdecimal() and int(remaining) <= 6:
            reset = headers.get("x-ratelimit-reset", "")
            self.github.last_headers = {}
            try:
                reset_at = datetime.fromtimestamp(int(reset), UTC)
            except ValueError, OverflowError, OSError:
                reset_at = self.now() + timedelta(hours=1)
            if reset_at > self.now():
                self.state.set_retry("github", reset_at)
                raise RoundStopError("github_backoff")
        if not self.state.reserve_request(self.now()):
            raise RoundStopError("request_budget")
        self.requests += 1
        return True

    def drain(self) -> None:
        retry_at = self.state.retry_at("otlp")
        if retry_at is not None and retry_at > self.now():
            if self.state.stats().pending:
                self.reason = "otlp_backoff"
            return
        while True:
            self.check()
            pending = self.state.pending(32, 65536)
            if not pending:
                return
            result = self.exporter.export(pending)
            ids = [event.event_id for event in pending]
            if result.disposition is ExportDisposition.ACCEPTED:
                self.state.ack(ids)
                self.state.clear_failures("otlp")
                self.exported += len(ids)
            elif result.disposition is ExportDisposition.QUARANTINED:
                self.state.quarantine(ids, result.reason)
                self.state.note_gap()
                self.reason = "outbox_quarantined"
            else:
                failures = self.state.record_failure("otlp")
                delay = (30, 60, 120, 300)[failures - 1]
                retry_at = self.now() + timedelta(seconds=delay)
                if result.retry_at is not None:
                    retry_at = max(retry_at, result.retry_at)
                self.state.set_retry("otlp", retry_at)
                self.reason = "otlp_backoff"
                return

    def validate(self) -> None:
        saved = self.state.source_validation()
        if saved is None or self.now() - saved.validated_at >= timedelta(days=1):
            workflow_id = self.github.validate_source()
            self.state.save_source_validation(workflow_id, self.now())
        else:
            self.github.workflow_id = saved.workflow_id

    def discover(self) -> None:
        self.check()
        scan = self.state.load_scan()
        if scan is None or scan.next_page == 0:
            scan = ScanState(self.now() - RETRO_WINDOW, self.now(), 1, False)
        elif scan.next_page > 10 or scan.end < self.now() - RETRO_WINDOW:
            self.state.note_gap()
            scan = ScanState(self.now() - RETRO_WINDOW, self.now(), 1, True)
        page = self.github.runs_page(scan.start, scan.end, scan.next_page)
        available = self.state.limits.max_candidates - self.state.stats().candidates
        candidates: list[RunCandidate] = []
        overflow = False
        for run in page.items:
            for attempt in range(1, run.latest_attempt + 1):
                self.check()
                if self.state.known_attempt(run.run_id, attempt):
                    continue
                if len(candidates) >= available:
                    overflow = True
                    break
                candidates.append(RunCandidate(run.run_id, attempt, run.created_at))
            if overflow:
                break
        next_page = scan.next_page if overflow else scan.next_page + 1 if page.has_next else 0
        if next_page > 10:
            self.state.note_gap()
            self.reason = "scan_limit"
        elif overflow:
            self.reason = "candidate_capacity"
        self.state.record_page(
            replace(scan, next_page=next_page, incomplete=scan.incomplete or next_page > 10),
            candidates,
        )

    def candidate(self, candidate: RunCandidate) -> None:
        self.check()
        if candidate.created_at < self.now() - RETRO_WINDOW:
            self.state.note_gap()
            self.state.defer_candidate(
                candidate.run_id, candidate.attempt, self.now() + timedelta(hours=1)
            )
            self.reason = "candidate_expired"
            return
        meta = self.github.attempt(candidate.run_id, candidate.attempt)
        jobs: list[Mapping[str, object]] = []
        for page_number in (1, 2):
            page = self.github.jobs_page(candidate.run_id, candidate.attempt, page_number)
            jobs.extend(page.items)
            if not page.has_next:
                break
            if page_number == 2:
                raise CiError("job_page_limit")
        events = project_attempt(meta, jobs, unix_ns(self.now()))
        before = self.state.stats()
        self.state.enqueue(events)
        self.state.complete_candidate(candidate.run_id, candidate.attempt)
        after = self.state.stats()
        self.collected += after.pending + after.quarantined - before.pending - before.quarantined
        self.state.clear_failures("github")

    def github_error(self, error: GitHubError) -> None:
        failures = self.state.record_failure("github")
        retry_at = self.now() + timedelta(seconds=POLL_SECONDS)
        if error.reply is not None:
            status = error.reply.status
            if status in {403, 429}:
                retry_at = self.now() + timedelta(seconds=(60, 120, 240, 3600)[failures - 1])
                reset = error.reply.headers.get("x-ratelimit-reset", "")
                if error.reply.headers.get("x-ratelimit-remaining") == "0":
                    with suppress(ValueError, OverflowError, OSError):
                        retry_at = max(retry_at, datetime.fromtimestamp(int(reset), UTC))
                requested = _retry_after(error.reply.headers.get("retry-after"), self.now())
                if requested is not None:
                    retry_at = max(retry_at, requested)
            elif status in {401, 404}:
                retry_at = self.now() + timedelta(hours=1)
        self.state.set_retry("github", retry_at)
        self.reason = "github_backoff"

    def execute(self) -> None:
        self.drain()
        self.check()
        self.state.maintain()
        stats = self.state.stats()
        if (
            stats.pending + stats.quarantined >= self.state.limits.max_events
            or stats.payload_bytes >= self.state.limits.max_payload_bytes
            or stats.delivered + stats.pending + stats.quarantined
            >= self.state.limits.max_delivered
        ):
            raise RoundStopError("outbox_full")
        self.validate()
        discovered = False
        while True:
            self.check()
            candidate = self.state.next_candidate()
            if candidate is None:
                if discovered:
                    return
                if self.state.stats().candidates >= self.state.limits.max_candidates:
                    raise RoundStopError("candidate_capacity")
                self.discover()
                discovered = True
                candidate = self.state.next_candidate()
                if candidate is None:
                    return
            try:
                self.candidate(candidate)
            except GitHubError:
                raise
            except RoundStopError:
                raise
            except StateError:
                raise
            except CiError:
                self.state.note_gap()
                self.state.defer_candidate(
                    candidate.run_id, candidate.attempt, self.now() + timedelta(hours=1)
                )
                self.reason = "candidate_incomplete"
            self.drain()


def run_round(
    github: GitHubClient,
    state: State,
    exporter: OtlpClient,
    now: datetime,
    deadline: float,
    *,
    monotonic: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], datetime] | None = None,
    stop: Callable[[], bool] = lambda: False,
) -> RoundReport:
    clock = wall_clock if wall_clock is not None else lambda: now
    current = _Round(github, state, exporter, deadline, monotonic, clock, stop)
    phase = "round"
    try:
        with (
            github.scoped_budget(current.reserve, current.timeout),
            exporter.scoped_timeout(current.timeout),
            wall_deadline(max(0.0, deadline - monotonic())),
        ):
            phase = "source"
            current.execute()
            if current.requests:
                state.clear_failures("github")
    except RoundStopError as error:
        current.reason = str(error)
    except GitHubError as error:
        current.github_error(error)
    except StateError:
        current.reason = "state_unavailable"
    except TimeoutError:
        current.reason = "round_deadline"
    except CiError:
        state.note_gap()
        state.set_retry("github", clock() + timedelta(hours=1))
        current.reason = "source_invalid" if phase == "source" else "round_incomplete"
    stats = state.stats()
    reason = current.reason
    if reason == "ok":
        if stats.quarantined:
            reason = "outbox_quarantined"
        elif stats.pending:
            reason = "outbox_pending"
        elif stats.candidates:
            reason = "candidates_pending"
    return RoundReport(
        current.requests,
        current.collected,
        current.exported,
        stats.pending,
        stats.quarantined,
        stats.candidates,
        stats.coverage_incomplete or reason != "ok",
        reason,
    )


@contextmanager
def instance_lock(path: Path) -> Iterator[None]:
    if path.parent.stat().st_mode & 0o077:
        raise CiError("directory_permissions")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise CiError("invalid_lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CiError("instance_busy") from None
        yield
    finally:
        os.close(descriptor)


def read_github_token(path: Path) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        token = raw.decode("ascii").strip()
        if any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise ValueError
        return token
    except OSError, ValueError:
        raise CiError("github_token_unavailable") from None


def serve(
    stop: Callable[[], bool],
    sleep: Callable[[float], None],
    *,
    state_path: Path = DEFAULT_STATE,
    github_token: Path = GITHUB_TOKEN,
    otlp_token: Path = OTLP_TOKEN,
    once: bool = False,
    emit: Callable[[RoundReport], None] = lambda report: print(json.dumps(asdict(report))),
) -> None:
    with instance_lock(state_path.with_suffix(".lock")), State(state_path) as state:
        github = GitHubClient(lambda: False, token=read_github_token(github_token))
        exporter = OtlpClient(otlp_token)
        try:
            while not stop():
                report = run_round(
                    github,
                    state,
                    exporter,
                    datetime.now(UTC),
                    time.monotonic() + ROUND_SECONDS,
                    wall_clock=lambda: datetime.now(UTC),
                    stop=stop,
                )
                emit(report)
                if once:
                    return
                for _ in range(POLL_SECONDS):
                    if stop():
                        return
                    sleep(1)
        finally:
            github.close()
            exporter.close()
