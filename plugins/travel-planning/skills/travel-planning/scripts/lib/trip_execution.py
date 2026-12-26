"""Review a static itinerary in local time. No route lookup or live availability claims."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .travel_needs import arrival_limit, clock, text, verify_sources
from .trip_budget import budget, budget_summary


def minutes(value):
    if type(value) is not int or value < 0:
        raise ValueError("时间、距离须为非负整数")
    return value


def verify_tasks(planning, events, actions):
    tasks = planning.get("booking_tasks", []) + planning.get("readiness", [])
    if not isinstance(actions, dict) or len(tasks) != len(actions) or set(actions) != {t.get("id") for t in tasks}:
        raise ValueError("办理清单须逐项对应预约和行前检查")
    for task in tasks:
        action = actions[task["id"]]
        if not isinstance(action, dict) or not all(text(action.get(k)) for k in ("by", "owner", "carry", "failure")):
            raise ValueError("办理事项须有计划时间、负责人、所需物品和失败处理")
        eid = task.get("event_id") or action.get("event_id")
        if eid not in events or action.get("event_id", eid) != eid:
            raise ValueError("办理事项须对应本次行程的真实活动")
        day, event = events[eid]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", action["by"]):
            raise ValueError("办理时间须写到当地几点几分")
        when = datetime.fromisoformat(action["by"])
        use = datetime.fromisoformat(day) + timedelta(minutes=arrival_limit(event))
        if when.tzinfo or when > use:
            raise ValueError("办理计划须用当地时间，不能晚于使用时刻")
        deadline = str(task.get("deadline") or "")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?", deadline):
            end = datetime.fromisoformat(deadline if "T" in deadline else deadline + "T23:59")
            if when > end:
                raise ValueError("计划办理时间超过期限")
        session = str(task.get("target_session") or "")
        if re.fullmatch(r"\d{2}:\d{2}", session) and clock(session) < arrival_limit(event):
            raise ValueError("计划到场时间晚于固定预约")
        if task.get("target_date") and task["target_date"] != day:
            raise ValueError("预约日期与使用日期不符")
        task["target_date"] = day


def electric_check(route, event, state, sources, duration):
    distance = route.get("distance_meters")
    if distance is None or not route.get("source_ids"):
        state["left"] = None
        return "缺少有依据的行驶距离，续航待核"
    verify_sources(route["source_ids"], sources)
    distance = minutes(distance)
    stops = event.get("charging_stops", [])
    if not isinstance(stops, list) or any(not isinstance(stop, dict) for stop in stops):
        raise ValueError("补能点须按行驶顺序列出")
    last = 0
    for stop in stops:
        offset = minutes(stop.get("at_meters"))
        if (not last <= offset <= distance or not route.get("id") or stop.get("route_id") != route["id"]
                or not text(stop.get("name")) or stop.get("reachable") is not True):
            raise ValueError("补能点顺序、通行方向或可达性未核准")
        verify_sources(stop.get("source_ids"), sources)
        if not minutes(stop.get("minutes")):
            raise ValueError("须为充电安排停留时间")
        if state["left"] is not None and offset - last > state["left"]:
            raise ValueError(f"剩余可用续航无法到达{stop['name']}")
        state["left"] = state["range"] if state["left"] is not None else None
        last = offset
    if stops and route.get("driving_duration_minutes") is not None:
        required = minutes(route["driving_duration_minutes"]) + minutes(route.get("buffer_minutes", 0))
        required += sum(minutes(s.get("minutes")) for s in stops)
        if required > duration:
            raise ValueError("交通时段容不下驾驶、补能停留和进出缓冲")
    if state["left"] is None:
        return f"约 {distance/1000:.1f} 公里，实际续航或沿途补能条件待核"
    state["left"] -= distance - last
    if state["left"] < 0:
        raise ValueError("纯电路段超过可用续航，须安排同向可达的补能点")
    via = "在" + "、".join(s["name"] for s in stops) + "补足电量" if stops else "途中不补能"
    return f"按{via}估算，到达余量约 {state['left']/1000:g} 公里，充电状态需临行复核"


def elapsed_minutes(day, start, finish_day, end, event, route):
    departure = datetime.combine(day, datetime.min.time()) + timedelta(minutes=start)
    arrival = datetime.combine(finish_day, datetime.min.time()) + timedelta(minutes=end)
    zones = [event.get(k) or route.get(k) for k in ("departure_timezone", "arrival_timezone")]
    if zones[0] != zones[1]:
        if not all(isinstance(z, str) and z for z in zones):
            return None
        try:
            departure = departure.replace(tzinfo=ZoneInfo(zones[0]))
            arrival = arrival.replace(tzinfo=ZoneInfo(zones[1]))
        except (ValueError, ZoneInfoNotFoundError):
            return None
        if any(t.utcoffset() != t.replace(fold=1).utcoffset() for t in (departure, arrival)):
            return None
    return int((arrival - departure).total_seconds() // 60)


def review_days(data, config, sources):
    planning = data["planning"]
    routes = {r["id"]: r for k in ("transport_edges", "intercity_options") for r in planning.get(k, [])}
    usable = config.get("usable_range_km")
    full = minutes(usable) * 1000 if usable is not None else None
    if full == 0:
        raise ValueError("可用续航须大于零，未知时省略")
    battery = {"range": full, "left": full}
    result, previous, events = [], None, {}
    for day in data["days"]:
        current = date.fromisoformat(day["date"])
        row = dict(date=day["date"], transport=0, rest=0, longest=0, walking=0, unknown_walk=[],
                   connections=[], energy=[], checks=[], free=not day.get("events"))
        active = 0
        for e in day.get("events", []):
            if not text(e.get("id")):
                raise ValueError("启用执行检查的活动须有唯一 ID")
            title = e.get("title") or e["id"]
            if e["id"] in events:
                raise ValueError("行程事件 ID 重复")
            events[e["id"]] = day["date"], e
            route = routes.get(e.get("route_id"), {})
            start = clock(e.get("time"))
            until = arrival_limit(e)
            end = clock(e.get("end_time"))
            finish_date = date.fromisoformat(e.get("end_date") or route.get("arrival_date") or day["date"])
            travel = e["type"] == "transport"
            if previous:
                prev_date, prev_end, prev_title = previous
                gap = (current - prev_date).days * 1440 + until - prev_end
                required = minutes(e.get("transfer_minutes", 0))
                if gap < required:
                    raise ValueError(f"{prev_title} → {title} 仅余 {gap} 分钟，无法满足到场或转乘缓冲 {required} 分钟")
                if prev_date == current and (required or e.get("arrive_by") or e.get("connection_note")):
                    row["connections"].append(dict(name=title, gap=gap, required=required,
                                                   note=e.get("connection_note", "")))
            previous = finish_date, end, title
            duration = elapsed_minutes(current, start, finish_date, end, e, route)
            if duration is None:
                row["checks"].append(f"{title} 跨时区，按两地当地时钟复核，未计入时长")
                if config.get("max_active_minutes") is not None:
                    raise ValueError("时区不明，无法确认连续活动上限")
                duration = 0
                if travel:
                    row["unknown_walk"].append(title)
                    if e.get("electric") or "纯电" in str(route.get("mode", "")):
                        battery["left"] = None
                        row["energy"].append(f"{title} · 行车时间与补能均待核")
                    continue
            elif duration < 0:
                raise ValueError("结束时间早于开始，跨日须标抵达日期")
            if travel:
                minimum = route.get("door_to_door_minutes")
                if minimum is not None and duration < minimum:
                    raise ValueError(f"{title} 少于门到门时间")
                row["transport"] += duration
                if minimum is None:
                    row["checks"].append(f"{title} 的门到门耗时待核")
                if e.get("electric") or "纯电" in str(route.get("mode", "")):
                    row["energy"].append(f"{title} · " + electric_check(route, e, battery, sources, duration))
            if e["type"] == "rest":
                row["rest"] += duration
                active = 0
            else:
                active += duration
                row["longest"] = max(active, row["longest"])
            if "walk_meters" in e:
                verify_sources(e.get("walk_source_ids"), sources)
                row["walking"] += minutes(e["walk_meters"])
            elif e.get("walk_unknown") or (config.get("max_walk_meters") is not None and e["type"] != "rest"):
                row["unknown_walk"].append(e.get("walk_unknown") or title)
            if e.get("time_risk"):
                row["checks"].append(e["time_risk"])
        for key, metric, label in (("max_walk_meters", "walking", "步行距离"),
                                   ("max_active_minutes", "longest", "连续活动时长")):
            if config.get(key) is not None and row[metric] > minutes(config[key]):
                raise ValueError(f"{day['date']} 已排{label}超过用户上限")
        result.append(row)
    verify_tasks(planning, events, config.get("actions", {}))
    return result


def execution_review(data):
    """Refresh the assembled or renderer-owned copy. Never use the cover as a price source."""
    planning = data.get("planning") or {}
    if "execution" not in planning:
        return None
    config = planning["execution"]
    if not isinstance(config, dict) or config.get("version") != 1:
        raise ValueError("行程执行检查须使用第 1 版")
    sources = {s["id"]: s for s in data.get("sources", [])}
    days = review_days(data, config, sources)
    amounts = budget(data["days"], config)
    for row in amounts["rows"]:
        if row.get("sources"):
            verify_sources(row["sources"], sources)
    data["trip"]["budget"] = budget_summary(amounts)
    return {"budget": amounts, "days": days}
