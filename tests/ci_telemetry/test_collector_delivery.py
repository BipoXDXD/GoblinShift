"""Synthetic GitHub metadata → production codec → real Collector → real log queries."""

import http.client
import json
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from string import Template

import pytest

from goblinshift.entrypoints.ci_telemetry.github import ROOT, GitHubClient, HttpReply
from goblinshift.entrypoints.ci_telemetry.loop import RoundReport, run_round
from goblinshift.entrypoints.ci_telemetry.model import CiEvent, project_attempt, unix_ns
from goblinshift.entrypoints.ci_telemetry.otlp import ExportDisposition, OtlpClient
from goblinshift.entrypoints.ci_telemetry.state import State
from tests.ci_telemetry.test_github import raw_run
from tests.ci_telemetry.test_model import job
from tests.openobserve.collector_harness import CollectorHarness
from tests.openobserve.conftest import (
    OTLP_TOKEN,
    now_us,
    wait_until,
)
from tests.openobserve.conftest import (
    collector_openobserve as collector_openobserve,
)

pytestmark = pytest.mark.openobserve
RECIPES = Path(__file__).resolve().parents[2] / "deploy" / "ci-telemetry" / "sql"
CANARY = "PRIVATE_METADATA_MUST_NOT_REACH_LOGS"
TOKEN_CANARY = "SYNTHETIC_GITHUB_TOKEN_MUST_NOT_REACH_LOGS"  # noqa: S105 (test canary)


def projected(
    run: int,
    *,
    attempt: int = 1,
    sha: str = "a" * 40,
    conclusion: str = "success",
    duration_ms: int | None = 1000,
    names: tuple[str, ...] = ("Verificações",),
) -> tuple[CiEvent, ...]:
    start = datetime.now(UTC) - timedelta(minutes=2)
    end = start + timedelta(milliseconds=duration_ms or 1000)
    payload = raw_run(
        id=run,
        run_attempt=attempt,
        head_sha=sha,
        conclusion=conclusion,
        run_started_at=start.isoformat(),
        created_at=start.isoformat(),
        actor={"login": CANARY},
        display_title=CANARY,
    )
    jobs = [
        job(
            id=run * 100 + attempt * 10 + index,
            run_id=run,
            run_attempt=attempt,
            head_sha=sha,
            name=name,
            conclusion=conclusion,
            started_at=start.isoformat() if duration_ms is not None else None,
            completed_at=end.isoformat() if duration_ms is not None else None,
            steps=[CANARY],
        )
        for index, name in enumerate(names)
    ]

    def source(path: str, headers: Mapping[str, str], _timeout: float) -> HttpReply:
        assert headers["Authorization"] == "Bearer " + TOKEN_CANARY
        if path == ROOT + f"/actions/runs/{run}/attempts/{attempt}":
            body: object = payload
        else:
            assert path == ROOT + f"/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100&page=1"
            body = {"total_count": len(jobs), "jobs": jobs}
        return HttpReply(200, {}, json.dumps(body).encode())

    client = GitHubClient(lambda: True, workflow_id=22, token=TOKEN_CANARY, transport=source)
    try:
        meta = client.attempt(run, attempt)
        page = client.jobs_page(run, attempt, 1)
        return project_attempt(meta, page.items, unix_ns(datetime.now(UTC)))
    finally:
        client.close()


class Delivery:
    def __init__(self, harness: CollectorHarness, directory: Path) -> None:
        self.harness = harness
        directory.mkdir(mode=0o700)
        token = directory / "otlp-token"
        token.write_text(OTLP_TOKEN)
        token.chmod(0o600)
        self.lose_ack = False
        self.reject_auth = False
        self.exporter = OtlpClient(token, transport=self.transport)
        self.state = State(directory / "state.sqlite")

    def close(self) -> None:
        self.exporter.close()
        self.state.close()

    def transport(self, body: bytes, headers: Mapping[str, str], timeout: float) -> HttpReply:
        connection = http.client.HTTPConnection(*self.harness.address, timeout=timeout)
        try:
            sent_headers = dict(headers)
            if self.reject_auth:
                sent_headers["Authorization"] = "Bearer SYNTHETIC_INVALID"
            connection.request("POST", "/v1/logs", body, sent_headers)
            response = connection.getresponse()
            reply = HttpReply(
                response.status,
                {key.lower(): value for key, value in response.getheaders()},
                response.read(65537),
            )
            if self.lose_ack:
                raise ConnectionError("synthetic lost ACK")
            return reply
        finally:
            connection.close()

    def query(self, sql: str) -> list[dict[str, object]]:
        assert self.harness.api is not None
        return self.harness.api.search(sql, "logs", now_us() - 3600_000_000, now_us() + 60_000_000)

    def recipe(self, name: str, sha: str = "") -> list[dict[str, object]]:
        assert re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", self.harness.stream)
        assert sha == "" or re.fullmatch(r"[0-9a-f]{40}", sha)
        template = Template((RECIPES / (name + ".sql")).read_text())
        return self.query(template.substitute(stream=self.harness.stream, sha=sha))

    def copies(self, expected: Sequence[CiEvent], minimum: int = 1) -> list[dict[str, object]]:
        assert self.harness.api is not None
        api = self.harness.api
        wait_until(
            lambda: api.stream_fields(self.harness.stream, "logs") or None,
            "CI log schema",
        )
        sql = Template('SELECT * FROM "$stream"').substitute(stream=self.harness.stream)

        def complete() -> list[dict[str, object]] | None:
            rows = self.query(sql)
            return (
                rows
                if all(
                    sum(row.get("event_id") == event.event_id for row in rows) >= minimum
                    for event in expected
                )
                else None
            )

        return wait_until(complete, "CI IDs persisted by OpenObserve")

    def send(self, events: Sequence[CiEvent]) -> None:
        for offset in range(0, len(events), 32):
            assert (
                self.exporter.export(events[offset : offset + 32]).disposition
                is ExportDisposition.ACCEPTED
            )
        self.copies(events)

    def round(self) -> RoundReport:
        now = datetime.now(UTC)
        self.state.save_source_validation(22, now)

        def source(path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
            assert path.startswith(ROOT + "/actions/runs?")
            return HttpReply(200, {}, b'{"total_count":0,"workflow_runs":[]}')

        github = GitHubClient(lambda: False, workflow_id=22, transport=source)
        try:
            return run_round(github, self.state, self.exporter, now, time.monotonic() + 30)
        finally:
            github.close()


@pytest.fixture
def delivery(collector_openobserve: CollectorHarness, tmp_path: Path) -> Iterator[Delivery]:
    client = Delivery(collector_openobserve, tmp_path / "ci-private")
    try:
        yield client
    finally:
        client.close()


def test_attempts_duplicates_and_privacy(
    delivery: Delivery, caplog: pytest.LogCaptureFixture
) -> None:
    events = projected(11, conclusion="failure") + projected(11, attempt=2)
    delivery.send(events)
    before = {name: delivery.recipe(name) for name in ("results", "frequency", "failure-success")}
    delivery.send(events)
    rows = delivery.copies(events, minimum=2)
    assert {name: delivery.recipe(name) for name in before} == before
    assert [row["attempt"] for row in before["results"]] == [1, 2]
    assert [row["workflow_conclusion"] for row in before["results"]] == ["failure", "success"]
    assert len(before["failure-success"]) == 1
    assert before["failure-success"][0]["failed_attempt"] == 1
    assert before["failure-success"][0]["successful_attempt"] == 2
    assert sum(int(str(row["observed_jobs"])) for row in before["frequency"]) == 2
    serialized = json.dumps(rows) + caplog.text
    assert (
        CANARY not in serialized and TOKEN_CANARY not in serialized and OTLP_TOKEN not in serialized
    )
    assert all(row["service_name"] == "goblinshift-ci" for row in rows)
    assert all(str(row["main"]).lower() == "true" for row in rows)


def test_job_trend_separates_sha_missing_and_unknown_alias(delivery: Delivery) -> None:
    events = (
        projected(21)
        + projected(22, sha="b" * 40, duration_ms=2000)
        + projected(23, sha="b" * 40, duration_ms=2000)
        + projected(24, sha="c" * 40, duration_ms=None, conclusion="skipped")
        + projected(25, names=(CANARY,))
        + projected(26, names=(CANARY,))
    )
    delivery.send(events)
    before = delivery.recipe("job-trend")
    delivery.send(events)
    delivery.copies(events, minimum=2)
    assert delivery.recipe("job-trend") == before
    known = [row for row in before if row["job"] == "checks"]
    by_sha = {row["sha"]: row for row in known}
    assert (by_sha["a" * 40]["n"], by_sha["a" * 40]["p50_ms"]) == (1, 1000)
    assert (by_sha["b" * 40]["n"], by_sha["b" * 40]["p50_ms"], by_sha["b" * 40]["p90_ms"]) == (
        2,
        2000,
        2000,
    )
    assert by_sha["c" * 40]["duration_missing"] == 1
    # OpenObserve omits SQL NULL columns from JSON hits.
    assert by_sha["c" * 40].get("p50_ms") is None
    unknown = [row for row in before if row["job"] == "other"]
    assert len(unknown) == 2 and len({row["other_job_id"] for row in unknown}) == 2
    assert all(
        row["n"] == 1 and row.get("p50_ms") is None and row.get("p90_ms") is None for row in unknown
    )


def test_workflow_wall_time_is_not_job_sum_or_missing_zero(delivery: Delivery) -> None:
    delivery.send(projected(31, names=("Verificações", "Tipos")) + projected(32, duration_ms=None))
    rows = delivery.recipe("wall-time")
    assert len(rows) == 2
    assert rows[0]["visible_wall_ms"] == 1000
    jobs = delivery.recipe("results")
    assert sum(float(str(row["job_duration_ms"])) for row in jobs if row["run_id"] == 31) == 2000
    assert rows[1].get("visible_wall_ms") is None and rows[1].get("ended_ns") is None


def test_loop_keeps_pending_during_receiver_outage_and_lost_ack(delivery: Delivery) -> None:
    events = projected(41)
    delivery.state.enqueue(events)
    container = delivery.harness.container.get_wrapped_container()
    container.stop(timeout=1)
    try:
        report = delivery.round()
        assert report.reason == "otlp_backoff" and report.pending == len(events)
        assert report.coverage_incomplete and delivery.state.stats().delivered == 0
    finally:
        container.start()
    # Docker may allocate a different published host port when restarting this fixture.
    delivery.harness.address = (
        delivery.harness.container.get_container_host_ip(),
        int(delivery.harness.container.get_exposed_port(4318)),
    )

    def receiver_ready() -> bool | None:
        try:
            return True if delivery.harness.post([], authenticated=False) == 401 else None
        except OSError, http.client.HTTPException:
            return None

    wait_until(receiver_ready, "authenticated receiver after fixture restart", 90)
    delivery.state.set_retry("otlp", datetime.now(UTC) - timedelta(seconds=1))
    delivery.lose_ack = True
    lost = delivery.round()
    assert lost.reason == "otlp_backoff" and lost.pending == len(events)
    delivery.copies(events)
    delivery.lose_ack = False
    delivery.state.set_retry("otlp", datetime.now(UTC) - timedelta(seconds=1))
    recovered = delivery.round()
    assert recovered.pending == 0 and recovered.exported == len(events)
    assert delivery.state.stats().delivered == len(events)
    delivery.copies(events, minimum=2)
    assert delivery.recipe("coverage")[0]["observed_events"] == len(events)


def test_missing_backend_and_quarantine_do_not_claim_complete_coverage(delivery: Delivery) -> None:
    delivery.send(projected(51))
    missing = projected(52, sha="b" * 40)
    delivery.state.enqueue(missing)
    delivery.reject_auth = True
    report = delivery.round()
    delivery.reject_auth = False
    assert report.quarantined == len(missing) and report.coverage_incomplete
    empty = delivery.recipe("coverage", "b" * 40)[0]
    assert empty["observed_events"] == 0 and empty.get("observed_success_fraction") is None
    assert empty["coverage_state"] == "unknown_without_source_reconciliation"
    # A real Collector ACK during a backend outage is not a backend persistence receipt.
    accepted_only = projected(53, sha="c" * 40)
    delivery.state.enqueue(accepted_only)
    requests_before = wait_until(
        lambda: delivery.harness.snapshot().metric("http_client_request_duration_count"),
        "completed warmup HTTP export",
    )
    assert requests_before >= 1
    delivery.harness.set_destination_mode("unavailable")
    try:
        acknowledged = delivery.round()
        assert acknowledged.pending == 0 and acknowledged.exported == len(accepted_only)
        assert acknowledged.coverage_incomplete  # Previous quarantine still exists.
        assert delivery.state.stats().delivered == len(accepted_only)

        def retrying() -> bool | None:
            snapshot = delivery.harness.snapshot()
            active = snapshot.metric("otelcol_exporter_in_flight_requests", data_type="logs")
            requests = snapshot.metric("http_client_request_duration_count")
            return (
                True
                if active is not None
                and active >= 1
                and requests is not None
                and requests >= requests_before + 1
                else None
            )

        wait_until(retrying, "Collector retry during destination outage")
        assert delivery.recipe("coverage", "c" * 40)[0]["observed_events"] == 0
    finally:
        delivery.harness.set_destination_mode("ok")
    delivery.copies(accepted_only)
    observed = delivery.recipe("coverage")[0]
    assert observed["observed_success_fraction"] == 1
    assert observed["coverage_state"] == "unknown_without_source_reconciliation"
