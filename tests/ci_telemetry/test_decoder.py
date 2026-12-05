import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry import decoder
from goblinshift.entrypoints.ci_telemetry.deadline import DeadlineWorker, remaining_seconds
from goblinshift.entrypoints.ci_telemetry.github import ROOT, GitHubClient, GitHubError, HttpReply
from goblinshift.entrypoints.ci_telemetry.model import CiError
from goblinshift.entrypoints.ci_telemetry.state import State
from tests.ci_telemetry.test_state import NOW


def fixture_helper(
    tmp_path: Path,
    preamble: str = "value = {}",
    header_change: str = "",
) -> Path:
    path = tmp_path / "fixture_helper.py"
    path.write_text(
        "import json, marshal, os, resource, sys, time\n"
        "sys.stdin.buffer.read()\n" + preamble + "\n"
        "data = marshal.dumps(value, 4, allow_code=True)\n"
        "header = {'format':4, 'pid':os.getpid(), 'fd_limit':16, 'status':'ok', "
        "'child_peak_rss_bytes':1, 'payload_bytes':len(data)}\n" + header_change + "\n"
        "sys.stdout.buffer.write(json.dumps(header).encode()+b'\\n')\n"
        "sys.stdout.buffer.write(data)\n"
    )
    return path


@pytest.mark.parametrize("escape", [r"\ud800", r"\udc00", r"\ud800a", r"\ud83d\ude00"])
@pytest.mark.parametrize("prefix", [16376, 16383, 16384])
def test_child_preserves_lone_surrogates_pairs_and_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    escape: str,
    prefix: int,
) -> None:
    monkeypatch.setattr(decoder, "INLINE_BODY", 0)
    content = "a" * prefix + escape
    body = ('{"' + content + '":"' + content + '"}').encode()
    assert decoder.decode_metadata(body) == json.loads(body.decode("utf-8"))


@pytest.mark.parametrize(
    "body,reason",
    [
        (b'{"x":"\xed\xa0\x80"}', "invalid_json"),
        (b'{"x":"\xed\xb0\x80"}', "invalid_json"),
        (b'{"x":1,"x":2}', "invalid_json"),
        ('{"é":0,"\\u00e9":1}'.encode(), "invalid_json"),
        (b'{"x":' + b"[" * 33 + b"0" + b"]" * 33 + b"}", "json_structure_limit"),
        (b'{"x":[' + b"0," * 50000 + b"0]}", "json_structure_limit"),
    ],
)
def test_child_keeps_utf8_duplicate_and_structure_guards(
    monkeypatch: pytest.MonkeyPatch,
    body: bytes,
    reason: str,
) -> None:
    monkeypatch.setattr(decoder, "INLINE_BODY", 0)
    with pytest.raises(CiError, match=reason):
        decoder.decode_metadata(body)


@pytest.mark.parametrize(
    "expression", ["()", "b'CANARY'", "{1,2}", "1j", "Ellipsis", "compile('1+1','CANARY','eval')"]
)
def test_local_ipc_refuses_non_json_types_and_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    expression: str,
) -> None:
    monkeypatch.setattr(decoder, "INLINE_BODY", 0)
    monkeypatch.setattr(decoder, "CHILD_PATH", fixture_helper(tmp_path, "value = " + expression))
    with pytest.raises(CiError, match="invalid_json") as error:
        decoder.decode_metadata(b"{}")
    assert "CANARY" not in str(error.value)


@pytest.mark.parametrize(
    "change",
    [
        "header['pid'] += 1",
        "header['format'] = False",
        "header['fd_limit'] = 32",
        "header['payload_bytes'] = 8*1024*1024+1",
        "header['payload_bytes'] += 1",
        "header['extra'] = 'CANARY'",
        "header['child_peak_rss_bytes'] = True",
    ],
)
def test_ipc_envelope_origin_lengths_and_types_are_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    monkeypatch.setattr(decoder, "INLINE_BODY", 0)
    monkeypatch.setattr(decoder, "CHILD_PATH", fixture_helper(tmp_path, header_change=change))
    with pytest.raises(CiError, match="invalid_json") as error:
        decoder.decode_metadata(b"{}")
    assert "CANARY" not in str(error.value)


def test_child_does_not_inherit_open_parent_fds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (tmp_path / "private").open("wb") as stream:
        os.set_inheritable(stream.fileno(), True)
        script = fixture_helper(
            tmp_path,
            (
                f"try:\n os.fstat({stream.fileno()}); value = {{'leaked':True}}\n"
                "except OSError:\n value = {'leaked':False}"
            ),
        )
        monkeypatch.setattr(decoder, "INLINE_BODY", 0)
        monkeypatch.setattr(decoder, "CHILD_PATH", script)
        assert decoder.decode_metadata(b"{}") == {"leaked": False}


def test_helper_has_kernel_deadline_even_if_parent_never_writes() -> None:
    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603 - fixed helper, no HTTP content in argv
        [sys.executable, "-I", "-S", "-B", str(decoder.CHILD_PATH), str(started + 0.2)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    try:
        assert process.wait(timeout=1) == -signal.SIGALRM
        assert time.monotonic() - started < 0.8
    finally:
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()


def test_deadline_kills_reaps_and_recovers_same_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_path = decoder.CHILD_PATH
    helper = decoder.DecodeProcess()
    worker = DeadlineWorker[Mapping[str, object]]("ci-decoder-test", helper.cancel)
    monkeypatch.setattr(
        decoder, "CHILD_PATH", fixture_helper(tmp_path, "time.sleep(10); value = {}")
    )
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            worker.call(lambda: helper.decode(b"{}"), 0.08)
        assert time.monotonic() - started < 0.2
        ident = worker.worker_ident
        until = time.monotonic() + 1
        while worker.busy and time.monotonic() < until:
            time.sleep(0.005)
        assert not worker.busy and helper.pid is None and helper.started == 1
        monkeypatch.setattr(decoder, "CHILD_PATH", real_path)
        assert worker.call(lambda: helper.decode(b"{}"), 1) == {}
        assert worker.worker_ident == ident and helper.started == 2
    finally:
        worker.close()
        helper.close()


def test_busy_worker_has_one_helper_and_close_reaps_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = decoder.DecodeProcess()
    worker = DeadlineWorker[Mapping[str, object]]("ci-decoder-close", helper.cancel)
    monkeypatch.setattr(
        decoder, "CHILD_PATH", fixture_helper(tmp_path, "time.sleep(10); value = {}")
    )
    errors: list[Exception] = []

    def call() -> None:
        try:
            worker.call(lambda: helper.decode(b"{}"), 1)
        except Exception as error:
            errors.append(error)

    caller = threading.Thread(target=call)
    caller.start()
    try:
        until = time.monotonic() + 1
        while helper.pid is None and time.monotonic() < until:
            time.sleep(0.005)
        pid = helper.pid
        assert pid is not None
        for _ in range(5):
            with pytest.raises(TimeoutError, match="transport_busy"):
                worker.call(lambda: helper.decode(b"{}"), 0.05)
        assert helper.started == 1
        started = time.monotonic()
        worker.close()
        helper.close()
        caller.join(timeout=0.5)
        assert time.monotonic() - started < 0.3 and not caller.is_alive()
        assert helper.pid is None and errors
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    finally:
        worker.close()
        helper.close()
        caller.join(timeout=1)


def test_http_and_decode_share_one_deadline_and_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    seconds: list[float] = []
    threads: list[int] = []

    def transport(_path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        threads.append(threading.get_ident())
        time.sleep(0.06)
        return HttpReply(200, {}, b"{}")

    def slow_decode(_body: bytes) -> Mapping[str, object]:
        seconds.append(remaining_seconds())
        threads.append(threading.get_ident())
        time.sleep(0.15)
        return {}

    monkeypatch.setattr("goblinshift.entrypoints.ci_telemetry.github.decode_metadata", slow_decode)
    client = GitHubClient(lambda: True, transport=transport, request_timeout=lambda: 0.1)
    try:
        started = time.monotonic()
        with pytest.raises(GitHubError, match="github_transport"):
            client.validate_source()
        assert time.monotonic() - started < 0.18
        assert len(set(threads)) == 1 and 0 < seconds[0] < 0.05
    finally:
        client.close()


def test_sqlite_reservation_stays_on_main_thread(tmp_path: Path) -> None:
    owner = threading.get_ident()
    calls: list[int] = []
    with State(tmp_path / "state.sqlite", clock=lambda: NOW) as state:

        def reserve() -> bool:
            calls.append(threading.get_ident())
            return state.reserve_request(NOW)

        def transport(path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
            value = (
                {
                    "id": 1416763346,
                    "private": False,
                    "visibility": "public",
                    "default_branch": "main",
                }
                if path == ROOT
                else {"id": 22, "path": ".github/workflows/ci.yml"}
            )
            return HttpReply(200, {}, json.dumps(value).encode())

        client = GitHubClient(reserve, transport=transport)
        try:
            assert client.validate_source() == 22 and calls == [owner, owner]
        finally:
            client.close()


def test_expired_http_reply_never_starts_helper() -> None:
    release = threading.Event()

    def transport(_path: str, _headers: Mapping[str, str], _timeout: float) -> HttpReply:
        release.wait(1)
        return HttpReply(200, {}, b'{"padding":"' + b"a" * 131072 + b'"}')

    client = GitHubClient(lambda: True, transport=transport, request_timeout=lambda: 0.05)
    try:
        with pytest.raises(GitHubError):
            client.validate_source()
        release.set()
        until = time.monotonic() + 1
        while client._worker.busy and time.monotonic() < until:
            time.sleep(0.005)
        assert not client._worker.busy and client._helper.started == 0
    finally:
        release.set()
        client.close()


def test_cli_sigterm_closes_and_reaps_owned_helper(tmp_path: Path) -> None:
    marker = tmp_path / "helper.pid"
    script = fixture_helper(
        tmp_path,
        (f"open({str(marker)!r},'w').write(str(os.getpid()))\ntime.sleep(10); value = {{}}"),
    )
    program = f"""
from goblinshift.entrypoints.ci_telemetry import __main__ as cli, decoder
from goblinshift.entrypoints.ci_telemetry.github import GitHubClient, GitHubError, HttpReply
from pathlib import Path
decoder.CHILD_PATH = Path({str(script)!r})
def serve(stop, sleep, **options):
    client = GitHubClient(lambda: True,
        transport=lambda *args: HttpReply(200, {{}}, b'{{"padding":"'+b'a'*131072+b'"}}'),
        request_timeout=lambda: 0.4)
    try:
        try:
            client.validate_source()
        except GitHubError:
            assert stop()
    finally:
        client.close()
cli.serve = serve
raise SystemExit(cli.main(['--once']))
"""
    process = subprocess.Popen(  # noqa: S603 - fixed test code, no shell or external network
        [sys.executable, "-B", "-c", program],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        until = time.monotonic() + 1
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.005)
        assert marker.exists()
        helper_pid = int(marker.read_text())
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=2)
        assert process.returncode == 0, (out, err)
        with pytest.raises(ProcessLookupError):
            os.kill(helper_pid, 0)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()


@pytest.mark.parametrize(
    "preamble",
    [
        "value = []",
        "value = {1:0}",
        "value = {}; value['x'] = value",
        "value = {'x':[]}; value['x'].append(value['x'])",
    ],
)
def test_ipc_rejects_non_mapping_keys_and_recursive_graphs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preamble: str,
) -> None:
    monkeypatch.setattr(decoder, "INLINE_BODY", 0)
    monkeypatch.setattr(decoder, "CHILD_PATH", fixture_helper(tmp_path, preamble))
    with pytest.raises(CiError, match="invalid_json"):
        decoder.decode_metadata(b"{}")
