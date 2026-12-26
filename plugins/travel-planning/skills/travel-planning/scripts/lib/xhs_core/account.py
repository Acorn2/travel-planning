"""Serialize local network workers sharing one account state directory."""
from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager

from .contract import InputError
from .execution import elapsed_ms
from .storage import read_private_json, write_json
from .xhs_client import STOP_STATES, XhsError


def acquire_account(lock):
    try:
        seconds = int(os.environ.get("XHS_ACCOUNT_WAIT_SECONDS", "5"))
        if not 0 <= seconds <= 300:
            raise ValueError
    except ValueError:
        raise InputError("XHS_ACCOUNT_WAIT_SECONDS 需要为 0 到 300 的整数") from None
    deadline = time.monotonic() + seconds
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise XhsError("account_busy") from None
            time.sleep(min(0.1, remaining))


@contextmanager
def account_access(home, *, recheck=False, metrics=None):
    directory = home / "state"
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    pause = directory / "research-pause.json"
    descriptor = os.open(directory / "research.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        started = time.monotonic()
        try:
            acquire_account(lock)
        finally:
            if metrics is not None:
                metrics["account_wait_ms"] = elapsed_ms(started)
        if pause.exists() and not recheck:
            state = read_private_json(pause)
            if not isinstance(state, dict) or state.get("status") not in tuple(STOP_STATES):
                raise ValueError("账号暂停记录无效")
            raise XhsError(state["status"])

        try:
            yield
        except XhsError as error:
            if error.status in STOP_STATES:
                write_json(pause, {"status": error.status})
            raise
        else:
            if recheck:
                pause.unlink(missing_ok=True)
