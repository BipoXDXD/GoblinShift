"""Closed CI event projection. Remote objects never become telemetry attributes."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

REPOSITORY_ID = 1416763346
REPOSITORY = "BipoXDXD/GoblinShift"
WORKFLOW_PATH = ".github/workflows/ci.yml"
MAX_ID = 2**63 - 1
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
CONCLUSIONS = frozenset(
    {
        "success",
        "failure",
        "neutral",
        "cancelled",
        "skipped",
        "timed_out",
        "action_required",
        "stale",
        "startup_failure",
        "unknown",
    }
)
JOB_ALIASES = {
    "Verificações": "checks",
    "Scripts do host (Python 3.12)": "host-python",
    "SLOs e alertas (OpenObserve)": "openobserve",
    "Contrato (Schemathesis)": "contract",
    "Interface web": "web",
    "Interface no navegador (Playwright)": "e2e",
    "Segredos (gitleaks)": "secrets",
    "Snapshots congelados": "snapshots",
    "Executor sob gVisor": "gvisor",
    "Jornadas reais sob gVisor (Playwright)": "e2e-gvisor",
    "Imagem": "image",
    "Imagem do executor": "executor-image",
    "Imagem do Nginx com a SPA": "web-image",
    "Deploy na VPS": "deploy",
    "Jornadas na VPS (pós-deploy)": "vps-smoke",
    "Imagem e componentes com tag main": "tag-main",
}


class CiError(ValueError):
    """Only a code chosen in this package, never a remote message or response."""


def identifier(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_ID:
        raise CiError("invalid_id")
    return value


def mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise CiError("invalid_object")
    return cast(Mapping[str, object], value)


def sha_value(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{40}", value) is None:
        raise CiError("invalid_sha")
    return value


def conclusion(value: object) -> str:
    return value if isinstance(value, str) and value in CONCLUSIONS else "unknown"


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        parsed = parsed.astimezone(UTC)
        return parsed if 0 <= unix_ns(parsed) <= MAX_ID else None
    except ValueError, OverflowError:
        return None


def unix_ns(value: datetime) -> int:
    delta = value - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


@dataclass(frozen=True, slots=True)
class AttemptMeta:
    repository_id: int
    workflow_id: int
    run_id: int
    attempt: int
    sha: str
    conclusion: str
    started_at: datetime | None


@dataclass(frozen=True, slots=True)
class CiEvent:
    event_id: str
    kind: str
    repository: str
    run_id: int
    attempt: int
    job_id: int | None
    workflow: str
    job: str | None
    sha: str
    conclusion: str
    started_ns: int | None
    ended_ns: int | None
    duration_ms: int | None
    observed_ns: int

    def __post_init__(self) -> None:
        identifier(self.run_id)
        identifier(self.attempt)
        sha_value(self.sha)
        if self.repository != REPOSITORY or self.workflow != "ci":
            raise CiError("invalid_context")
        suffix = "workflow"
        if self.kind == "ci.job":
            suffix = str(identifier(self.job_id))
            if self.job not in {*JOB_ALIASES.values(), "other"}:
                raise CiError("invalid_alias")
        elif self.kind != "ci.workflow" or self.job_id is not None or self.job is not None:
            raise CiError("invalid_kind")
        if self.event_id != f"{REPOSITORY_ID}:{self.run_id}:{self.attempt}:{suffix}":
            raise CiError("invalid_event_id")
        if self.conclusion not in CONCLUSIONS:
            raise CiError("invalid_conclusion")
        for value in (self.started_ns, self.ended_ns, self.duration_ms, self.observed_ns):
            if value is not None and (type(value) is not int or not 0 <= value <= MAX_ID):
                raise CiError("invalid_time")


def project_attempt(
    meta: AttemptMeta, jobs: Sequence[Mapping[str, object]], observed_ns: int
) -> tuple[CiEvent, ...]:
    if meta.repository_id != REPOSITORY_ID:
        raise CiError("invalid_context")
    identifier(meta.workflow_id)
    identifier(meta.run_id)
    identifier(meta.attempt)
    sha_value(meta.sha)
    events: list[CiEvent] = []
    seen: set[int] = set()
    prefix = f"{REPOSITORY_ID}:{meta.run_id}:{meta.attempt}:"
    for job in jobs:
        job_id = identifier(job.get("id"))
        if identifier(job.get("run_id")) != meta.run_id or job.get("head_sha") != meta.sha:
            raise CiError("job_context_mismatch")
        attempt = identifier(job.get("run_attempt"))
        if attempt < meta.attempt:
            continue  # A reused job retains its original attempt identity.
        if attempt != meta.attempt or job.get("head_branch", "main") != "main":
            raise CiError("job_context_mismatch")
        if job.get("status") != "completed":
            raise CiError("job_incomplete")
        if job_id in seen:
            raise CiError("duplicate_job")
        seen.add(job_id)
        start = timestamp(job.get("started_at"))
        end = timestamp(job.get("completed_at"))
        start_ns = unix_ns(start) if start else None
        end_ns = unix_ns(end) if end else None
        duration = (
            (end_ns - start_ns) // 1_000_000
            if start_ns is not None and end_ns is not None and end_ns >= start_ns
            else None
        )
        name = job.get("name")
        alias = JOB_ALIASES.get(name, "other") if isinstance(name, str) else "other"
        events.append(
            CiEvent(
                prefix + str(job_id),
                "ci.job",
                REPOSITORY,
                meta.run_id,
                meta.attempt,
                job_id,
                "ci",
                alias,
                meta.sha,
                conclusion(job.get("conclusion")),
                start_ns,
                end_ns,
                duration,
                observed_ns,
            )
        )
    start_ns = unix_ns(meta.started_at) if meta.started_at else None
    endings = [event.ended_ns for event in events if event.ended_ns is not None]
    end_ns = max(endings) if endings else None
    duration = (
        (end_ns - start_ns) // 1_000_000
        if start_ns is not None and end_ns is not None and end_ns >= start_ns
        else None
    )
    workflow = CiEvent(
        prefix + "workflow",
        "ci.workflow",
        REPOSITORY,
        meta.run_id,
        meta.attempt,
        None,
        "ci",
        None,
        meta.sha,
        conclusion(meta.conclusion),
        start_ns,
        end_ns,
        duration,
        observed_ns,
    )
    return (workflow, *events)
