"""Prova em processo real (ADR 050, Compliance #1) que a sonda /livez disputa o teto do uvicorn.

O comando da sonda da `api` em `deploy/coolify/app.json` abre uma conexão HTTP para a mesma
instância única do uvicorn configurada com `--limit-concurrency` em `docker/app.Dockerfile`.
Com `N - 1` pedidos em curso, a própria conexão da sonda completa `N` e recebe 503 antes do ASGI;
quando os pedidos terminam, a mesma sonda volta a sair com 0.
"""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from tests.test_container_logs import uvicorn_cmd

ROOT = Path(__file__).resolve().parent.parent
COOLIFY_APP = ROOT / "deploy" / "coolify" / "app.json"

_SLOW_APP_SOURCE = """\
import asyncio
import os
from pathlib import Path

RELEASE_FILE = Path(os.environ["GS_TEST_RELEASE_FILE"])


async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    if scope["path"] == "/livez":
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"status":"ok"}'})
        return
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/plain")],
        }
    )
    for _ in range(1500):
        if RELEASE_FILE.exists():
            break
        await asyncio.sleep(0.02)
    await send({"type": "http.response.body", "body": b"done"})
"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


def _uvicorn_server_flags(cmd: list[str]) -> tuple[int, list[str]]:
    assert "--limit-concurrency" in cmd, f"--limit-concurrency ausente em {cmd}"
    limit = int(cmd[cmd.index("--limit-concurrency") + 1])
    assert limit == 72, f"teto esperado 72 (ADR 048/050), veio {limit}"

    flags: list[str] = []
    idx = 2  # pula "uvicorn" e o target ASGI do app
    while idx < len(cmd):
        arg = cmd[idx]
        if arg == "--factory":
            idx += 1
        elif arg in {"--host", "--port"}:
            idx += 2
        else:
            flags.append(arg)
            idx += 1
    return limit, flags


def _api_probe_argv(port: int) -> list[str]:
    services: dict[str, Any] = json.loads(COOLIFY_APP.read_text(encoding="utf-8"))["services"]
    test_cmd: list[str] = services["api"]["healthcheck"]["test"]
    assert test_cmd[:2] == ["CMD", "python"], f"healthcheck inesperado da api: {test_cmd}"
    assert any("/livez" in part for part in test_cmd), f"healthcheck sem /livez: {test_cmd}"
    return [
        sys.executable,
        *(part.replace("127.0.0.1:8000", f"127.0.0.1:{port}") for part in test_cmd[2:]),
    ]


def _run_probe(probe_argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - argv lido do healthcheck do repositório, sem shell
        probe_argv,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )


def _wait_probe_status(
    probe_argv: list[str], *, expect_zero: bool, timeout_s: float = 10.0
) -> subprocess.CompletedProcess[str]:
    deadline = time.monotonic() + timeout_s
    last: subprocess.CompletedProcess[str] | None = None
    while time.monotonic() < deadline:
        last = _run_probe(probe_argv)
        if (last.returncode == 0) == expect_zero:
            return last
        time.sleep(0.05)
    raise AssertionError(
        f"Sonda não atingiu exit==0 ({expect_zero}) em {timeout_s}s: "
        f"rc={last.returncode if last else None}, stderr={last.stderr if last else None}"
    )


def _open_inflight_requests(port: int, count: int, stack: ExitStack) -> list[socket.socket]:
    sockets: list[socket.socket] = []
    request = b"GET /slow HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
    for _ in range(count):
        sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5.0))
        sock.sendall(request)
        header_buf = bytearray()
        while b"\r\n\r\n" not in header_buf:
            chunk = sock.recv(1024)
            if not chunk:
                raise AssertionError("Conexão /slow fechou antes dos cabeçalhos")
            header_buf.extend(chunk)
        assert header_buf.startswith(b"HTTP/1.1 200 "), header_buf[:64]
        sockets.append(sock)
    return sockets


def _drain_sockets(sockets: Iterator[socket.socket]) -> None:
    for sock in sockets:
        while sock.recv(1024):
            pass


def test_sonda_livez_falha_sob_teto_cheio_e_recupera_apos_liberacao(tmp_path: Path) -> None:
    limit, server_flags = _uvicorn_server_flags(uvicorn_cmd())
    port = _free_port()
    probe_argv = _api_probe_argv(port)

    app_file = tmp_path / "slow_app.py"
    app_file.write_text(_SLOW_APP_SOURCE, encoding="utf-8")
    release_file = tmp_path / "release.flag"

    env = os.environ.copy()
    env["PYTHONPATH"] = (
        f"{tmp_path}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else str(tmp_path)
    )
    env["GS_TEST_RELEASE_FILE"] = str(release_file)

    uvicorn_argv = [
        sys.executable,
        "-m",
        "uvicorn",
        "slow_app:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        *server_flags,
    ]
    with subprocess.Popen(  # noqa: S603 - argv controlado pelo teste a partir do Dockerfile
        uvicorn_argv,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            assert proc.poll() is None
            _wait_probe_status(probe_argv, expect_zero=True, timeout_s=10.0)

            with ExitStack() as stack:
                sockets = _open_inflight_requests(port, limit - 1, stack)
                saturated = _run_probe(probe_argv)
                assert saturated.returncode != 0
                assert "503" in saturated.stderr

                release_file.write_text("release", encoding="utf-8")
                _drain_sockets(iter(sockets))

            recovered = _wait_probe_status(probe_argv, expect_zero=True, timeout_s=5.0)
            assert recovered.returncode == 0
        finally:
            release_file.touch()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
