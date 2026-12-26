#!/usr/bin/env python3
"""Prepare reviewed local artwork for a single-file travel notebook."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import execution_log
from render_itinerary import day_focus_items, load_visual_manifest, VISUAL_MIME_TYPES

LIMIT = 250_000


def local_path(root, relative):
    path = Path(relative)
    resolved = (root / path).resolve()
    if path.is_absolute() or ".." in path.parts or not resolved.is_relative_to(root):
        raise ValueError(f"素材路径超出清单目录：{path}")
    return resolved


def encode(source, directory):
    try:
        from PIL import Image, ImageOps, features
    except ImportError:
        if not shutil.which("sips"):
            raise ValueError("需要系统 sips 或已有 Pillow 才能压缩图片") from None
        formats = subprocess.check_output(["sips", "--formats"], text=True)
        webp = any("webp" in line.lower() and "Writable" in line for line in formats.splitlines())
        target_format = "webp" if webp else "jpeg"

        def convert(edge):
            target = directory / ("image.webp" if webp else "image.jpg")
            subprocess.run(["sips", "-Z", str(edge), "-s", "format", target_format, "-s", "formatOptions", "78",
                            str(source), "--out", str(target)], capture_output=True, check=True)
            output = subprocess.check_output(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(target)], text=True)
            width, height = [int(x) for x in re.findall(r"pixel(?:Width|Height): (\d+)", output)]
            return target, width / height
    else:
        def convert(edge):
            with Image.open(source) as original:
                bitmap = ImageOps.exif_transpose(original)
                bitmap.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                target = directory / ("image.webp" if features.check("webp") else "image.jpg")
                if target.suffix == ".jpg":
                    bitmap = bitmap.convert("RGB")
                bitmap.save(target, quality=78)
                return target, bitmap.width / bitmap.height
    for edge in (1000, 850, 700, 550, 400):
        target, ratio = convert(edge)
        if target.stat().st_size <= LIMIT:
            return target, ratio
    raise ValueError(f"无法压缩到 250 KB：{source.name}")


def binding_keys(data):
    planning = data.get("planning", {})
    meals = {i["id"]: i for i in planning.get("meal_options", [])}
    restaurants = {i["id"]: i for i in planning.get("restaurants", [])}
    days, events, foods = set(), set(), set()
    for day in data["days"]:
        days.add(day["date"])
        foods.update(day_focus_items(day, meals, restaurants)[1])
        for event in day.get("events", []):
            events.update([event.get("id"), event.get("title")])
            restaurant = restaurants.get(meals.get(event.get("meal_id"), {}).get("selected_candidate_id"), {})
            if restaurant.get("name"):
                foods.add(restaurant["name"])
    foods.update(item.get("name") for item in planning.get("food_highlights", []))
    return {"days": days, "experiences": events, "food_items": foods}


def prepare(manifest_path, data):
    root = manifest_path.resolve().parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bindings = binding_keys(data)
    assets = [manifest[k] for k in ("cover", "food") if k in manifest]
    for group, keys in bindings.items():
        for key, asset in manifest.get(group, {}).items():
            if key not in keys:
                raise ValueError(f"{group}.{key} 找不到对应行程绑定")
            assets.append(asset)
    sizes = {}
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for asset in assets:
            source = local_path(root, asset.get("original_path") or asset["path"])
            local_path(root, asset["path"])
            if source.suffix.lower() not in VISUAL_MIME_TYPES or not source.is_file():
                raise ValueError(f"找不到合法格式素材：{source.name}")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            archive = local_path(root, f"originals/{digest}.original{source.suffix.lower()}")
            archive.parent.mkdir(exist_ok=True)
            if not archive.exists():
                shutil.copyfile(source, archive)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                raise ValueError("原图归档摘要不匹配")
            if digest not in sizes:
                temp, ratio = encode(archive, Path(tmp))
                target = local_path(root, f"prepared/{digest}{temp.suffix}")
                target.parent.mkdir(exist_ok=True)
                temp.replace(target)
                sizes[digest] = (target, ratio, target.stat().st_size)
            target, ratio, _ = sizes[digest]
            asset.update(path=target.relative_to(root).as_posix(), aspect_ratio=ratio,
                         original_path=archive.relative_to(root).as_posix())
        # Validate exactly what the renderer will embed before replacing the user's manifest.
        with tempfile.NamedTemporaryFile(mode="w", dir=root, suffix=".json", encoding="utf-8") as candidate:
            json.dump(manifest, candidate, ensure_ascii=False)
            candidate.flush()
            load_visual_manifest(Path(candidate.name))
        execution_log.write_json(manifest_path, manifest)
    total = sum(entry[2] for entry in sizes.values())
    return {"images": len(sizes), "bytes": total, "largest": max((v[2] for v in sizes.values()), default=0),
            "warnings": ["内嵌图片总量超过 1.2 MB"] if total > 1_200_000 else []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--itinerary", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.manifest, json.loads(args.itinerary.read_text(encoding="utf-8"))), ensure_ascii=False))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
