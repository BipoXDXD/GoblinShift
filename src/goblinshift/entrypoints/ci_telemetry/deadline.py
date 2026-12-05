"""Bound the network caller with one worker/client and main-thread rounds with POSIX.

An OS resolver may outlive the caller, but busy work is not queued again and its late
result cannot acknowledge delivery. The main-thread signal timer is complementary:
interpreter-dispatched signals alone cannot cancel an uninterruptible C operation.
"""

import math
import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import FrameType
from typing import NoReturn, cast


@dataclass
class _Work[T]:
    operation: Callable[[], T] | None
    deadline: float
    cancelled: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    result: T | None = None
    error: BaseException | None = None

    def check(self) -> float:
        remaining = self.deadline - time.monotonic()
        if self.cancelled.is_set() or remaining <= 0:
            raise TimeoutError("wall_deadline")
        return remaining


class _Current(threading.local):
    work: _Work[object] | None = None


_CURRENT = _Current()


def ensure_active() -> None:
    """Do not start another I/O phase or publish a late result after caller expiry."""
    if _CURRENT.work is not None:
        _CURRENT.work.check()


def inside_worker() -> bool:
    return _CURRENT.work is not None


def remaining_seconds() -> float:
    return _CURRENT.work.check() if _CURRENT.work is not None else 5.0


class DeadlineWorker[T]:
    """One daemon and outstanding operation per client, with no waiting shutdown.

    Timeout bounds the caller, not DNS cancellation. Busy retries never enqueue work;
    completion after expiry is discarded. close() never waits for a stuck resolver.
    """

    def __init__(self, name: str, cancel: Callable[[], None] | None = None) -> None:
        self._name = name
        self._condition = threading.Condition()
        self._thread: threading.Thread | None = None
        self._work: _Work[T] | None = None
        self._closed = False
        self._cancel = cancel

    @property
    def busy(self) -> bool:
        with self._condition:
            return self._work is not None

    @property
    def worker_ident(self) -> int | None:
        with self._condition:
            return self._thread.ident if self._thread is not None else None

    def call(self, operation: Callable[[], T], timeout: float) -> T:
        if not math.isfinite(timeout) or timeout <= 0:
            raise TimeoutError("wall_deadline")
        work = _Work(operation, time.monotonic() + timeout)
        with self._condition:
            if self._closed:
                raise TimeoutError("transport_closed")
            if self._work is not None:
                raise TimeoutError("transport_busy")
            self._work = work
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                self._thread.start()
            self._condition.notify()
        try:
            completed = work.done.wait(max(0.0, work.deadline - time.monotonic()))
        except BaseException:
            with self._condition:
                work.cancelled.set()
                if self._work is work and self._cancel is not None:
                    self._cancel()
            raise
        with self._condition:
            if not completed or time.monotonic() >= work.deadline:
                work.cancelled.set()
                work.result = None
                work.error = None
                # A completed item must never cancel a later operation at the timeout boundary.
                if self._work is work and self._cancel is not None:
                    self._cancel()
                expired = True
                error = result = None
            else:
                expired = False
                error, work.error = work.error, None
                result, work.result = work.result, None
        if expired:
            raise TimeoutError("wall_deadline")
        if error is not None:
            try:
                raise error
            finally:
                error = None  # Do not retain payload frames through the exception traceback.
        if result is None:
            raise TimeoutError("operation_cancelled")
        return result

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._work is not None or self._closed)
                if self._work is None:
                    return
                work = self._work
            _CURRENT.work = cast(_Work[object], work)
            result = None
            error = None
            try:
                work.check()
                operation = work.operation
                if operation is not None:
                    result = operation()
                    work.check()
            except BaseException as caught:
                error = caught
            finally:
                operation = None
                _CURRENT.work = None
            with self._condition:
                if not work.cancelled.is_set() and time.monotonic() < work.deadline:
                    work.result, work.error = result, error
                work.operation = None
                self._work = None
                work.done.set()
                if self._closed:
                    return
            # An idle worker must not retain a late body, headers or exception.
            result = error = None
            del work

    def close(self) -> None:
        with self._condition:
            self._closed = True
            if self._work is not None:
                self._work.cancelled.set()
            self._condition.notify()
        if self._cancel is not None:
            self._cancel()


def _expired(_number: int, _frame: FrameType | None) -> NoReturn:
    raise TimeoutError("wall_deadline")


@contextmanager
def wall_deadline(seconds: float) -> Iterator[None]:
    if not math.isfinite(seconds) or seconds <= 0:
        raise TimeoutError("wall_deadline")
    if threading.current_thread() is not threading.main_thread():
        raise TimeoutError("deadline_unavailable")
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_delay, previous_interval = signal.getitimer(signal.ITIMER_REAL)
    if previous_interval or (previous_delay and previous_handler is not _expired):
        raise TimeoutError("deadline_unavailable")
    started = time.monotonic()
    delay = min(seconds, previous_delay) if previous_delay else seconds
    signal.signal(signal.SIGALRM, _expired)
    signal.setitimer(signal.ITIMER_REAL, delay)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        remaining = previous_delay - (time.monotonic() - started)
        if remaining > 0:
            signal.setitimer(signal.ITIMER_REAL, remaining)
