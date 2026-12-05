import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from goblinshift.entrypoints.ci_telemetry import __main__ as cli
from goblinshift.entrypoints.ci_telemetry.model import CiError


def test_main_once_and_signal_stop_restore_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    seen: list[bool] = []

    def fake_serve(
        stop: Callable[[], bool], sleep: Callable[[float], None], **options: object
    ) -> None:
        assert options["once"] is True
        seen.append(stop())
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        seen.append(stop())
        sleep(0)

    monkeypatch.setattr(cli, "serve", fake_serve)
    assert cli.main(["--once"]) == 0
    assert seen == [False, True]
    assert handlers == {number: signal.getsignal(number) for number in handlers}


def test_main_configuration_error_is_closed_and_fatal(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(*_args: object, **_options: object) -> None:
        raise CiError("SECRET_CANARY")

    monkeypatch.setattr(cli, "serve", broken)
    assert cli.main([]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert json.loads(output.err) == {"coverage_incomplete": True, "reason": "local_configuration"}
    assert "SECRET_CANARY" not in output.err


def test_cli_import_is_dynamically_isolated_from_app_and_heavy_libraries(tmp_path: Path) -> None:
    code = """
import json, sys
from goblinshift.entrypoints.ci_telemetry import __main__
assert __main__.main(['--help']) == 0
"""
    # argparse exits before any configuration or network access; inspect imports after catching it.
    code = code.replace(
        "assert __main__.main(['--help']) == 0",
        """
try:
    __main__.main(['--help'])
except SystemExit as error:
    assert error.code == 0
blocked = ('goblinshift.platform', 'goblinshift.application', 'goblinshift.domains',
           'fastapi', 'sqlalchemy', 'pydantic', 'opentelemetry', 'PIL', 'numpy', 'httpx')
assert not [name for name in sys.modules
            if any(name == p or name.startswith(p+'.') for p in blocked)]
print(json.dumps({'isolated': True}))
""",
    )
    result = subprocess.run(  # noqa: S603 - fixed code, current interpreter, no shell
        [sys.executable, "-B", "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "TMPDIR": str(tmp_path)},
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == {"isolated": True}
