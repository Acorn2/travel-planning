"""Validate itinerary structure, evidence and entity bindings."""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import research_evidence
import xhs_comment_contract

from .render_common import DUPLICATE_MEAL_SUMMARY_FIELDS, WEATHER_ICONS, provider_display_name
from .destination_guide import guide_links
from .travel_needs import check_personalization


def validate_action_links(value: Any, path: str = "data") -> None:
    """Reject unsafe links anywhere in the structured plan, not only in events."""
    if isinstance(value, dict):
        actions = value.get("action_links")
        if actions is not None:
            if not isinstance(actions, list):
                raise ValueError(f"{path}.action_links 必须是数组")
            for index, action in enumerate(actions):
                if not isinstance(action, dict) or not str(action.get("url") or "").startswith("https://"):
                    raise ValueError(f"{path}.action_links[{index}] 必须使用 HTTPS")
        for key, child in value.items():
            validate_action_links(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            validate_action_links(child, f"{path}[{index}]")


def parse_coordinates(value: Any, path: str) -> tuple[float, float]:
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", str(value or ""))
    if not match:
        raise ValueError(f"{path} 必须是 lng,lat 数值坐标")
    lng, lat = float(match.group(1)), float(match.group(2))
    if not math.isfinite(lng) or not math.isfinite(lat) or not -180 <= lng <= 180 or not -90 <= lat <= 90:
        raise ValueError(f"{path} 超出合法经纬度范围")
    return lng, lat


def normalized_place_text(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(value or "").casefold())


def point_distance_meters(first: tuple[float, float], second: tuple[float, float]) -> float:
    mean_lat = math.radians((first[1] + second[1]) / 2)
    dx = (first[0] - second[0]) * 111_320 * math.cos(mean_lat)
    dy = (first[1] - second[1]) * 110_540
    return math.hypot(dx, dy)


def iso_date(value: Any, path: str) -> datetime:
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError as error:
        raise ValueError(f"{path} 必须是 ISO 日期或时间") from error


def validate_inventory_research(data: dict[str, Any]) -> None:
    """Validate that normalized provider snapshots are bound to concrete trip candidates."""
    planning = data.get("planning") or {}
    snapshots = planning.get("source_snapshots") or []
    if not snapshots:
        return
    snapshot_map: dict[str, dict[str, Any]] = {}
    for snapshot in snapshots:
        snapshot_id = str(snapshot.get("snapshot_id") or "")
        if not snapshot_id or snapshot_id in snapshot_map:
            raise ValueError("酒旅 source_snapshots 的 snapshot_id 缺失或重复")
        if snapshot.get("schema_version") != "travel-source-snapshot/v1":
            raise ValueError(f"酒旅快照“{snapshot_id}”的 schema_version 无效")
        if snapshot.get("status") not in {"platform_reported", "no_results"}:
            raise ValueError(f"酒旅快照“{snapshot_id}”的 status 无效")
        freshness = snapshot.get("freshness") or {}
        if not freshness.get("checked_at") or not freshness.get("expires_at"):
            raise ValueError(f"酒旅快照“{snapshot_id}”缺少 checked_at 或 expires_at")
        checked = iso_date(freshness["checked_at"], f"酒旅快照“{snapshot_id}”.checked_at")
        expires = iso_date(freshness["expires_at"], f"酒旅快照“{snapshot_id}”.expires_at")
        if expires <= checked:
            raise ValueError(f"酒旅快照“{snapshot_id}”的 expires_at 必须晚于 checked_at")
        items = snapshot.get("items") or []
        if snapshot.get("count") != len(items):
            raise ValueError(f"酒旅快照“{snapshot_id}”的 count 与 items 不一致")
        offer_ids = [str(item.get("offer_id") or "") for item in items]
        if any(not offer_id for offer_id in offer_ids) or len(offer_ids) != len(set(offer_ids)):
            raise ValueError(f"酒旅快照“{snapshot_id}”的 offer_id 缺失或重复")
        snapshot_map[snapshot_id] = snapshot

    for group_name, candidates in (
        ("transport_edges", planning.get("transport_edges") or []),
        ("intercity_options", planning.get("intercity_options") or []),
        ("lodging_options", planning.get("lodging_options") or []),
    ):
        for candidate in candidates:
            for ref in candidate.get("inventory_refs") or []:
                if any(not ref.get(field) for field in ("snapshot_id", "offer_id", "role")):
                    raise ValueError(f"{group_name} 候选“{candidate.get('id') or '未命名'}”的 inventory_ref 不完整")
                snapshot = snapshot_map.get(str(ref["snapshot_id"]))
                if not snapshot:
                    raise ValueError(f"{group_name} 候选“{candidate.get('id') or '未命名'}”引用了不存在的酒旅快照")
                offer_ids = {str(item.get("offer_id")) for item in snapshot.get("items") or []}
                if str(ref["offer_id"]) not in offer_ids:
                    raise ValueError(f"{group_name} 候选“{candidate.get('id') or '未命名'}”的 offer_id 不属于引用快照")
                if ref.get("role") not in {"candidate_quote", "operational_check", "station_lookup"}:
                    raise ValueError(f"{group_name} 候选“{candidate.get('id') or '未命名'}”的 inventory_ref.role 无效")
                if ref.get("role") == "candidate_quote" and snapshot.get("snapshot_kind") != "quote":
                    raise ValueError(f"{group_name} 候选“{candidate.get('id') or '未命名'}”的报价引用不是 quote 快照")
                if group_name == "lodging_options" and snapshot.get("product_type") != "hotel":
                    raise ValueError("住宿候选只能引用 hotel 快照")
                if group_name in {"transport_edges", "intercity_options"} and snapshot.get("product_type") == "hotel":
                    raise ValueError("城际交通候选不能引用 hotel 快照")


def validate_restaurant_research_integrity(data: dict[str, Any]) -> None:
    """Cross-check identity, evidence, route baselines and source closure once for every meal."""
    planning = data.get("planning") or {}
    if planning.get("restaurant_research_version") == 4:
        registry = {item["id"]: item for item in data.get("sources") or []}
        dates = {event.get("meal_id"): day.get("date") for day in data.get("days") or [] for event in day.get("events") or [] if event.get("meal_id")}
        for day in data.get("days") or []:
            for event in day.get("events") or []:
                for point in (event.get("execution") or {}).get("checkpoints") or []:
                    if point.get("meal_id"):
                        dates[point["meal_id"]] = day.get("date")
        for meal in planning.get("meal_options") or []:
            if meal.get("id") in dates:
                research_evidence.validate_meal(meal, dates[meal["id"]], planning, registry)
        return
    if planning.get("restaurant_research_version") != 3:
        return
    restaurants = {str(item.get("id") or ""): item for item in planning.get("restaurants") or []}
    snapshots = {str(item.get("snapshot_id") or ""): item for item in planning.get("restaurant_snapshots") or []}
    evaluations = {str(item.get("id") or ""): item for item in planning.get("meal_route_evaluations") or []}
    baselines = {str(item.get("id") or ""): item for item in planning.get("meal_baseline_routes") or []}
    source_registry = {str(item.get("id") or ""): item for item in data.get("sources") or [] if item.get("id")}
    sources = set(source_registry)
    if not source_registry:
        raise ValueError("餐厅研究必须提供顶层 sources 来源注册表")

    referenced_sources: set[str] = set()
    def collect_sources(value: Any) -> None:
        if isinstance(value, dict):
            if "source_ids" in value:
                if not isinstance(value["source_ids"], list):
                    raise ValueError("餐厅研究中的 source_ids 必须是数组")
                referenced_sources.update(str(item) for item in value["source_ids"] if item)
            for child in value.values():
                collect_sources(child)
        elif isinstance(value, list):
            for child in value:
                collect_sources(child)

    research_objects = [
        planning.get("restaurants") or [], planning.get("restaurant_snapshots") or [],
        planning.get("meal_baseline_routes") or [], planning.get("meal_route_evaluations") or [],
        planning.get("meal_options") or [],
    ]
    collect_sources(research_objects)
    missing_sources = sorted(referenced_sources - sources)
    if missing_sources:
        raise ValueError(f"餐厅研究引用了不存在的 source_ids：{', '.join(missing_sources)}")

    restaurant_points: dict[str, tuple[float, float]] = {}
    for restaurant_id, restaurant in restaurants.items():
        location = restaurant.get("location") or {}
        if location.get("coordinate_system") not in {"GCJ-02", "WGS84"}:
            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须声明 GCJ-02 或 WGS84 坐标系")
        point = parse_coordinates(location.get("coordinates"), f"餐厅“{restaurant.get('name') or restaurant_id}”坐标")
        address = str(location.get("physical_address") or "").strip()
        poi_id = str(location.get("poi_id") or "").strip()
        placeholders = ("附近", "周边", "待定", "待确认", "unknown", "tbd", "景区内")
        if len(normalized_place_text(address)) < 6 or any(token in address.casefold() for token in placeholders):
            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须提供可定位的完整门牌地址")
        if normalized_place_text(poi_id) in {"", "unknown", "tbd", "none", "待定", "待确认"}:
            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须提供真实平台 POI ID")
        poi_provider = str(location.get("poi_provider") or "").casefold()
        poi_source_id = str(location.get("poi_source_id") or "")
        poi_source = source_registry.get(poi_source_id) or {}
        provider_ids = [str(item) for item in poi_source.get("provider_poi_ids") or []]
        if not poi_provider or not location.get("poi_verified_at") or poi_source_id not in (restaurant.get("source_ids") or []):
            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 POI 缺少 provider、核验时间或证据来源绑定")
        if poi_source.get("kind") not in {"map", "restaurant_platform"} or str(poi_source.get("provider") or "").casefold() != poi_provider or poi_id not in provider_ids:
            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 POI 与地图来源证据不一致")
        restaurant_points[restaurant_id] = point

    for meal in planning.get("meal_options") or []:
        meal_id = str(meal.get("id") or "")
        candidate_ids = [str(item) for item in meal.get("candidate_ids") or []]
        for anchor_name in ("previous_anchor", "next_anchor"):
            anchor = meal.get(anchor_name) or {}
            if not all(anchor.get(field) for field in ("name", "physical_address", "coordinates")):
                raise ValueError(f"餐饮“{meal_id}”的 {anchor_name} 必须提供名称、具体地址和坐标")
        max_detour = (meal.get("constraints") or {}).get("max_detour_minutes")
        if not isinstance(max_detour, (int, float)) or isinstance(max_detour, bool) or max_detour < 0:
            raise ValueError(f"餐饮“{meal_id}”必须提供非负数值 max_detour_minutes")
        baseline_id = str(meal.get("baseline_route_id") or "")
        baseline = baselines.get(baseline_id)
        if not baseline or baseline.get("meal_id") != meal_id:
            raise ValueError(f"餐饮“{meal_id}”必须引用本餐唯一的 baseline route")
        meal_baselines = [item for item in baselines.values() if item.get("meal_id") == meal_id]
        if len(meal_baselines) != 1:
            raise ValueError(f"餐饮“{meal_id}”必须且只能有一条统一 baseline route")
        for anchor_field, baseline_field in (("previous_anchor", "from_anchor"), ("next_anchor", "to_anchor")):
            anchor = meal.get(anchor_field) or {}
            endpoint = baseline.get(baseline_field) or {}
            if (
                any(not endpoint.get(field) for field in ("name", "physical_address", "coordinates"))
                or any(endpoint.get(field) != anchor.get(field) for field in ("name", "physical_address"))
                or parse_coordinates(endpoint.get("coordinates"), f"{baseline_id}.{baseline_field}") != parse_coordinates(anchor.get("coordinates"), f"{meal_id}.{anchor_field}")
            ):
                raise ValueError(f"餐饮“{meal_id}”的 baseline route 锚点与餐窗不一致")
        baseline_required = {"mode", "routing_policy", "departure_at", "distance_meters", "duration_minutes", "door_to_door_minutes", "map_url", "checked_at", "source_ids"}
        if any(baseline.get(field) in (None, "", []) for field in baseline_required) or not str(baseline.get("map_url") or "").startswith("https://"):
            raise ValueError(f"餐饮“{meal_id}”的 baseline route 缺少同口径路线证据")

        seen_pois: set[str] = set()
        seen_addresses: set[str] = set()
        seen_name_points: list[tuple[str, tuple[float, float]]] = []
        bindings = {str(item.get("restaurant_id") or ""): item for item in meal.get("candidates") or []}
        for restaurant_id in candidate_ids:
            restaurant = restaurants.get(restaurant_id) or {}
            location = restaurant.get("location") or {}
            poi_key = normalized_place_text(location.get("poi_id"))
            address_key = normalized_place_text(location.get("physical_address"))
            name_key = normalized_place_text(restaurant.get("name"))
            point = restaurant_points.get(restaurant_id)
            if poi_key in seen_pois or address_key in seen_addresses or any(name_key == old_name and point and point_distance_meters(point, old_point) <= 30 for old_name, old_point in seen_name_points):
                raise ValueError(f"餐饮“{meal_id}”包含重复餐厅实体，不能靠不同 ID 充当候选")
            seen_pois.add(poi_key)
            seen_addresses.add(address_key)
            if point:
                seen_name_points.append((name_key, point))

            binding = bindings.get(restaurant_id) or {}
            snapshot = snapshots.get(str(binding.get("snapshot_id") or "")) or {}
            community = snapshot.get("community_consensus") or {}
            if community.get("status") == "unavailable":
                required_unavailable = {"query_runs", "failure_kind", "unavailable_reason", "manual_action_links", "recheck_at", "checked_at"}
                if any(community.get(field) in (None, "", []) for field in required_unavailable):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”社区不可用时必须记录查询、失败类型、手动入口和复核时间")
                if any(not str(action.get("url") or "").startswith("https://") for action in community.get("manual_action_links") or []):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区手动查询入口必须使用 HTTPS")
            else:
                references = community.get("references") or []
                if not community.get("query_runs"):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区研究必须记录实际查询条件")
                note_ids: set[str] = set()
                urls: set[str] = set()
                authors: set[str] = set()
                checked = iso_date(community.get("checked_at"), f"{restaurant_id}.community.checked_at")
                for reference in references:
                    required_reference = {"note_id", "title", "url", "author", "published_at", "checked_at", "source_id"}
                    if any(reference.get(field) in (None, "") for field in required_reference):
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区原帖缺少 ID、作者、发布时间、查询时间或来源")
                    if str(reference["source_id"]) not in sources:
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区原帖引用了不存在的来源")
                    host = (urlparse(str(reference["url"])).hostname or "").casefold()
                    platform = provider_display_name(reference.get("platform") or community.get("platform"))
                    domain = {"小红书": "xiaohongshu.com"}.get(platform)
                    if domain and not (host == domain or host.endswith("." + domain)):
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的{platform}原帖 URL 域名不匹配")
                    if not domain and "小红书" in platform:
                        raise ValueError("混合社区来源须逐条标注原帖 platform，小红书原帖使用 platform=小红书")
                    published = iso_date(reference["published_at"], f"{restaurant_id}.community.published_at")
                    reference_checked = iso_date(reference["checked_at"], f"{restaurant_id}.community.reference.checked_at")
                    if published > checked or published < checked - timedelta(days=366):
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区原帖不在查询前12个月内")
                    if reference_checked < published:
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区原帖查询时间早于发布时间")
                    if reference["note_id"] in note_ids or reference["url"] in urls:
                        raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区原帖不能重复")
                    note_ids.add(str(reference["note_id"]))
                    urls.add(str(reference["url"]))
                    authors.add(normalized_place_text(reference["author"]))
                minimum = 3 if restaurant_id == meal.get("selected_candidate_id") else 2
                if int(community.get("recent_note_count") or 0) != len(references) or int(community.get("notes_considered") or 0) < len(references):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区统计与原帖明细不一致")
                if community.get("status") == "partial" and (not references or community.get("confidence") != "low"):
                    raise ValueError("社区 partial 必须有至少一条实际原帖且 confidence=low")
                if community.get("status") != "partial" and len(references) >= minimum and len(authors) < 2:
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区参考必须来自至少2位作者")

            evaluation = evaluations.get(str(binding.get("route_evaluation_id") or "")) or {}
            if evaluation.get("baseline_route_id") != baseline_id:
                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须引用本餐统一 baseline route")
            basis = evaluation.get("comparison_basis") or {}
            if any(basis.get(field) != baseline.get(field) for field in ("mode", "routing_policy", "departure_at")):
                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的候选路线与 baseline 口径不一致")
            restaurant_endpoint = {"name": restaurant.get("name"), **(restaurant.get("location") or {})}
            expected_endpoints = (("from_previous", meal.get("previous_anchor") or {}, restaurant_endpoint), ("to_next", restaurant_endpoint, meal.get("next_anchor") or {}))
            for leg_name, expected_origin, expected_destination in expected_endpoints:
                leg = evaluation.get(leg_name) or {}
                if not leg.get("route_id"):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 缺少 route_id")
                if not isinstance(leg.get("door_to_door_minutes"), (int, float)) or isinstance(leg.get("door_to_door_minutes"), bool):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 缺少数值门到门耗时")
                origin = leg.get("origin") or {}
                destination = leg.get("destination") or {}
                if any(not endpoint.get(field) for endpoint in (origin, destination) for field in ("name", "physical_address", "coordinates")):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 端点必须提供名称、具体地址和坐标")
                if any(origin.get(field) != expected_origin.get(field) for field in ("name", "physical_address")) or parse_coordinates(origin.get("coordinates"), f"{leg_name}.origin") != parse_coordinates(expected_origin.get("coordinates"), f"{leg_name}.expected_origin"):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 起点与餐窗锚点不一致")
                if any(destination.get(field) != expected_destination.get(field) for field in ("name", "physical_address")) or parse_coordinates(destination.get("coordinates"), f"{leg_name}.destination") != parse_coordinates(expected_destination.get("coordinates"), f"{leg_name}.expected_destination"):
                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 终点与餐窗锚点不一致")
            if not isinstance(evaluation.get("total_door_to_door_minutes"), (int, float)) or not isinstance(evaluation.get("baseline_door_to_door_minutes"), (int, float)) or not isinstance(baseline.get("door_to_door_minutes"), (int, float)):
                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少可比较的数值路线耗时")
            total = float((evaluation.get("from_previous") or {}).get("door_to_door_minutes")) + float((evaluation.get("to_next") or {}).get("door_to_door_minutes"))
            if abs(total - float(evaluation.get("total_door_to_door_minutes"))) > 0.01:
                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的候选总耗时必须等于两腿门到门耗时之和")
            if abs(float(evaluation.get("baseline_door_to_door_minutes")) - float(baseline.get("door_to_door_minutes"))) > 0.01:
                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 baseline 耗时与统一基准路线不一致")


def validate_embedded_meal(
    title: str,
    meal_id: str,
    applicable_date: str,
    planning: dict[str, Any],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
    evaluations: dict[str, dict[str, Any]],
) -> None:
    """Apply the versioned restaurant gate to checkpoint meals."""
    if planning.get("restaurant_research_version") == 4:
        # Full source and route validation is performed by the integrity gate.
        if meal_id not in meals:
            raise ValueError(f"景点节点“{title}”引用了无效 meal_id")
        return
    if planning.get("restaurant_research_version") != 3:
        raise ValueError("正式规划必须使用 restaurant_research_version=3 的餐厅候选研究契约")
    meal = meals.get(meal_id)
    if not meal:
        raise ValueError(f"景点节点“{title}”引用了无效 meal_id")
    duplicate_fields = sorted(DUPLICATE_MEAL_SUMMARY_FIELDS.intersection(meal))
    if duplicate_fields:
        raise ValueError(f"景点节点“{title}”的嵌入用餐不得复制候选摘要字段：{', '.join(duplicate_fields)}")
    required_display = {"name", "time_window"}
    missing_display = sorted(field for field in required_display if not meal.get(field))
    if missing_display:
        raise ValueError(f"景点节点“{title}”的嵌入用餐缺少展示字段：{', '.join(missing_display)}")
    required = {
        "previous_anchor", "next_anchor", "constraints", "candidate_ids",
        "selected_candidate_id", "fallback_candidate_ids", "candidates",
        "candidate_policy", "baseline_route_id", "selection_summary", "fallback_rule", "checked_at",
    }
    missing = sorted(field for field in required if field not in meal or meal.get(field) in (None, ""))
    if missing:
        raise ValueError(f"景点节点“{title}”的嵌入用餐缺少正式候选研究字段：{', '.join(missing)}")
    for anchor_name in ("previous_anchor", "next_anchor"):
        anchor = meal.get(anchor_name) or {}
        if not all(anchor.get(field) for field in ("name", "physical_address", "coordinates")):
            raise ValueError(f"景点节点“{title}”的 {anchor_name} 必须提供名称、具体地址和坐标")
    candidate_ids = [str(value) for value in meal.get("candidate_ids") or []]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError(f"景点节点“{title}”的 candidate_ids 不能重复")
    policy = meal.get("candidate_policy") or {}
    status = policy.get("status")
    if status == "normal" and not 2 <= len(candidate_ids) <= 3:
        raise ValueError(f"景点节点“{title}”的正常用餐必须提供2至3个餐厅候选")
    if status == "constrained":
        required_policy = {"restriction_reason", "search_scope", "emergency_fallback", "source_ids"}
        if any(not policy.get(field) for field in required_policy):
            raise ValueError(f"景点节点“{title}”的受限候选必须记录搜索范围、原因、应急备选和来源")
    elif status != "normal":
        raise ValueError(f"景点节点“{title}”的 candidate_policy.status 无效")
    selected = str(meal.get("selected_candidate_id") or "")
    fallback_ids = [str(value) for value in meal.get("fallback_candidate_ids") or []]
    if selected not in candidate_ids or any(value not in candidate_ids or value == selected for value in fallback_ids):
        raise ValueError(f"景点节点“{title}”的主选或备选餐厅引用无效")
    if status == "normal" and not fallback_ids:
        raise ValueError(f"景点节点“{title}”的正常用餐必须提供结构化备选餐厅")
    bindings = {str(item.get("restaurant_id") or ""): item for item in meal.get("candidates") or []}
    if set(bindings) != set(candidate_ids):
        raise ValueError(f"景点节点“{title}”必须为每个候选绑定动态快照和双腿路线")
    ranks = [item.get("rank") for item in meal.get("candidates") or []]
    if any(not isinstance(rank, int) for rank in ranks) or sorted(ranks) != list(range(1, len(candidate_ids) + 1)) or bindings[selected].get("rank") != 1:
        raise ValueError(f"景点节点“{title}”的候选 rank 必须连续，且主选必须是 rank=1")
    if not isinstance(policy.get("searched_count"), int) or policy["searched_count"] < len(candidate_ids):
        raise ValueError(f"景点节点“{title}”必须记录实际搜索候选数")
    max_detour = (meal.get("constraints") or {}).get("max_detour_minutes")
    for restaurant_id in candidate_ids:
        restaurant = restaurants.get(restaurant_id) or {}
        location = restaurant.get("location") or {}
        if not restaurant.get("name") or not restaurant.get("signature_dishes") or not restaurant.get("media") or not restaurant.get("action_links") or not restaurant.get("source_ids"):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少实体、特色菜、可视证据、链接或来源")
        if not all(location.get(field) for field in ("physical_address", "coordinates", "coordinate_system", "poi_id")):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少准确地址、坐标或 POI")
        if not any(action.get("type") in {"restaurant", "map"} for action in restaurant.get("action_links") or []):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少餐厅详情或地图入口")
        for media_index, media in enumerate(restaurant.get("media") or []):
            if media.get("kind") == "display_image":
                needed = {"url", "alt", "source_url", "license_or_permission", "checked_at"}
                if any(not media.get(field) for field in needed) or not (media.get("author") or media.get("source_label")):
                    raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”展示图片[{media_index}]缺少权利或来源信息")
            elif media.get("kind") == "link_preview":
                if not all(media.get(field) for field in ("source_url", "alt", "source_label")):
                    raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”链接预览[{media_index}]缺少来源")
            else:
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”media.kind 无效")
        binding = bindings[restaurant_id]
        snapshot = snapshots.get(str(binding.get("snapshot_id") or "")) or {}
        if snapshot.get("restaurant_id") != restaurant_id or snapshot.get("schema_version") != "restaurant-source-snapshot/v1":
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少匹配动态快照")
        if not snapshot.get("platform_signals") or not snapshot.get("community_consensus") or not snapshot.get("operations") or not snapshot.get("action_links") or not snapshot.get("source_ids") or not snapshot.get("expires_at"):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少平台、社区、营业或复核数据")
        if snapshot.get("applicable_date") != applicable_date or snapshot.get("time_window") != meal.get("time_window"):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”动态快照日期或用餐时段不一致")
        for signal in snapshot.get("platform_signals") or []:
            if not signal.get("platform") or not signal.get("checked_at") or not signal.get("source_ids"):
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”平台信号缺少平台、查询时间或来源")
            if signal.get("status") == "unavailable":
                if not signal.get("unavailable_reason"):
                    raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”未取得评分时必须说明原因")
            elif signal.get("rating") is None:
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”可用平台评分必须提供评分展示值")
        community = snapshot.get("community_consensus") or {}
        if not community.get("checked_at") or "notes_considered" not in community or "recent_note_count" not in community:
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少社区研究结论")
        if community.get("status") == "unavailable":
            if not community.get("unavailable_reason"):
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”必须说明社区来源不可用原因")
        else:
            minimum_notes = 1 if community.get("status") == "partial" else 3 if restaurant_id == selected else 2
            references = community.get("references") or []
            if int(community.get("notes_considered") or 0) < minimum_notes or int(community.get("recent_note_count") or 0) < minimum_notes or len(references) < minimum_notes:
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少近期社区原帖参考")
            if any(not ref.get("title") or not str(ref.get("url") or "").startswith("https://") for ref in references):
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”社区参考必须提供标题和 HTTPS 原帖链接")
        operations = snapshot.get("operations") or {}
        required_operations = {"opening_hours", "reservation", "queue", "parking", "status", "checked_at", "recheck_at"}
        if any(not operations.get(field) for field in required_operations):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少营业、预约、排队、停车或复核时间")
        evaluation = evaluations.get(str(binding.get("route_evaluation_id") or "")) or {}
        if evaluation.get("restaurant_id") != restaurant_id or evaluation.get("meal_id") != meal_id:
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少匹配双腿路线")
        for leg_name in ("from_previous", "to_next"):
            leg = evaluation.get(leg_name) or {}
            if any(leg.get(field) is None for field in ("distance_meters", "duration_minutes", "door_to_door_minutes")) or not str(leg.get("map_url") or "").startswith("https://"):
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少完整 {leg_name} 路线")
            if any(not (leg.get(endpoint) or {}).get(field) for endpoint in ("origin", "destination") for field in ("name", "physical_address", "coordinates")):
                raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”的 {leg_name} 端点缺少名称、具体地址或坐标")
        route_numbers = ("total_door_to_door_minutes", "baseline_door_to_door_minutes", "detour_minutes")
        if any(evaluation.get(field) is None for field in route_numbers) or not evaluation.get("checked_at") or not evaluation.get("source_ids"):
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”缺少路线基准、绕行、查询时间或来源")
        if abs(float(evaluation["total_door_to_door_minutes"]) - float(evaluation["baseline_door_to_door_minutes"]) - float(evaluation["detour_minutes"])) > 0.01:
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”绕行计算不一致")
        if isinstance(max_detour, (int, float)) and float(evaluation["detour_minutes"]) > max_detour:
            raise ValueError(f"景点节点“{title}”的餐厅候选“{restaurant_id}”超过最大允许绕行")


def validate_food_walk(event: dict[str, Any], sources: set[str]) -> None:
    walk = event.get("food_walk")
    research_evidence.validate_food_walk_structure(walk)
    for field in ("entry", "exit"):
        point = walk[field]
        parse_coordinates(point["coordinates"], f"food_walk.{field}")
        if not str(point["map_url"]).startswith("https://"):
            raise ValueError("逛吃地图入口必须使用 HTTPS")
    for item in walk["food_items"]:
        if not set(item["source_ids"]).issubset(sources):
            raise ValueError("逛吃食物必须有名称和有效来源，不把城市特色直接写成该街有售")


def separate_transport_clocks(event, route):
    return event.get("type") == "transport" and any(
        item.get("departure_timezone") != item.get("arrival_timezone") for item in (route, event)
    )


def validate_schedule(data):
    """Check explicit local calendar dates and comparable door-to-door legs."""
    days = data["days"]
    period = str(data["trip"].get("date_range") or "").strip()
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:\s*[—–~～至-]\s*(\d{4}-\d{2}-\d{2}))?", period)
    if match:
        start = datetime.fromisoformat(match[1]).date()
        end = datetime.fromisoformat(match[2] or match[1]).date()
        if len(days) != (end - start).days + 1 or any(
            day.get("date") != (start + timedelta(days=i)).isoformat() for i, day in enumerate(days)
        ):
            raise ValueError("每日日期须按顺序完整覆盖出行日期，自由日也须保留日期")

    planning = data.get("planning") or {}
    routes = {r["id"]: r for key in ("transport_edges", "intercity_options") for r in planning.get(key, [])}
    for day in days:
        for event in day.get("events", []):
            if event.get("type") != "transport" or not event.get("time") or not event.get("end_time"):
                continue
            route = routes.get(event.get("route_id"), {})
            if separate_transport_clocks(event, route):
                continue  # Different local clocks require a separate review.
            try:
                start = datetime.strptime(event["time"], "%H:%M")
                end = datetime.strptime(event["end_time"], "%H:%M")
            except (ValueError, TypeError):
                continue  # The event time audit handles invalid clock values.
            end_date = event.get("end_date") or route.get("arrival_date")
            if end_date and day.get("date"):
                end += datetime.fromisoformat(str(end_date)) - datetime.fromisoformat(str(day["date"]))
            available = (end - start).total_seconds() / 60
            if available < 0:
                raise ValueError("交通段的 end_time 早于 time，跨日请注明抵达日期")
            minutes = route.get("door_to_door_minutes")
            if isinstance(minutes, (int, float)) and available < minutes:
                raise ValueError(f"交通段 {route['id']} 仅预留 {available:g} 分钟，少于门到门耗时 {minutes:g} 分钟")


def validate_data(data: dict[str, Any], workspace: Path | None = None):
    """校验研究数据与最终日程之间的引用关系。"""
    trip, days = data.get("trip") or {}, data.get("days") or []
    if not trip.get("title") or not days:
        raise ValueError("必须提供 trip.title，并且 days 至少包含一天行程")
    validate_schedule(data)
    links = guide_links(data)
    check_personalization(data, workspace)
    source_ids = {str(item.get("id")) for item in data.get("sources") or [] if item.get("id")}
    for day in days:
        for event in day.get("events") or []:
            research_evidence.validate_event_prose(event)
            if event.get("type") == "food_walk":
                validate_food_walk(event, source_ids)
    planning = data.get("planning") or {}
    if not planning:
        return links
    workflow = data.get("workflow") or {}
    evidence_blocking, _ = research_evidence.audit_research(data, workspace)
    if evidence_blocking:
        raise ValueError("；".join(evidence_blocking))
    comment_blocking, _, _ = xhs_comment_contract.audit_reviews(data, workspace)
    if comment_blocking:
        raise ValueError("；".join(comment_blocking))
    if workflow.get("phase") == "final" and not workflow.get("selected_route_id"):
        raise ValueError("最终行程必须包含已确认的 selected_route_id")
    if workflow.get("phase") == "final" and not planning.get("readiness"):
        raise ValueError("最终行程必须包含 planning.readiness 行前就绪检查")
    readiness_statuses = {"verified", "platform_reported", "estimated", "to_recheck", "not_applicable"}
    for item in planning.get("readiness") or []:
        summary = item.get("summary", "")
        legacy = all(isinstance(item.get(k), str) and item[k].strip() for k in ("name", "disclaimer"))
        if not isinstance(summary, str) or not (summary.strip() or legacy):
            raise ValueError("行前检查须提供可读的 summary 或历史说明 disclaimer")
        if item.get("status") not in readiness_statuses:
            raise ValueError(f"行前就绪项“{item.get('category') or '未命名'}”的 status 无效")
        if item.get("status") == "to_recheck" and not item.get("action_links"):
            raise ValueError(f"待复核的行前就绪项“{item.get('category') or '未命名'}”必须提供 action_links")
    validate_action_links(data)
    depth_enabled = type(planning.get("research_depth_version")) is int and planning["research_depth_version"] == 1
    if "research_depth_version" in planning and not depth_enabled:
        raise ValueError("研究深度版本必须是1")
    for candidate in [*(planning.get("transport_edges") or []), *(planning.get("intercity_options") or [])]:
        research_evidence.validate_depth(candidate, "transport", depth_enabled)
        if depth_enabled and not candidate.get("selection_context"):
            raise ValueError("新交通研究必须声明选择场景，不默认展开全部比较")
        if depth_enabled or candidate.get("selection_context"):
            research_evidence.transport_comparison_sorts(candidate)
    area_sources = {item["id"]: item for item in data.get("sources") or [] if item.get("id")}
    for lodging in planning.get("lodging_options") or []:
        if not isinstance(lodging, dict):
            raise ValueError("住宿建议必须是对象")
        if lodging.get("kind") not in (None, "area", "hotel"):
            raise ValueError("住宿 kind 必须是 area 或 hotel")
        research_evidence.validate_lodging_area(lodging, area_sources)
    validate_inventory_research(data)
    validate_restaurant_research_integrity(data)
    attraction_records = {x.get("id"): x for x in planning.get("attractions") or [] if x.get("id")}
    attraction_ids = set(attraction_records)
    transport_edges = planning.get("transport_edges") or []
    route_ids = {x.get("id") for x in transport_edges if x.get("id")}
    intercity_ids = {x.get("id") for x in planning.get("intercity_options") or [] if x.get("id")}
    lodging_ids = {x.get("id") for x in planning.get("lodging_options") or [] if x.get("id")}
    meal_ids = {x.get("id") for x in planning.get("meal_options") or [] if x.get("id")}
    meals = {x.get("id"): x for x in planning.get("meal_options") or [] if x.get("id")}
    restaurants = {x.get("id"): x for x in planning.get("restaurants") or [] if x.get("id")}
    restaurant_snapshots = {x.get("snapshot_id"): x for x in planning.get("restaurant_snapshots") or [] if x.get("snapshot_id")}
    meal_route_evaluations = {x.get("id"): x for x in planning.get("meal_route_evaluations") or [] if x.get("id")}
    weather_ids = {x.get("id") for x in planning.get("weather") or [] if x.get("id")}
    for weather in planning.get("weather") or []:
        research_evidence.validate_depth(weather, "weather", depth_enabled)
        if depth_enabled:
            if weather.get("basis_type") not in ("seasonal", "forecast") or not weather.get("risk_summary") or not weather.get("recheck_at"):
                raise ValueError("天气须说明季节/预报依据、风险及复核时间")
            if weather.get("basis_type") == "seasonal" and (weather.get("icon_code") != "unknown" or weather.get("status") not in ("estimated", "to_recheck")):
                raise ValueError("季节天气不能冒充已确认的逐日预报")
            if weather.get("research_depth") == "detailed" and not weather.get("impact_plan"):
                raise ValueError("详细天气研究必须有实际调整方案")
            dates = weather.get("dates") or ([weather["date"]] if weather.get("date") else [])
            if not isinstance(dates, list) or not dates or any(not isinstance(value, str) for value in dates):
                raise ValueError("天气必须声明适用日期")
            for value in dates:
                parsed = iso_date(value, "天气适用日期")
                if parsed.date().isoformat() != value:
                    raise ValueError("天气适用日期必须使用 YYYY-MM-DD")
            if not isinstance(weather.get("source_ids"), list) or not weather["source_ids"] or any(not isinstance(sid, str) for sid in weather["source_ids"]):
                raise ValueError("天气的季节或预报依据必须有实际已读来源")
            if weather.get("basis_type") == "forecast" and len(dates) != 1:
                raise ValueError("单日预报对象只能覆盖一个日期；同地点查询结果可拆成逐日对象复用")
            for sid in weather.get("source_ids") or []:
                if sid not in area_sources:
                    raise ValueError("天气引用了未登记来源")
                research_evidence.validate_source(area_sources[sid])
        if weather.get("icon_code") not in WEATHER_ICONS:
            raise ValueError(f"天气“{weather.get('id') or weather.get('date') or '未命名'}”的 icon_code 无效")
        required_weather = {"summary", "status", "checked_at", "action_links"}
        missing_weather = sorted(field for field in required_weather if not weather.get(field))
        if missing_weather:
            raise ValueError(f"天气“{weather.get('id') or weather.get('date') or '未命名'}”缺少字段：{', '.join(missing_weather)}")
        if not any(action.get("type") == "weather" for action in weather.get("action_links") or []):
            raise ValueError(f"天气“{weather.get('id') or weather.get('date') or '未命名'}”必须提供 weather 类型的查看入口")
    booking_tasks = {x.get("id"): x for x in planning.get("booking_tasks") or [] if x.get("id")}
    allowed_booking_priorities = {"book_now", "book_when_open", "recheck_later", "optional"}
    for task in booking_tasks.values():
        if task.get("priority") not in allowed_booking_priorities:
            raise ValueError(f"预约任务“{task.get('title') or task.get('id')}”的 priority 无效")
        if task.get("priority") in {"book_now", "book_when_open"} and not task.get("action_links"):
            raise ValueError(f"预约任务“{task.get('title') or task.get('id')}”必须提供可执行 action_links")
    if workflow.get("phase") in {"confirmed_planning", "final"}:
        for route in transport_edges:
            map_route = route.get("map_route") or {}
            multi_source = bool(planning.get("research_contract"))
            if multi_source:
                research_evidence.validate_route(route, {item["id"]: item for item in data.get("sources") or []})
            if not multi_source and (not map_route.get("origin") or not map_route.get("destination")):
                raise ValueError(f"交通段“{route.get('id') or '未命名'}”必须提供 map_route 起终点坐标")
            mode = map_route.get("mode")
            if not multi_source and mode not in {"car", "bus", "walk"}:
                raise ValueError(f"交通段“{route.get('id') or '未命名'}”的 map_route.mode 必须是 car、bus 或 walk")
            map_actions = [
                action for action in route.get("action_links") or []
                if action.get("type") == "map" and (multi_source or urlparse(str(action.get("url") or "")).hostname == "uri.amap.com")
            ]
            if not map_actions and not (multi_source and route.get("status") == "estimated" and route.get("action_links")):
                raise ValueError(f"交通段“{route.get('id') or '未命名'}”必须提供可独立打开的高德 URI 路线 action_link")
        daily_routes = planning.get("daily_routes") or []
        route_dates: set[str] = set()
        for route in daily_routes:
            route_date = str(route.get("date") or "")
            if not route_date:
                raise ValueError("每日完整路线缺少 date")
            if route_date in route_dates:
                raise ValueError(f"日期 {route_date} 只能配置一条每日完整路线")
            route_dates.add(route_date)
            stops = route.get("stops") or []
            if len(stops) < 2:
                raise ValueError(f"日期 {route_date} 的每日完整路线至少需要起点和终点")
            for stop_index, stop in enumerate(stops, 1):
                if not stop.get("name"):
                    raise ValueError(f"日期 {route_date} 的第{stop_index}个停靠点缺少名称")
                if stop.get("coordinates") and stop.get("coordinate_system") not in ({"GCJ-02", "WGS84"} if planning.get("research_contract") else {"GCJ-02"}):
                    raise ValueError(f"日期 {route_date} 的第{stop_index}个路线站点必须使用 GCJ-02 坐标")
            if route.get("mode") and route["mode"] not in {"car", "bus", "walk", "mixed"}:
                raise ValueError(f"日期 {route_date} 的停靠顺序 mode 必须是 car、bus、walk 或 mixed")
        if daily_routes:
            missing_dates = [str(day.get("date") or "") for day in days if str(day.get("date") or "") not in route_dates]
            if missing_dates:
                raise ValueError(f"每日完整路线缺少日期：{', '.join(missing_dates)}")
    event_ids: set[str] = set()
    for day in days:
        for event in day.get("events") or []:
            kind = event.get("type")
            title = event.get("title") or "未命名事件"
            if depth_enabled and event.get("weather_sensitive"):
                record = next((item for item in planning.get("weather") or [] if item.get("id") == event.get("weather_id")), {})
                if record.get("research_depth") != "detailed" or day.get("date") not in (record.get("dates") or [record.get("date")]):
                    raise ValueError("天气敏感事件必须引用适用日期的 detailed 天气与调整方案")
            event_id = str(event.get("id") or "")
            if workflow.get("phase") in {"confirmed_planning", "final"}:
                if not event_id:
                    raise ValueError(f"事件“{title}”缺少稳定 id")
                if event_id in event_ids:
                    raise ValueError(f"事件 id 重复：{event_id}")
                event_ids.add(event_id)
            if kind == "attraction" and event.get("attraction_id") not in attraction_ids:
                raise ValueError(f"景点事件“{title}”缺少有效的 attraction_id")
            if kind == "attraction" and workflow.get("phase") in {"confirmed_planning", "final"}:
                attraction = attraction_records[event.get("attraction_id")]
                official = attraction.get("official") or {}
                required_official = {"physical_address", "homepage_url", "notice_url", "checked_at"}
                missing_official = sorted(field for field in required_official if not official.get(field))
                if missing_official:
                    raise ValueError(f"景点“{attraction.get('name') or title}”的 official 缺少字段：{', '.join(missing_official)}")
                for field in ("homepage_url", "notice_url", "booking_url"):
                    value = official.get(field)
                    if value and not str(value).startswith("https://"):
                        raise ValueError(f"景点“{attraction.get('name') or title}”的 official.{field} 必须使用 HTTPS")
                wechat = official.get("wechat")
                if wechat is not None:
                    if not isinstance(wechat, dict):
                        raise ValueError(f"景点“{attraction.get('name') or title}”的 official.wechat 必须是对象")
                    required_wechat = {"account_name", "menu_path", "checked_at"}
                    missing_wechat = sorted(field for field in required_wechat if not wechat.get(field))
                    if missing_wechat:
                        raise ValueError(
                            f"景点“{attraction.get('name') or title}”的 official.wechat 缺少字段："
                            f"{', '.join(missing_wechat)}"
                        )
                    guide_url = str(wechat.get("guide_url") or "")
                    if guide_url:
                        guide_host = (urlparse(guide_url).hostname or "").casefold()
                        if not guide_url.startswith("https://") or guide_host != "mp.weixin.qq.com":
                            raise ValueError(
                                f"景点“{attraction.get('name') or title}”的 official.wechat.guide_url "
                                "必须使用 https://mp.weixin.qq.com"
                            )
                reservation_state = event.get("reservation_required")
                has_booking_guidance = (
                    official.get("booking_status") == "official_channel_listed"
                    and official.get("notice_url")
                )
                has_wechat_guide = bool((wechat or {}).get("guide_url"))
                if reservation_state is True and not (official.get("booking_url") or has_booking_guidance or has_wechat_guide):
                    raise ValueError(
                        f"需要预约的景点“{attraction.get('name') or title}”必须提供 official.booking_url，"
                        "official.wechat.guide_url，或以 official_channel_listed + notice_url 标明官方预约说明"
                    )
                if reservation_state is False and not official.get("booking_url") and official.get("booking_status") != "not_applicable":
                    raise ValueError(f"无需预约的景点“{attraction.get('name') or title}”必须将 official.booking_status 标记为 not_applicable")
                admission = event.get("admission") or {}
                required_admission = {"opening_hours", "last_entry", "reservation_method", "entry_requirement", "notice"}
                missing_admission = sorted(field for field in required_admission if not admission.get(field))
                if missing_admission:
                    raise ValueError(f"景点事件“{title}”的 admission 缺少字段：{', '.join(missing_admission)}")
                if event.get("weather_id") not in weather_ids:
                    raise ValueError(f"景点事件“{title}”必须引用有效的 weather_id")
                if depth_enabled:
                    record = next(item for item in planning.get("weather") or [] if item.get("id") == event["weather_id"])
                    if day.get("date") not in (record.get("dates") or [record.get("date")]):
                        raise ValueError("天气对象不能引用到适用日期之外")
                execution = event.get("execution") or {}
                entry = execution.get("entry") or {}
                exit_point = execution.get("exit") or {}
                if not all(entry.get(key) for key in ("name", "location_query", "reason")):
                    raise ValueError(f"景点事件“{title}”必须提供 execution.entry 的名称、定位词和选择理由")
                if not all(exit_point.get(key) for key in ("name", "location_query")):
                    raise ValueError(f"景点事件“{title}”必须提供 execution.exit 的名称和定位词")
                checkpoints = execution.get("checkpoints") or []
                if not checkpoints or not any(point.get("required") for point in checkpoints):
                    raise ValueError(f"景点事件“{title}”必须提供含必达点的 execution.checkpoints")
                for point_index, point in enumerate(checkpoints):
                    required_point_fields = {"id", "order", "time", "end_time", "kind", "name", "required", "instruction"}
                    missing_point = sorted(field for field in required_point_fields if field not in point or point.get(field) in (None, ""))
                    if missing_point:
                        raise ValueError(f"景点事件“{title}”的 checkpoint[{point_index}] 缺少字段：{', '.join(missing_point)}")
                    if point.get("meal_id") and point.get("meal_id") not in meal_ids:
                        raise ValueError(f"景点事件“{title}”的 checkpoint[{point_index}] 引用了无效 meal_id")
                    if point.get("meal_id"):
                        validate_embedded_meal(
                            str(point.get("name") or f"{title} checkpoint[{point_index}]"),
                            str(point["meal_id"]),
                            str(day.get("date") or ""),
                            planning,
                            meals,
                            restaurants,
                            restaurant_snapshots,
                            meal_route_evaluations,
                        )
                task_ids = event.get("booking_task_ids") or []
                if reservation_state in {True, "to_recheck"} and not task_ids:
                    raise ValueError(f"需要预约的景点事件“{title}”必须提供 booking_task_ids")
                for task_id in task_ids:
                    task = booking_tasks.get(task_id)
                    if not task:
                        raise ValueError(f"景点事件“{title}”引用了无效的 booking_task_id：{task_id}")
                    if task.get("event_id") != event_id or task.get("attraction_id") != event.get("attraction_id"):
                        raise ValueError(f"预约任务“{task_id}”必须同时绑定事件和景点")
                costs = event.get("cost_items") or []
                if not costs or not any(item.get("kind") == "base_ticket" for item in costs):
                    raise ValueError(f"景点事件“{title}”必须在事件内提供基础门票 cost_items")
                required = {"unit_price", "quantity", "subtotal", "pricing_role", "required", "status", "source_ids"}
                for cost_index, item in enumerate(costs):
                    missing = sorted(key for key in required if key not in item)
                    if missing:
                        raise ValueError(f"景点事件“{title}”的 cost_items[{cost_index}] 缺少字段：{', '.join(missing)}")
            if kind == "transport":
                route_id = event.get("route_id")
                if route_id not in route_ids and route_id not in intercity_ids:
                    raise ValueError(f"交通事件“{title}”缺少有效的 route_id")
            if kind == "lodging" and event.get("lodging_id") not in lodging_ids:
                raise ValueError(f"住宿事件“{title}”缺少有效的 lodging_id")
            if kind == "meal":
                meal_id = event.get("meal_id")
                if workflow.get("phase") in {"confirmed_planning", "final"} and meal_id not in meal_ids:
                    raise ValueError(f"餐饮事件“{title}”必须引用有效的 meal_id")
                meal = meals.get(meal_id) or {}
                if meal.get("mode") == "area":
                    research_evidence.validate_area_meal(meal, day.get("date"), area_sources)
                if workflow.get("phase") in {"confirmed_planning", "final"}:
                    if planning.get("restaurant_research_version") == 4:
                        duplicate_fields = sorted(DUPLICATE_MEAL_SUMMARY_FIELDS.intersection(meal))
                        if duplicate_fields:
                            raise ValueError("餐饮事件不得复制候选摘要字段：" + ", ".join(duplicate_fields))
                        # v4 is validated once, including source closure and both route legs.
                        continue
                    if planning.get("restaurant_research_version") != 3:
                        raise ValueError("正式规划必须使用 restaurant_research_version=3 的餐厅候选研究契约")
                    duplicate_fields = sorted(DUPLICATE_MEAL_SUMMARY_FIELDS.intersection(meal))
                    if duplicate_fields:
                        raise ValueError(f"餐饮事件“{title}”不得复制候选摘要字段：{', '.join(duplicate_fields)}")
                    required_meal_fields = {"name", "time_window"}
                    missing = sorted(field for field in required_meal_fields if not meal.get(field))
                    if missing:
                        raise ValueError(f"餐饮事件“{title}”的 meal_option 缺少字段：{', '.join(missing)}")
                    required_research = {
                        "previous_anchor", "next_anchor", "constraints", "candidate_ids",
                        "selected_candidate_id", "fallback_candidate_ids", "candidates",
                        "candidate_policy", "baseline_route_id", "selection_summary", "fallback_rule", "checked_at",
                    }
                    missing_research = sorted(field for field in required_research if field not in meal or meal.get(field) in (None, ""))
                    if missing_research:
                        raise ValueError(f"餐饮事件“{title}”缺少正式候选研究字段：{', '.join(missing_research)}")
                    for anchor_name in ("previous_anchor", "next_anchor"):
                        anchor = meal.get(anchor_name) or {}
                        if not all(anchor.get(field) for field in ("name", "physical_address", "coordinates")):
                            raise ValueError(f"餐饮事件“{title}”的 {anchor_name} 必须提供名称、具体地址和坐标")
                    candidate_ids = [str(value) for value in meal.get("candidate_ids") or []]
                    if len(candidate_ids) != len(set(candidate_ids)):
                        raise ValueError(f"餐饮事件“{title}”的 candidate_ids 不能重复")
                    policy = meal.get("candidate_policy") or {}
                    policy_status = policy.get("status")
                    if policy_status == "normal" and not 2 <= len(candidate_ids) <= 3:
                        raise ValueError(f"餐饮事件“{title}”的正常正餐必须提供2至3个餐厅候选")
                    if policy_status == "constrained":
                        required_policy = {"restriction_reason", "search_scope", "emergency_fallback", "source_ids"}
                        missing_policy = sorted(field for field in required_policy if not policy.get(field))
                        if missing_policy:
                            raise ValueError(f"餐饮事件“{title}”的受限候选声明缺少字段：{', '.join(missing_policy)}")
                    elif policy_status != "normal":
                        raise ValueError(f"餐饮事件“{title}”的 candidate_policy.status 无效")
                    selected = str(meal.get("selected_candidate_id") or "")
                    if selected not in candidate_ids:
                        raise ValueError(f"餐饮事件“{title}”的 selected_candidate_id 必须属于 candidate_ids")
                    fallback_ids = [str(value) for value in meal.get("fallback_candidate_ids") or []]
                    if policy_status == "normal" and not fallback_ids:
                        raise ValueError(f"餐饮事件“{title}”必须提供至少一个结构化备选餐厅")
                    if any(value not in candidate_ids or value == selected for value in fallback_ids):
                        raise ValueError(f"餐饮事件“{title}”的备选必须属于候选且不同于主选")
                    bindings = {str(item.get("restaurant_id") or ""): item for item in meal.get("candidates") or []}
                    if set(bindings) != set(candidate_ids):
                        raise ValueError(f"餐饮事件“{title}”必须为每个 candidate_id 提供快照与路线绑定")
                    ranks = [item.get("rank") for item in meal.get("candidates") or []]
                    if any(not isinstance(rank, int) for rank in ranks) or sorted(ranks) != list(range(1, len(candidate_ids) + 1)):
                        raise ValueError(f"餐饮事件“{title}”的候选 rank 必须从1连续递增且不能重复")
                    if bindings[selected].get("rank") != 1:
                        raise ValueError(f"餐饮事件“{title}”的 selected_candidate_id 必须是 rank=1 的主选")
                    searched_count = policy.get("searched_count")
                    if not isinstance(searched_count, int) or searched_count < len(candidate_ids):
                        raise ValueError(f"餐饮事件“{title}”必须记录不小于有效候选数的 searched_count")
                    for restaurant_id in candidate_ids:
                        restaurant = restaurants.get(restaurant_id)
                        if not restaurant:
                            raise ValueError(f"餐饮事件“{title}”引用了无效餐厅：{restaurant_id}")
                        location = restaurant.get("location") or {}
                        required_restaurant = {"name", "signature_dishes", "media", "action_links", "source_ids"}
                        missing_restaurant = sorted(field for field in required_restaurant if not restaurant.get(field))
                        if missing_restaurant or not all(location.get(field) for field in ("physical_address", "coordinates", "coordinate_system", "poi_id")):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少准确位置、特色菜、可视证据、链接或来源")
                        if not any(action.get("type") in {"restaurant", "map"} for action in restaurant.get("action_links") or []):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须提供餐厅详情或地图入口")
                        for media_index, media in enumerate(restaurant.get("media") or []):
                            kind_media = media.get("kind")
                            if kind_media == "display_image":
                                needed = {"url", "alt", "source_url", "license_or_permission", "checked_at"}
                                missing_media = sorted(field for field in needed if not media.get(field))
                                if missing_media or not (media.get("author") or media.get("source_label")):
                                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的展示图片[{media_index}]缺少权利或来源信息")
                            elif kind_media == "link_preview":
                                if not all(media.get(field) for field in ("source_url", "alt", "source_label")):
                                    raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的链接预览[{media_index}]缺少来源")
                            else:
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 media.kind 无效")
                        binding = bindings[restaurant_id]
                        snapshot = restaurant_snapshots.get(binding.get("snapshot_id"))
                        if not snapshot or snapshot.get("restaurant_id") != restaurant_id:
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少匹配的动态快照")
                        if snapshot.get("schema_version") != "restaurant-source-snapshot/v1":
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的动态快照版本无效")
                        if not snapshot.get("checked_at") or not snapshot.get("expires_at") or not snapshot.get("source_ids") or not snapshot.get("action_links"):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的动态快照缺少查询时间、过期时间、来源或复核入口")
                        if snapshot.get("applicable_date") != day.get("date") or snapshot.get("time_window") != meal.get("time_window"):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的动态快照日期或用餐时段与事件不一致")
                        signals = snapshot.get("platform_signals") or []
                        if not signals:
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少分平台评分信号")
                        for signal in signals:
                            if not signal.get("platform") or not signal.get("checked_at") or not signal.get("source_ids"):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的平台信号缺少平台、查询时间或来源")
                            if signal.get("status") != "unavailable" and signal.get("rating") is None:
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的可用平台评分必须提供评分展示值")
                            if signal.get("status") == "unavailable" and not signal.get("unavailable_reason"):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”未取得评分时必须说明原因")
                        community = snapshot.get("community_consensus") or {}
                        if not community.get("checked_at") or "notes_considered" not in community or "recent_note_count" not in community:
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少社区研究结论")
                        notes_considered = int(community.get("notes_considered") or 0)
                        recent_note_count = int(community.get("recent_note_count") or 0)
                        if community.get("status") == "unavailable":
                            if not community.get("unavailable_reason"):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”社区来源不可用时必须说明原因")
                        else:
                            minimum_notes = 1 if community.get("status") == "partial" else 3 if restaurant_id == selected else 2
                            references = community.get("references") or []
                            if notes_considered < minimum_notes or recent_note_count < minimum_notes or len(references) < minimum_notes:
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”必须提供至少{minimum_notes}条近期社区参考及原帖链接")
                            if any(not ref.get("title") or not str(ref.get("url") or "").startswith("https://") for ref in references):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的社区参考必须提供标题和 HTTPS 原帖链接")
                        if restaurant_id == selected and policy_status == "normal" and notes_considered < 3 and community.get("status") not in {"unavailable", "partial"}:
                            raise ValueError(f"主选餐厅“{restaurant.get('name') or restaurant_id}”必须交叉至少3条近期社区内容，或明确记录来源不可用")
                        operations = snapshot.get("operations") or {}
                        required_operations = {"opening_hours", "reservation", "queue", "parking", "status", "checked_at", "recheck_at"}
                        if any(not operations.get(field) for field in required_operations):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少营业、预约、排队、停车或复核时间")
                        evaluation = meal_route_evaluations.get(binding.get("route_evaluation_id"))
                        if not evaluation or evaluation.get("restaurant_id") != restaurant_id or evaluation.get("meal_id") != meal_id:
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”缺少匹配的双腿路线评估")
                        route_numbers = {"total_door_to_door_minutes", "baseline_door_to_door_minutes", "detour_minutes"}
                        if any(evaluation.get(field) is None for field in route_numbers) or not evaluation.get("checked_at") or not evaluation.get("source_ids"):
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的路线评估缺少总耗时、同口径基准、绕行、查询时间或来源")
                        if abs(
                            float(evaluation["total_door_to_door_minutes"])
                            - float(evaluation["baseline_door_to_door_minutes"])
                            - float(evaluation["detour_minutes"])
                        ) > 0.01:
                            raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的额外绕行必须等于候选总耗时减同口径基准耗时")
                        for leg_name in ("from_previous", "to_next"):
                            leg = evaluation.get(leg_name) or {}
                            needed_leg = {"distance_meters", "duration_minutes", "door_to_door_minutes", "map_url"}
                            if any(leg.get(field) is None for field in needed_leg) or not str(leg.get("map_url") or "").startswith("https://"):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 路线数据不完整")
                            if any(not (leg.get(endpoint) or {}).get(field) for endpoint in ("origin", "destination") for field in ("name", "physical_address", "coordinates")):
                                raise ValueError(f"餐厅“{restaurant.get('name') or restaurant_id}”的 {leg_name} 端点缺少名称、具体地址或坐标")
                        max_detour = (meal.get("constraints") or {}).get("max_detour_minutes")
                        if isinstance(max_detour, (int, float)) and evaluation.get("detour_minutes") > max_detour:
                            raise ValueError(f"餐厅候选“{restaurant.get('name') or restaurant_id}”超过本餐最大允许绕行，不能保留为主选或备选")
    return links
