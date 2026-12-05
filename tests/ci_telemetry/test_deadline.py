"""Local peers keep making socket progress; that must not extend the wall timer."""

import gc
import http.client
import json
import signal
import socket
import threading
import time
import weakref
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry import github, otlp
from goblinshift.entrypoints.ci_telemetry.deadline import (
    DeadlineWorker,
    ensure_active,
    wall_deadline,
)
from goblinshift.entrypoints.ci_telemetry.github import ROOT, GitHubClient, GitHubError, HttpReply
from goblinshift.entrypoints.ci_telemetry.model import CiError
from goblinshift.entrypoints.ci_telemetry.otlp import ExportDisposition, OtlpClient
from goblinshift.entrypoints.ci_telemetry.state import State
from tests.ci_telemetry.test_state import event


@contextmanager
def drip_peer(mode: str) -> Iterator[int]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(0.5)
    stop = threading.Event()

    def serve() -> None:
        try:
            connection, _address = listener.accept()
            with connection:
                connection.settimeout(0.5)
                connection.recv(4096)
                body = b'{"value":"' + b"x" * 30 + b'"}'
                headers = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n"
                )
                if mode == "headers":
                    connection.sendall(headers + b"X-Drip: ")
                    slow = b"x" * 40 + b"\r\n\r\n" + body
                else:
                    connection.sendall(headers + b"\r\n")
                    slow = body
                for byte in slow:
                    if stop.wait(0.02):
                        return
                    connection.sendall(bytes([byte]))
        except OSError:
            pass  # The tested client closes the deadline-expired socket.

    worker = threading.Thread(target=serve)
    worker.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        listener.close()
        worker.join(timeout=2)
        assert not worker.is_alive()


@pytest.mark.parametrize("mode", ["headers", "body"])
@pytest.mark.parametrize("target", ["github", "otlp"])
def test_progressing_peer_cannot_extend_total_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    target: str,
) -> None:
    original = http.client.HTTPConnection
    with drip_peer(mode) as port:

        def local_connection(
            _host: str,
            _port: int,
            *,
            timeout: float,
            **_options: object,
        ) -> http.client.HTTPConnection:
            return original("127.0.0.1", port, timeout=timeout)

        if target == "github":
            monkeypatch.setattr(http.client, "HTTPSConnection", local_connection)
        else:
            monkeypatch.setattr(http.client, "HTTPConnection", local_connection)
        started = time.monotonic()
        with pytest.raises((TimeoutError, GitHubError)):
            if target == "github":
                github.https_request("/synthetic", {}, 0.08)
            else:
                otlp.http_request(b"{}", {"Content-Type": "application/json"}, 0.08)
        # Without a wall timer, the valid response takes >0.8s despite socket progress.
        elapsed = time.monotonic() - started
        assert elapsed < 0.3
        (tmp_path / "deadline-proof.json").write_text(
            json.dumps(
                {
                    "target": target,
                    "phase": mode,
                    "budget_s": 0.08,
                    "elapsed_s": elapsed,
                }
            )
        )
    worker = github._DIRECT_WORKER if target == "github" else otlp._DIRECT_WORKER
    deadline = time.monotonic() + 1
    while worker.busy and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not worker.busy


def test_deadline_restores_timer_and_handler() -> None:
    previous = signal.getsignal(signal.SIGALRM)
    with pytest.raises(TimeoutError, match="wall_deadline"), wall_deadline(0.02):
        time.sleep(0.5)
    assert signal.getsignal(signal.SIGALRM) is previous
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_nested_deadline_does_not_extend_outer_budget() -> None:
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="wall_deadline"), wall_deadline(0.04), wall_deadline(2):
        time.sleep(0.5)
    assert time.monotonic() - started < 0.3
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_non_main_thread_fails_closed_without_worker_leak() -> None:
    results: list[str] = []

    def use_deadline() -> None:
        try:
            with wall_deadline(1):
                results.append("entered")
        except TimeoutError as error:
            results.append(str(error))

    worker = threading.Thread(target=use_deadline)
    worker.start()
    worker.join(timeout=1)
    assert not worker.is_alive() and results == ["deadline_unavailable"]


@pytest.mark.parametrize("target", ["github", "otlp"])
def test_blocked_dns_bounds_caller_and_reuses_one_worker_without_late_ack(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    target: str,
) -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.1)
    port = listener.getsockname()[1]
    stop = threading.Event()
    dns_started = threading.Event()
    release_dns = threading.Event()
    requests: list[bytes] = []
    dns_calls: list[str] = []
    original_resolver = socket.getaddrinfo
    original_connection = http.client.HTTPConnection

    def resolve(host: str, *_args: object, **_options: object) -> Sequence[tuple[object, ...]]:
        dns_calls.append(host)
        if len(dns_calls) == 1:
            dns_started.set()
            release_dns.wait(2)
        return original_resolver("127.0.0.1", port, type=socket.SOCK_STREAM)

    def serve() -> None:
        while not stop.is_set():
            try:
                connection, _address = listener.accept()
                with connection:
                    connection.settimeout(0.5)
                    body = b""
                    while b"\r\n\r\n" not in body:
                        part = connection.recv(4096)
                        if not part:
                            break
                        body += part
                    if b"\r\n\r\n" not in body:
                        continue
                    headers, data = body.split(b"\r\n\r\n", 1)
                    length = 0
                    for line in headers.split(b"\r\n"):
                        if line.lower().startswith(b"content-length:"):
                            length = int(line.split(b":", 1)[1])
                    while len(data) < length:
                        data += connection.recv(length - len(data))
                    requests.append(headers)
                    connection.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        b"Content-Length: 2\r\n\r\n{}"
                    )
            except OSError:
                continue

    def local_connection(
        _host: str,
        _port: int,
        *,
        timeout: float,
        **_options: object,
    ) -> http.client.HTTPConnection:
        return original_connection("127.0.0.1", port, timeout=timeout)

    server = threading.Thread(target=serve)
    server.start()
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    token = tmp_path / "synthetic-token"
    token.write_text("SYNTHETIC")
    observer: GitHubClient | OtlpClient
    if target == "github":
        monkeypatch.setattr(http.client, "HTTPSConnection", local_connection)
        observer = GitHubClient(lambda: True, request_timeout=lambda: 0.1)
    else:
        monkeypatch.setattr(http.client, "HTTPConnection", local_connection)
        observer = OtlpClient(token, request_timeout=lambda: 0.1)

    def invoke() -> bool:
        if isinstance(observer, GitHubClient):
            try:
                return observer.request(ROOT).status == 200
            except GitHubError:
                return False
        return observer.export([event()]).disposition is ExportDisposition.ACCEPTED

    try:
        with State(tmp_path / "state.sqlite") as state:
            state.enqueue([event()])
            started = time.monotonic()
            assert not invoke()
            elapsed = time.monotonic() - started
            assert elapsed < 0.3
            assert dns_started.is_set()
            worker_id = observer._worker.worker_ident
            assert observer._worker.busy
            worker_threads = {
                thread.ident
                for thread in threading.enumerate()
                if thread.name == f"ci-{target}-http"
            }
            assert worker_id in worker_threads
            for _ in range(5):
                assert not invoke()
                assert observer._worker.worker_ident == worker_id
                assert {
                    thread.ident
                    for thread in threading.enumerate()
                    if thread.name == f"ci-{target}-http"
                }.issubset(worker_threads)
            assert len(dns_calls) == 1
            release_dns.set()
            deadline = time.monotonic() + 1
            while observer._worker.busy and time.monotonic() < deadline:
                time.sleep(0.005)
            assert not observer._worker.busy
            assert requests == []  # No HTTP payload is sent after the blocked DNS returns late.
            assert state.stats().pending == 1 and state.stats().delivered == 0
            assert invoke()
            assert observer._worker.worker_ident == worker_id
            assert len(requests) == 1
            state.ack([event().event_id])
            assert state.stats().delivered == 1
            (tmp_path / "deadline-proof.json").write_text(
                json.dumps(
                    {
                        "target": target,
                        "phase": "blocked_dns",
                        "budget_s": 0.1,
                        "elapsed_s": elapsed,
                        "http_after_expiry": 0,
                        "http_after_recovery": len(requests),
                        "delivered_after_recovery": 1,
                        "same_worker_reused": observer._worker.worker_ident == worker_id,
                    }
                )
            )
    finally:
        release_dns.set()
        observer.close()
        stop.set()
        listener.close()
        server.join(timeout=2)
        assert not server.is_alive()
        deadline = time.monotonic() + 1
        while observer._worker.worker_ident in {thread.ident for thread in threading.enumerate()}:
            if time.monotonic() >= deadline:
                pytest.fail("client worker did not close after DNS release")
            time.sleep(0.005)


def test_close_does_not_wait_for_blocked_worker_and_late_work_is_discarded() -> None:
    worker = DeadlineWorker[int]("ci-shutdown-test")
    release = threading.Event()
    sent: list[str] = []

    def blocked() -> int:
        release.wait(2)
        ensure_active()
        sent.append("should not send")
        return 1

    try:
        with pytest.raises(TimeoutError):
            worker.call(blocked, 0.02)
        started = time.monotonic()
        worker.close()
        assert time.monotonic() - started < 0.1
        release.set()
        deadline = time.monotonic() + 1
        while worker.busy and time.monotonic() < deadline:
            time.sleep(0.005)
        assert not worker.busy and sent == []
    finally:
        release.set()
        worker.close()


class _Payload:
    def __init__(self) -> None:
        self.body = b"a" * (2 * 1024 * 1024)


def test_worker_error_releases_payload_without_cyclic_gc() -> None:
    refs: list[weakref.ReferenceType[_Payload]] = []
    worker = DeadlineWorker[int]("ci-retention-test")

    def operation() -> int:
        payload = _Payload()
        refs.append(weakref.ref(payload))
        raise CiError("invalid_json")

    def invoke() -> None:
        try:
            worker.call(operation, 1)
        except CiError:
            return
        pytest.fail("worker must propagate the closed error")

    was_enabled = gc.isenabled()
    gc.disable()
    try:
        invoke()
        # A subsequent item proves the previous worker frame released its locals.
        assert worker.call(lambda: 1, 1) == 1
        assert len(refs) == 1 and refs[0]() is None
    finally:
        worker.close()
        if was_enabled:
            gc.enable()


@pytest.mark.parametrize("kind", [CiError, OSError, http.client.HTTPException])
def test_metadata_error_releases_payload_without_cyclic_gc(
    monkeypatch: pytest.MonkeyPatch, kind: type[Exception]
) -> None:
    refs: list[weakref.ReferenceType[_Payload]] = []

    def failed_decode(_body: bytes) -> Mapping[str, object]:
        payload = _Payload()
        refs.append(weakref.ref(payload))
        raise kind("invalid_json")

    def transport(_path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        return HttpReply(200, {}, b"{}")

    monkeypatch.setattr(github, "decode_metadata", failed_decode)
    client = GitHubClient(lambda: True, transport=transport)

    def invoke() -> None:
        try:
            client.validate_source()
        except CiError:
            return
        pytest.fail("metadata must propagate the closed error")

    was_enabled = gc.isenabled()
    gc.disable()
    try:
        invoke()
        assert client.request(ROOT).status == 200
        assert len(refs) == 1 and refs[0]() is None
    finally:
        client.close()
        if was_enabled:
            gc.enable()
