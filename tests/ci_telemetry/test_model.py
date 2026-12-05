import json
from dataclasses import asdict, replace
from datetime import UTC, datetime

import pytest

from goblinshift.entrypoints.ci_telemetry.model import (
    REPOSITORY_ID,
    AttemptMeta,
    CiError,
    project_attempt,
)

NOW = datetime(2026, 12, 4, tzinfo=UTC)
SHA = "a" * 40
META = AttemptMeta(REPOSITORY_ID, 22, 11, 1, SHA, "failure", NOW)


def job(**changes: object) -> dict[str, object]:
    return {
        "id": 33,
        "run_id": 11,
        "run_attempt": 1,
        "head_sha": SHA,
        "head_branch": "main",
        "name": "Verificações",
        "status": "completed",
        "conclusion": "failure",
        "started_at": "2026-12-04T00:00:00Z",
        "completed_at": "2026-12-04T00:00:01Z",
        **changes,
    }


def test_parallel_jobs_do_not_sum_workflow_duration() -> None:
    events = project_attempt(META, [job(), job(id=34)], 123)
    assert [event.duration_ms for event in events] == [1000, 1000, 1000]
    assert events[0].event_id == "1416763346:11:1:workflow"
    assert events[1].job == "checks"


def test_rerun_partial_does_not_relabel_old_jobs() -> None:
    events = project_attempt(replace(META, attempt=2), [job(), job(id=34, run_attempt=2)], 123)
    assert [event.job_id for event in events] == [None, 34]
    assert events[1].event_id == "1416763346:11:2:34"


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": 12},
        {"head_sha": "b" * 40},
        {"run_attempt": None},
        {"run_attempt": 3},
        {"head_branch": "fork-main"},
        {"id": True},
        {"status": "in_progress"},
    ],
)
def test_untrusted_job_context_is_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(CiError):
        project_attempt(META, [job(**changes)], 123)


def test_payload_canaries_are_not_projected() -> None:
    canary = "PRIVATE_CANARY"
    events = project_attempt(
        META, [job(name=canary, actor=canary, steps=[canary], url=canary)], 123
    )
    assert canary not in json.dumps([asdict(event) for event in events])
    assert events[1].job == "other"


@pytest.mark.parametrize(
    "changes",
    [
        {"started_at": None, "completed_at": None, "conclusion": "skipped"},
        {"started_at": "2026-12-04T00:00:02Z"},
        {"started_at": "invalid"},
    ],
)
def test_missing_or_inverted_time_is_not_zero(changes: dict[str, object]) -> None:
    assert project_attempt(META, [job(**changes)], 123)[1].duration_ms is None


def test_workflow_job_join_uses_run_and_attempt() -> None:
    one = project_attempt(META, [job()], 123)
    two = project_attempt(replace(META, run_id=12), [job(run_id=12)], 123)
    retry = project_attempt(replace(META, attempt=2), [job(run_attempt=2)], 123)
    assert len({events[0].event_id for events in (one, two, retry)}) == 3
    assert all(events[0].sha == SHA for events in (one, two, retry))


def test_foreign_repository_is_rejected() -> None:
    with pytest.raises(CiError, match="invalid_context"):
        project_attempt(replace(META, repository_id=1), [job()], 123)
