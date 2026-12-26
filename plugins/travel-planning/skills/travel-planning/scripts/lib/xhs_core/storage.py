"""Run artifacts and private caches."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from .contract import InputError, check_artifact

TOKEN_FILE = ".xhs_tokens.json"
SECRETS = {"xsectoken", "cookie", "cookies", "authorization"}
SECRET_PARAMETER = re.compile(
    # Header values can contain whitespace, quoted strings and several cookie pairs.
    r"""(?:cookies?|authorization)["']?\s*(?:=|:|：|%3[ad])\s*[^\r\n]*"""
    r"""|\bBearer[ \t]+[A-Za-z0-9._~+/=-]+"""
    r"""|xsec(?:[_-]|%5f)?token["']?\s*(?:=|:|：|%3[ad])\s*["']?[^&\s"'<>,;)]+""",
    re.IGNORECASE,
)
NOTE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def valid_id(value):
    return isinstance(value, str) and NOTE_ID.fullmatch(value) is not None


def secret_key(key):
    normalized = key.replace("_", "").replace("-", "").lower()
    return normalized if normalized in SECRETS else None


def collect_secrets(value, secrets):
    if isinstance(value, dict):
        for key, item in value.items():
            kind = secret_key(key)
            if kind and isinstance(item, str) and item:
                secrets.add(item)
                # Other notes may echo just a credential, without its header or cookie name.
                if kind == "authorization":
                    parts = item.split(None, 1)
                    if len(parts) == 2 and parts[0].lower() in {"bearer", "basic"}:
                        secrets.add(parts[1].strip())
                elif kind in {"cookie", "cookies"}:
                    for pair in item.split(";"):
                        component = pair.partition("=")[2].strip().strip("\"'")
                        if component:
                            secrets.add(pair.strip())
                            # Short flags such as mode=1 must not mask every ID containing "1".
                            if len(component) >= 8:
                                secrets.add(component)
            else:
                collect_secrets(item, secrets)
    elif isinstance(value, list):
        for item in value:
            collect_secrets(item, secrets)


def redact(value, secrets):
    pattern = None
    if secrets:
        variants = secrets | {quote(item, safe="") for item in secrets}
        pattern = re.compile("|".join(re.escape(item) for item in sorted(variants, key=len, reverse=True)))

    def clean(item):
        if isinstance(item, dict):
            return {key: clean(child) for key, child in item.items() if not secret_key(key)}
        if isinstance(item, list):
            return [clean(child) for child in item]
        if isinstance(item, str):
            stripped = SECRET_PARAMETER.sub("[redacted]", item)
            return pattern.sub("[redacted]", stripped) if pattern else stripped
        return item

    return clean(value)


def atomic_write(path: Path, data: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".xhs-write-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_text(path, text):
    atomic_write(path, text.encode("utf-8"))


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def token_scope(run_id, home, endpoint):
    return hashlib.sha256(json.dumps([run_id, str(home), endpoint]).encode()).hexdigest()


def write_token_cache(root, tokens, *, run_id, home, endpoint):
    # Only a verified search task under the exclusive directory lock may republish this cache.
    write_json(root / TOKEN_FILE, {"version": 1, "scope_digest": token_scope(run_id, home, endpoint),
                                   "tokens": tokens})


def read_token_cache(root, *, home, endpoint):
    cache = read_private_json(root / TOKEN_FILE)
    if not isinstance(cache, dict) or type(cache.get("version")) is not int or cache["version"] != 1:
        raise InputError("搜索凭证缓存缺少可验证的来源，请使用新目录重新搜索")
    source = check_artifact(read_json(root / "results.json"), {"search"})
    run_id = source.get("run_id")
    if not valid_id(run_id) or cache.get("scope_digest") != token_scope(run_id, home, endpoint):
        raise InputError("搜索凭证与搜索批次、账号目录或 MCP 端点不匹配，请核对配置或重新搜索")
    tokens = cache.get("tokens")
    if not isinstance(tokens, dict) or any(not valid_id(key) or not isinstance(value, str) or not value.strip()
                                           for key, value in tokens.items()):
        raise InputError("详情令牌缓存格式无效")
    return tokens, source


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InputError("无法读取输入 JSON，请检查文件是否存在及格式是否正确") from None


def read_private_json(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_uid != os.getuid() or info.st_nlink != 1):
                raise ValueError
            return json.load(stream)
    except (OSError, ValueError):
        raise InputError("私密缓存缺失、格式无效或权限需要为 0600") from None


@contextmanager
def new_run(path, *, resume=False):
    import fcntl
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InputError("该运行目录有任务正在执行", "run_busy") from None
        if not resume and any(path.iterdir()):
            raise InputError("运行目录须为空，请使用新目录", "run_conflict")
        yield path
    finally:
        os.close(descriptor)
