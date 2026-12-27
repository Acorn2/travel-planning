#!/usr/bin/env python3
"""Install and manage the pinned local MCP runtime."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import platform
import secrets
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import sys
sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path(__file__).resolve().parents[2] / "travel-planning/scripts")]
import build_runtime
from lib.xhs_core.storage import write_json
from lib.xhs_core.xhs_client import NoRedirect
from urllib.request import ProxyHandler, build_opener


def data_root():
    return Path(os.environ.get("TRAVEL_XHS_MCP_HOME", Path.home() / ".local/share/travel-planning/xiaohongshu-mcp")).expanduser().resolve()


def platform_suffix():
    return {("Darwin", "arm64"): "darwin-arm64", ("Linux", "x86_64"): "linux-amd64"}.get(
        (platform.system(), platform.machine()))


def process_identity(pid):
    if type(pid) is not int or not 1 < pid <= 2**31 - 1:
        return None
    result = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "lstart=", "-o", "command="],
                            capture_output=True, text=True, timeout=2, env={**os.environ, "LC_ALL": "C"})
    parts = result.stdout.strip().split(None, 5)
    if result.returncode != 0 or len(parts) != 6 or parts[5].startswith("<defunct>"):
        return None
    return {"pid": pid, "started_at": " ".join(parts[:5]), "command": parts[5]}


def process_alive(pid):
    if type(pid) is not int or not 1 < pid <= 2**31 - 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Runtime:
    def __init__(self):
        self.root = data_root()
        self.state = self.root / "state"
        self.cookie = self.state / "cookies.json"
        self.record = self.state / "service.json"
        self.auth = self.state / "service-auth.json"
        self.log = self.state / "lifecycle.log"
        self.port = 18061
        self.origin = f"http://127.0.0.1:{self.port}"
        self.lock = build_runtime.load_lock()
        self.version = self.lock["version"]
        self.runtime_version = f"{self.version}-{self.lock['local_repair']['version']}"
        self.suffix = platform_suffix()

    def binary(self, kind):
        name = f"xiaohongshu-{kind}-{self.suffix}"
        release = self.runtime_version if kind == "mcp" else self.version
        return self.root / "releases" / release / name

    def verified(self, kind):
        if not self.suffix:
            return False
        binary = self.binary(kind)
        if kind == "mcp":
            return build_runtime.verified_build(binary)
        try:
            digest = self.lock["assets"][binary.name].removeprefix("sha256:")
            return os.access(binary, os.X_OK) and build_runtime.sha256(binary) == digest
        except OSError:
            return False

    def health(self):
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(self.origin + "/health", timeout=2) as response:
                return response.status == 200
        except OSError:
            return False

    def read_record(self):
        try:
            record = json.loads(self.record.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise RuntimeError("服务记录无法读取，请人工核对受管进程") from None
        if not isinstance(record, dict) or type(record.get("pid")) is not int:
            raise RuntimeError("服务记录格式无效，请人工核对受管进程")
        record.setdefault("port", self.port)
        return record

    def command(self, port):
        return [str(self.binary("mcp")), "-headless=true", f"-port=127.0.0.1:{port}"]

    def managed_identity(self, record, *, allow_previous=False):
        pid = record.get("pid")
        port = record.get("port")
        if type(port) is not int or not 1 <= port <= 65535:
            return None
        identity = process_identity(pid)
        command = self.command(port)
        commands = {" ".join(command)}
        if allow_previous:
            for repair in ("search-ready-v1", "search-ready-v2", "search-ready-v3", "search-ready-v4"):
                previous = self.root / "releases" / f"{self.version}-{repair}" / self.binary("mcp").name
                commands.add(" ".join([str(previous), *command[1:]]))
        if identity and identity["command"] in commands and {**identity, "port": port} == record:
            return identity
        return None

    @contextmanager
    def exclusive(self):
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.root.chmod(0o700)
        self.state.mkdir(mode=0o700, exist_ok=True)
        self.state.chmod(0o700)
        descriptor = os.open(self.state / "lifecycle.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "rb") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            if self.cookie.is_file():
                self.cookie.chmod(0o600)
            yield

    def event(self, name):
        # Only lifecycle events are recorded. Upstream stdout/stderr can contain credentials.
        descriptor = os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {name}\n")

    def environment(self):
        temporary = self.state / "tmp"
        temporary.mkdir(mode=0o700, exist_ok=True)
        return {**os.environ, "COOKIES_PATH": str(self.cookie), "TMPDIR": str(temporary),
                "XDG_CACHE_HOME": str(self.root / "browser-cache")}

    def status(self):
        record = self.read_record()
        managed = self.managed_identity(record) is not None
        verified = {"server": self.verified("mcp"), "login": self.verified("login")}
        healthy = self.health()
        ready = healthy and managed and record["port"] == self.port and verified["server"]
        return {"status": "ready" if ready else "installed" if all(verified.values()) else "not_installed",
                "version": self.version, "runtime_version": self.runtime_version, "supported_platform": bool(self.suffix),
                "assets_verified": verified, "data_root": str(self.root), "cookie_file_present": self.cookie.is_file(),
                "service": {"healthy": healthy, "managed_process_alive": managed,
                            "managed_port": record.get("port") if managed else None, "endpoint": self.origin + "/mcp"}}

    def install(self):
        if not self.suffix:
            raise RuntimeError("受管运行时支持 macOS arm64 和 Linux x86_64")
        if not self.verified("mcp"):
            if process_alive(self.read_record().get("pid")):
                raise RuntimeError("请先停止受管服务再重新构建")
            build_runtime.build(self.binary("mcp"), self.root)
        if not self.verified("login"):
            binary = self.binary("login")
            digest = self.lock["assets"][binary.name].removeprefix("sha256:")
            build_runtime.download(
                f"https://github.com/xpzouying/xiaohongshu-mcp/releases/download/{self.version}/{binary.name}",
                digest, binary)
            binary.chmod(0o755)
        if not (self.verified("mcp") and self.verified("login")):
            raise RuntimeError("安装后的运行时校验失败")
        self.event("installed")
        return self.status()

    def start(self, timeout):
        if not self.verified("mcp"):
            raise RuntimeError("请先运行 setup.py install")
        record = self.read_record()
        if process_alive(record.get("pid")):
            if self.managed_identity(record) and record["port"] == self.port and self.health():
                return self.status()
            raise RuntimeError("运行记录对应的进程仍在运行，请核对后先运行 setup.py stop")
        with socket.socket() as port_check:
            try:
                port_check.bind(("127.0.0.1", self.port))
            except OSError:
                raise RuntimeError("受管端口已被占用，请检查旅行插件的 18061 端口") from None
        command = self.command(self.port)
        token = secrets.token_hex(32)
        write_json(self.auth, {"endpoint": self.origin + "/mcp", "key": token})
        self.auth.chmod(0o600)
        process = subprocess.Popen(command, cwd=self.state, env={**self.environment(), "AUTH_TOKEN": token},
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True, umask=0o077)
        ready = False
        try:
            identity = process_identity(process.pid)
            if not identity or identity["command"] != " ".join(command):
                raise RuntimeError("无法确认新服务的进程身份")
            write_json(self.record, {**identity, "port": self.port})
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"受管服务退出，退出码 {process.returncode}")
                if self.health() and self.managed_identity(self.read_record()):
                    self.event("started")
                    result = self.status()
                    if result["status"] == "ready":
                        ready = True
                        return result
                time.sleep(0.3)
            raise RuntimeError("受管服务启动超时")
        finally:
            if not ready:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                self.record.unlink(missing_ok=True)
                self.auth.unlink(missing_ok=True)
                self.event("start_failed")

    def stop(self):
        record = self.read_record()
        pid = record.get("pid")
        if process_alive(pid):
            identity = self.managed_identity(record, allow_previous=True)
            if not identity or process_identity(pid) != identity:
                raise RuntimeError("进程身份无法核对，请人工检查受管服务")
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 10
            while process_alive(pid):
                current = process_identity(pid)
                if current is not None and current != identity:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("无法在 10 秒内确认受管进程停止")
                time.sleep(0.2)
        self.record.unlink(missing_ok=True)
        self.auth.unlink(missing_ok=True)
        self.event("stopped")
        return {"status": "stopped"}

    def login(self):
        if not self.verified("login"):
            raise RuntimeError("请先运行 setup.py install")
        if process_alive(self.read_record().get("pid")):
            raise RuntimeError("请先运行 setup.py stop，避免多个进程同时使用登录态")
        result = subprocess.run([str(self.binary("login"))], cwd=self.state, env=self.environment(),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, umask=0o077)
        if result.returncode or not self.cookie.is_file():
            self.event("login_incomplete")
            raise RuntimeError("登录工具未完成，请检查扫码或浏览器启动状态")
        self.cookie.chmod(0o600)
        self.event("login_tool_completed")
        return {"status": "login_tool_completed", "cookie_file_present": True}

    def diagnostics(self):
        from lib import xhs_availability as availability
        try:
            pause = availability.pause_state(self.root)
        except (OSError, ValueError):
            return {"status": "error", "message": "本地小红书账号暂停记录无法读取，请检查权限与内容"}
        return {"status": "paused", **pause} if pause else {"status": "no_pause", "data_root": str(self.root)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("install", "status", "stop", "login", "diagnostics"):
        commands.add_parser(command)
    start = commands.add_parser("start")
    start.add_argument("--timeout", type=int, choices=range(5, 601), metavar="5-600", default=300)
    args = parser.parse_args(argv)
    try:
        runtime = Runtime()
        if args.command in {"status", "diagnostics"}:
            result = getattr(runtime, args.command)()
        else:
            with runtime.exclusive():
                result = runtime.start(args.timeout) if args.command == "start" else getattr(runtime, args.command)()
    except (OSError, subprocess.SubprocessError):
        result = {"status": "error", "message": "运行时文件或系统命令失败，请检查目录权限与安装依赖"}
    except (RuntimeError, ValueError) as error:
        result = {"status": "error", "message": str(error)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
