"""Travel questions that can be asked without assuming a particular attraction or merchant."""
from __future__ import annotations

import re
from .travel_needs import excludes_driving

# scene -> (topic, suggested suffix, default ordering, optional cue in the brief)
SCENES = {
    "recent": ("play", "刚回来", "latest", ""),
    "pitfalls": ("play", "旅游避坑", "most_commented", ""),
    "local": ("eat", "本地人吃什么", "most_collected", ""),
    "food_pitfalls": ("eat", "美食避坑", "most_commented", ""),
    "driving": ("play", "自驾停车", "latest", r"自驾|开车|纯电|新能源"),
    "ev": ("play", "新能源自驾充电", "latest", r"纯电|新能源|充电|电动车"),
    "family": ("play", "亲子游", "most_collected", r"亲子|孩子|儿童|小孩|宝宝|带娃"),
    "senior": ("play", "带爸妈", "relevance", r"老人|长辈|父母|爸妈|老年"),
    "accessible": ("play", "无障碍出游", "relevance", r"无障碍|轮椅|少走路"),
    "pet": ("play", "宠物友好", "latest", r"宠物|带狗|带猫|犬|柯基"),
    "rain": ("play", "下雨去哪", "relevance", r"下雨|雨天|阴雨"),
    "stay": ("play", "住哪里方便", "most_commented", r"住宿区域|住哪里"),
    "night": ("eat", "夜宵推荐", "latest", r"夜宵|宵夜"),
    "slow": ("play", "慢旅行", "relevance", r"慢游|慢旅行|慢节奏"),
}


def scene_for(keyword, destination, topic):
    compact = re.sub(r"\s+", "", keyword)
    return next((key for key, (scope, suffix, _, _) in SCENES.items()
                 if scope == topic and compact == re.sub(r"\s+", "", destination) + suffix), None)


def suggested_scenes(brief):
    text = " ".join(str(brief.get(key, "")) for key in ("preferences", "constraints", "travelers", "transport"))
    text += " " + " ".join(n["text"] for n in brief.get("travel_needs", []) if n.get("kind") != "assumption")
    skip = {"driving", "ev"} if excludes_driving(brief) else set()
    return [name for name, (_, _, _, cue) in SCENES.items() if name not in skip and cue and re.search(cue, text)]


def route_gap_queries(route, city):
    """Expand route decisions into bounded queries without inventing route facts."""
    gaps = route.get("xhs_route_gaps", [])
    if not isinstance(gaps, list):
        raise ValueError("xhs_route_gaps 须为数组")
    primary, named = [], []
    for item in gaps:
        if not isinstance(item, dict) or item.get("destination") not in (route.get("cities") or []):
            raise ValueError("小红书路线缺口须关联已确认的目的地城市")
        if item["destination"] != city:
            continue
        gap = {key: value for key, value in item.items() if key != "destination"}
        keywords = gap_keywords(gap)
        if not keywords:
            raise ValueError("小红书路线缺口须提供景区名称，或高速名称、起点与终点")
        base = {key: value for key, value in gap.items() if key not in {"service_area", "heading"}}
        additions = ((base, primary), (gap, named)) if base != gap else ((gap, primary),)
        for target, queries in additions:
            for keyword in gap_keywords(target):
                query = {"topic": "play", "keyword": keyword, "sort_by": "relevance",
                         "search_stage": "detail", "route_gap": {"route_id": route["id"], **target}}
                if query not in queries:
                    queries.append(query)
    if len(primary) + len(named) > 6:
        raise ValueError("每城最多六组小红书路线缺口补搜")
    return primary + named


def gap_keywords(gap):
    fields = {"driving_access": {"place"}, "highway_charging": {"road", "origin", "destination_city"}}
    kind = gap.get("kind")
    values = fields.get(kind) if isinstance(kind, str) else None
    if kind == "highway_charging" and ({"service_area", "heading"} & gap.keys()):
        values = values | {"service_area", "heading"}
    if not values or set(gap) != {"kind", *values} or any(
        not isinstance(gap[key], str) or not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 -]{1,28}", gap[key])
        or gap[key] != gap[key].strip() for key in values
    ):
        return ()
    if kind == "driving_access":
        return (f"{gap['place']} 自驾 通行证", f"{gap['place']} 游客换乘中心 自驾")
    if gap["origin"] == gap["destination_city"]:
        return ()
    if "service_area" in gap:
        if not gap["service_area"].endswith("服务区"):
            return ()
        return (f"{gap['service_area']} {gap['heading']}方向 充电",)
    return (f"{gap['road']} {gap['origin']}到{gap['destination_city']} 服务区 充电",)


def route_gap_match(keyword, gap):
    return (isinstance(gap, dict) and isinstance(gap.get("route_id"), str) and bool(gap["route_id"])
            and keyword in gap_keywords({key: value for key, value in gap.items() if key != "route_id"}))


def route_gap_group(gap):
    if gap["kind"] == "driving_access":
        return f"driving_access:{gap['place']}"
    return f"highway_charging:{gap['road']}:{gap['origin']}→{gap['destination_city']}"
