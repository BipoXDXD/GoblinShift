"""GitHub metadata client with closed destinations and bounded decoding."""

import http.client
import re
import ssl
import weakref
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from .codec import MAX_BODY as MAX_BODY
from .deadline import DeadlineWorker, ensure_active, inside_worker
from .decoder import DecodeProcess, scoped_helper
from .decoder import decode_metadata as decode_metadata
from .model import (
    REPOSITORY,
    REPOSITORY_ID,
    WORKFLOW_PATH,
    AttemptMeta,
    CiError,
    conclusion,
    identifier,
    mapping,
    sha_value,
    timestamp,
)

ROOT = f"/repos/{REPOSITORY}"
API_VERSION = "2026-03-10"


@dataclass(frozen=True, slots=True)
class HttpReply:
    status: int
    headers: Mapping[str, str]
    body: bytes


_DIRECT_WORKER = DeadlineWorker[HttpReply]("ci-github-direct")


class GitHubError(CiError):
    def __init__(self, reason: str, reply: HttpReply | None = None) -> None:
        super().__init__(reason)
        self.reply = reply


@dataclass(frozen=True, slots=True)
class DiscoveredRun:
    run_id: int
    latest_attempt: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RunPage:
    items: tuple[DiscoveredRun, ...]
    total_count: int
    has_next: bool


@dataclass(frozen=True, slots=True)
class JobPage:
    items: tuple[Mapping[str, object], ...]
    total_count: int
    has_next: bool


def https_request(path: str, headers: Mapping[str, str], timeout: float) -> HttpReply:
    try:
        if inside_worker():
            return _https_request(path, headers, timeout)
        return _DIRECT_WORKER.call(lambda: _https_request(path, headers, timeout), timeout)
    except OSError, http.client.HTTPException:
        raise GitHubError("github_transport") from None


def _https_request(path: str, headers: Mapping[str, str], timeout: float) -> HttpReply:
    ensure_active()
    connection = http.client.HTTPSConnection(
        "api.github.com", 443, timeout=timeout, context=ssl.create_default_context()
    )
    try:
        ensure_active()
        connection.connect()
        ensure_active()
        connection.request("GET", path, headers=dict(headers))
        response = connection.getresponse()
        ensure_active()
        body = response.read(MAX_BODY + 1)
        ensure_active()
        if len(body) > MAX_BODY:
            raise CiError("response_too_large")
        allowed = {"link", "retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"}
        safe_headers = {
            key.lower(): val for key, val in response.getheaders() if key.lower() in allowed
        }
        return HttpReply(response.status, safe_headers, body)
    except OSError, http.client.HTTPException:
        raise GitHubError("github_transport") from None
    finally:
        connection.close()


def _validate_path(path: str) -> None:
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment or not path.startswith(ROOT):
        raise CiError("invalid_api_path")
    endpoint = parsed.path.removeprefix(ROOT)
    query = parse_qs(parsed.query, strict_parsing=True)
    if endpoint in {"", "/actions/workflows/ci.yml"} and not query:
        return
    if endpoint == "/actions/runs" and (
        set(query) == {"branch", "event", "created", "per_page", "page"}
        and query["branch"] == ["main"]
        and query["event"] == ["push"]
        and query["per_page"] == ["100"]
        and len(query["created"]) == 1
        and re.fullmatch(r"[0-9TZ:.-]+\.\.[0-9TZ:.-]+", query["created"][0])
        and len(query["page"]) == 1
        and query["page"][0].isdigit()
        and 1 <= int(query["page"][0]) <= 10
    ):
        return
    if (
        re.fullmatch(r"/actions/runs/[1-9][0-9]{0,18}/attempts/[1-9][0-9]{0,2}", endpoint)
        and not query
    ):
        return
    if (
        re.fullmatch(r"/actions/runs/[1-9][0-9]{0,18}/attempts/[1-9][0-9]{0,2}/jobs", endpoint)
        and query.get("per_page") == ["100"]
        and query.get("page") in (["1"], ["2"])
        and set(query) == {"per_page", "page"}
    ):
        return
    raise CiError("invalid_api_path")


@dataclass(frozen=True, slots=True)
class _Fetched:
    reply: HttpReply
    metadata: Mapping[str, object] | None
    failure: Exception | None = None


def _close_client(worker: DeadlineWorker[_Fetched], helper: DecodeProcess) -> None:
    worker.close()
    helper.close()


class GitHubClient:
    def __init__(
        self,
        reserve: Callable[[], bool],
        *,
        token: str = "",
        transport: Callable[[str, Mapping[str, str], float], HttpReply] = https_request,
        workflow_id: int | None = None,
        request_timeout: Callable[[], float] = lambda: 5.0,
    ) -> None:
        if any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise CiError("invalid_token_file")
        self.reserve = reserve
        self.transport = transport
        self.workflow_id = workflow_id
        self.last_headers: Mapping[str, str] = {}
        self._timeout = request_timeout
        self._helper = DecodeProcess()
        self._worker = DeadlineWorker[_Fetched]("ci-github-http", self._helper.cancel)
        self._finalizer = weakref.finalize(self, _close_client, self._worker, self._helper)
        self._headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "goblinshift-ci-telemetry",
            "X-GitHub-Api-Version": API_VERSION,
        }
        if token:
            self._headers["Authorization"] = "Bearer " + token

    def _fetch_operation(self, path: str, seconds: float, metadata: bool) -> _Fetched:
        ensure_active()
        reply = self.transport(path, self._headers, seconds)
        ensure_active()
        if len(reply.body) > MAX_BODY:
            raise GitHubError("response_too_large")
        if reply.status != 200:
            raise GitHubError("github_http", HttpReply(reply.status, reply.headers, b""))
        if not metadata:
            return _Fetched(reply, None)
        try:
            with scoped_helper(self._helper):
                data = decode_metadata(reply.body)
        except (CiError, OSError, http.client.HTTPException) as error:
            return _Fetched(HttpReply(reply.status, reply.headers, b""), None, error)
        return _Fetched(HttpReply(reply.status, reply.headers, b""), data)

    def _fetch(self, path: str, metadata: bool) -> _Fetched:
        _validate_path(path)
        # SQLite reservation must stay on the caller thread, before the single bounded work item.
        if not self.reserve():
            raise GitHubError("request_budget")
        seconds = self._timeout()
        if not 0 < seconds <= 5:
            raise GitHubError("request_deadline")
        try:
            fetched = self._worker.call(
                lambda: self._fetch_operation(path, seconds, metadata),
                seconds,
            )
        except GitHubError as error:
            if error.reply is not None:
                self.last_headers = error.reply.headers
            raise
        except OSError, http.client.HTTPException:
            raise GitHubError("github_transport") from None
        self.last_headers = fetched.reply.headers
        if fetched.failure is not None:
            try:
                if isinstance(fetched.failure, (OSError, http.client.HTTPException)):
                    raise GitHubError("github_transport") from None
                raise fetched.failure
            finally:
                del fetched  # The exception must not keep its own failure container alive.
        return fetched

    def request(self, path: str) -> HttpReply:
        return self._fetch(path, False).reply

    def _metadata(self, path: str) -> Mapping[str, object]:
        result = self._fetch(path, True).metadata
        if result is None:
            raise CiError("invalid_json")
        return result

    def close(self) -> None:
        self._finalizer()

    @contextmanager
    def scoped_budget(
        self,
        reserve: Callable[[], bool],
        timeout: Callable[[], float],
    ) -> Iterator[None]:
        previous = self.reserve, self._timeout
        self.reserve, self._timeout = reserve, timeout
        try:
            yield
        finally:
            self.reserve, self._timeout = previous

    def validate_source(self) -> int:
        repo = self._metadata(ROOT)
        if (
            repo.get("id") != REPOSITORY_ID
            or repo.get("default_branch") != "main"
            or repo.get("visibility") != "public"
            or repo.get("private") is not False
        ):
            raise CiError("source_changed")
        workflow = self._metadata(ROOT + "/actions/workflows/ci.yml")
        if workflow.get("path") != WORKFLOW_PATH:
            raise CiError("workflow_changed")
        self.workflow_id = identifier(workflow.get("id"))
        return self.workflow_id

    def _run(self, raw: Mapping[str, object]) -> AttemptMeta:
        if self.workflow_id is None:
            raise CiError("source_not_validated")
        if (
            mapping(raw.get("repository")).get("id") != REPOSITORY_ID
            or mapping(raw.get("head_repository")).get("id") != REPOSITORY_ID
            or raw.get("head_branch") != "main"
            or raw.get("event") != "push"
            or raw.get("path") != WORKFLOW_PATH
            or raw.get("workflow_id") != self.workflow_id
        ):
            raise CiError("run_context_mismatch")
        if raw.get("status") != "completed":
            raise CiError("run_incomplete")
        attempt = identifier(raw.get("run_attempt"))
        if attempt > 100:
            raise CiError("attempt_limit")
        return AttemptMeta(
            REPOSITORY_ID,
            self.workflow_id,
            identifier(raw.get("id")),
            attempt,
            sha_value(raw.get("head_sha")),
            conclusion(raw.get("conclusion")),
            timestamp(raw.get("run_started_at")),
        )

    def runs_page(self, start: datetime, end: datetime, page: int) -> RunPage:
        if type(page) is not int or not 1 <= page <= 10:
            raise CiError("run_page_limit")
        query = urlencode(
            {
                "branch": "main",
                "event": "push",
                "created": start.isoformat().replace("+00:00", "Z")
                + ".."
                + end.isoformat().replace("+00:00", "Z"),
                "per_page": 100,
                "page": page,
            }
        )
        payload = self._metadata(ROOT + "/actions/runs?" + query)
        rows = payload.get("workflow_runs")
        if not isinstance(rows, list) or len(rows) > 100:
            raise CiError("invalid_run_page")
        total = _total(payload)
        _page_size(len(rows), page, total)
        items: list[DiscoveredRun] = []
        for row in rows:
            raw = mapping(row)
            if raw.get("path") != WORKFLOW_PATH or raw.get("status") != "completed":
                continue
            meta = self._run(raw)
            created = timestamp(raw.get("created_at"))
            if created is None or not start <= created <= end:
                raise CiError("run_window_mismatch")
            items.append(DiscoveredRun(meta.run_id, meta.attempt, created))
        return RunPage(
            tuple(items), total, _has_next(HttpReply(200, self.last_headers, b""), page, total)
        )

    def attempt(self, run_id: int, attempt: int) -> AttemptMeta:
        identifier(run_id)
        if not 1 <= identifier(attempt) <= 100:
            raise CiError("attempt_limit")
        raw = self._metadata(f"{ROOT}/actions/runs/{run_id}/attempts/{attempt}")
        meta = self._run(raw)
        if meta.run_id != run_id or meta.attempt != attempt:
            raise CiError("attempt_context_mismatch")
        return meta

    def jobs_page(self, run_id: int, attempt: int, page: int) -> JobPage:
        identifier(run_id)
        if not 1 <= identifier(attempt) <= 100 or type(page) is not int or page not in {1, 2}:
            raise CiError("job_page_limit")
        payload = self._metadata(
            f"{ROOT}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page={page}"
        )
        rows = payload.get("jobs")
        if not isinstance(rows, list) or len(rows) > 100:
            raise CiError("invalid_job_page")
        total = _total(payload)
        _page_size(len(rows), page, total)
        # Only metadata required for projection crosses the client boundary.
        fields = {
            "id",
            "run_id",
            "run_attempt",
            "head_sha",
            "head_branch",
            "status",
            "conclusion",
            "name",
            "started_at",
            "completed_at",
        }
        jobs = tuple(
            {key: value for key, value in mapping(row).items() if key in fields} for row in rows
        )
        return JobPage(jobs, total, _has_next(HttpReply(200, self.last_headers, b""), page, total))


def _total(payload: Mapping[str, object]) -> int:
    value = payload.get("total_count")
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise CiError("invalid_total")
    return value


def _page_size(count: int, page: int, total: int) -> None:
    if count != min(100, max(0, total - (page - 1) * 100)):
        raise CiError("page_changed")


def _has_next(reply: HttpReply, page: int, total: int) -> bool:
    return 'rel="next"' in reply.headers.get("link", "") or page * 100 < total
