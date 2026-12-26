"""POSIX time limits for single-process CLI jobs, including streaming responses."""
from __future__ import annotations

import signal
import threading
import time
from contextlib import contextmanager


def elapsed_ms(start):
    return int((time.monotonic() - start) * 1000)


@contextmanager
def time_limit(seconds, error):
    """Keep the earlier alarm active when a request is nested inside a job."""
    if threading.current_thread() is not threading.main_thread():
        # Only the CLI's main thread can own process timers.
        yield
        return
    previous, interval = signal.getitimer(signal.ITIMER_REAL)
    if 0 < previous <= seconds:
        yield
        return

    def expire(signum, frame):
        raise error

    started = time.monotonic()
    old_handler = signal.signal(signal.SIGALRM, expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        if previous:
            remaining = previous - (time.monotonic() - started)
            signal.setitimer(signal.ITIMER_REAL, max(0.000001, remaining), interval)


@contextmanager
def cancellation():
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)
