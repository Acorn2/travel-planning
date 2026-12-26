"""Open discovery before targeted travel searches, with durable query records."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

import sys

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import execution_log
from lib.xhs_scenes import route_gap_group, route_gap_match, route_gap_queries, scene_for
from lib.xhs_selection import gap_priorities, gap_title_strength, group_merchants, merchant_names, prioritize, route_context

SUFFIXES = {"eat": ("美食推荐", "小吃推荐"), "play": ("旅游推荐", "旅游攻略")}
SAMPLE_TARGETS = {"standard": (8, 4), "deep": (15, 5)}
RESEARCH_MODES = {"optional", "required"}
DURATION = re.compile(r"(?:[0-9０-９一二两三四五六七八九十百]+\s*(?:天|日|晚|夜)|[0-9]+\s*[-–~至]\s*[0-9]+\s*(?:天|日)|\b[0-9]+\s*(?:days?|nights?)\b)", re.I)


def discovery_keyword(destination: str, scope: str) -> str:
    destination = str(destination or "").strip()
    if not destination or DURATION.search(destination):
        raise ValueError("开放发现需要目的地名称，不带旅行天数")
    return destination + SUFFIXES[scope][0]


def is_open_keyword(keyword: str, destination: str, scope: str) -> bool:
    compact = re.sub(r"\s+", "", keyword)
    return compact in {re.sub(r"\s+", "", destination) + suffix for suffix in SUFFIXES[scope]}


def route_cities(route: Any) -> list[str]:
    """Use explicit destination cities, never infer cities from route prose or searches."""
    cities = route.get("cities") if isinstance(route, dict) else None
    if (not isinstance(cities, list) or not cities
            or any(not isinstance(city, str) or not city.strip() or re.search(r"[、,，;；]", city) for city in cities)):
        raise ValueError("已确认路线须提供非空 cities 数组，每项为一个目的地城市；不能用 city_order、片区或已搜索城市推断")
    return list(dict.fromkeys(city.strip() for city in cities))


def research_mode(data: dict[str, Any] | None = None, workspace: Path | None = None) -> str:
    settings = ((execution_log.read_json(workspace / "manifest.json") or {}) if workspace is not None
                else (data or {}).get("planning") or {})
    mode = settings.get("xhs_research_mode", "required" if settings.get("xhs_detail_sampling_version") == 1 else "optional")
    if not isinstance(mode, str) or mode not in RESEARCH_MODES:
        raise ValueError("小红书研究模式必须为 optional 或 required")
    return mode


def xhs_attribution(item: dict[str, Any]) -> bool:
    provider = str(item.get("provider") or item.get("platform") or "").casefold()
    if "xiaohongshu" in provider or "小红书" in provider:
        return True
    for key in ("origin_url", "url"):
        try:
            host = (urlparse(str(item.get(key) or "")).hostname or "").casefold()
        except ValueError:
            continue
        if any(host == domain or host.endswith("." + domain) for domain in ("xiaohongshu.com", "xhslink.com")):
            return True
    return False


def xhs_is_cited(data: dict[str, Any]) -> bool:
    if any(xhs_attribution(item) for item in data.get("sources") or [] if isinstance(item, dict)):
        return True
    planning = data.get("planning") or {}
    if any(item.get("comment_note_id") or xhs_attribution(item)
           for item in planning.get("community_evidence") or [] if isinstance(item, dict)):
        return True
    for snapshot in planning.get("restaurant_snapshots") or []:
        if not isinstance(snapshot, dict):
            continue
        community = snapshot.get("community_consensus") or {}
        for reference in community.get("references") or []:
            if isinstance(reference, dict) and xhs_attribution({"platform": community.get("platform"), **reference}):
                return True
    return False


def quota_required(data: dict[str, Any], workspace: Path | None = None) -> bool:
    return research_mode(data, workspace) == "required" or xhs_is_cited(data)


def policy_digest(data: dict[str, Any]) -> str:
    planning = data.get("planning") or {}
    return execution_log.fingerprint({"mode": research_mode(data), "cited": xhs_is_cited(data),
        **({"profile": planning["xhs_sample_profile"]} if "xhs_sample_profile" in planning else {}),
        "fallback_reason": (planning.get("research_contract") or {}).get("xiaohongshu_fallback_reason")})


def required_destinations(root: Path) -> list[str]:
    manifest = execution_log.read_json(root / "manifest.json") or {}
    route = execution_log.read_json(root / "selected-route.json")
    strict = manifest.get("xhs_detail_sampling_version") == 1
    if route is not None and (strict or isinstance(route, dict) and route.get("cities")):
        if not isinstance(route, dict) or not route.get("id"):
            raise ValueError("已确认路线缺少有效 id")
        if manifest.get("selected_route_id") and route["id"] != manifest["selected_route_id"]:
            raise ValueError("selected-route.json 与工作区已确认路线 ID 不一致")
        return route_cities(route)
    if strict:
        raise ValueError("缺少已确认路线 selected-route.json；请先确认路线并提供 cities 城市名单，再进行正式采样")
    destination = (execution_log.read_json(root / "brief.json") or {}).get("destination")
    if not isinstance(destination, str) or not destination.strip():
        raise ValueError("小红书详情采样缺少目的地")
    return [destination.strip()]  # Legacy workspaces have no route-backed sampling contract.


def records(root: Path) -> list[dict[str, Any]]:
    items = []
    for path in sorted((root / "evidence").glob("*/xhs-searches/*.json")):
        item = execution_log.read_json(path)
        if not isinstance(item, dict) or item.get("schema_version") != "travel-xhs-search/v1":
            raise ValueError(f"小红书搜索记录无效：{path}")
        if execution_log.unsafe_payload(item):
            raise ValueError("小红书搜索记录含敏感字段")
        items.append(item)
    # The same cached observation can be referenced by different tasks.
    unique = {item["id"]: item for item in items}
    return sorted(unique.values(), key=lambda item: (
        execution_log.parse_stamp(item["checked_at"]), item.get("observed_at_ns", 0)))


def source_catalog(root: Path) -> dict[str, dict[str, Any]]:
    """Registered research sources include candidates that were later rejected."""
    catalog = {}
    for path in sorted((root / "sources").rglob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                item = json.loads(line)
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    raise ValueError("研究来源目录必须是带 ID 的对象")
                catalog[item["id"]] = item
    return catalog


def validate_search(args: Any) -> dict[str, Any] | None:
    if not getattr(args, "workspace", None):
        return None  # Preserve the standalone, general-purpose MCP wrapper.
    root = execution_log.workspace_root(args.workspace)
    brief = execution_log.read_json(root / "brief.json") or {}
    destination = getattr(args, "destination", None) or brief.get("destination")
    stage = getattr(args, "search_stage", "discovery")
    scope = getattr(args, "topic", None)
    if not scope:
        matches = [s for s in SUFFIXES if destination and is_open_keyword(args.keyword, destination, s)]
        scope = matches[0] if matches else None
    if scope not in SUFFIXES:
        raise ValueError("旅行小红书搜索需声明 --topic eat/play；先用 xhs-discover 发现选择")
    if not destination:
        raise ValueError("旅行小红书搜索缺少目的地；使用 --destination 或工作区 brief.destination")
    meta = {"destination": destination, "scope": scope, "stage": stage,
            "target_source_id": getattr(args, "target_source_id", None),
            "user_request": getattr(args, "user_request", None)}
    if DURATION.search(args.keyword) and not meta["user_request"]:
        raise ValueError("小红书旅行搜索不带天数或几天几夜；天数用于筛选排程，不用于发现关键词")
    gap = getattr(args, "route_gap", None)
    if gap is not None:
        route = execution_log.read_json(root / "selected-route.json") or {}
        if (stage != "detail" or scope != "play" or meta["target_source_id"] or meta["user_request"]
                or destination not in required_destinations(root)
                or not any(q["keyword"] == args.keyword and q["route_gap"] == gap
                           for q in route_gap_queries(route, destination))):
            raise ValueError("路线补搜须与已确认路线的缺口配置匹配")
        return {**meta, "route_gap": gap}
    if stage == "discovery":
        if not is_open_keyword(args.keyword, destination, scope):
            raise ValueError(f"先开放发现，不预设菜品或景点；使用 {discovery_keyword(destination, scope)}")
    elif stage == "scene":
        scene = scene_for(args.keyword, destination, scope)
        if not scene or meta["target_source_id"] or meta["user_request"]:
            raise ValueError("场景查询须使用本城对应主题的通用场景词；具体对象请走 detail 补查")
        if destination not in required_destinations(root):
            raise ValueError("场景查询须使用已确认路线中的城市")
        meta["scene"] = scene
    elif meta["user_request"]:
        if not str(meta["user_request"]).strip():
            raise ValueError("user_request 必须记录用户明确指定的查询要求")
    else:
        source_id = meta["target_source_id"]
        if not source_id:
            raise ValueError("具体对象补查须用 --target-source-id 引用发现来源，或 --user-request 记录用户指定")
        catalog = source_catalog(root)
        if source_id not in catalog:
            raise ValueError("具体对象的发现来源未登记，不能先定答案再补证据")
        source = catalog[source_id]
        parsed = urlparse(str(source.get("url") or ""))
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("具体对象的发现来源须有真实 HTTPS 原文链接")
        meta["target_source"] = {"id": source_id, "url": source["url"]}
        if not any(r.get("scope") == scope and r.get("destination") == destination
                   and r.get("stage") == "discovery" and r.get("status") == "success" for r in records(root)):
            raise ValueError("具体对象补查之前缺少本目的地同主题的成功开放发现")
    return meta


def candidate_metadata(rows, filters):
    """Keep only public display fields. Reject nested provider data in scalar fields."""
    result = []
    for row in rows:
        if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", str(row.get("note_id") or "")):
            continue
        item = {"note_id": row["note_id"]}
        for key in ("title", "author", "note_type"):
            value = row.get(key)
            item[key] = value if isinstance(value, str) and "://" not in value else None
        counts = row.get("interactions")
        item["interactions"] = {}
        for key in ("likes", "collections", "comments", "shares"):
            count = counts.get(key) if isinstance(counts, dict) else None
            item["interactions"][key] = count if re.fullmatch(r"[0-9.,万亿千kKwW+ ]+", str(count)) else None
        result.append({**item, "sort_by": filters.get("sort_by", "relevance"), "publish_time": filters.get("publish_time", "all")})
    return result


def interaction_count(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([万千wk]?)\+?", str(value).strip().lower().replace(",", ""))
    return float(match[1]) * {"": 1, "万": 10000, "w": 10000, "千": 1000, "k": 1000}[match[2]] if match else 0


def eligible(search, destination, scope):
    if (search.get("destination") != destination or search.get("scope") != scope
            or search.get("status") != "success" or scope not in SUFFIXES):
        return False
    keyword = str(search.get("keyword") or "")
    stage = search.get("stage")
    if "route_gap" in search:
        return stage == "detail" and scope == "play" and route_gap_match(keyword, search["route_gap"])
    if stage == "scene":
        return bool(search.get("scene")) and scene_for(keyword, destination, scope) == search["scene"]
    if stage == "detail":
        target = search.get("target_source") or {}
        return bool(str(search.get("user_request") or "").strip() or (
            isinstance(target, dict) and search.get("target_source_id") and target.get("id") == search["target_source_id"]
            and str(target.get("url", "")).startswith("https://")))
    return stage == "discovery" and is_open_keyword(keyword, destination, scope)


def group_name(search):
    gap = search.get("route_gap")
    if route_gap_match(search.get("keyword"), gap):
        return route_gap_group(gap)
    return search.get("scene") or ("target" if search["stage"] == "detail" else search["scope"])


def active_searches(root, searches):
    """Keep superseded route-gap observations for audit, but use only current questions."""
    if not any("route_gap" in item for item in searches):
        return searches
    route = execution_log.read_json(root / "selected-route.json") or {}
    active = {city: route_gap_queries(route, city) for city in required_destinations(root)}
    return [item for item in searches if "route_gap" not in item or any(
        query["keyword"] == item["keyword"] and query["route_gap"] == item["route_gap"]
        for query in active.get(item["destination"], [])
    )]


def rank_candidates(searches, destination, scope, ids, sampled):
    """Interleave distinct questions and boards, retaining the order of fresh results."""
    allowed = set(ids) | sampled
    metadata, boards = {}, {}
    for search in reversed(searches):
        if not eligible(search, destination, search.get("scope")):
            continue
        for item in search.get("candidates", []):
            note = item["note_id"]
            metadata.setdefault(note, item)
            if search.get("scope") == scope and note in allowed:
                board = (group_name(search), search["keyword"], item.get("sort_by"))
                boards.setdefault(board, {}).setdefault(note, item)
    authors = {metadata[n].get("author") for n in sampled if n in metadata} - {None, ""}
    positions = {}
    for index, ((group, _, sort), board) in enumerate(boards.items()):
        def score(note):
            counts = board[note].get("interactions", {})
            key = {"most_liked": "likes", "most_collected": "collections", "most_commented": "comments"}.get(sort)
            if key:
                return interaction_count(counts.get(key))
            return interaction_count(counts.get("collections")) + 2 * interaction_count(counts.get("comments"))
        ordered = list(board) if sort == "latest" else sorted(board, key=score, reverse=True)
        read_count = len(sampled.intersection(board))
        priority = 0 if group in SUFFIXES else 2 if group in {"recent", "pitfalls", "local", "food_pitfalls"} else 1
        for offset, note in enumerate(n for n in ordered if n not in sampled):
            position = (read_count + offset, priority, index)
            positions[note] = min(positions.get(note, position), position)
    return sorted(ids, key=lambda n: (metadata.get(n, {}).get("note_type") == "video",
                                      metadata.get(n, {}).get("author") in authors, positions.get(n, (float("inf"),))))


def store_search(root: Path, payload: dict[str, Any], task_id: str | None = None) -> str | None:
    meta = payload.get("search_design")
    if not isinstance(meta, dict):
        return
    value = {"schema_version": "travel-xhs-search/v1", **meta,
             "keyword": payload["query"]["keyword"], "parameters": payload["query"],
             "checked_at": payload["checked_at"], "status": payload.get("search_status", "failed"),
             "observed_at_ns": payload.get("observed_at_ns", 0),
             "returned_count": payload.get("returned_count"), "selected_count": payload.get("count"),
             "candidate_note_ids": payload.get("candidate_note_ids", []),
             "candidates": candidate_metadata(payload.get("candidates", payload.get("results", [])), payload["query"].get("filters", {})),
             "selected_note_ids": [r["note_id"] for r in payload.get("results", []) if r.get("note_id")]}
    for key in ("filter_quality", "filter_evidence", "warnings"):
        if key in payload:
            value[key] = payload[key]
    if payload.get("failure_kind"):
        value["failure_kind"] = payload["failure_kind"]
    if payload.get("search_attempts"):
        value["search_attempts"] = payload["search_attempts"]
    if execution_log.unsafe_payload(value):
        raise ValueError("搜索记录含敏感字段，拒绝保存")
    value["id"] = "xhs-" + execution_log.fingerprint(value)[:24]
    task = execution_log.identifier(task_id or "main")
    path = root / "evidence" / task / "xhs-searches" / f"{value['id']}.json"
    if not path.exists():
        execution_log.write_json(path, value)
    return value["id"]


def _valid_detail_capture(item: Any) -> bool:
    if not isinstance(item, dict) or not item.get("note_id"):
        return False
    if item.get("capture_purpose") == "diagnostic":
        return False
    note_id = str(item["note_id"])
    parsed = urlparse(str(item.get("source_url") or ""))
    match = re.fullmatch(r"/(?:explore|discovery/item)/([a-zA-Z0-9_-]+)/?", parsed.path)
    if parsed.hostname not in {"www.xiaohongshu.com", "xiaohongshu.com"} or not match or match.group(1) != note_id:
        return False
    if not isinstance(item.get("collection"), dict) or item["collection"].get("mode") not in {"expanded", "sampled"}:
        return False
    analysis = item.get("analysis")
    fields = ("input_count", "top_level_count", "reply_count", "eligible_count", "filtered_count", "group_count")
    if not isinstance(analysis, dict) or any(type(analysis.get(key)) is not int or analysis[key] < 0 for key in fields):
        return False
    if (analysis["input_count"] != analysis["top_level_count"] + analysis["reply_count"]
            or analysis["input_count"] != analysis["eligible_count"] + analysis["filtered_count"]):
        return False
    try:
        execution_log.parse_stamp(item.get("checked_at", ""))
    except (ValueError, TypeError, AttributeError):
        return False
    return item.get("review_status") in {"pending", "reviewed"}


def _candidate_ids(searches: list[dict[str, Any]], destination: str, scope: str | None = None) -> dict[str, list[str]]:
    result = {key: [] for key in SUFFIXES}
    seen = {key: set() for key in SUFFIXES}
    opened = {item["scope"] for item in searches if item.get("destination") == destination
              and item.get("stage") == "discovery" and item.get("scope") in SUFFIXES
              and item.get("status") in {"success", "no_results"}
              and is_open_keyword(str(item.get("keyword") or ""), destination, item["scope"])}
    for item in reversed(searches):
        item_scope = item.get("scope")
        if item_scope not in opened:
            continue
        if (scope and item_scope != scope) or not eligible(item, destination, item_scope):
            continue
        for raw_id in item.get("candidate_note_ids") or []:
            if not isinstance(raw_id, str):
                continue
            note_id = raw_id.strip()
            if note_id and note_id not in seen[item_scope]:
                seen[item_scope].add(note_id)
                result[item_scope].append(note_id)
    return result


def _latest_discoveries(searches: list[dict[str, Any]], destination: str) -> dict[str, dict[str, Any]]:
    latest = {}
    for item in searches:
        scope = item.get("scope")
        if item.get("destination") == destination and item.get("stage") == "discovery" and scope in SUFFIXES:
            latest[scope] = item
    return latest


def _progress_for_destination(destination: str, searches: list[dict[str, Any]], captures: dict[str, dict[str, Any]],
                              profile: str = "deep", *, context=None) -> dict[str, Any]:
    if profile not in SAMPLE_TARGETS:
        raise ValueError("无效的 xhs_sample_profile")
    total, per_scope = SAMPLE_TARGETS[profile]
    candidates = _candidate_ids(searches, destination)
    sampled_by_scope = {
        scope: sorted(set(note_ids).intersection(captures))
        for scope, note_ids in candidates.items()
    }
    sampled_unique = set().union(*sampled_by_scope.values())
    latest = _latest_discoveries(searches, destination)
    groups, gap_groups = {}, {}
    for item in searches:
        if item.get("destination") == destination and item.get("status") == "no_results":
            group = group_name(item)
            groups.setdefault(group, set())
            if item.get("route_gap"):
                gap_groups.setdefault(group, {})
        if eligible(item, destination, item.get("scope")):
            group = group_name(item)
            groups.setdefault(group, set()).update(item.get("candidate_note_ids") or [])
            if gap := item.get("route_gap"):
                scores = gap_groups.setdefault(group, {})
                for card in item.get("candidates", []):
                    note = card["note_id"]
                    strength = gap_title_strength(card.get("title") or "", gap)
                    if strength:
                        scores[note] = max(scores.get(note, 0), strength)
    counts = {scope: len(sampled_by_scope[scope]) for scope in SUFFIXES}
    deficits = {scope: max(0, per_scope - counts[scope]) for scope in SUFFIXES}
    remaining = {scope: [note_id for note_id in candidates[scope] if note_id not in captures]
                 for scope in SUFFIXES}
    ranked = {scope: rank_candidates(searches, destination, scope, ids, sampled_unique)
              for scope, ids in remaining.items()}
    deferred = {}
    same_merchant_groups = {}
    if context is not None:
        metadata = {}
        for search in searches:
            if eligible(search, destination, search.get("scope")):
                metadata.update({item["note_id"]: item for item in search.get("candidates", [])})
        for scope, ids in ranked.items():
            relevant_samples = {n: captures[n] for n in sampled_by_scope[scope]}
            ranked[scope], deferred[scope] = prioritize(ids, metadata, relevant_samples, scope, context)
            if scope == "eat":
                same_merchant_groups = {name: notes for name, notes in group_merchants(metadata, relevant_samples).items()
                                        if len(notes) > 1}
        if gap_groups:
            priority = gap_priorities(gap_groups, set(sampled_by_scope["play"]))
            ranked["play"].sort(key=lambda note: (note in deferred["play"], -priority.get(note, 0)))
    return {
        "destination": destination,
        "target_total": total,
        "target_per_scope": per_scope,
        "sampled_total": len(sampled_unique),
        "sampled_by_scope": counts,
        "deficit_total": max(0, total - len(sampled_unique)),
        "deficit_by_scope": deficits,
        "group_coverage": {group: {"candidates": len(notes), "details": len(notes.intersection(sampled_unique))}
                           for group, notes in groups.items()},
        **({"route_gap_coverage": {group: {"title_matches": len(notes),
                                          "sampled_title_matches": len(sampled_unique.intersection(notes))}
                                   for group, notes in gap_groups.items()}} if gap_groups else {}),
        "candidate_count_by_scope": {scope: len(candidates[scope]) for scope in SUFFIXES},
        "remaining_candidate_count_by_scope": {scope: len(remaining[scope]) for scope in SUFFIXES},
        "remaining_candidate_ids_by_scope": ranked,
        **({"deferred_candidate_ids_by_scope": deferred, "same_merchant_groups": same_merchant_groups}
           if context is not None else {}),
        "latest_search_by_scope": {
            scope: {key: item[key] for key in ("status", "failure_kind", "checked_at", "id") if key in item}
            for scope, item in latest.items()
        },
        "complete": len(sampled_unique) >= total and all(value == 0 for value in deficits.values()),
    }


def restore_merchant_hints(root: Path, captures: dict[str, dict[str, Any]]) -> None:
    """Use only the exact preserved body when an older capture has no merchant hint."""
    unresolved = {note for note, item in captures.items()
                  if "selection_merchants" not in item and item.get("note_context_digest")}
    if not unresolved:
        return
    cache = root / "state/execution/cache"
    for path in cache.glob("*.json"):
        record = execution_log.read_json(path)
        payload = record.get("payload") if isinstance(record, dict) else None
        note = payload.get("note") if isinstance(payload, dict) else None
        if not isinstance(note, dict):
            continue
        note_id = note.get("note_id")
        if not isinstance(note_id, str) or note_id not in unresolved:
            continue
        capture = captures[note_id]
        if (payload.get("checked_at") != capture["checked_at"]
                or payload.get("capture_purpose", "research") != capture.get("capture_purpose", "research")
                or execution_log.fingerprint({"note": note, "image_reading": payload.get("image_reading")})
                != capture.get("note_context_digest")):
            continue
        keys = merchant_names(f'{note.get("title") or ""}\n{note.get("description") or ""}')
        captures[note_id] = {**capture, "selection_merchants": keys if len(keys) == 1 else []}
        unresolved.remove(note_id)
        if not unresolved:
            break


def sampling_progress(root: Path, destination: str | None = None) -> dict[str, Any]:
    destinations = required_destinations(root)
    strict = (execution_log.read_json(root / "manifest.json") or {}).get("xhs_detail_sampling_version") == 1
    if destination and destination not in destinations:
        route = execution_log.read_json(root / "selected-route.json")
        if strict or isinstance(route, dict) and route.get("cities"):
            raise ValueError("采样城市不在已确认路线 cities 中，不能替换逐城验收名单")
        destinations = [destination]
    searches = active_searches(root, records(root))
    captures: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "evidence").glob("*/xhs-comments/*.json")):
        item = execution_log.read_json(path)
        if not isinstance(item, dict) or item.get("schema_version") != "travel-xhs-comment-review/v1":
            raise ValueError(f"小红书详情观察无效：{path}")
        if execution_log.unsafe_payload(item):
            raise ValueError("小红书详情观察含敏感字段")
        if not _valid_detail_capture(item):
            continue
        note_id = str(item["note_id"])
        previous = captures.get(note_id)
        if previous is None or execution_log.parse_stamp(item["checked_at"]) > execution_log.parse_stamp(previous["checked_at"]):
            captures[note_id] = item
    restore_merchant_hints(root, captures)
    profile = (execution_log.read_json(root / "manifest.json") or {}).get("xhs_sample_profile", "deep")
    route = execution_log.read_json(root / "selected-route.json") or {}
    brief = execution_log.read_json(root / "brief.json") or {}
    all_progress = {
        city: _progress_for_destination(city, searches, captures, profile, context=route_context(route, brief, city))
        for city in destinations
    }
    active = destination or next((city for city, value in all_progress.items() if not value["complete"]), destinations[0])
    progress = all_progress[active]
    public = {city: {key: value for key, value in item.items()
                    if key not in {"remaining_candidate_ids_by_scope", "latest_search_by_scope", "deferred_candidate_ids_by_scope"}}
              for city, item in all_progress.items()}
    return {"status": "sampling_progress", **progress, "destination_complete": progress["complete"],
            "required_destinations": destinations, "by_destination": public,
            "complete": all(item["complete"] for item in all_progress.values())}


def audit_detail_sample(data: dict[str, Any], workspace: Path | None = None) -> list[str]:
    """Block final v1 itineraries until unique, detail-backed note targets are met."""
    planning = data.get("planning") or {}
    searches = planning.get("xhs_search_records") or []
    reviews = planning.get("xhs_comment_reviews") or []
    if not isinstance(searches, list) or any(not isinstance(item, dict) for item in searches):
        return ["小红书详情采样无法验收：xhs_search_records 必须是对象数组"]
    if not isinstance(reviews, list) or any(not isinstance(item, dict) for item in reviews):
        return ["小红书详情采样无法验收：xhs_comment_reviews 必须是对象数组"]
    selected_id = (data.get("workflow") or {}).get("selected_route_id")
    proposals = data.get("route_proposals") or []
    if not isinstance(proposals, list):
        return ["小红书逐城采样无法验收：route_proposals 必须是数组"]
    selected = [route for route in proposals if isinstance(route, dict) and selected_id and route.get("id") == selected_id]
    issues = []
    try:
        if len(selected) != 1:
            raise ValueError("缺少唯一匹配 selected_route_id 的已确认路线")
        destinations = route_cities(selected[0])
    except ValueError as error:
        return [f"小红书逐城采样无法验收：{error}"]
    if workspace is not None:
        try:
            current = execution_log.read_json(workspace / "selected-route.json")
            if not isinstance(current, dict) or current.get("id") != selected_id:
                raise ValueError("当前工作区已确认路线与行程路线 ID 不一致")
            actual = route_cities(current)
        except ValueError as error:
            return [f"小红书逐城采样无法验收：{error}"]
        if actual != destinations:
            issues.append("已确认路线城市名单已变更或未完整装配，请重新装配；当前应研究：" + "、".join(actual))
        destinations = actual
    captures = {str(item.get("note_id")): item for item in reviews if _valid_detail_capture(item)}
    settings = execution_log.read_json(workspace / "manifest.json") if workspace else planning
    profile = settings.get("xhs_sample_profile", "deep")
    if profile not in SAMPLE_TARGETS or planning.get("xhs_sample_profile", "deep") != profile:
        return ["小红书采样档位无效或与工作区不一致，请重新装配"]
    total, per_scope = SAMPLE_TARGETS[profile]
    for destination in destinations:
        progress = _progress_for_destination(destination, searches, captures, profile)
        if progress["complete"]:
            continue
        eat, play = progress["sampled_by_scope"]["eat"], progress["sampled_by_scope"]["play"]
        issues.append(
            f"{destination} 小红书详情采样未达标：已实际读取 {progress['sampled_total']}/{total} 篇独立笔记，"
            f"吃 {eat}/{per_scope}、玩 {play}/{per_scope}；"
            f"总量还差 {progress['deficit_total']} 篇，吃/玩分别还差 "
            f"{progress['deficit_by_scope']['eat']}/{progress['deficit_by_scope']['play']} 篇"
        )
    return issues


def observation_state(root: Path, *, now: datetime | None = None) -> dict[str, Any]:
    """Summarize the latest evidence, without presenting history as a live probe."""
    now = now or datetime.now(timezone.utc)
    destination = (execution_log.read_json(root / "brief.json") or {}).get("destination")
    route_issue = None
    try:
        destinations = required_destinations(root)
    except ValueError as error:
        destinations = []
        route_issue = str(error)
    search_records = records(root)
    latest = {}
    for item in search_records:
        if item.get("destination") in destinations and item.get("stage") == "discovery":
            latest[(item["destination"], item.get("scope"))] = item
    captures = {}
    for path in sorted((root / "evidence").glob("*/xhs-comments/*.json")):
        item = execution_log.read_json(path)
        if (not isinstance(item, dict) or item.get("schema_version") != "travel-xhs-comment-review/v1"
                or not item.get("note_id") or not isinstance(item.get("analysis"), dict)
                or not isinstance(item.get("collection"), dict) or execution_log.unsafe_payload(item)):
            raise ValueError("小红书详情观察无效或含敏感字段")
        if item.get("capture_purpose") == "diagnostic":
            continue
        previous = captures.get(item.get("note_id"))
        if previous is None or execution_log.parse_stamp(item["checked_at"]) > execution_log.parse_stamp(previous["checked_at"]):
            captures[item["note_id"]] = item
    manifest = execution_log.read_json(root / "manifest.json") or {}
    sampling_enabled = manifest.get("xhs_detail_sampling_version") == 1
    mode = research_mode(workspace=root)
    progress = None
    if sampling_enabled:
        progress = (sampling_progress(root) if not route_issue else
                    {"complete": False, "route_required": True, "required_destinations": [], "reason": route_issue})
    topics = []
    for city, scope in ((city, scope) for city in destinations for scope in SUFFIXES):
        item = latest.get((city, scope))
        value = {"destination": city, "scope": scope, "keyword": discovery_keyword(city, scope),
                 "latest_search": None, "can_reuse_search_result": False, "detail_observations": []}
        if item is None:
            value["next_action"] = "run_discovery"
        else:
            age = (now - execution_log.parse_stamp(item["checked_at"])).total_seconds()
            recent = 0 <= age <= 600
            value["latest_search"] = {key: item[key] for key in
                ("id", "checked_at", "status", "keyword", "returned_count", "failure_kind", "filter_quality", "warnings") if key in item}
            value["latest_search"]["age_seconds"] = round(age)
            value["can_reuse_search_result"] = recent and item["status"] == "success"
            value["detail_observations"] = [{"note_id": note_id, "checked_at": captures[note_id]["checked_at"],
                "analysis": captures[note_id]["analysis"], "collection": captures[note_id]["collection"]}
                for note_id in item.get("candidate_note_ids", []) if note_id in captures]
            if item["status"] == "success":
                city_progress = (progress or {}).get("by_destination", {}).get(city)
                if city_progress and not city_progress["complete"]:
                    value["next_action"] = "run_xhs_sample" if mode == "required" else "review_source_usage"
                else:
                    value["next_action"] = "review_detail_evidence" if value["detail_observations"] else "read_details_and_comments"
            elif item["status"] == "no_results":
                value["next_action"] = "review_empty_result" if recent else "refresh_discovery"
            elif item.get("failure_kind") in {"login_required", "verification_required", "quota_exceeded",
                                               "access_restricted", "restriction_unknown"}:
                value["next_action"] = "check_login_or_platform_restriction"
            else:
                value["next_action"] = "inspect_current_failure" if recent else "refresh_discovery"
        topics.append(value)
    return {"status": "observations_only", "generated_at": now.isoformat(), "live_service_checked": False,
            "destination": destination, "topics": topics,
            "required_destinations": destinations,
            "xhs_research_mode": mode,
            "detail_sampling": progress,
            "notice": "数量进度不等于最终交付门槛：optional 模式未引用小红书时无需采样配额，正式引用或 required 模式才验收配额。历史失败不能证明当前服务不可用；搜索列表、正文与评论分别验收。未调用详情不能说评论读取失败。"}


def filter_evidence_matches(item):
    if "filter_quality" not in item and "filter_evidence" not in item:
        return True  # Legacy observations do not prove a filter change.
    evidence = item.get("filter_evidence")
    if not isinstance(evidence, dict):
        return False
    requested = evidence.get("requested_filters")
    submitted = evidence.get("submitted_filters")
    applied = evidence.get("applied_filters")
    quality = item.get("filter_quality")
    if not isinstance(requested, dict) or not isinstance(submitted, dict):
        return False
    defaults = {"sort_by": "relevance", "note_type": "all", "publish_time": "all",
                "location": "all", "search_scope": "all"}
    if set(requested) != set(defaults):
        return False
    parameters = item.get("parameters")
    if not isinstance(parameters, dict) or parameters.get("filters") != (applied or defaults):
        return False
    confirmation = evidence.get("filter_confirmation")
    if quality == "degraded":
        return confirmation == "not_requested" and requested != defaults and submitted == applied == defaults
    if submitted != requested or confirmation != quality:
        return False
    if quality == "unconfirmed":
        return applied is None and requested != defaults
    return applied == submitted and quality == ("not_requested" if requested == defaults else "confirmed")


def audit_searches(data: dict[str, Any], workspace: Path | None = None) -> tuple[list[str], list[str]]:
    planning = data.get("planning") or {}
    manifest = (execution_log.read_json(workspace / "manifest.json") or {}) if workspace is not None else {}
    mode_declared = "xhs_research_mode" in planning or "xhs_research_mode" in manifest
    sampling_enabled = (planning.get("xhs_detail_sampling_version") == 1
                        or manifest.get("xhs_detail_sampling_version") == 1 or mode_declared)
    if planning.get("xhs_search_design_version") != 1 and not sampling_enabled:
        return [], []
    items = planning.get("xhs_search_records") or []
    issues = []
    try:
        mode = research_mode(data, workspace)
        if "xhs_research_mode" in planning:
            research_mode(data)
    except ValueError as error:
        return [str(error)], []
    if "xhs_research_mode" in manifest and planning.get("xhs_research_mode") != mode:
        issues.append("行程小红书研究模式与工作区模式不一致或缺失，请重新装配与渲染")
    if sampling_enabled and planning.get("xhs_search_design_version") != 1:
        issues.append("逐城采样必须保留 xhs_search_design_version=1 与实际搜索记录，请重新装配")
    if manifest.get("xhs_detail_sampling_version") == 1 and planning.get("xhs_detail_sampling_version") != 1:
        issues.append("新工作区不能删除逐城采样版本以跳过验收，请重新装配")
    elif mode_declared and planning.get("xhs_detail_sampling_version") != 1:
        issues.append("声明小红书研究模式时须保留 xhs_detail_sampling_version=1 契约，请重新装配")
    if not isinstance(items, list) or any(not isinstance(r, dict) for r in items):
        return ["xhs_search_records 必须是对象数组"], []
    research_queries = (planning.get("research_contract") or {}).get("queries") or []
    used_xhs = any("xiaohongshu.com/explore/" in str(s.get("url")) for s in data.get("sources") or [] if isinstance(s, dict))
    if (used_xhs or any(q.get("provider") == "xiaohongshu" and "search" in str(q.get("tool")) for q in research_queries)) and not items:
        issues.append("小红书旅行搜索缺少自动保存的查询记录，不能只记录已采用原帖")
    for query in research_queries:
        if query.get("provider") == "xiaohongshu" and "search" in str(query.get("tool")):
            keyword = (query.get("parameters") or {}).get("keyword")
            if not any(item.get("keyword") == keyword for item in items):
                issues.append("研究契约的小红书关键词缺少对应实际搜索记录")
    seen_open = set()
    attempted_open = set()
    source_ids = {s.get("id") for s in data.get("sources") or [] if isinstance(s, dict)}
    catalog = source_catalog(workspace) if workspace is not None else None
    for item in items:
        destination, scope, keyword = item.get("destination"), item.get("scope"), item.get("keyword")
        if scope not in SUFFIXES or not isinstance(destination, str) or not isinstance(keyword, str):
            issues.append("小红书搜索记录缺少目的地、主题或关键词")
            continue
        user_request = isinstance(item.get("user_request"), str) and bool(item["user_request"].strip())
        if DURATION.search(keyword) and not user_request:
            issues.append("小红书关键词包含旅行天数，缺少用户明确要求")
        if "route_gap" in item:
            if (item.get("stage") != "detail" or scope != "play" or (destination, scope) not in attempted_open
                    or not route_gap_match(keyword, item["route_gap"])
                    or item.get("target_source_id") or user_request):
                issues.append("小红书路线补搜缺少前置开放搜索或路线缺口与关键词不匹配")
        elif item.get("stage") == "discovery":
            if not is_open_keyword(keyword, destination, scope):
                issues.append("小红书发现关键词预设了具体对象，必须先发现吃什么、玩什么")
            elif item.get("status") in {"success", "no_results"}:
                attempted_open.add((destination, scope))
                if item["status"] == "success":
                    seen_open.add((destination, scope))
        elif item.get("stage") == "scene":
            if not item.get("scene") or scene_for(keyword, destination, scope) != item["scene"]:
                issues.append("小红书场景词与目的地或主题不符")
        elif item.get("stage") == "detail":
            target_id = item.get("target_source_id")
            target = item.get("target_source")
            registered = isinstance(target_id, str) and (target_id in source_ids or catalog is not None and target_id in catalog)
            if isinstance(target, dict):
                parsed = urlparse(str(target.get("url") or ""))
                bound = target.get("id") == target_id and parsed.scheme == "https" and bool(parsed.hostname)
                if catalog is not None:
                    bound = bound and target_id in catalog and catalog[target_id].get("url") == target.get("url")
                registered = registered or bound
                if not bound:
                    issues.append("具体对象查询的发现来源快照与实际来源不一致")
            if not user_request and ((destination, scope) not in seen_open or not registered):
                issues.append("小红书具体对象查询缺少前置开放发现或发现来源")
        else:
            issues.append("小红书搜索阶段无效")
        if item.get("status") in {"success", "no_results"}:
            if not filter_evidence_matches(item):
                issues.append("小红书筛选状态与生效证据不符")
            returned, selected = item.get("returned_count"), item.get("selected_count")
            ids = item.get("candidate_note_ids")
            if (type(returned) is not int or type(selected) is not int or not isinstance(ids, list)
                or returned != len(ids) or selected < 0 or selected > returned):
                issues.append("小红书搜索返回数量或候选列表记录不完整")
    if (data.get("workflow") or {}).get("phase") == "final":
        if sampling_enabled and quota_required(data, workspace):
            issues.extend(audit_detail_sample(data, workspace))
        elif sampling_enabled:
            research = planning.get("research_contract") or {}
            unavailable = (research.get("capabilities") or {}).get("xiaohongshu") == "unavailable"
            failed = any(item.get("status") in {"failed", "no_results"} for item in items)
            failed = failed or any(xhs_attribution(query) and query.get("status") in {"failed", "no_results"}
                                   for query in research.get("queries") or [] if isinstance(query, dict))
            unavailable = unavailable or any(review.get("review_status") == "unavailable"
                                             for review in planning.get("xhs_comment_reviews") or [] if isinstance(review, dict))
            if unavailable or failed:
                reason = research.get("xiaohongshu_fallback_reason")
                if not isinstance(reason, str) or not reason.strip():
                    issues.append("小红书不可用或查询失败后未采用，须记录具体降级原因 xiaohongshu_fallback_reason")
                return issues, ["小红书为可选来源，本次未引用；保留降级原因，其他来源仍须通过研究验收"]
        return issues, []
    return [], issues
