#!/usr/bin/env python3
"""Build the locked MCP source plus the local search-wait repair, in isolation."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
LOCK = SKILL_ROOT / "references" / "upstream.lock.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_lock() -> dict:
    try:
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        repair = lock["local_repair"]
        if (lock["repository"] != "https://github.com/xpzouying/xiaohongshu-mcp.git"
                or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", lock["version"])
                or not re.fullmatch(r"[a-f0-9]{40}", lock["commit"])
                or not re.fullmatch(r"[a-z0-9-]+", repair["version"])
                or not re.fullmatch(r"go[0-9.]+", repair["go_version"])
                or repair["patch"] != "references/search-wait.patch"
                or repair["source_overlay"] != "scripts/search_ready.go"
                or repair["readonly_patch"] != "references/readonly.patch"
                or repair["readonly_overlay"] != "scripts/readonly_routes.go"):
            raise ValueError
        for platform_key, asset_suffix in (("darwin-arm64", "darwin-arm64"), ("linux-x86_64", "linux-amd64")):
            toolchain = repair["toolchains"][platform_key]
            if toolchain["filename"] != f"{repair['go_version']}.{asset_suffix}.tar.gz":
                raise ValueError
            for kind in ("mcp", "login"):
                digest = lock["assets"][f"xiaohongshu-{kind}-{asset_suffix}"]
                if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                    raise ValueError
            if not re.fullmatch(r"[a-f0-9]{64}", toolchain["sha256"]):
                raise ValueError
        if not re.fullmatch(r"[a-f0-9]{64}", repair["source_sha256"]):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise RuntimeError("上游锁文件缺失或格式无效") from None
    return lock


def repair_fingerprint() -> str:
    digest = hashlib.sha256(LOCK.read_bytes())
    for name in ("references/search-wait.patch", "references/readonly.patch",
                 "scripts/search_ready.go", "scripts/search_ready_test.go",
                 "scripts/readonly_routes.go", "scripts/readonly_routes_test.go"):
        digest.update((SKILL_ROOT / name).read_bytes())
    return digest.hexdigest()


def build_manifest(binary: Path, lock: dict) -> dict:
    repair = lock["local_repair"]
    return {"upstream_commit": lock["commit"], "repair": repair["version"],
            "go_version": repair["go_version"], "repair_fingerprint": repair_fingerprint(),
            "binary_sha256": sha256(binary)}


def verified_build(binary: Path) -> bool:
    lock = load_lock()
    try:
        manifest = json.loads(binary.with_suffix(".build.json").read_text())
        return os.access(binary, os.X_OK) and manifest == build_manifest(binary, lock)
    except (OSError, ValueError):
        return False


def download(url: str, digest: str, target_path: Path) -> None:
    if target_path.is_file() and sha256(target_path) == digest:
        return
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = target_path.with_suffix(".download")
    # Native curl uses the OS trust store (some standalone Python installs lack it).
    subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                    "--connect-timeout", "30", "--max-time", "600",
                    url, "--output", str(temporary)], check=True)
    if sha256(temporary) != digest:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("运行时下载的 SHA256 不匹配")
    temporary.replace(target_path)


def extract(archive: Path, target_path: Path) -> None:
    target_path.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            target = (target_path / member.name).resolve()
            if not target.is_relative_to(target_path.resolve()) or not (member.isfile() or member.isdir()):
                raise RuntimeError("运行时归档含不安全路径或链接")
        tar.extractall(target_path)


def build(binary: Path, data_root: Path) -> None:
    lock = load_lock()
    repair = lock["local_repair"]
    key = f"{platform.system().lower()}-{platform.machine().lower()}"
    toolchain = repair["toolchains"][key]
    cache = data_root / "build-cache"
    go_archive = cache / toolchain["filename"]
    download(f"https://go.dev/dl/{toolchain['filename']}", toolchain["sha256"], go_archive)
    source_archive = cache / f"{lock['commit']}.tar.gz"
    download(f"https://codeload.github.com/xpzouying/xiaohongshu-mcp/tar.gz/{lock['commit']}",
             repair["source_sha256"], source_archive)
    with tempfile.TemporaryDirectory(prefix="repair-", dir=cache) as directory:
        work = Path(directory)
        extract(go_archive, work / "toolchain")
        extract(source_archive, work / "source")
        source = work / "source" / f"xiaohongshu-mcp-{lock['commit']}"
        subprocess.run(["patch", "--batch", "-p1", "-i", str(SKILL_ROOT / "references/search-wait.patch")],
                       cwd=source, check=True)
        subprocess.run(["patch", "--batch", "-p1", "-i", str(SKILL_ROOT / "references/readonly.patch")],
                       cwd=source, check=True)
        for name in ("search_ready.go", "search_ready_test.go"):
            shutil.copyfile(Path(__file__).with_name(name), source / "xiaohongshu" / name)
        shutil.copyfile(Path(__file__).with_name("readonly_routes.go"), source / "routes.go")
        shutil.copyfile(Path(__file__).with_name("readonly_routes_test.go"), source / "routes_test.go")
        go_root = work / "toolchain/go"
        go = go_root / "bin/go"
        temporary_root = work / "tmp"
        temporary_root.mkdir()
        environment = {**os.environ, "GOROOT": str(go_root), "GOTOOLCHAIN": "local",
                       "GOWORK": "off", "GOENV": "off", "GOMODCACHE": str(cache / "modules"),
                       "TMPDIR": str(temporary_root), "GOTMPDIR": str(temporary_root),
                       "XDG_CONFIG_HOME": str(cache / "config"),
                       "GOCACHE": str(cache / "objects"), "CGO_ENABLED": "0",
                       "GOSUMDB": "sum.golang.org", "GOPROXY": "https://proxy.golang.org,direct"}
        # A fully qualified Go executable prevents changing the user's PATH or Go install.
        subprocess.run([str(go), "test", "-mod=readonly", "./xiaohongshu", "-run",
                        "TestSearchReadiness", "-count=1"], cwd=source, env=environment, check=True)
        subprocess.run([str(go), "test", "-mod=readonly", ".", "-run",
                        "TestTravelReadOnlyRoutes", "-count=1"], cwd=source, env=environment, check=True)
        temporary = work / "server"
        subprocess.run([str(go), "build", "-mod=readonly", "-trimpath", "-buildvcs=false",
                        "-ldflags=-s -w", "-o", str(temporary), "."],
                       cwd=source, env=environment, check=True)
        binary.parent.mkdir(parents=True, exist_ok=True)
        temporary.chmod(0o755)
        temporary.replace(binary)
    manifest = build_manifest(binary, lock)
    with tempfile.NamedTemporaryFile(mode="w", dir=binary.parent, delete=False) as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")
    Path(stream.name).replace(binary.with_suffix(".build.json"))
