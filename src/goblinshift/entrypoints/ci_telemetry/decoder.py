"""Bounded local decode helper. HTTP bytes are never interpreted as marshal input."""

import atexit
import marshal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path

from . import codec
from .deadline import DeadlineWorker, ensure_active, inside_worker, remaining_seconds
from .model import CiError, mapping

INLINE_BODY = 128 * 1024
CHILD_PATH = Path(codec.__file__).resolve()


def _json_types(value: object, depth: int = 0, active: set[int] | None = None) -> None:
    if depth > 32:
        raise CiError("invalid_json")
    if active is None:
        active = set()
    if type(value) in {str, int, float, bool, type(None)}:
        return
    if type(value) not in {dict, list} or id(value) in active:
        raise CiError("invalid_json")
    active.add(id(value))
    if isinstance(value, dict):
        for key, child in value.items():
            if type(key) is not str:
                raise CiError("invalid_json")
            _json_types(child, depth + 1, active)
    elif isinstance(value, list):
        for child in value:
            _json_types(child, depth + 1, active)
    active.remove(id(value))


class DecodeProcess:
    """One owned child, no queue; cancel kills it and the worker reaps it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._busy = self._closed = False
        self._generation = 0
        self.started = 0
        self.peak_rss_bytes = 0

    @property
    def pid(self) -> int | None:
        with self._lock:
            return self._process.pid if self._process is not None else None

    def cancel(self) -> None:
        with self._lock:
            self._generation += 1
            process = self._process
        if process is not None:
            with suppress(OSError):
                process.kill()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            process = self._process
        self.cancel()
        if process is not None:
            # The sole worker retains ownership if bounded reaping has not finished yet.
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=0.05)

    def decode(self, body: bytes) -> Mapping[str, object]:
        ensure_active()
        with self._lock:
            if self._closed or self._busy:
                raise TimeoutError("decoder_busy")
            self._busy = True
            generation = self._generation
        process: subprocess.Popen[bytes] | None = None
        try:
            deadline = time.monotonic() + remaining_seconds()
            process = subprocess.Popen(  # noqa: S603 - fixed interpreter/helper, private pipes
                [sys.executable, "-I", "-S", "-B", str(CHILD_PATH), str(deadline)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                env={},
            )
            with self._lock:
                self._process = process
                self.started += 1
                cancelled = self._closed or self._generation != generation
            if cancelled:
                raise TimeoutError("decoder_cancelled")
            ensure_active()
            if process.stdin is None or process.stdout is None:
                raise CiError("invalid_json")
            process.stdin.write(body)
            process.stdin.close()
            envelope = process.stdout.readline(1025)
            ensure_active()
            if not envelope:
                process.wait(timeout=remaining_seconds())
                if process.returncode != 0:
                    raise TimeoutError("decoder_exit")
            if len(envelope) > 1024 or not envelope.endswith(b"\n"):
                raise CiError("invalid_json")
            header = codec.decode(envelope)
            expected = {
                "format",
                "pid",
                "status",
                "child_peak_rss_bytes",
                "payload_bytes",
                "fd_limit",
            }
            if header.get("status") == "error":
                expected.add("reason")
            size, peak = header.get("payload_bytes"), header.get("child_peak_rss_bytes")
            if (
                set(header) != expected
                or type(header.get("format")) is not int
                or header["format"] != codec.FORMAT
                or type(header.get("pid")) is not int
                or header["pid"] != process.pid
                or type(header.get("fd_limit")) is not int
                or header["fd_limit"] != 16
                or type(size) is not int
                or not 0 <= size <= codec.MAX_IPC
                or type(peak) is not int
                or peak <= 0
            ):
                raise CiError("invalid_json")
            payload = process.stdout.read(size)
            trailing = process.stdout.read(1)
            ensure_active()
            process.wait(timeout=remaining_seconds())
            if process.returncode != 0:
                raise TimeoutError("decoder_exit")
            if len(payload) != size or trailing:
                raise CiError("invalid_json")
            self.peak_rss_bytes = max(self.peak_rss_bytes, peak)
            if header["status"] == "error":
                reason = header.get("reason")
                if size or reason not in codec.ERRORS:
                    raise CiError("invalid_json")
                raise CiError(str(reason))
            if header["status"] != "ok":
                raise CiError("invalid_json")
            # Only this reviewed local child writes the private FD. Both endpoints disallow code.
            value = marshal.loads(  # noqa: S302 - fixed private child only; code objects forbidden
                payload,
                allow_code=False,
            )
            ensure_active()
            if type(value) is not dict:
                raise CiError("invalid_json")
            _json_types(value)
            return mapping(value)
        except CiError:
            raise
        except subprocess.TimeoutExpired:
            raise TimeoutError("decoder_timeout") from None
        except codec.DecodeError, EOFError, TypeError, ValueError, RecursionError:
            raise CiError("invalid_json") from None
        finally:
            try:
                if process is not None:
                    if process.poll() is None:
                        with suppress(ProcessLookupError):
                            process.kill()
                    process.wait()  # Only the daemon worker can wait for final reaping.
                    for stream in (process.stdin, process.stdout):
                        if stream is not None:
                            stream.close()
            finally:
                with self._lock:
                    self._process = None
                    self._busy = False


class _Scope(threading.local):
    helper: DecodeProcess | None = None


_SCOPE = _Scope()
_DIRECT_HELPER = DecodeProcess()
_DIRECT_WORKER = DeadlineWorker[Mapping[str, object]]("ci-json-direct", _DIRECT_HELPER.cancel)


@contextmanager
def scoped_helper(helper: DecodeProcess) -> Iterator[None]:
    previous = _SCOPE.helper
    _SCOPE.helper = helper
    try:
        yield
    finally:
        _SCOPE.helper = previous


def _decode(body: bytes) -> Mapping[str, object]:
    ensure_active()
    if len(body) <= INLINE_BODY:
        try:
            return codec.decode(body)
        except codec.DecodeError as error:
            raise CiError(str(error)) from None
    return (_SCOPE.helper or _DIRECT_HELPER).decode(body)


def decode_metadata(body: bytes) -> Mapping[str, object]:
    if len(body) > codec.MAX_BODY:
        raise CiError("response_too_large")
    if inside_worker():
        return _decode(body)
    return _DIRECT_WORKER.call(lambda: _decode(body), 5.0)


def _close_direct() -> None:
    _DIRECT_WORKER.close()
    _DIRECT_HELPER.close()


atexit.register(_close_direct)
