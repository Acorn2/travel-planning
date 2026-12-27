"""Serialize local network workers sharing one account state directory."""
from __future__ import annotations

import fcntl
import os
import stat
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone

from .contract import InputError
from .execution import elapsed_ms
from .storage import read_private_json, write_json
from .xhs_client import SIGNALS, STOP_STATES, TOOLS, XhsError

LOGIN_TTL_SECONDS = 300
VALID_SIGNALS = frozenset({*SIGNALS, *STOP_STATES, "http_429"})
VALID_OPERATIONS = frozenset({*TOOLS, "account", "read_images"})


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


def read_pause(path):
    if not path.exists() and not path.is_symlink():
        return None
    record = read_private_json(path)
    if not isinstance(record, dict) or record.get("status") not in tuple(STOP_STATES):
        raise ValueError("账号暂停记录无效")
    status = record["status"]
    signal = record.get("signal", status)
    operation = record.get("operation", "account")
    if signal not in VALID_SIGNALS or operation not in VALID_OPERATIONS:
        raise ValueError("账号暂停记录无效")
    error = XhsError(status, signal)
    error.operation = operation
    if record.get("at"):
        error.at = datetime.fromisoformat(record["at"]).isoformat()
    error.mirrored = record.get("owner") == "travel-planning"
    error.paused = True
    return error


def pause_error(home, shared=None):
    local = read_pause(home / "state/research-pause.json")
    if shared is not None and shared != home:
        peer = read_pause(shared / "state/research-pause.json")
        if peer:
            peer.external = not (local and local.at and local.at == peer.at and peer.mirrored)
            if peer.external:
                return peer
    return local


def _lock_directory(stack, directory, metrics=None):
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("账号状态目录权限不安全")
    if info.st_mode & 0o077:
        directory.chmod(0o700)
    descriptor = os.open(directory / "research.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    lock = stack.enter_context(os.fdopen(descriptor, "rb"))
    started = time.monotonic()
    try:
        acquire_account(lock)
    finally:
        if metrics is not None:
            metrics["account_wait_ms"] = metrics.get("account_wait_ms", 0) + elapsed_ms(started)


def login_cache_path(home):
    return home / "state/login-verified.json"


def clear_login_verified(home):
    login_cache_path(home).unlink(missing_ok=True)


def record_login_verified(home, endpoint):
    directory = home / "state"
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    write_json(login_cache_path(home), {"endpoint": endpoint, "verified_at": time.time()})


def login_cache_valid(home, endpoint, ttl=None):
    if ttl is None:
        try:
            ttl = float(os.environ.get("XHS_LOGIN_TTL", str(LOGIN_TTL_SECONDS)))
        except ValueError:
            ttl = float(LOGIN_TTL_SECONDS)
    if ttl <= 0:
        return False
    path = login_cache_path(home)
    if not path.exists() or path.is_symlink():
        return False
    try:
        record = read_private_json(path)
    except (InputError, ValueError, OSError):
        return False
    if not isinstance(record, dict) or record.get("endpoint") != endpoint:
        return False
    verified_at = record.get("verified_at")
    if type(verified_at) not in (int, float):
        return False
    age = time.time() - verified_at
    return 0 <= age < ttl


def wait_interval(home, kind, minimum):
    if minimum <= 0:
        return
    path = home / f"state/last-{kind}.json"
    if not path.exists() or path.is_symlink():
        return
    try:
        last = read_private_json(path)
    except (InputError, ValueError, OSError):
        return
    if type(last) not in (int, float):
        return
    elapsed = time.monotonic() - last
    if 0 <= elapsed < minimum:
        time.sleep(minimum - elapsed)


def record_interval(home, kind):
    directory = home / "state"
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    write_json(home / f"state/last-{kind}.json", time.monotonic())


@contextmanager
def account_access(home, *, shared=None, recheck=False, metrics=None):
    directory = home / "state"
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    local = directory / "research-pause.json"
    mirror = shared / "state/research-pause.json" if shared and shared != home else None
    with ExitStack() as stack:
        for root in sorted({home, shared} - {None}):
            _lock_directory(stack, root / "state", metrics)
        previous = pause_error(home, shared)
        if previous and (not recheck or previous.external):
            raise previous

        try:
            yield
        except XhsError as error:
            if error.status not in {"note_unavailable", "filter_unavailable", "filter_unconfirmed"}:
                clear_login_verified(home)
            if error.status in STOP_STATES:
                if not error.paused:
                    error.at = datetime.now(timezone.utc).isoformat()
                    record = {"status": error.status, "signal": error.signal,
                              "operation": error.operation, "at": error.at}
                    write_json(local, record)
                    if mirror:
                        write_json(mirror, {**record, "owner": "travel-planning"})
            raise
        else:
            if recheck:
                if mirror and previous:
                    peer = read_pause(mirror)
                    if peer and peer.mirrored and peer.at == previous.at:
                        mirror.unlink(missing_ok=True)
                local.unlink(missing_ok=True)
