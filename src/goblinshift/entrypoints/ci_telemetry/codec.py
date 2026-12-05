"""Strict JSON codec and fixed stdlib-only child. Never imports the app or HTTP stack."""

import json
import marshal
import math
import os
import resource
import signal
import sys
import time
from typing import cast

MAX_BODY = 2 * 1024 * 1024
MAX_IPC = 8 * 1024 * 1024
FORMAT = 4
ERRORS = frozenset({"invalid_json", "json_structure_limit", "response_too_large"})
type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


class DecodeError(ValueError):
    pass


def _constant(_value: str) -> object:
    raise DecodeError("invalid_json")


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise DecodeError("invalid_json")
        result[key] = value
    return result


def decode(body: bytes) -> dict[str, JsonValue]:
    if len(body) > MAX_BODY:
        raise DecodeError("response_too_large")
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise DecodeError("invalid_json") from None
    depth = tokens = 0
    quoted = escaped = False
    for value in text:
        if quoted:
            if escaped:
                escaped = False
            elif value == "\\":
                escaped = True
            elif value == '"':
                quoted = False
        elif value == '"':
            quoted = True
        elif value in "{}[]:,":
            tokens += 1
            if value in "{[":
                depth += 1
            elif value in "}]":
                depth -= 1
            if depth > 32 or tokens > 50000:
                raise DecodeError("json_structure_limit")
    try:
        result = json.loads(text, parse_constant=_constant, object_pairs_hook=_pairs)
        if not isinstance(result, dict):
            raise ValueError
        return cast(dict[str, JsonValue], result)
    except ValueError, UnicodeError, RecursionError:
        raise DecodeError("invalid_json") from None


def main() -> int:
    # The parent supplies only an absolute monotonic deadline, never a command from metadata.
    remaining = float(sys.argv[1]) - time.monotonic()
    if not math.isfinite(remaining) or not 0 < remaining <= 5:
        return 2
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.setitimer(signal.ITIMER_REAL, remaining)
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    header: dict[str, object] = {
        "format": FORMAT,
        "pid": os.getpid(),
        "fd_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
    }
    try:
        body = sys.stdin.buffer.read(MAX_BODY + 1)
        value = decode(body)
        payload = marshal.dumps(value, FORMAT, allow_code=False)
        del body, value
        if len(payload) > MAX_IPC:
            raise DecodeError("invalid_json")
        header["status"] = "ok"
    except DecodeError as error:
        payload = b""
        header.update(status="error", reason=str(error))
    scale = 1024 if sys.platform == "linux" else 1
    header["child_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
    header["payload_bytes"] = len(payload)
    sys.stdout.buffer.write(json.dumps(header).encode("ascii") + b"\n")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
