import json
import os
import time
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry.github import ROOT, GitHubClient, HttpReply
from goblinshift.entrypoints.ci_telemetry.loop import (
    RoundReport,
    instance_lock,
    read_github_token,
    run_round,
    serve,
)
from goblinshift.entrypoints.ci_telemetry.model import CiError
from goblinshift.entrypoints.ci_telemetry.otlp import OtlpClient
from goblinshift.entrypoints.ci_telemetry.state import RunCandidate, ScanState, State, StateLimits
from tests.ci_telemetry.test_github import raw_run
from tests.ci_telemetry.test_model import job
from tests.ci_telemetry.test_state import NOW, event


class Api:
    def __init__(self) -> None:
        self.paths: list[str] = []
        self.runs = [raw_run()]
        self.job_pages: dict[int, dict[str, object]] = {1: {"total_count": 1, "jobs": [job()]}}
        self.run_payload = raw_run()
        self.run_pages: dict[int, dict[str, object]] | None = None
        self.failure: HttpReply | None = None

    def __call__(self, path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        self.paths.append(path)
        if self.failure is not None:
            return self.failure
        if path == ROOT:
            data: object = {
                "id": 1416763346,
                "private": False,
                "visibility": "public",
                "default_branch": "main",
            }
        elif path.endswith("/workflows/ci.yml"):
            data = {"id": 22, "path": ".github/workflows/ci.yml"}
        elif "/jobs?" in path:
            data = self.job_pages[int(path.rsplit("=", 1)[1])]
        elif "/attempts/" in path:
            data = self.run_payload
        elif self.run_pages is not None:
            data = self.run_pages[int(path.rsplit("=", 1)[1])]
        else:
            data = {"total_count": len(self.runs), "workflow_runs": self.runs}
        return HttpReply(200, {}, json.dumps(data).encode())


def observer(tmp_path: Path, api: Api) -> tuple[GitHubClient, OtlpClient, list[bytes]]:
    token = tmp_path / "token"
    token.write_text("SYNTHETIC")
    exported: list[bytes] = []

    def transport(body: bytes, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        exported.append(body)
        return HttpReply(200, {"content-type": "application/json"}, b"{}")

    return (
        GitHubClient(lambda: False, transport=api),
        OtlpClient(token, transport=transport),
        exported,
    )


def round_for(gh: GitHubClient, state: State, exporter: OtlpClient) -> RoundReport:
    return run_round(gh, state, exporter, NOW, time.monotonic() + 30)


def test_four_request_round_resumes_candidate_then_delivers(tmp_path: Path) -> None:
    api = Api()
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            first = round_for(gh, state, exporter)
            assert first.github_requests == 4 and len(api.paths) == 4
            assert first.coverage_incomplete and first.candidates == 1
            assert state.stats().delivered == 0
            second = round_for(gh, state, exporter)
            assert second.collected == second.exported == 2
            assert second.github_requests <= 4
            assert state.stats().delivered == 2
            assert len(bodies) == 1
            assert second.coverage_incomplete is False
    finally:
        gh.close()
        exporter.close()


def test_budget_is_persisted_across_observer_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    api = Api()
    api.runs = []
    for iteration in range(35):
        gh, exporter, _bodies = observer(tmp_path, api)
        try:
            with State(path, clock=lambda: NOW) as state:
                report = round_for(gh, state, exporter)
                assert report.github_requests <= 4
                if iteration >= 30:
                    assert report.reason == "request_budget"
        finally:
            gh.close()
            exporter.close()
    assert len(api.paths) == 30


@pytest.mark.parametrize(
    "headers,seconds",
    [
        ({"retry-after": "1200"}, 1200),
        ({}, 60),
    ],
)
def test_rate_backoff_persists_and_does_not_change_ci_result(
    tmp_path: Path,
    headers: dict[str, str],
    seconds: int,
) -> None:
    api = Api()
    api.failure = HttpReply(429 if headers else 403, headers, b"PRIVATE_CANARY")
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        path = tmp_path / "state.sqlite"
        with State(path, clock=lambda: NOW) as state:
            report = round_for(gh, state, exporter)
            assert report.reason == "github_backoff" and report.coverage_incomplete
            assert state.retry_at("github") == NOW + timedelta(seconds=seconds)
        with State(path, clock=lambda: NOW) as state:
            before = len(api.paths)
            round_for(gh, state, exporter)
            assert len(api.paths) == before
        assert bodies == [] and api.run_payload["conclusion"] == "success"
    finally:
        gh.close()
        exporter.close()


def test_daily_source_validation_survives_restart(tmp_path: Path) -> None:
    api = Api()
    api.runs = []
    gh, exporter, _bodies = observer(tmp_path, api)
    try:
        path = tmp_path / "state.sqlite"
        with State(path, clock=lambda: NOW) as state:
            round_for(gh, state, exporter)
        gh.close()
        gh = GitHubClient(lambda: False, transport=api)
        with State(path, clock=lambda: NOW) as state:
            report = round_for(gh, state, exporter)
            assert report.github_requests == 1
        assert api.paths.count(ROOT) == 1
    finally:
        gh.close()
        exporter.close()


def test_pending_drain_precedes_new_github_queries(tmp_path: Path) -> None:
    api = Api()
    gh, exporter, bodies = observer(tmp_path, api)
    api.runs = []
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.enqueue([event()])
            report = round_for(gh, state, exporter)
            assert report.exported == 1 and bodies
            assert state.stats().delivered == 1
    finally:
        gh.close()
        exporter.close()


def test_stop_and_expired_deadline_do_not_start_requests_or_exports(tmp_path: Path) -> None:
    api = Api()
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.enqueue([event()])
            report = run_round(gh, state, exporter, NOW, time.monotonic() + 30, stop=lambda: True)
            assert report.reason == "stopped"
            report = run_round(gh, state, exporter, NOW, time.monotonic() - 1)
            assert report.reason == "round_deadline"
            assert not api.paths and not bodies and state.stats().pending == 1
    finally:
        gh.close()
        exporter.close()


def test_job_page_cap_defers_without_materializing_partial_attempt(tmp_path: Path) -> None:
    api = Api()
    api.job_pages = {
        1: {"total_count": 201, "jobs": [job(id=n + 1) for n in range(100)]},
        2: {"total_count": 201, "jobs": [job(id=n + 101) for n in range(100)]},
    }
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.save_source_validation(22, NOW)
            state.record_page(
                ScanState(NOW - timedelta(days=7), NOW, 0, False), [RunCandidate(11, 1, NOW)]
            )
            report = round_for(gh, state, exporter)
            assert report.coverage_incomplete and report.candidates == 1
            assert not bodies and state.stats().delivered == 0
            assert state.next_candidate() is None
            assert all("page=3" not in path for path in api.paths)
    finally:
        gh.close()
        exporter.close()


def test_expired_candidate_is_retained_and_coverage_gap_is_sticky(tmp_path: Path) -> None:
    api = Api()
    api.runs = []
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.save_source_validation(22, NOW)
            state.record_page(
                ScanState(NOW - timedelta(days=8), NOW, 0, False),
                [RunCandidate(11, 1, NOW - timedelta(days=8))],
            )
            report = round_for(gh, state, exporter)
            assert report.coverage_incomplete and report.candidates == 1
            assert state.stats().coverage_incomplete
            assert not bodies and not any("/attempts/" in path for path in api.paths)
    finally:
        gh.close()
        exporter.close()


def test_instance_lock_prevents_second_writer_and_recovers(tmp_path: Path) -> None:
    path = tmp_path / "state.lock"
    with instance_lock(path), pytest.raises(CiError, match="instance_busy"), instance_lock(path):
        pytest.fail("second writer acquired lock")
    with instance_lock(path):
        pass


def test_empty_github_token_means_anonymous_and_invalid_token_is_not_exposed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "token"
    path.write_text("")
    assert read_github_token(path) == ""
    path.write_bytes(b"CANARY\ninternal")
    with pytest.raises(CiError, match="github_token_unavailable") as error:
        read_github_token(path)
    assert "CANARY" not in str(error.value)


def test_github_token_rejects_symlink_and_fifo_without_blocking(tmp_path: Path) -> None:
    token = tmp_path / "real"
    token.write_text("")
    link = tmp_path / "link"
    link.symlink_to(token)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for path in (link, fifo):
        started = time.monotonic()
        with pytest.raises(CiError, match="github_token_unavailable"):
            read_github_token(path)
        assert time.monotonic() - started < 0.1


def test_serve_stopped_does_not_read_network(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("")
    serve(
        lambda: True,
        lambda _seconds: pytest.fail("sleep"),
        state_path=tmp_path / "state.sqlite",
        github_token=token,
        otlp_token=token,
    )


def test_scan_resumes_pinned_window_after_restart_between_pages(tmp_path: Path) -> None:
    api = Api()
    api.run_pages = {
        1: {
            "total_count": 101,
            "workflow_runs": [raw_run(id=n + 1, status="in_progress") for n in range(100)],
        },
        2: {"total_count": 101, "workflow_runs": [raw_run(status="in_progress")]},
    }
    path = tmp_path / "state.sqlite"
    for page in (1, 2):
        gh, exporter, _bodies = observer(tmp_path, api)
        try:
            with State(path, clock=lambda: NOW) as state:
                report = round_for(gh, state, exporter)
                scan = state.load_scan()
                assert (
                    scan is not None and scan.start == NOW - timedelta(days=7) and scan.end == NOW
                )
                assert scan.next_page == (2 if page == 1 else 0)
                assert report.coverage_incomplete is (page == 1)
        finally:
            gh.close()
            exporter.close()
    paths = [path for path in api.paths if "/actions/runs?" in path]
    assert paths[0].endswith("page=1") and paths[1].endswith("page=2")
    assert paths[0].split("&page=")[0] == paths[1].split("&page=")[0]


def test_run_finishing_during_scan_is_discovered_by_next_scan(tmp_path: Path) -> None:
    api = Api()
    api.runs = [raw_run(status="in_progress")]
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            assert round_for(gh, state, exporter).collected == 0
            api.runs = [raw_run()]
            report = round_for(gh, state, exporter)
            assert report.collected == 2 and bodies and state.stats().delivered == 2
    finally:
        gh.close()
        exporter.close()


def test_new_attempt_preserves_first_attempt_and_ids(tmp_path: Path) -> None:
    api = Api()
    api.runs = [raw_run(run_attempt=2)]
    api.run_payload = raw_run(run_attempt=2)
    api.job_pages = {1: {"total_count": 1, "jobs": [job(run_attempt=2)]}}
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            previous = event(run=11, attempt=1)
            state.enqueue([previous])
            state.ack([previous.event_id])
            state.save_source_validation(22, NOW)
            report = round_for(gh, state, exporter)
            assert report.collected == 2 and state.stats().delivered == 3
            assert not any("/attempts/1" in path for path in api.paths)
            assert bodies and b'"intValue":"2"' in bodies[0]
            assert state.known_attempt(11, 1) and state.known_attempt(11, 2)
    finally:
        gh.close()
        exporter.close()


def test_run_page_cap_and_expired_window_remain_incomplete(tmp_path: Path) -> None:
    api = Api()
    api.run_pages = {
        10: {
            "total_count": 1001,
            "workflow_runs": [raw_run(status="in_progress") for _ in range(100)],
        }
    }
    gh, exporter, _bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.save_source_validation(22, NOW)
            state.save_scan(ScanState(NOW - timedelta(days=7), NOW, 10, False))
            report = round_for(gh, state, exporter)
            scan = state.load_scan()
            assert report.reason == "scan_limit" and report.coverage_incomplete
            assert scan is not None and scan.next_page == 11
            api.run_pages = {1: {"total_count": 0, "workflow_runs": []}}
            state.save_scan(ScanState(NOW - timedelta(days=15), NOW - timedelta(days=8), 2, False))
            report = round_for(gh, state, exporter)
            assert report.coverage_incomplete and state.stats().coverage_incomplete
            assert api.paths[-1].endswith("page=1")
    finally:
        gh.close()
        exporter.close()


def test_candidate_capacity_replays_page_without_losing_attempts(tmp_path: Path) -> None:
    api = Api()
    api.runs = [raw_run(run_attempt=3)]
    gh, exporter, _bodies = observer(tmp_path, api)
    try:
        with State(
            tmp_path / "state.sqlite", limits=StateLimits(max_candidates=2), clock=lambda: NOW
        ) as state:
            state.save_source_validation(22, NOW)
            # Discovery consumes the last per-round request, keeping both candidates pending.
            for _ in range(27):
                assert state.reserve_request(NOW)
            first = round_for(gh, state, exporter)
            scan = state.load_scan()
            assert first.coverage_incomplete and scan is not None and scan.next_page == 1
            assert state.known_attempt(11, 1) and state.known_attempt(11, 2)
            assert not state.known_attempt(11, 3)
            # Simulate materializing these candidates, then re-read the same page after reset.
            for attempt in (1, 2):
                state.enqueue([event(run=11, attempt=attempt)])
                state.complete_candidate(11, attempt)
                state.ack([event(run=11, attempt=attempt).event_id])
        later = NOW + timedelta(hours=2)
        with State(
            tmp_path / "state.sqlite", limits=StateLimits(max_candidates=2), clock=lambda: later
        ) as state:
            run_round(gh, state, exporter, later, time.monotonic() + 30)
            assert state.known_attempt(11, 3) and state.stats().coverage_incomplete
    finally:
        gh.close()
        exporter.close()


def test_quarantine_and_full_outbox_do_not_collect_or_claim_complete(tmp_path: Path) -> None:
    api = Api()
    gh, exporter, bodies = observer(tmp_path, api)
    try:
        with State(
            tmp_path / "state.sqlite", limits=StateLimits(max_events=1), clock=lambda: NOW
        ) as state:
            state.enqueue([event()])
            state.quarantine([event().event_id], "partial_success")
            report = round_for(gh, state, exporter)
            assert report.reason == "outbox_full" and report.coverage_incomplete
            assert report.quarantined == 1 and not api.paths and not bodies
    finally:
        gh.close()
        exporter.close()


def test_otlp_retry_is_persistent_and_preserves_pending(tmp_path: Path) -> None:
    api = Api()
    api.runs = []
    gh, old, _bodies = observer(tmp_path, api)
    old.close()
    sent: list[int] = []

    def unavailable(_body: bytes, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        sent.append(1)
        return HttpReply(503, {}, b"ERROR_CANARY")

    exporter = OtlpClient(tmp_path / "token", transport=unavailable)
    try:
        path = tmp_path / "state.sqlite"
        with State(path, clock=lambda: NOW) as state:
            state.enqueue([event()])
            first = round_for(gh, state, exporter)
            assert first.coverage_incomplete and first.pending == 1
            assert state.retry_at("otlp") == NOW + timedelta(seconds=30)
        with State(path, clock=lambda: NOW) as state:
            round_for(gh, state, exporter)
            assert len(sent) == 1 and state.stats().pending == 1
    finally:
        gh.close()
        exporter.close()


def test_round_deadline_caps_request_timeout_and_does_not_ack_late(tmp_path: Path) -> None:
    api = Api()
    gh, old, _bodies = observer(tmp_path, api)
    old.close()
    durations: list[float] = []

    def slow(_body: bytes, _headers: Mapping[str, str], timeout: float) -> HttpReply:
        durations.append(timeout)
        time.sleep(0.15)
        return HttpReply(200, {"content-type": "application/json"}, b"{}")

    exporter = OtlpClient(tmp_path / "token", transport=slow)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            state.enqueue([event()])
            started = time.monotonic()
            report = run_round(gh, state, exporter, NOW, started + 0.05)
            assert time.monotonic() - started < 0.14
            assert report.coverage_incomplete and state.stats().delivered == 0
            assert durations and 0 < durations[0] <= 0.05
            time.sleep(0.17)
            assert state.stats().pending == 1 and state.stats().delivered == 0
            assert not api.paths
    finally:
        gh.close()
        exporter.close()


def test_consecutive_rate_failures_and_daily_validation_are_bounded(tmp_path: Path) -> None:
    api = Api()
    api.failure = HttpReply(403, {}, b"ERROR_CANARY")
    gh, exporter, _bodies = observer(tmp_path, api)
    current = NOW
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: current) as state:
            for seconds in (60, 120, 240, 3600, 3600):
                before = len(api.paths)
                report = run_round(gh, state, exporter, current, time.monotonic() + 30)
                assert report.github_requests == 1 and len(api.paths) == before + 1
                assert state.retry_at("github") == current + timedelta(seconds=seconds)
                current += timedelta(seconds=seconds)
            api.failure, api.runs = None, []
            run_round(gh, state, exporter, current, time.monotonic() + 30)
            before = api.paths.count(ROOT)
            current += timedelta(hours=24)
            run_round(gh, state, exporter, current, time.monotonic() + 30)
            assert api.paths.count(ROOT) == before + 1
    finally:
        gh.close()
        exporter.close()


def test_regressive_clock_does_not_release_loop_budget(tmp_path: Path) -> None:
    api = Api()
    api.runs = []
    gh, exporter, _bodies = observer(tmp_path, api)
    try:
        with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
            for _ in range(30):
                assert state.reserve_request(NOW)
            report = run_round(gh, state, exporter, NOW - timedelta(hours=1), time.monotonic() + 30)
            assert report.reason == "request_budget" and not api.paths
    finally:
        gh.close()
        exporter.close()


def test_full_delivered_capacity_recovers_after_retention_and_restart(tmp_path: Path) -> None:
    api = Api()
    api.runs = []
    gh, exporter, bodies = observer(tmp_path, api)
    path = tmp_path / "state.sqlite"
    limits = StateLimits(max_delivered=2)
    try:
        with State(path, limits=limits, clock=lambda: NOW) as state:
            state.enqueue([event(1), event(2)])
            state.ack([event(1).event_id, event(2).event_id])
            assert state.stats().delivered == limits.max_delivered
        # Exactly thirty days is still inside the retention boundary.
        boundary = NOW + timedelta(days=30)
        with State(path, limits=limits, clock=lambda: boundary) as state:
            report = run_round(gh, state, exporter, boundary, time.monotonic() + 30)
            assert report.reason == "outbox_full" and state.stats().delivered == 2
            assert not api.paths and not bodies
        later = NOW + timedelta(days=31)
        with State(path, limits=limits, clock=lambda: later) as state:
            report = run_round(gh, state, exporter, later, time.monotonic() + 30)
            assert report.reason == "ok" and report.github_requests == len(api.paths) == 3
            assert state.stats().delivered == 0 and not bodies
        with State(path, limits=limits, clock=lambda: later) as state:
            assert state.stats().delivered == 0
    finally:
        gh.close()
        exporter.close()
