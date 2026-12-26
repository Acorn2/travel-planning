"""Plan a bounded travel search, checkpoint observations and rank them offline."""
from __future__ import annotations

import argparse

import execution_log as log
import xhs_search_contract as contract
from source_adapters import AdapterError
from .query_cache import command_parameters, run_query, source_context
from .source_common import SourceError
from .xhs_availability import recovery
from .xhs_core import xhs_content as core
from .xhs_scenes import SCENES, route_gap_queries, scene_for, suggested_scenes
from .travel_needs import excludes_driving

SORTS = ("relevance", "latest", "most_liked", "most_commented", "most_collected")


def resume_signature_matches(previous, plan, context):
    if not isinstance(previous, dict):
        return False
    if previous.get("signature") == log.fingerprint([plan, context]):
        return True
    # Adding named service areas can extend a batch without repeating its unchanged prefix.
    queries = plan["queries"]
    for length in range(len(queries) - 1, 0, -1):
        if "service_area" not in queries[length].get("route_gap", {}):
            break
        prefix = {**plan, "queries": queries[:length], "planned_count": length}
        if previous.get("signature") == log.fingerprint([prefix, context]):
            return True
    return False


def plan(args, root):
    city = args.destination
    if city not in contract.required_destinations(root):
        raise SourceError("批量搜索城市须属于已确认路线")
    brief = log.read_json(root / "brief.json") or {}
    suggestions = suggested_scenes(brief)
    if args.query_file:
        if args.scene:
            raise SourceError("自定义查询清单与 --scene 不能同时使用")
        queries = log.read_json(args.query_file)
        if not isinstance(queries, list) or not queries:
            raise SourceError("查询清单须为非空 JSON 数组")
        deferred = []
    else:
        deep = log.read_json(root / "manifest.json").get("xhs_sample_profile") == "deep"
        options = list(dict.fromkeys(args.scene or suggestions))
        extra = ["recent", "pitfalls"] + (["local", "food_pitfalls"] if deep else [])
        deferred = [] if args.scene else options[2:]
        scenes = list(dict.fromkeys((options if args.scene else options[:2]) + extra))
        queries = [{"topic": topic, "keyword": contract.discovery_keyword(city, topic), "sort_by": sort}
                   for topic, sort in (("eat", "most_collected"), ("play", "relevance"))]
        for scene in scenes:
            topic, suffix, sort, _ = SCENES[scene]
            queries.append({"topic": topic, "keyword": city + suffix, "sort_by": sort})

    planned = []
    for row in queries:
        if not isinstance(row, dict) or set(row) - {"keyword", "topic", "sort_by"}:
            raise SourceError("每项仅允许 keyword、topic 和 sort_by")
        topic, keyword = row.get("topic"), row.get("keyword")
        if not isinstance(topic, str) or topic not in contract.SUFFIXES or not isinstance(keyword, str):
            raise SourceError("每项须指定 eat/play 与有效关键词")
        sorts = row.get("sort_by", "relevance")
        sorts = sorts if isinstance(sorts, list) else [sorts]
        if not sorts or any(order not in SORTS for order in sorts):
            raise SourceError("排序方式无效")
        for order in sorts:
            query = {"keyword": keyword, "topic": topic, "sort_by": order,
                     "search_stage": "scene" if scene_for(keyword, city, topic) else "discovery"}
            if query not in planned:
                planned.append(query)
    if not args.query_file:
        gap_queries = [] if excludes_driving(brief) else route_gap_queries(log.read_json(root / "selected-route.json") or {}, city)
        if not args.scene and gap_queries:
            # Keep open discovery first and make space for the route questions within the existing cap.
            omitted = planned[12 - len(gap_queries):]
            deferred.extend(scene_for(q["keyword"], city, q["topic"]) for q in omitted)
            planned = planned[:12 - len(gap_queries)]
        planned.extend(gap_queries)
    if len(planned) > 12:
        raise SourceError("每批最多 12 组查询，请缩小范围")
    return planned, deferred


def search_args(args, query):
    return argparse.Namespace(**query, command="xhs-search", workspace=args.workspace, task_id=args.task_id,
        phase=args.phase, destination=args.destination, filter_mode=args.filter_mode, timeout=args.timeout,
        refresh=args.refresh, note_type=args.note_type, publish_time=args.publish_time, location="all",
        search_scope="all", limit=20, target_source_id=None, user_request=None)


def pool(searches, city, topic=None):
    by_id = {}
    for record in searches:
        scope = record["scope"]
        if (topic and topic != scope) or not contract.eligible(record, city, scope):
            continue
        metadata = {row["note_id"]: row for row in record.get("candidates", [])}
        for note_id in record["candidate_note_ids"]:
            row = by_id.setdefault(note_id, {"note_id": note_id, "keywords": [], "matches": []})
            if note_id in metadata:
                row.update(metadata[note_id])
            if record["keyword"] not in row["keywords"]:
                row["keywords"].append(record["keyword"])
            row["matches"].append({"search_id": record["id"], "group": contract.group_name(record),
                                   "scope": scope, "filter_quality": record.get("filter_quality", "unknown"),
                                   "sort_by": (record["parameters"].get("filters") or {}).get("sort_by")})
    return list(by_id.values())


def rank(args):
    root = log.workspace_root(args.workspace)
    if args.destination not in contract.required_destinations(root):
        raise SourceError("重排城市须属于已确认路线")
    searches = contract.active_searches(root, contract.records(root))
    rows = pool(searches, args.destination, args.topic)
    normalized = []
    for index, row in enumerate(rows):
        counts = row.get("interactions", {})
        normalized.append({**row, "title": row.get("title") or "", "author": row.get("author") or "",
                           "relevance_order": index, "interactions": core.metrics(
                               {**counts, "collects": counts.get("collections")})})
    ordered = core.rank_candidates(normalized, args.rank, include_any=args.include_any, exclude_any=args.exclude_any,
                                   min_comments=args.min_comments, min_likes=args.min_likes,
                                   threshold_mode=args.threshold_mode)
    return {"status": "ranked", "destination": args.destination, "candidate_count": len(rows),
            "matched_count": len(ordered), "candidates": [rows[item["relevance_order"]] for item in ordered[:args.limit]],
            "live_service_checked": False}


def batch(args, search):
    root = log.workspace_root(args.workspace)
    queries, deferred = plan(args, root)
    calls = [search_args(args, row) for row in queries]
    for call in calls:
        contract.validate_search(call)  # Validate the whole plan before the first request.
    result = {"destination": args.destination, "queries": queries, "planned_count": len(calls),
              "deferred_scenes": deferred, "filter_mode": args.filter_mode,
              "publish_time": args.publish_time, "note_type": args.note_type}
    if args.preview:
        return {**result, "status": "preview"}
    context = source_context("xiaohongshu")
    path = root / "state/xhs-batches" / (log.fingerprint([args.destination, args.task_id]) + ".json")
    signature = log.fingerprint([result, context])
    with log.query_lock(path.with_suffix(".lock")):
        previous = log.read_json(path)
        observations = {r["id"]: r for r in contract.records(root)}
        completed = []
        if args.resume:
            if not resume_signature_matches(previous, result, context):
                raise SourceError("未找到匹配的搜索断点，城市、任务、查询或运行环境已变化")
            completed = previous.get("completed")
            if (not isinstance(completed, list) or len(completed) > len(calls)
                    or not all(isinstance(key, str) for key in completed)):
                raise SourceError("搜索断点无效")
            for call, key in zip(calls, completed):
                old = observations.get(key)
                expected = {field: getattr(call, field) for field in (
                    "sort_by", "note_type", "publish_time", "location", "search_scope")}
                if (not old or not contract.filter_evidence_matches(old) or old.get("status") not in {"success", "no_results"}
                        or old.get("keyword") != call.keyword or old.get("destination") != args.destination
                        or old.get("scope") != call.topic or old.get("stage") != call.search_stage
                        or old.get("route_gap") != getattr(call, "route_gap", None)
                        or old.get("filter_evidence", {}).get("requested_filters") != expected
                        or args.filter_mode == "strict" and old.get("filter_quality") not in {"confirmed", "not_requested"}):
                    raise SourceError("断点引用的搜索观察缺失或不匹配")
        elif path.exists() and not args.refresh:
            raise SourceError("此城市已有批次，使用 --resume 续跑，或 --refresh 重新查询")
        resumed = len(completed)
        state = {"signature": signature, "completed": completed}
        log.write_json(path, state)
        failure = advice = None
        live_queries = 0
        for call in calls[resumed:]:
            try:
                run_query(call, "xhs-search", command_parameters(call), lambda: search(call),
                          "xiaohongshu", prove_health=True)
            except (AdapterError, SourceError) as error:
                failure = getattr(error, "failure_kind", None) or "query_failed"
                advice = getattr(error, "recovery", None) or recovery(failure)
                break
            if call._execution.get("mode") == "fresh":
                live_queries += 1
            completed.append(call._execution["search_id"])
            log.write_json(path, state)
        observations = {r["id"]: r for r in contract.records(root)}
        records = [observations[key] for key in completed]
    candidates = pool(records, args.destination)
    if failure:
        next_action = advice["next_action"]
    else:
        next_action = "xhs-rank" if candidates else "review_empty_result"
    qualities = [r.get("filter_quality") for r in records]
    quality = next((q for q in ("degraded", "unconfirmed") if q in qualities),
                   "not_checked" if failure else "confirmed" if "confirmed" in qualities else "not_requested")
    return {**result, "filter_quality": quality, "status": "incomplete" if failure else "complete", "failure_kind": failure,
            "search_availability": ("blocked" if failure and advice["paused"] else "unconfirmed" if failure
                                    else "available" if live_queries else "cached"),
            "recovery": advice, "fresh_successful_queries": live_queries,
            "completed_count": len(completed), "resumed_count": resumed, "pending_count": len(calls) - len(completed),
            "observations": [{key: item[key] for key in ("id", "status", "filter_quality", "returned_count", "warnings", "route_gap")
                              if key in item} for item in records],
            "candidate_count": len(candidates), "candidates": candidates,
            "next_action": next_action}
