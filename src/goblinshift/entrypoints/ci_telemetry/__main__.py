"""Private VPS observer entrypoint; analytical failures do not change product gates."""

import argparse
import signal
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from .loop import DEFAULT_STATE, GITHUB_TOKEN, OTLP_TOKEN, serve
from .model import CiError


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Observe completed CI/main metadata from the VPS")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--github-token-file", type=Path, default=GITHUB_TOKEN)
    parser.add_argument("--otlp-token-file", type=Path, default=OTLP_TOKEN)
    args = parser.parse_args(argv)
    stopped = threading.Event()

    def stop(_number: int, _frame: object) -> None:
        stopped.set()

    def sleep(seconds: float) -> None:
        stopped.wait(seconds)

    previous = {number: signal.signal(number, stop) for number in (signal.SIGTERM, signal.SIGINT)}
    try:
        serve(
            stopped.is_set,
            sleep,
            state_path=args.state,
            github_token=args.github_token_file,
            otlp_token=args.otlp_token_file,
            once=args.once,
        )
    except CiError, OSError:
        print('{"coverage_incomplete":true,"reason":"local_configuration"}', file=sys.stderr)
        return 2
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
