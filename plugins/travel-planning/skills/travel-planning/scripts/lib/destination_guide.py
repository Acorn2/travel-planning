"""Validate public guide entries and resolve their links against the actual schedule."""
from __future__ import annotations

from collections import defaultdict
import re

import research_evidence


def require_text(record, fields):
    if not isinstance(record, dict) or any(
        not isinstance(record.get(key), str) or not record[key].strip() for key in fields
    ):
        raise ValueError(f"目的地攻略缺少可读内容（{'、'.join(fields)}）")


def checked_sources(item, key, sources):
    ids = item.get("source_ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError(f"攻略 {key} 缺少来源")
    for sid in ids:
        if not isinstance(sid, str) or sid not in sources:
            raise ValueError(f"攻略 {key} 引用未登记来源")
        research_evidence.validate_source(sources[sid])
    if len(set(ids)) != len(ids):
        raise ValueError(f"攻略 {key} 引用了重复来源")
    return ids


def check_flavors(items):
    """A city flavor is not proof that a particular branch serves it."""
    flavors = {i["id"]: i["name"] for i in items if i["kind"] == "flavor"}
    if len({name.strip().casefold() for name in flavors.values()}) != len(flavors):
        raise ValueError("同一城市的同名风味须合并")
    return flavors


def guide_links(data):
    """Return entry -> [(day, event number, time)] and event number -> entries.

    DOM ordinals follow render_day. The persisted references are entity IDs, never
    ordinals, display names or a second copy of the day's route.
    """
    planning = data.get("planning") or {}
    forward, reverse = defaultdict(list), defaultdict(list)
    if "destination_guide" not in planning:
        return forward, reverse
    guide = planning["destination_guide"]
    if (not isinstance(guide, dict) or type(guide.get("version")) is not int or guide["version"] not in (1, 2)
            or set(guide) != {"version", "cities"}
            or not isinstance(guide.get("cities"), list) or not guide["cities"]):
        raise ValueError("目的地攻略需要 version=1 或 2 和非空 cities")
    extended = guide["version"] == 2

    selected = (data.get("workflow") or {}).get("selected_route_id")
    proposals = data.get("route_proposals") or []
    matches = [r for r in proposals if r.get("id") == selected]
    if proposals and len(matches) != 1:
        raise ValueError("目的地攻略须对应唯一的已选路线")
    route = matches[0] if matches else {}
    cities = route.get("cities") or [data["trip"].get("destination")]
    if not isinstance(cities, list):
        raise ValueError("攻略城市须来自已选路线的城市列表")
    sources = {s["id"]: s for s in data.get("sources") or [] if s.get("id")}
    decisions = {d["target_id"]: d for d in (planning.get("research_contract") or {}).get("decisions") or []
                 if d.get("target_id")}
    entities = {
        "attraction_id": {a["id"]: a for a in planning.get("attractions", [])},
        "restaurant_id": {r["id"]: r for r in planning.get("restaurants", [])},
    }
    meals = {m["id"]: m.get("selected_candidate_id") for m in planning.get("meal_options", [])}
    if extended:
        entities["meal_id"] = {m["id"]: m for m in planning.get("meal_options", []) if m.get("mode") == "area"}
        entities["event_id"] = {}
    scheduled = defaultdict(list)
    ordinal = 0
    for day_index, day in enumerate(data["days"], 1):
        for event in day.get("events", []):
            ordinal += 1
            position = (day_index, ordinal, event.get("time", ""), event.get("city") or day.get("city"))
            if event.get("type") == "attraction":
                scheduled["attraction_id", event.get("attraction_id")].append(position)
            if extended and event.get("type") in ("note", "food_walk") and event.get("id"):
                entities["event_id"][event["id"]] = event
                scheduled["event_id", event["id"]].append(position)
            points = (event.get("execution") or {}).get("checkpoints") or []
            for node in [event, *points]:
                if node.get("meal_id") and position not in scheduled["meal_id", node["meal_id"]]:
                    scheduled["meal_id", node["meal_id"]].append(position)
                restaurant = meals.get(node.get("meal_id"))
                if restaurant and position not in scheduled["restaurant_id", restaurant]:
                    scheduled["restaurant_id", restaurant].append(position)

    seen_cities, seen_ids, seen_targets = set(), set(), set()
    for chapter in guide["cities"]:
        require_text(chapter, ("city", "headline", "intro"))
        city = chapter["city"]
        if city in seen_cities or city not in cities:
            raise ValueError(f"攻略城市重复或不属于已选路线：{city}")
        seen_cities.add(city)
        chapter_fields = {"city", "headline", "intro", "items"}
        if extended:
            optional = {"season", "question", "route_note"}
            chapter_fields.update(optional | {"source_ids"})
            require_text(chapter, optional.intersection(chapter))
            checked_sources(chapter, city, sources)
        if set(chapter) - chapter_fields or not isinstance(chapter.get("items"), list) or not chapter["items"]:
            raise ValueError(f"{city}攻略需要具体推荐")
        if extended:
            for item in chapter["items"]:
                require_text(item, ("kind", "id", "name"))
            flavors = check_flavors(chapter["items"])
            if "question" in chapter and sum(i["kind"] == "highlight" for i in chapter["items"]) < 2:
                raise ValueError("比较问题至少需要两种重点体验")
        for item in chapter["items"]:
            fields = ("id", "name", "summary", "fit", "tradeoff")
            require_text(item, fields)
            key = item["id"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or key in seen_ids:
                raise ValueError(f"攻略条目 ID 无效或重复：{key}")
            seen_ids.add(key)
            targets = set(item).intersection(entities)
            allowed = {*fields, "source_ids", *entities}
            if extended:
                allowed.update(("kind", "detail", "reminder"))
                require_text(item, {"detail", "reminder"}.intersection(item))
                kind = item["kind"]
                if kind in ("highlight", "experience"):
                    valid = targets <= {"attraction_id", "event_id"}
                elif kind == "restaurant":
                    valid = targets == {"restaurant_id"}
                    allowed.add("flavor_ids")
                elif kind == "dining":
                    valid = targets <= {"meal_id"}
                else:
                    valid = kind in ("area", "flavor", "tip") and not targets
                if not valid:
                    raise ValueError(f"攻略 {key} 的条目类型与关联对象不符")
            if len(targets) > 1 or set(item) - allowed:
                raise ValueError(f"攻略 {key} 有额外字段或多个目标，排程状态须由行程推导")
            ids = checked_sources(item, key, sources)
            if not targets:
                continue
            field = targets.pop()
            target = item[field]
            if not isinstance(target, str) or target not in entities[field] or (field, target) in seen_targets:
                raise ValueError(f"攻略 {key} 的关联对象不存在或重复")
            seen_targets.add((field, target))
            entity = entities[field][target]
            if entity.get("city") and entity["city"] != city:
                raise ValueError(f"攻略 {key} 与关联对象城市不符")
            if field == "restaurant_id" and item["name"] != entity.get("name"):
                raise ValueError(f"攻略 {key} 的分店全名与餐厅不符")
            if extended and field == "restaurant_id":
                if not set(ids).intersection(entity.get("source_ids") or []):
                    raise ValueError(f"攻略 {key} 缺少本分店来源")
                if "flavor_ids" in item:
                    dishes = item["flavor_ids"]
                    if (not isinstance(dishes, list) or not dishes or
                            any(not isinstance(f, str) or f not in flavors or
                                flavors[f] not in (entity.get("signature_dishes") or []) for f in dishes)
                            or len(set(dishes)) != len(dishes)):
                        raise ValueError(f"攻略 {key} 关联菜品须有同城风味和本分店菜单依据")
            if field == "meal_id" and not set(ids).intersection((entity.get("area_dining") or {}).get("source_ids") or []):
                raise ValueError(f"攻略 {key} 缺少对应区域的用餐依据")
            if extended and len(cities) > 1 and not entity.get("city"):
                positions = scheduled[field, target]
                if not positions or not all(pos[3] for pos in positions):
                    raise ValueError(f"多城攻略 {key} 需注明对象或事件城市")
            if target in decisions:
                evidence = decisions[target].get("evidence") or []
                if not any(sid in ids for entry in evidence for sid in entry.get("source_ids") or []):
                    raise ValueError(f"攻略 {key} 缺少关联对象的研究依据")
            for day, number, time, location in scheduled[field, target]:
                if location and location != city:
                    raise ValueError(f"攻略 {key} 与事件城市不符")
                forward[key].append((day, number, time))
                reverse[number].append(item)
    return forward, reverse
