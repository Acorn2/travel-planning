"""Bind engine image manifests to travel observations without archiving signed links."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from lib.xhs_core import xhs_images as core
from lib.xhs_core.storage import read_private_json, valid_id


def cache_path(root: Path, note_id: str) -> Path:
    if not valid_id(note_id):
        raise ValueError("小红书笔记 ID 无效")
    return root / ".xhs-images" / f"{note_id}.json"


def images_digest(images, secrets=None):
    links = [next(iter(row.values()), None) for row in core.approved_images(images, secrets or set())]
    return core.digest_links(links)


def cache_images(root: Path, note_id: str, images: list, secrets=None) -> str:
    if not valid_id(note_id) or not isinstance(images, list) or any(not isinstance(row, dict) for row in images):
        raise ValueError("笔记 ID 或图片列表格式无效")
    if not images:
        return core.digest_links([])
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (root / ".xhs-images").is_symlink():
        raise ValueError("图片缓存目录不能是符号链接")
    return core.cache_images(root, note_id, images, secrets or set(), expires_at=time.time() + core.CACHE_SECONDS)


def prepare_images(root: Path, note_id: str, indices: list[int], expected_digest: str | None = None) -> dict:
    if any(type(index) is not int for index in indices):
        raise ValueError("图片序号必须为正整数")
    path = cache_path(root, note_id)
    if expected_digest is None:
        cached = read_private_json(path)
        if not isinstance(cached, dict) or not isinstance(cached.get("links"), list):
            raise ValueError("缺少有效图片缓存")
        expected_digest = core.digest_links(cached["links"])
    output = Path(tempfile.mkdtemp(prefix="travel-xhs-image-"))
    result = core.prepare_images(root, output, note_id, indices, expected_digest)
    for item in result["images"]:
        if "file" in item:
            item["local_path"] = str(output / item.pop("file"))
    return {**result, "text_extracted": False,
            "next_step": "用 view_image 查看 local_path，只归档相关摘要、原帖链接和图片序号"}
