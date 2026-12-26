"""Cache temporary image URLs and download a bounded set of selected images."""
from __future__ import annotations

import hashlib
import json
import ssl
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

from .contract import InputError
from .execution import time_limit
from .storage import atomic_write, read_private_json, redact, write_json
from .xhs_client import NoRedirect, XhsError, failure_kind

MAX_IMAGES = 3
MAX_BYTES = 8 * 1024 * 1024
CACHE_SECONDS = 1200


def image_url(value):
    if not isinstance(value, str) or any(character.isspace() for character in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme in {"http", "https"} and (parsed.hostname or "").endswith(".xhscdn.com")
                and parsed.username is None and parsed.password is None and parsed.port is None and parsed.path):
            return parsed._replace(scheme="https", fragment="").geturl()
    except ValueError:
        pass
    return None


def digest_links(links):
    return hashlib.sha256(json.dumps(links, separators=(",", ":")).encode()).hexdigest()


def approved_images(images, secrets):
    approved = []
    for row in images:
        urls = {}
        for key in ("urlDefault", "urlPre"):
            url = image_url(row.get(key))
            if url and redact(url, secrets) == url:
                urls[key] = url
        approved.append(urls)
    return approved


def cache_images(root, note_id, images, secrets, *, expires_at):
    if not images:
        return None
    links = [next(iter(row.values()), None) for row in approved_images(images, secrets)]
    directory = root / ".xhs-images"
    directory.mkdir(exist_ok=True, mode=0o700)
    write_json(directory / f"{note_id}.json", {"expires_at": expires_at, "links": links})
    return digest_links(links)


def fetch_image(url, timeout=15):
    context = ssl.create_default_context()
    if not context.get_ca_certs():
        context.load_verify_locations(cafile="/etc/ssl/cert.pem")
    opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
    request = Request(url, headers={"Accept": "image/*", "Referer": "https://www.xiaohongshu.com/"})
    try:
        with opener.open(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > MAX_BYTES:
                raise ValueError("image_too_large")
            data = response.read(MAX_BYTES + 1)
    except HTTPError as error:
        with error:
            if error.code in {401, 403}:
                raise XhsError("image_access_denied") from None
            if error.code == 429:
                raise XhsError("image_rate_limited") from None
        raise
    if len(data) > MAX_BYTES:
        raise ValueError("image_too_large")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        extension = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        extension = "jpg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        extension = "webp"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        extension = "gif"
    else:
        kind = failure_kind(data[:2048].decode(errors="ignore"))
        if kind == "mcp_rate_limited":
            raise XhsError("image_rate_limited")
        if kind in {"risk_control", "auth_required"}:
            raise XhsError("image_access_denied")
        raise ValueError("not_supported_image")
    return data, extension


def prepare_images(source, output, note_id, indices, expected_digest, request_timeout=None):
    if not indices or len(indices) > MAX_IMAGES or len(set(indices)) != len(indices) or min(indices) < 1:
        raise InputError("每次请选择 1 至 3 个不同的正整数图片序号")
    try:
        cached = read_private_json(source / ".xhs-images" / f"{note_id}.json")
        links = cached["links"]
        if (cached["expires_at"] < time.time() or not isinstance(links, list)
                or digest_links(links) != expected_digest):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise InputError("图片缓存缺失、已过期或与详情不匹配，请重新读取笔记详情") from None
    if max(indices) > len(links):
        raise InputError("所选图片序号超出笔记图片数量")
    files = []
    terminal_status = None
    for index in indices:
        url = image_url(links[index - 1])
        item = {"image_index": index, "status": "unavailable"}
        files.append(item)
        if not url or redact(url, set()) != url:
            item["reason"] = "没有可用的图片链接"
            continue
        try:
            with time_limit(request_timeout or 15, XhsError("request_timeout")):
                data, extension = fetch_image(url, request_timeout) if request_timeout else fetch_image(url)
        except XhsError as error:
            terminal_status = item["status"] = error.status
            break
        except (OSError, ValueError) as error:
            if isinstance(getattr(error, "reason", error), TimeoutError):
                terminal_status = item["status"] = "request_timeout"
                break
            item["reason"] = "图片下载失败或格式不支持"
        else:
            filename = f"image-{index}.{extension}"
            atomic_write(output / filename, data)
            item.update(status="ready_for_reading", file=filename, bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest())
    ready = sum(item["status"] == "ready_for_reading" for item in files)
    return {"note_id": note_id, "status": terminal_status or
            ("ready_for_reading" if ready == len(indices) else "partial" if ready else "unavailable"),
            "image_manifest_digest": expected_digest, "requested_indices": indices, "images": files}
