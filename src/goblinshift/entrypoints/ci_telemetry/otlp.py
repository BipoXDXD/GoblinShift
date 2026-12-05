"""Bounded OTLP/JSON logs exporter; one attempt, no implicit retry or trace claims."""

import http.client
import json
import weakref
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from enum import StrEnum
from pathlib import Path

from .deadline import DeadlineWorker, ensure_active, inside_worker
from .github import HttpReply, decode_metadata
from .model import CiError, CiEvent

MAX_BATCH_BYTES = 65536
MAX_RESPONSE_BYTES = 65536
REASONS = frozenset(
    {
        "ok",
        "transport",
        "throttled",
        "transient_http",
        "partial_success",
        "invalid_response",
        "response_too_large",
        "rejected",
        "invalid_batch",
        "token_unavailable",
    }
)


class ExportDisposition(StrEnum):
    ACCEPTED = "accepted"
    RETRYABLE = "retryable"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class ExportResult:
    disposition: ExportDisposition
    retry_at: datetime | None
    reason: str

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise CiError("invalid_export_reason")


_DIRECT_WORKER = DeadlineWorker[HttpReply]("ci-otlp-direct")


def _attribute(key: str, value: object) -> dict[str, object]:
    if isinstance(value, bool):
        encoded: dict[str, object] = {"boolValue": value}
    elif type(value) is int:
        encoded = {"intValue": str(value)}
    elif isinstance(value, str):
        encoded = {"stringValue": value}
    else:
        raise CiError("invalid_attribute")
    return {"key": key, "value": encoded}


def encode_batch(events: Sequence[CiEvent]) -> bytes:
    if not 1 <= len(events) <= 32:
        raise CiError("invalid_batch")
    records = []
    for event in events:
        attributes = [
            _attribute(key, value) for key, value in asdict(event).items() if value is not None
        ]
        attributes.append(_attribute("main", True))
        records.append(
            {
                "timeUnixNano": str(
                    event.ended_ns if event.ended_ns is not None else event.observed_ns
                ),
                "observedTimeUnixNano": str(event.observed_ns),
                "body": {"stringValue": event.kind},
                "attributes": attributes,
            }
        )
    payload = {
        "resourceLogs": [
            {
                "resource": {"attributes": [_attribute("service.name", "goblinshift-ci")]},
                "scopeLogs": [{"scope": {"name": "goblinshift.ci"}, "logRecords": records}],
            }
        ]
    }
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode(
        "utf-8"
    )
    if len(body) > MAX_BATCH_BYTES:
        raise CiError("invalid_batch")
    return body


def http_request(body: bytes, headers: Mapping[str, str], timeout: float) -> HttpReply:
    if inside_worker():
        return _http_request(body, headers, timeout)
    return _DIRECT_WORKER.call(lambda: _http_request(body, headers, timeout), timeout)


def _http_request(body: bytes, headers: Mapping[str, str], timeout: float) -> HttpReply:
    ensure_active()
    connection = http.client.HTTPConnection("otel-collector", 4318, timeout=timeout)
    try:
        connection.connect()
        ensure_active()
        connection.request("POST", "/v1/logs", body, dict(headers))
        response = connection.getresponse()
        ensure_active()
        safe_headers = {
            key.lower(): value
            for key, value in response.getheaders()
            if key.lower() in {"content-type", "retry-after"}
        }
        body = response.read(MAX_RESPONSE_BYTES + 1)
        ensure_active()
        return HttpReply(response.status, safe_headers, body)
    finally:
        connection.close()


def _retry_after(value: str | None, now: datetime) -> datetime | None:
    if value is None or len(value) > 64:
        return None
    try:
        if value.isascii() and value.isdecimal():
            return now + timedelta(seconds=int(value))
        result = parsedate_to_datetime(value)
        return max(now, result.astimezone(UTC)) if result.tzinfo is not None else None
    except ValueError, OverflowError, TypeError:
        return None


def _empty_partial(payload: Mapping[str, object]) -> bool:
    if not payload:
        return True
    if set(payload) != {"partialSuccess"}:
        raise ValueError
    partial = payload["partialSuccess"]
    if not isinstance(partial, dict) or set(partial) - {"rejectedLogRecords", "errorMessage"}:
        raise ValueError
    rejected = partial.get("rejectedLogRecords", 0)
    if type(rejected) is int:
        count = rejected
    elif (
        isinstance(rejected, str)
        and 1 <= len(rejected) <= 19
        and rejected.isascii()
        and rejected.isdecimal()
        and (len(rejected) == 1 or not rejected.startswith("0"))
    ):
        count = int(rejected)
    else:
        raise ValueError
    message = partial.get("errorMessage", "")
    if not 0 <= count <= 2**63 - 1 or not isinstance(message, str):
        raise ValueError
    # OTLP LogsServiceResponse defines an empty message as equivalent to absent.
    # Real rejections and warnings remain quarantined by the observer's policy.
    return count == 0 and message == ""


class OtlpClient:
    def __init__(
        self,
        token_file: Path,
        *,
        transport: Callable[[bytes, Mapping[str, str], float], HttpReply] = http_request,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        request_timeout: Callable[[], float] = lambda: 5.0,
    ) -> None:
        self._token_file = token_file
        self._transport = transport
        self._clock = clock
        self._timeout = request_timeout
        self._worker = DeadlineWorker[ExportResult]("ci-otlp-http")
        self._finalizer = weakref.finalize(self, self._worker.close)

    def close(self) -> None:
        self._finalizer()

    @contextmanager
    def scoped_timeout(self, timeout: Callable[[], float]) -> Iterator[None]:
        previous = self._timeout
        self._timeout = timeout
        try:
            yield
        finally:
            self._timeout = previous

    def export(self, events: Sequence[CiEvent]) -> ExportResult:
        seconds = self._timeout()
        if not 0 < seconds <= 5:
            return ExportResult(ExportDisposition.RETRYABLE, None, "transport")
        if not 1 <= len(events) <= 32:
            return ExportResult(ExportDisposition.QUARANTINED, None, "invalid_batch")
        batch = tuple(events)
        try:
            return self._worker.call(lambda: self._export(batch, seconds), seconds)
        except OSError, http.client.HTTPException:
            return ExportResult(ExportDisposition.RETRYABLE, None, "transport")

    def _export(self, events: Sequence[CiEvent], seconds: float) -> ExportResult:
        try:
            body = encode_batch(events)
        except ValueError, TypeError:
            return ExportResult(ExportDisposition.QUARANTINED, None, "invalid_batch")
        try:
            with self._token_file.open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                raise ValueError
            token = raw.decode("ascii").strip()
            if not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
                raise ValueError
        except OSError, ValueError:
            return ExportResult(ExportDisposition.RETRYABLE, None, "token_unavailable")
        try:
            ensure_active()
            reply = self._transport(
                body,
                {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + token,
                },
                seconds,
            )
        except OSError, http.client.HTTPException:
            return ExportResult(ExportDisposition.RETRYABLE, None, "transport")
        if len(reply.body) > MAX_RESPONSE_BYTES:
            return ExportResult(ExportDisposition.QUARANTINED, None, "response_too_large")
        if reply.status in {429, 502, 503, 504}:
            return ExportResult(
                ExportDisposition.RETRYABLE,
                _retry_after(reply.headers.get("retry-after"), self._clock()),
                "throttled" if reply.status == 429 else "transient_http",
            )
        if reply.status != 200:
            return ExportResult(ExportDisposition.QUARANTINED, None, "rejected")
        try:
            if reply.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
                raise ValueError
            # Reuse the strict UTF-8/structure/duplicate-key guard, within the 64 KiB cap.
            payload = decode_metadata(reply.body)
            if not _empty_partial(payload):
                return ExportResult(ExportDisposition.QUARANTINED, None, "partial_success")
        except ValueError, RecursionError:
            return ExportResult(ExportDisposition.QUARANTINED, None, "invalid_response")
        return ExportResult(ExportDisposition.ACCEPTED, None, "ok")
