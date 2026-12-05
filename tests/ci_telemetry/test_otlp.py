import http.client
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry import otlp
from goblinshift.entrypoints.ci_telemetry.github import HttpReply
from goblinshift.entrypoints.ci_telemetry.model import CiError
from goblinshift.entrypoints.ci_telemetry.otlp import (
    MAX_BATCH_BYTES,
    ExportDisposition,
    OtlpClient,
    encode_batch,
)
from goblinshift.entrypoints.ci_telemetry.state import State
from tests.ci_telemetry.test_state import NOW, event


def client(tmp_path: Path, reply: HttpReply) -> OtlpClient:
    token = tmp_path / "synthetic-token"
    token.write_text("SYNTHETIC_TOKEN")

    def transport(_body: bytes, _headers: Mapping[str, str], timeout: float) -> HttpReply:
        assert timeout == 5
        return reply

    return OtlpClient(token, transport=transport, clock=lambda: NOW)


def response(
    status: int = 200,
    body: bytes = b"{}",
    *,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpReply:
    return HttpReply(status, {"content-type": "application/json", **(extra_headers or {})}, body)


def test_200_empty_object_is_accepted(tmp_path: Path) -> None:
    assert client(tmp_path, response()).export([event()]).disposition is ExportDisposition.ACCEPTED


@pytest.mark.parametrize(
    "partial",
    [
        {},
        {"rejectedLogRecords": 0},
        {"rejectedLogRecords": "0"},
        {"errorMessage": ""},
        {"rejectedLogRecords": 0, "errorMessage": ""},
        {"rejectedLogRecords": "0", "errorMessage": ""},
    ],
)
def test_empty_otlp_partial_message_is_full_success(
    tmp_path: Path,
    partial: dict[str, object],
) -> None:
    body = json.dumps({"partialSuccess": partial}).encode()
    with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
        state.enqueue([event()])
        result = client(tmp_path, response(body=body)).export(state.pending(32, 65536))
        assert result.disposition is ExportDisposition.ACCEPTED and result.reason == "ok"
        state.ack([event().event_id])
        assert state.stats().delivered == 1 and state.stats().pending == 0


def test_204_is_not_ack(tmp_path: Path) -> None:
    result = client(tmp_path, response(204)).export([event()])
    assert result.disposition is ExportDisposition.QUARANTINED


@pytest.mark.parametrize(
    "body",
    [
        b'{"partialSuccess":{"rejectedLogRecords":"1","errorMessage":"CANARY"}}',
        b'{"partialSuccess":{"rejectedLogRecords":1}}',
        b'{"partialSuccess":{"rejectedLogRecords":"0","errorMessage":"CANARY"}}',
    ],
)
def test_partial_success_is_quarantined_without_retry(tmp_path: Path, body: bytes) -> None:
    with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
        state.enqueue([event()])
        result = client(tmp_path, response(body=body)).export(state.pending(32, 65536))
        assert result.disposition is ExportDisposition.QUARANTINED
        state.quarantine([event().event_id], result.reason)
        assert state.stats().quarantined == 1 and state.stats().delivered == 0
        assert state.pending(32, 65536) == ()
        assert "CANARY" not in repr(result)


@pytest.mark.parametrize(
    "body",
    [
        b'{"partialSuccess":{"rejectedLogRecords":false}}',
        b'{"partialSuccess":{"rejectedLogRecords":true}}',
        b'{"partialSuccess":{"rejectedLogRecords":-1}}',
        b'{"partialSuccess":{"rejectedLogRecords":"-1"}}',
        b'{"partialSuccess":{"rejectedLogRecords":0.0}}',
        b'{"partialSuccess":{"rejectedLogRecords":"0.0"}}',
        b'{"partialSuccess":{"rejectedLogRecords":null}}',
        b'{"partialSuccess":{"rejectedLogRecords":9223372036854775808}}',
        b'{"partialSuccess":{"rejectedLogRecords":"9223372036854775808"}}',
        b'{"partialSuccess":{"errorMessage":null}}',
        b'{"partialSuccess":{"errorMessage":false}}',
        b'{"partialSuccess":{"arbitrary":"CANARY"}}',
        b'{"partialSuccess":{},"arbitrary":"CANARY"}',
        b'{"partialSuccess":null}',
        b'{"partialSuccess":[]}',
        b'{"partialSuccess":{"rejectedLogRecords":"1","rejectedLogRecords":"0"}}',
        b'{"partialSuccess":{"errorMessage":"CANARY","errorMessage":""}}',
        b'{"partialSuccess":{"rejectedLogRecords":1},"partialSuccess":{}}',
    ],
)
def test_invalid_partial_message_never_acknowledges(tmp_path: Path, body: bytes) -> None:
    with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:
        state.enqueue([event()])
        result = client(tmp_path, response(body=body)).export(state.pending(32, 65536))
        assert result.disposition is ExportDisposition.QUARANTINED
        assert result.reason == "invalid_response" and "CANARY" not in repr(result)
        assert state.stats().pending == 1 and state.stats().delivered == 0


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_retryable_http_retains_outbox(tmp_path: Path, status: int) -> None:
    with State(tmp_path / "state.sqlite") as state:
        state.enqueue([event()])
        result = client(tmp_path, response(status, extra_headers={"retry-after": "1200"})).export(
            state.pending(32, 65536)
        )
        assert result.disposition is ExportDisposition.RETRYABLE
        assert result.retry_at == NOW + timedelta(seconds=1200)
        assert state.stats().pending == 1 and state.stats().delivered == 0


def test_otlp_timeout_keeps_outbox(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("SYNTHETIC")

    def timeout(_body: bytes, _headers: Mapping[str, str], _seconds: float) -> HttpReply:
        raise TimeoutError("PRIVATE_CANARY")

    with State(tmp_path / "state.sqlite") as state:
        state.enqueue([event()])
        result = OtlpClient(token, transport=timeout).export(state.pending(32, 65536))
        assert result.disposition is ExportDisposition.RETRYABLE
        assert state.stats().pending == 1 and "PRIVATE_CANARY" not in repr(result)


@pytest.mark.parametrize(
    "reply,reason",
    [
        (response(body=b"x" * 65537), "response_too_large"),
        (response(body=b""), "invalid_response"),
        (response(body=b"[]"), "invalid_response"),
        (response(body=b'{"other":"CANARY"}'), "invalid_response"),
        (response(body=b'{"partial_success":{}}'), "invalid_response"),
        (response(400, b"CANARY"), "rejected"),
        (response(302, b"CANARY"), "rejected"),
        (response(extra_headers={"content-type": "text/plain"}), "invalid_response"),
    ],
)
def test_invalid_or_nonretryable_response_is_not_delivery(
    tmp_path: Path, reply: HttpReply, reason: str
) -> None:
    result = client(tmp_path, reply).export([event()])
    assert result.disposition is ExportDisposition.QUARANTINED and result.reason == reason
    assert "CANARY" not in repr(result)


def test_auth_and_response_canaries_never_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    token = tmp_path / "token"
    token.write_text("TOKEN_CANARY")

    def failed(_body: bytes, headers: Mapping[str, str], _seconds: float) -> HttpReply:
        assert headers["Authorization"] == "Bearer TOKEN_CANARY"
        raise http.client.HTTPException("RESPONSE_CANARY")

    result = OtlpClient(token, transport=failed).export([event()])
    output = capsys.readouterr()
    assert output.out == output.err == ""
    assert "CANARY" not in repr(result)


@pytest.mark.parametrize("value", [b"", b"bad\nline", b"\xff", b"x" * 4097])
def test_invalid_secret_file_is_safe_retryable(tmp_path: Path, value: bytes) -> None:
    token = tmp_path / "token"
    token.write_bytes(value)
    result = OtlpClient(token).export([event()])
    assert (
        result.disposition is ExportDisposition.RETRYABLE and result.reason == "token_unavailable"
    )


def test_log_records_keep_logical_hierarchy_without_trace_claim() -> None:
    from goblinshift.entrypoints.ci_telemetry.model import (
        REPOSITORY_ID,
        AttemptMeta,
        project_attempt,
    )

    meta = AttemptMeta(REPOSITORY_ID, 22, 1, 1, "a" * 40, "success", datetime.now(UTC))
    jobs = [
        {
            "id": 3,
            "run_id": 1,
            "run_attempt": 1,
            "head_sha": "a" * 40,
            "status": "completed",
            "conclusion": "success",
            "name": "Verificações",
        }
    ]
    body = encode_batch(project_attempt(meta, jobs, 123))
    assert len(body) <= MAX_BATCH_BYTES
    payload = json.loads(body)
    records = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    assert len(records) == 2
    assert [row["body"]["stringValue"] for row in records] == ["ci.workflow", "ci.job"]
    for record in records:
        assert record["timeUnixNano"] == record["observedTimeUnixNano"] == "123"
        attributes = {item["key"]: item["value"] for item in record["attributes"]}
        assert attributes["main"] == {"boolValue": True}
        assert attributes["run_id"] == attributes["attempt"] == {"intValue": "1"}
    assert (
        "traceId" not in body.decode()
        and "spanId" not in body.decode()
        and "parentSpanId" not in body.decode()
    )


def test_batch_boundaries() -> None:
    assert len(encode_batch([event(n) for n in range(1, 33)])) <= 65536
    with pytest.raises(CiError, match="invalid_batch"):
        encode_batch([event(n) for n in range(1, 34)])
    with pytest.raises(CiError, match="invalid_batch"):
        encode_batch([])


def test_http_transport_has_fixed_destination_and_bounded_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []

    class Reply:
        status = 200

        def getheaders(self) -> list[tuple[str, str]]:
            return [("Content-Type", "application/json"), ("Location", "http://CANARY")]

        def read(self, size: int) -> bytes:
            seen.append(size)
            return b"{}"

    class Connection:
        def __init__(self, host: str, port: int, *, timeout: float) -> None:
            seen.append((host, port, timeout))

        def connect(self) -> None:
            pass

        def request(self, method: str, path: str, body: bytes, headers: Mapping[str, str]) -> None:
            seen.append((method, path, body, dict(headers)))

        def getresponse(self) -> Reply:
            return Reply()

        def close(self) -> None:
            seen.append("closed")

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    reply = otlp.http_request(b"{}", {"Content-Type": "application/json"}, 5)
    assert seen == [
        ("otel-collector", 4318, 5),
        ("POST", "/v1/logs", b"{}", {"Content-Type": "application/json"}),
        65537,
        "closed",
    ]
    assert reply.headers == {"content-type": "application/json"}


def test_missing_token_file_is_retryable_without_network(tmp_path: Path) -> None:
    result = OtlpClient(tmp_path / "absent").export([event()])
    assert (
        result.disposition is ExportDisposition.RETRYABLE and result.reason == "token_unavailable"
    )
