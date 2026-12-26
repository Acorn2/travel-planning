"""Render notebook views, daily events and portable print content."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import research_evidence

from .render_execution import day_check, action_details, portable_budget
from .render_common import (
    TYPES, actionable_reservation, amap_restaurant_actions, area_meal_facts, dining_fallback_text,
    esc, first_event_visual, food_walk_lines, is_amap_restaurant_action, is_routine_event,
    merge_actions, render_actions, render_admission_panel, render_checkpoints,
    render_community_refs, render_cost_items, render_event_images, render_facts, render_list,
    render_meal_candidates, render_route_handoff, render_visual, render_weather_badge,
    transport_mode_display_name, traveler_status,
)


def render_inventory_refs(
    candidate: dict[str, Any] | None,
    snapshots: dict[str, dict[str, Any]],
) -> str:
    if not candidate:
        return ""
    rows = []
    for ref in candidate.get("inventory_refs") or []:
        snapshot = snapshots.get(str(ref.get("snapshot_id") or "")) or {}
        item = next(
            (
                value for value in snapshot.get("items") or []
                if str(value.get("offer_id") or "") == str(ref.get("offer_id") or "")
            ),
            {},
        )
        if not snapshot or not item:
            continue
        provider = snapshot.get("provider") or {}
        freshness = snapshot.get("freshness") or {}
        price = item.get("price") or {}
        price_text = price.get("display")
        if not price_text and price.get("amount") is not None:
            price_text = f'{price.get("currency") or ""} {price.get("amount")}'.strip()
        link = item.get("action_link")
        action = (
            f'<a href="{esc(link)}" target="_blank" rel="noopener noreferrer">查看供应商结果 ↗</a>'
            if link else ""
        )
        rows.append(
            f'''<li><strong>{esc(provider.get("name"))} · {esc(item.get("name"))}</strong>
            <span>{esc(price_text or "本次未返回可解析价格")} · 查询于 {esc(freshness.get("checked_at"))}</span>
            <small>有效至 {esc(freshness.get("expires_at"))} · 下单前重新核验</small>{action}</li>'''
        )
    if not rows:
        return ""
    return f'<details class="inventory-proof"><summary>报价与核验依据</summary><ul>{"".join(rows)}</ul></details>'


def overview_fact(label: str, value: Any) -> str:
    """Render one compact, labeled fact for the overview table."""
    if value is None or value == "" or value == []:
        return ""
    if isinstance(value, list):
        value = "、".join(str(item) for item in value if item)
    if not value:
        return ""
    return f'<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>'


def overview_location(
    event: dict[str, Any],
    route: dict[str, Any] | None,
    meal: dict[str, Any] | None,
    restaurants: dict[str, dict[str, Any]],
    lodging: dict[str, Any] | None,
) -> tuple[str, str]:
    """Choose the concrete place a traveler needs to recognize at a glance."""
    kind = str(event.get("type") or "note")
    if kind == "food_walk":
        return str(event.get("title") or "逛吃"), str(((event.get("food_walk") or {}).get("entry") or {}).get("physical_address") or "")
    if kind == "transport" and route:
        return (
            f'{route.get("from") or "起点"} → {route.get("to") or "终点"}',
            str(route.get("departure_station") or route.get("arrival_station") or ""),
        )
    if kind == "meal" and meal:
        if meal.get("mode") == "area":
            area = meal.get("area_dining") or {}
            return str(area.get("name") or meal.get("name")), str(area.get("physical_address") or "")
        restaurant = restaurants.get(str(meal.get("selected_candidate_id") or "")) or {}
        return (
            str(restaurant.get("name") or event.get("title") or "用餐点"),
            str((restaurant.get("location") or {}).get("physical_address") or event.get("subtitle") or ""),
        )
    if kind == "lodging" and lodging:
        location = lodging.get("location") or {}
        return (
            str(lodging.get("name") or lodging.get("hotel_name") or event.get("title") or "住宿"),
            str(location.get("physical_address") or lodging.get("area") or event.get("area") or ""),
        )
    return (
        str(event.get("title") or "未命名安排"),
        str(event.get("area") or event.get("subtitle") or ""),
    )


def render_overview_event(
    event: dict[str, Any],
    attraction: dict[str, Any] | None,
    route: dict[str, Any] | None,
    meal: dict[str, Any] | None,
    restaurants: dict[str, dict[str, Any]],
    restaurant_snapshots: dict[str, dict[str, Any]],
    meal_route_evaluations: dict[str, dict[str, Any]],
    lodging: dict[str, Any] | None,
) -> str:
    """Render a dense three-column row whose facts adapt to the event type."""
    kind = str(event.get("type") or "note")
    label, _ = TYPES.get(kind, TYPES["note"])
    location, address = overview_location(event, route, meal, restaurants, lodging)
    facts: list[str] = []
    if kind == "attraction":
        execution = event.get("execution") or {}
        checkpoints = execution.get("checkpoints") or []
        checkpoint_text = " → ".join(
            f'{point.get("time")} {point.get("name")}' if point.get("time") else str(point.get("name") or "")
            for point in checkpoints if point.get("name")
        )
        admission = event.get("admission") or {}
        facts.extend([
            overview_fact("特色", (attraction or {}).get("seasonal_highlights") or event.get("subtitle")),
            overview_fact("游览", checkpoint_text),
            overview_fact("开放", " · ".join(str(value) for value in [admission.get("opening_hours"), f'停止入场 {admission.get("last_entry")}' if admission.get("last_entry") else ""] if value)),
            overview_fact("入口", (execution.get("entry") or {}).get("name") or event.get("entrance")),
            overview_fact("离开", " · ".join(str(value) for value in [(execution.get("exit") or {}).get("name"), f'最晚 {execution.get("leave_by")}' if execution.get("leave_by") else ""] if value)),
            overview_fact("预约", admission.get("reservation_method") or event.get("reservation")),
            overview_fact("费用", event.get("cost_summary") or event.get("cost")),
            overview_fact("备选", execution.get("fallback")),
        ])
    elif kind == "transport" and route:
        facts.extend([
            overview_fact("方式", transport_mode_display_name(route.get("mode") or event.get("transport_mode"))),
            overview_fact("线路", route.get("route") or route.get("service_or_train")),
            overview_fact("门到门", route.get("door_to_door_duration") or event.get("duration")),
            overview_fact("费用", route.get("cost") or route.get("fare") or event.get("cost_summary") or event.get("cost")),
            overview_fact("备选", route.get("fallback")),
        ])
    elif kind == "meal" and meal and meal.get("mode") == "area":
        facts.extend(overview_fact(label, value) for label, value in area_meal_facts(meal))
    elif kind == "meal" and meal:
        selected_id = str(meal.get("selected_candidate_id") or "")
        restaurant = restaurants.get(selected_id) or {}
        candidate = next(
            (item for item in meal.get("candidates") or [] if str(item.get("restaurant_id") or "") == selected_id),
            {},
        )
        snapshot = restaurant_snapshots.get(str(candidate.get("snapshot_id") or "")) or {}
        evaluation = meal_route_evaluations.get(str(candidate.get("route_evaluation_id") or "")) or {}
        per_person = next(
            (signal.get("per_person") for signal in snapshot.get("platform_signals") or [] if signal.get("per_person")),
            None,
        )
        facts.extend([
            overview_fact("特色", restaurant.get("signature_dishes")),
            overview_fact("菜系", restaurant.get("cuisine")),
            overview_fact("人均", per_person),
            overview_fact("营业", (snapshot.get("operations") or {}).get("opening_hours")),
            overview_fact("绕行", f'约 {evaluation.get("detour_minutes")} 分钟' if evaluation.get("detour_minutes") is not None else None),
        ])
    elif kind == "lodging" and lodging and lodging.get("kind") == "area":
        facts.extend(overview_fact(label, value) for label, value in lodging_area_facts(lodging))
    elif kind == "lodging" and lodging:
        occupancy = lodging.get("requested_occupancy") or {}
        occupancy_text = " · ".join(
            str(value) for value in [
                f'{occupancy.get("adults")}人' if occupancy.get("adults") else "",
                f'{occupancy.get("rooms")}间' if occupancy.get("rooms") else "",
                occupancy.get("bed_type") or lodging.get("bed_type"),
                f'{lodging.get("nights")}晚' if lodging.get("nights") else "",
            ] if value
        )
        facts.extend([
            overview_fact("入住", occupancy_text or event.get("duration")),
            overview_fact("价格", lodging.get("price") or event.get("cost_summary") or event.get("cost")),
            overview_fact("行李", lodging.get("luggage_storage")),
            overview_fact("下一站", lodging.get("next_stop_duration")),
        ])
    else:
        facts.extend([
            overview_fact("安排", event.get("subtitle")),
            overview_fact("时长", event.get("duration")),
            overview_fact("要点", event.get("details")),
            overview_fact("提醒", event.get("tips")),
            overview_fact("费用", event.get("cost_summary") or event.get("cost")),
        ])
    time_text = f'<strong>{esc(event.get("time") or "—")}</strong>'
    if event.get("end_time"):
        time_text += f'<span>{esc(event.get("end_time"))}</span>'
    return f'''<tr class="overview-event overview-{esc(kind)}">
      <td class="overview-time">{time_text}</td>
      <td class="overview-place"><span class="overview-type">{esc(label)}</span><strong>{esc(location)}</strong>{f'<small>{esc(address)}</small>' if address else ''}</td>
      <td><dl class="overview-facts">{"".join(facts)}</dl></td>
    </tr>'''


def render_overview(
    days: list[dict[str, Any]],
    attractions: dict[str, dict[str, Any]],
    routes: dict[str, dict[str, Any]],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    restaurant_snapshots: dict[str, dict[str, Any]],
    meal_route_evaluations: dict[str, dict[str, Any]],
    lodgings: dict[str, dict[str, Any]],
) -> str:
    """Render the secondary, print-friendly overview of the full itinerary."""
    bodies = []
    for index, day in enumerate(days):
        heading_id = f"overview-day-{index}"
        day_meta = " · ".join(
            str(value) for value in [day.get("label") or f"D{index + 1}", day.get("date"), day.get("title") or day.get("theme")] if value
        )
        summary = " · ".join(str(value) for value in [day.get("summary"), day.get("weather"), day.get("cost_summary")] if value)
        rows = []
        for event in day.get("events") or []:
            rows.append(render_overview_event(
                event,
                attractions.get(str(event.get("attraction_id") or "")),
                routes.get(str(event.get("route_id") or "")),
                meals.get(str(event.get("meal_id") or "")),
                restaurants,
                restaurant_snapshots,
                meal_route_evaluations,
                lodgings.get(str(event.get("lodging_id") or "")),
            ))
        bodies.append(f'''<tbody aria-labelledby="{heading_id}">
          <tr class="overview-day-row"><th id="{heading_id}" colspan="3"><strong>{esc(day_meta)}</strong>{f'<span>{esc(summary)}</span>' if summary else ''}</th></tr>
          {''.join(rows) if rows else '<tr><td colspan="3" class="overview-empty">这一天还没有安排。</td></tr>'}
        </tbody>''')
    return f'''<section class="itinerary-overview" id="overview-view" data-itinerary-view="overview" aria-labelledby="overview-heading">
      <header class="overview-heading"><span class="eyebrow">紧凑版</span><h2 id="overview-heading">行程一览</h2><p>按时间、地点与执行要点汇总；左右滑动可查看完整表格。</p></header>
      <div class="overview-table-wrap" role="region" aria-label="行程一览表" tabindex="0"><table class="overview-table">
        <colgroup><col class="overview-time-col"><col class="overview-place-col"><col></colgroup>
        <thead><tr><th scope="col">时间</th><th scope="col">地点</th><th scope="col">关键信息</th></tr></thead>{''.join(bodies)}
      </table></div>
    </section>'''


def render_route_overview(
    days: list[dict[str, Any]],
    daily_routes: list[dict[str, Any]],
) -> str:
    """Show ordered stops without implying one navigation mode for the day."""
    routes_by_date = {
        str(route["date"]): route for route in daily_routes
        if route.get("date") and len(route.get("stops") or []) >= 2
    }
    day_sections = []
    for index, day in enumerate(days):
        route = routes_by_date.get(str(day.get("date") or ""))
        stops = (route or {}).get("stops") or []
        stop_items = []
        for number, stop in enumerate(stops, 1):
            arrival = stop.get("arrival_mode") if number > 1 else ""
            arrival_html = f'<span class="route-stop-mode">到达方式：{esc(arrival)}</span>' if arrival else ""
            note_html = f'<small>{esc(stop.get("note"))}</small>' if stop.get("note") else ""
            stop_items.append(
                f'<li><span class="route-stop-number">{number}</span><div><strong>{esc(stop.get("name") or f"第{number}站")}</strong>'
                f'{arrival_html}{note_html}'
                '</div></li>'
            )
        route_html = (
            f'<section class="route-sequence"><h4>{esc(route.get("title") or "当天停靠顺序")}</h4>'
            f'<ol class="route-stop-list" aria-label="当天停靠顺序">{"".join(stop_items)}</ol>'
            f'<p>{esc(route.get("assumption") or "各段交通方式以详细行程和现场指引为准。")}</p></section>'
            if route else ""
        )
        heading_id = f"route-day-{index}-heading"
        day_meta = " · ".join(
            str(value) for value in [day.get("label") or f"D{index + 1}", day.get("date")] if value
        )
        stop_count = len(stops)
        count_text = f"{stop_count} 个停靠点" if route_html else "暂无停靠点"
        day_sections.append(f'''<section class="route-day" aria-labelledby="{heading_id}">
          <header class="route-day-heading"><div><span class="eyebrow">{esc(day_meta)}</span><h3 id="{heading_id}">{esc(day.get("title") or day.get("theme") or "当日路线")}</h3></div><span>{esc(count_text)}</span></header>
          {route_html if route_html else '<p class="route-day-empty">当天没有可展示的停靠顺序。</p>'}
        </section>''')
    return f'''<section class="itinerary-routes" id="route-view" data-itinerary-view="routes" aria-labelledby="route-heading">
      <header class="route-view-heading"><span class="eyebrow">按天查看</span><h2 id="route-heading">停靠顺序</h2><p>按当天执行顺序查看地点；导航时从详细行程打开单段目的地。</p></header>
      {''.join(day_sections) if day_sections else '<p class="route-day-empty">当前行程还没有可展示的停靠顺序。</p>'}
    </section>'''


def day_highlights(
    day: dict[str, Any],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    routes: dict[str, dict[str, Any]],
) -> list[str]:
    stops = []
    for event in day.get("events") or []:
        if is_routine_event(event):
            continue
        kind = event.get("type")
        if kind == "transport":
            route = routes.get(str(event.get("route_id") or "")) or {}
            if str(route.get("mode") or "").lower() not in {"flight", "train", "rail"}:
                continue
        if kind == "note" and not event.get("choice"):
            continue
        title = str(event.get("title") or "")
        if title and (event.get("choice") or {}).get("priority") == "optional":
            title = f"可省略 · {title}"
        if kind == "meal":
            meal = meals.get(str(event.get("meal_id") or "")) or {}
            restaurant = restaurants.get(str(meal.get("selected_candidate_id") or "")) or {}
            title = restaurant.get("name") or title
        if title and (not stops or stops[-1] != title):
            stops.append(title)
    return stops


def day_focus_items(
    day: dict[str, Any],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """Show actual experiences and food choices before routine itinerary steps."""
    experiences: list[str] = []
    food: list[str] = []
    for event in day.get("events") or []:
        kind = event.get("type")
        title = str(event.get("title") or "").strip()
        if kind == "attraction" and title:
            experiences.append(title)
        elif kind == "rest" and title and re.search(r"散步|漫步|慢逛|逛街|徒步|公园|喝茶|骑行|游览|博物馆|展览", title):
            experiences.append(re.sub(r"^睡到自然醒[，,]\s*", "", title))
        elif kind == "meal":
            meal = meals.get(str(event.get("meal_id") or "")) or {}
            restaurant = restaurants.get(str(meal.get("selected_candidate_id") or "")) or {}
            name = str(restaurant.get("name") or title).strip()
            meal_type = str(meal.get("meal_type") or "").strip()
            if name:
                food.append(f"{meal_type}：{name}" if meal_type and not name.startswith(meal_type) else name)
        elif kind == "food_walk":
            walk = event.get("food_walk") or {}
            for item in walk.get("food_items") or []:
                name = str(item.get("name") or "").strip()
                if name:
                    food.append(name)
        elif kind == "note" and title and event.get("choice"):
            prefix = "可省略 · " if event["choice"]["priority"] == "optional" else ""
            experiences.append(prefix + title)
        elif kind == "note" and title and re.search(r"早餐|午餐|晚餐|简餐|小吃|用餐|吃饭|餐厅", title):
            food.append(title)

    if not food:
        for event in day.get("events") or []:
            for item in event.get("cost_items") or []:
                name = str(item.get("name") or "").replace("预算估算", "").strip()
                if item.get("kind") == "meal" and re.search(r"早餐|午餐|晚餐|简餐|小吃|用餐", name):
                    food.append(name)

    if not experiences:
        transports = [str(event.get("title") or "") for event in day.get("events") or [] if event.get("type") == "transport"]
        if any("返" in title for title in transports):
            experiences.append("返程日，留足路上休息")
        elif transports:
            experiences.append("抵达日，不安排景点")
        else:
            experiences.append("当天无固定景点，按体力自由安排")
    return list(dict.fromkeys(experiences)), list(dict.fromkeys(food))


def render_handbook_overview(
    days: list[dict[str, Any]],
    booking_tasks: dict[str, dict[str, Any]],
    full_overview: str,
    route_overview: str,
    notebook_route: str = "",
    route_notes: str = "",
) -> str:
    summaries = []
    for index, day in enumerate(days):
        events = day.get("events") or []
        tasks = [booking_tasks[task_id] for event in events for task_id in event.get("booking_task_ids") or [] if task_id in booking_tasks]
        reminder = "；".join(str(task.get("title") or "预约需提前办理") for task in tasks)
        timing = "–".join(str(value) for value in [events[0].get("time") if events else None, (events[-1].get("end_time") or events[-1].get("time")) if events else None] if value)
        summaries.append(f'''<article class="handbook-day">
          <span class="handbook-day-number" aria-hidden="true">{index + 1:02d}</span><div class="handbook-day-content">
          <div class="handbook-day-meta"><span class="eyebrow">{esc(day.get("label") or f"D{index + 1}")} · {esc(day.get("date"))}</span><small>{esc(timing)}</small></div>
          <h3>{esc(day.get("title") or day.get("theme") or "当日安排")}</h3>
          {f'<p>{esc(day.get("summary"))}</p>' if day.get("summary") else ''}
          {f'<p class="day-reminder"><b>提前准备</b>{esc(reminder)}</p>' if reminder else ''}
          <a class="day-open-link" href="#day-{index}" data-day-target="day-{index}">查看当天安排 ↗</a>
          <label class="day-open-fallback" for="itinerary-view-detail">查看每日行程 ↗</label></div>
        </article>''')
    full_overview = full_overview.replace('id="overview-view" data-itinerary-view="overview"', 'id="full-overview"')
    route_overview = route_overview.replace(' data-itinerary-view="routes"', '')
    return f'''<section class="handbook-overview" id="overview-view" data-itinerary-view="overview" aria-labelledby="handbook-heading">
      <header class="overview-heading"><span class="chapter-number">03 / THE ROUTE</span><h2 id="handbook-heading">把旅程摊开看</h2><p>先看每天的主题与节奏，再决定从哪天读起。</p></header>
      {route_notes}<div class="notebook-section">{notebook_route}</div>
      <div class="handbook-days">{"".join(summaries)}</div>
      <a class="preparation-shortcut day-open-link" href="#prepare-view" data-open-view="prepare">查看订票、住宿与预约准备 →</a>
      <label class="preparation-shortcut day-open-fallback" for="itinerary-view-prepare">查看订票、住宿与预约准备 →</label>
      <details class="reference-details"><summary>查看完整行程表</summary>{full_overview}</details>
      <details class="reference-details"><summary>查看完整停靠顺序</summary>{route_overview}</details>
    </section>'''


def visual_for_event(event: dict[str, Any], visuals: dict[str, Any]) -> dict[str, Any]:
    assets = visuals.get("experiences") or {}
    return assets.get(str(event.get("id") or "")) or assets.get(str(event.get("title") or "")) or first_event_visual([{"events": [event]}])


def visual_for_day(day: dict[str, Any], visuals: dict[str, Any]) -> dict[str, Any]:
    asset = (visuals.get("days") or {}).get(str(day.get("date") or ""))
    if asset:
        return asset
    for event in day.get("events") or []:
        asset = visual_for_event(event, visuals)
        if asset:
            return asset
    return {}


def notebook_day_link(index: int, text: str = "翻到这一天") -> str:
    return f'<a class="notebook-day-link day-open-link" href="#day-{index}" data-day-target="day-{index}">{esc(text)} <span aria-hidden="true">↗</span></a><label class="day-open-fallback notebook-day-link" for="itinerary-view-detail">查看每日行程 ↗</label>'


def render_notebook_route(days: list[dict[str, Any]], visuals: dict[str, Any], meals: dict[str, Any], restaurants: dict[str, Any]) -> str:
    tickets = []
    for index, day in enumerate(days):
        experiences, _ = day_focus_items(day, meals, restaurants)
        # Use original titles and summaries; no invented route, transport or pace.
        title = day.get("title") or day.get("theme") or f"第 {index + 1} 天"
        summary = day.get("summary") or " · ".join(experiences)
        media = render_visual(visual_for_day(day, visuals), "route-scenery", source_link=False)
        tickets.append(f'<li><a class="route-ticket day-open-link{ "" if media else " text-only"}" href="#day-{index}" data-day-target="day-{index}"><span class="route-day">D{index + 1}</span><div><small>{esc(day.get("date"))}</small><h3>{esc(title)}</h3><p>{esc(summary)}</p></div>{media}<span class="ticket-arrow" aria-hidden="true">↗</span></a><label class="day-open-fallback" for="itinerary-view-detail">查看每日行程 ↗</label></li>')
    columns = min(5, max(1, len(days)))
    return f'<ol class="notebook-route{ " route-many" if len(days) > 5 else ""}" style="--route-columns:{columns}" aria-label="{len(days)}日行程示意">{"".join(tickets)}</ol><div class="route-footnote"><span>行程顺序示意，非导航地图</span><span>点一天，查看具体安排</span></div>'


def render_day_postcard(day: dict[str, Any], index: int, visuals: dict[str, Any], highlights: list[str], booking_tasks: dict[str, Any]) -> str:
    media = render_visual(visual_for_day(day, visuals), "day-postcard-media")
    # Without an illustration keep the original day heading instead of duplicating it.
    if not media:
        return ""
    tasks = [booking_tasks[task_id] for event in day.get("events") or [] for task_id in event.get("booking_task_ids") or [] if task_id in booking_tasks]
    reminder = "；".join(str(task.get("title") or "") for task in tasks if task.get("title"))
    reminder_html = f'<p class="day-important">出发前：{esc(reminder)}</p>' if reminder else ""
    return f'<aside class="day-postcard" aria-label="D{index + 1} 每日旅行摘要">{media}<div class="day-postcard-copy"><span class="notebook-kicker">D{index + 1} / 今日手账</span><h3>{esc(day.get("title") or day.get("theme") or "今日安排")}</h3><p>{esc(day.get("summary") or " → ".join(highlights))}</p>{reminder_html}</div></aside>'


def render_destination_guide(guide, links, sources):
    if not guide:
        return ""
    chapters = []
    for chapter in guide["cities"]:
        cards = []
        for index, item in enumerate(chapter["items"], 1):
            positions = links.get(item["id"], [])
            status = "已安排" if positions else "本次未安排"
            dates = " · ".join(dict.fromkeys(f"D{day}" for day, _, _ in positions))
            jump = "".join(
                f'<a class="day-open-link guide-jump" href="#event-{number}">查看第 {day} 天 {esc(time)} 的安排 ↗</a>'
                f'<label class="day-open-fallback guide-jump" for="itinerary-view-detail">前往每日行程 · 第 {day} 天 {esc(time)}</label>'
                for day, number, time in positions
            )
            refs = "".join(
                f'<li><a href="{esc(sources[sid]["url"])}" rel="noopener noreferrer" target="_blank">'
                f'{esc(sources[sid]["title"])} ↗</a> · {esc(sources[sid]["checked_at"][:10])}</li>'
                for sid in dict.fromkeys(item["source_ids"])
            )
            cards.append(f'''<article id="guide-{esc(item["id"])}" tabindex="-1"
              class="guide-option{' guide-chosen' if positions else ''}">
              <header><span class="guide-index">{index:02}</span><span>{status}{' · ' + dates if dates else ''}</span></header>
              <h3>{esc(item["name"])}</h3><p>{esc(item["summary"])}</p>
              <p class="guide-fit"><b>适合</b>{esc(item["fit"])}</p>
              <p class="guide-reason">{esc(item["tradeoff"])}</p>
              <footer>{jump}<details><summary>查看依据</summary><ul>{refs}</ul></details></footer>
            </article>''')
        chapters.append(f'''<section class="destination-guide">
          <span class="notebook-kicker">{esc(chapter["city"])} · 目的地攻略</span>
          <h2>{esc(chapter["headline"])}</h2><p class="guide-intro">{esc(chapter["intro"])}</p>
          <div class="guide-options">{"".join(cards)}</div>
        </section>''')
    return "".join(chapters)


def render_trip_focus(
    days: list[dict[str, Any]],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    planning: dict[str, Any] | None = None,
    visuals: dict[str, Any] | None = None,
    guide: str = "",
) -> str:
    visuals, planning = visuals or {}, planning or {}
    experiences: list[tuple[int, dict[str, Any]]] = []
    secondary: list[tuple[int, dict[str, Any]]] = []
    foods: dict[str, tuple[int | None, str]] = {}
    for index, day in enumerate(days):
        chosen = []
        day_experiences, _ = day_focus_items(day, meals, restaurants)
        for event in day.get("events") or []:
            if event.get("type") == "attraction" or event.get("title") in day_experiences:
                chosen.append((index, event))
            if event.get("type") == "food_walk":
                for item in (event.get("food_walk") or {}).get("food_items") or []:
                    name = str(item.get("name") or "").strip()
                    if name:
                        foods.setdefault(name, (index, str(item.get("note") or item.get("summary") or "")))
        if chosen:
            experiences.append(chosen[0])
            secondary.extend(chosen[1:])
    for item in planning.get("food_highlights") or []:
        name = str(item.get("name") or "").strip()
        if name:
            # Preserve parentheses containing candidate status and source limitations.
            day_index = None
            for index, day in enumerate(days):
                for event in day.get("events") or []:
                    meal = meals.get(str(event.get("meal_id") or "")) or {}
                    restaurant = restaurants.get(str(meal.get("selected_candidate_id") or "")) or {}
                    restaurant_name = str(restaurant.get("name") or "").strip()
                    if restaurant_name and re.split(r"[（(]", name)[0].strip() == re.split(r"[（(]", restaurant_name)[0].strip():
                        day_index = index
                        break
                if day_index is not None:
                    break
            foods.setdefault(name, (day_index, str(item.get("summary") or "")))
    if not foods:
        for index, day in enumerate(days):
            for name in day_focus_items(day, meals, restaurants)[1]:
                foods.setdefault(name, (index, ""))
    stories = []
    seen = set()
    attractions = {str(item.get("id")): item for item in planning.get("attractions") or []}
    for index, event in experiences + secondary:
        identity = event.get("attraction_id") or event.get("id") or event.get("title")
        if identity in seen:
            continue
        seen.add(identity)
        media = render_visual(visual_for_event(event, visuals), "story-media")
        attraction = attractions.get(str(event.get("attraction_id") or "")) or {}
        summary = event.get("subtitle") or attraction.get("summary") or ""
        if event.get("type") != "attraction":
            summary = summary or (event.get("details") or [""])[0]
        tips = event.get("tips") or [] if event.get("type") != "attraction" else []
        note = str(tips[0]) if tips else ""
        if event.get("type") == "attraction":
            checkpoints = (event.get("execution") or {}).get("checkpoints") or []
            names = [str(point["name"]) for point in checkpoints if point.get("name") and point.get("kind") not in {"entry", "exit"}]
            summary = " → ".join(names) or summary
            note = str(checkpoints[0].get("instruction") or "") if checkpoints else ""
        note_html = f'<div class="story-note">{esc(note)}</div>' if note else ""
        stories.append(f'<article class="notebook-story{ "" if media else " text-only"}">{media}<div class="story-copy"><span class="story-number">{len(stories) + 1:02d} / D{index + 1}</span><h3>{esc(event.get("title"))}</h3>{f"<p>{esc(summary)}</p>" if summary else ""}{note_html}{notebook_day_link(index)}</div></article>')
        if len(stories) == 3:
            break
    stickers = []
    food_assets = visuals.get("food_items") or {}
    ordered_foods = sorted(foods.items(), key=lambda item: not bool(food_assets.get(item[0])))
    primary_foods, remaining_foods = ordered_foods[:4], ordered_foods[4:]
    for name, (index, note) in primary_foods:
        media = render_visual((visuals.get("food_items") or {}).get(name) or {}, "sticker-picture")
        link = notebook_day_link(index, "查看吃法与地点") if index is not None else '<a class="notebook-day-link day-open-link" href="#detail-view" data-open-view="detail">查看每日用餐 ↗</a><label class="day-open-fallback notebook-day-link" for="itinerary-view-detail">查看每日用餐 ↗</label>'
        stickers.append(f'<article class="food-sticker">{media}<span class="sticker-day">{f"D{index + 1} · " if index is not None else ""}行程餐饮线索</span><h3>{esc(name)}</h3>{f"<p>{esc(note)}</p>" if note else ""}{link}</article>')
    food_media = render_visual(visuals.get("food") or {}, "food-collection-media") if stickers else ""
    more_food = '<details class="food-more"><summary>更多餐饮线索</summary><ul>' + "".join(f'<li><strong>{esc(name)}</strong>{f"<p>{esc(note)}</p>" if note else ""}{notebook_day_link(index, "查看当天用餐") if index is not None else ""}</li>' for name, (index, note) in remaining_foods) + '</ul></details>' if remaining_foods else ""
    return f'''<section id="focus-view" data-itinerary-view="focus" aria-labelledby="focus-heading">{guide}
      <section class="notebook-section"><header class="notebook-section-head"><div><span class="notebook-kicker">01 / 把旅程摊开</span><h2 id="focus-heading">{len(days)}天，一页页走过</h2><p>先看看每天的主题，再翻到当天查看时间、地点与准备。</p></div></header>{render_notebook_route(days, visuals, meals, restaurants)}</section>
      <section class="notebook-section" aria-labelledby="notebook-experiences"><header class="notebook-section-head"><div><span class="notebook-kicker">02 / 值得期待的体验</span><h2 id="notebook-experiences">这趟旅行，想这样度过</h2></div></header><div class="notebook-stories">{"".join(stories) or '<p>游玩安排可在每日行程查看。</p>'}</div></section>
      <section class="notebook-section notebook-food" aria-labelledby="food-heading"><header class="notebook-section-head"><div><span class="notebook-kicker">03 / 地方风味贴纸册</span><h2 id="food-heading">把当地的味道，夹进手账</h2><p>候选与待确认事项沿用原行程记录，具体安排见对应日期。</p></div></header>{food_media}<div class="food-stickers">{"".join(stickers) or '<p>当前未列出餐饮线索，需补充用餐安排。</p>'}</div>{more_food}</section>
      <div class="notebook-closing"><p>把需要确认的事，提前办好。</p><a class="day-open-link" href="#prepare-view" data-open-view="prepare">翻到出发准备 ↗</a><label class="day-open-fallback" for="itinerary-view-prepare">查看出发准备 ↗</label></div>
    </section>'''


def preparation_sort_key(task: dict[str, Any]) -> tuple[str, int]:
    value = str(task.get("next_action_at") or task.get("sales_open_at") or task.get("deadline") or "")
    iso = re.search(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?", value)
    month_days = re.findall(r"(\d{1,2})月(\d{1,2})日", value)
    target = str(task.get("target_date") or "")
    if iso:
        when = iso.group()
    elif month_days and re.match(r"\d{4}-", target):
        when = min(f"{target[:4]}-{int(month):02d}-{int(day):02d}" for month, day in month_days)
    else:
        when = target or "9999"
    return (when, 0 if task.get("priority") == "book_now" else 1)


def traveler_time(value: Any) -> str:
    text = str(value or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", text):
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
    return text


def render_preparation(planning: dict[str, Any]) -> str:
    actions = (planning.get("execution") or {}).get("actions", {})
    tasks = []
    bookings = sorted(planning.get("booking_tasks") or [], key=preparation_sort_key)
    checks = sorted(planning.get("readiness") or [], key=preparation_sort_key)
    for task in bookings:
        timing = render_facts([
            ("何时办理", traveler_time(task.get("next_action_at") or task.get("sales_open_at"))),
            ("办理期限", traveler_time(task.get("deadline"))),
            ("使用日期", task.get("target_date")),
            ("计划时段" if actions else "预约时段", task.get("target_session")),
            ("放票规则", task.get("release_rule")),
        ])
        tasks.append(f'''<li><div class="preparation-title"><h3>{esc(task.get("title") or "预约与购票")}</h3><span>{esc(traveler_status(task.get("status")))}</span></div>
          {action_details(actions.get(task.get("id")))}{timing}{f'<p>{esc(task.get("action"))}</p>' if task.get("action") else ''}{render_actions(task.get("action_links") or [])}</li>''')
    categories = {"transport": "交通订票", "booking": "景点预约与复核", "lodging": "住宿确认", "weather": "天气与穿着", "travelers": "同行与饮食", "emergency": "应急联系", "documents": "证件准备", "luggage": "行李安排"}
    readiness = []
    for item in checks:
        category = str(item.get("category") or "")
        title = item.get("name") or categories.get(category) or category or "出行检查"
        summary = str(item.get("summary") or "").strip() or item.get("disclaimer")
        readiness.append(f'''<li><div class="preparation-title"><h3>{esc(title)}</h3><span>{esc(traveler_status(item.get("status")))}</span></div>
          {f'<p class="preparation-deadline">处理时间：{esc(traveler_time(item.get("deadline")))}</p>' if item.get("deadline") else ''}
          {action_details(actions.get(item.get("id")))}<p>{esc(summary)}</p>{render_actions(item.get("action_links") or [])}</li>''')
    weather_notes = []
    for weather in planning.get("weather") or []:
        if weather.get("research_depth"):
            facts = render_facts([("适用日期", "、".join(weather.get("dates") or [weather.get("date") or ""])),
                ("依据", "季节资料，非逐日预报" if weather.get("basis_type") == "seasonal" else "日期预报"),
                ("风险", weather.get("risk_summary")), ("调整方案", weather.get("impact_plan")),
                ("复核时间", weather.get("recheck_at"))])
            weather_notes.append(f'<li><h3>{esc(weather.get("location") or "天气与活动")}</h3>{facts}{render_actions(weather.get("action_links") or [])}</li>')
    if actions or (planning.get("destination_guide") or {}).get("version") == 2:
        ordered = sorted(zip(bookings + checks, tasks + readiness), key=lambda pair: (actions.get(pair[0].get("id"), {}).get("by", ""), preparation_sort_key(pair[0])))
        rows = "".join(row for _, row in ordered)
        checklist = f'<ul class="preparation-list">{rows}</ul>' if rows else ""
    else:
        checklist = (
            (f'<h3 class="preparation-section-title">预约与购票</h3><ul class="preparation-list">{"".join(tasks)}</ul>' if tasks else '<p>当前没有单独列出的预约任务；仍需核对每日行程中的入场要求。</p>')
            + (f'<h3 class="preparation-section-title">交通、住宿与其他检查</h3><ul class="preparation-list">{"".join(readiness)}</ul>' if readiness else '<p>当前没有额外的行前检查项。</p>')
        )
    gaps = "".join(f'<li>{esc(row["unknown"])}</li>' for row in (planning.get("need_checks") or {}).values()
                   if row.get("status") in ("pending", "conflict"))
    gaps = f'<div class="atlas-route"><h3>先确认这些条件</h3><ul>{gaps}</ul></div>' if gaps else ""
    return f'''<section class="itinerary-prepare" id="prepare-view" data-itinerary-view="prepare" aria-labelledby="prepare-heading">
      <header class="overview-heading"><span class="chapter-number">05 / BEFORE YOU GO</span><h2 id="prepare-heading">出发前，逐项确认</h2><p>先办有期限的事，再核对交通、住宿和当天条件。这里显示规划时记录的状态，请以实际办理结果为准。</p></header>
      {gaps}{checklist}
      {f'<h3 class="preparation-section-title">天气与活动调整</h3><ul class="preparation-list">{"".join(weather_notes)}</ul>' if weather_notes else ''}
    </section>'''


def lodging_area_facts(lodging: dict[str, Any]) -> list[tuple[str, Any]]:
    return [
        ("住宿区域", lodging.get("area")),
        ("大概位置", (lodging.get("location") or {}).get("address")),
        ("住宿安排", f'{lodging.get("check_in")} 至 {lodging.get("check_out")} · {lodging.get("nights")}晚'),
        ("选址理由", lodging.get("why_here")),
        ("预算预留", research_evidence.lodging_budget_summary(lodging)),
        ("选店条件", "；".join(lodging.get("selection_notes") or [])),
        ("交通估算", lodging.get("route_note")),
    ]


def choice_lines(event):
    choice = event.get("choice")
    if not choice:
        return []
    lines = [("优先保留" if choice["priority"] == "core" else "可省略", choice["why"])]
    alt = choice.get("fallback")
    if alt:
        idea = f'{alt["when"]}，{alt["plan"]}'
        if alt["status"] == "ready":
            switch = f'最晚 {alt["switch_by"]} 决定。' if alt.get("switch_by") else ""
            lines.append(("可替换", f'{switch}{idea}。{alt["entry"]} → {alt["exit"]}，含接回下一站共 {alt["minutes"]} 分钟。{alt["booking"]}。{alt["cost_change"]}'))
        else:
            lines.append(("备选待核", f'{idea}。{alt["unknown"]}'))
    return lines


def render_event(
    event: dict[str, Any],
    idx: int,
    attraction: dict[str, Any] | None = None,
    route: dict[str, Any] | None = None,
    meal: dict[str, Any] | None = None,
    booking_tasks: list[dict[str, Any]] | None = None,
    weather: dict[str, Any] | None = None,
    meals: dict[str, dict[str, Any]] | None = None,
    restaurants: dict[str, dict[str, Any]] | None = None,
    restaurant_snapshots: dict[str, dict[str, Any]] | None = None,
    meal_route_evaluations: dict[str, dict[str, Any]] | None = None,
    lodging: dict[str, Any] | None = None,
    source_snapshots: dict[str, dict[str, Any]] | None = None,
    guide_items=(),
) -> str:
    kind = event.get("type", "note")
    research_evidence.validate_event_prose(event)
    label, icon = TYPES.get(kind, TYPES["note"])
    images = [image for image in event.get("images") or [] if image.get("url")]
    image_html = render_event_images(images[:3], str(event.get("title") or "景点实景"))
    map_html = f'<a class="map-link" href="{esc(event["map_url"])}" target="_blank" rel="noopener noreferrer">打开地图 ↗</a>' if event.get("map_url") and kind != "transport" else ""
    weather_html = render_weather_badge(weather)
    merged_actions = (
        []
        if kind == "meal"
        else merge_actions(event.get("action_links") or [], (attraction or {}).get("action_links") or [], (route or {}).get("action_links") or [], (lodging or {}).get("action_links") or [])
    )
    if kind == "food_walk":
        walk = event.get("food_walk") or {}
        merged_actions = merge_actions(merged_actions, [
            {"type": "map", "label": f"{label} · {point.get('name')}", "url": point.get("map_url")}
            for label, point in (("进入街区", walk.get("entry") or {}), ("离开街区", walk.get("exit") or {}))
            if point.get("map_url")
        ])
    route_handoff_html = render_route_handoff(route) if kind == "transport" and route else ""
    if route_handoff_html:
        merged_actions = [action for action in merged_actions if action.get("type") != "map"]
    actions_html = render_actions(merged_actions)
    subtitle = (
        f'<p class="subtitle">{esc(event.get("subtitle"))}</p>'
        if event.get("subtitle") and event.get("type") != "meal" else ""
    )
    # Attraction execution guidance belongs to checkpoints; rendering legacy
    # event-level notes here would duplicate the card's actionable timeline.
    details = "" if kind == "attraction" else render_list([*(food_walk_lines(event) if kind == "food_walk" else []), *(event.get("details") or [])])
    tips = "" if kind == "attraction" else render_list(event.get("tips") or [], "tip-list")
    context_html = ""
    if kind == "attraction":
        context_html = render_facts([
            ("建议游览时长", event.get("duration") or (attraction or {}).get("visit_duration")),
            ("所在区域", event.get("area") or (attraction or {}).get("area")),
        ])
    elif kind == "transport" and route:
        route_facts = [
            ("交通方式", transport_mode_display_name(route.get("mode") or event.get("transport_mode"))),
            ("出发地", route.get("from")),
            ("预计门到门", route.get("door_to_door_duration")),
            ("费用", route.get("cost")),
            ("备选", route.get("fallback")),
        ]
        if (route.get("map_route") or {}).get("mode") not in {"car", "walk"}:
            route_facts.insert(2, ("乘车与换乘", route.get("route")))
        context_html = render_facts(route_facts)
    elif kind == "meal" and meal:
        context_html = render_meal_candidates(
            meal,
            restaurants or {},
            restaurant_snapshots or {},
            meal_route_evaluations or {},
        )
    elif kind == "lodging" and lodging and lodging.get("kind") == "area":
        context_html = render_facts(lodging_area_facts(lodging))
    else:
        context_html = render_facts([
            ("时长", event.get("duration")),
            ("所在区域", event.get("area")),
            ("预约状态", event.get("reservation")),
            ("推荐入口", event.get("entrance")),
            ("交通方式", event.get("transport_mode")),
            ("费用", event.get("cost")),
        ])
    cost_html = "" if kind == "attraction" else render_cost_items(
        event.get("cost_items") or [], event.get("cost_summary") or ""
    )
    if cost_html:
        cost_html = f'<details class="event-evidence"><summary>查看费用明细</summary>{cost_html}</details>'
    inventory_html = render_inventory_refs(
        route if kind == "transport" else lodging if kind == "lodging" else None,
        source_snapshots or {},
    )
    admission_html = render_admission_panel(event, booking_tasks or [], attraction or {}) if kind == "attraction" else ""
    checkpoint_html = render_checkpoints(
        event,
        meals or {},
        restaurants or {},
        restaurant_snapshots or {},
        meal_route_evaluations or {},
    ) if kind == "attraction" else ""
    community_html = render_community_refs(event.get("community_refs") or [])
    notes_html = ""
    if details or tips:
        notes_html = f'''<div class="event-notes">
          {f'<section><h4>执行细节</h4>{details}</section>' if details else ''}
          {f'<section><h4>注意事项</h4>{tips}</section>' if tips else ''}
        </div>'''
    end_time = f'<span class="end-time">– {esc(event.get("end_time"))}</span>' if event.get("end_time") else ""
    compact_class = " event-compact" if is_routine_event(event) else ""
    choices = "".join(f'<p class="trip-choice"><b>{esc(label)}</b>{esc(reason)}</p>' for label, reason in choice_lines(event))
    reminder_html = "".join(f'<p class="atlas-warning">{esc(item["reminder"])}</p>'
                            for item in guide_items if item.get("reminder"))
    backlinks = "".join(
        f'<a class="day-open-link guide-return" href="#guide-{esc(item["id"])}">← 回看攻略 · {esc(item["name"])}</a>'
        '<label class="day-open-fallback guide-return" for="itinerary-view-focus">← 回看目的地攻略</label>'
        for item in guide_items
    )
    return f'''<article class="event event-{esc(kind)}{compact_class}" id="event-{idx}">
      <div class="rail"><span class="dot">{icon}</span></div>
      <div class="event-body"><div class="time"><strong>{esc(event.get("time"))}</strong>{end_time}</div>
      <div class="card"><div class="card-top"><span class="type-label">{label}</span><div class="card-tools">{weather_html}{map_html}</div></div>
        <h3>{esc(event.get("title"))}</h3>{choices}{backlinks}{reminder_html}{subtitle}{image_html}
        {context_html}{admission_html}{checkpoint_html}{route_handoff_html}{inventory_html}{cost_html}{community_html}{actions_html}{notes_html}</div>
      </div>
    </article>'''


def render_day(
    day: dict[str, Any],
    day_idx: int,
    counter: list[int],
    attractions: dict[str, dict[str, Any]],
    routes: dict[str, dict[str, Any]],
    meals: dict[str, dict[str, Any]],
    booking_tasks: dict[str, dict[str, Any]],
    weather: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    restaurant_snapshots: dict[str, dict[str, Any]],
    meal_route_evaluations: dict[str, dict[str, Any]],
    lodgings: dict[str, dict[str, Any]],
    source_snapshots: dict[str, dict[str, Any]],
    visuals: dict[str, Any] | None = None,
    guide_entries: dict | None = None,
    report: dict | None = None,
) -> str:
    events = []
    for event in day.get("events") or []:
        counter[0] += 1
        events.append(render_event(
            event,
            counter[0],
            attractions.get(str(event.get("attraction_id") or "")),
            routes.get(str(event.get("route_id") or "")),
            meals.get(str(event.get("meal_id") or "")),
            [booking_tasks[task_id] for task_id in event.get("booking_task_ids") or [] if task_id in booking_tasks],
            weather.get(str(event.get("weather_id") or "")),
            meals,
            restaurants,
            restaurant_snapshots,
            meal_route_evaluations,
            lodgings.get(str(event.get("lodging_id") or "")),
            source_snapshots,
            (guide_entries or {}).get(counter[0], ()),
        ))
    weather = f'<p class="day-weather">{esc(day.get("weather"))}</p>' if day.get("weather") else ""
    cost = f'<p class="day-cost">{esc(day.get("cost_summary"))}</p>' if day.get("cost_summary") else ""
    highlights = day_highlights(day, meals, restaurants, routes)
    postcard = render_day_postcard(day, day_idx, visuals or {}, highlights, booking_tasks)
    return f'''<details class="day" id="day-{day_idx}"{' open' if day_idx == 0 else ''}>
      <summary class="day-heading"><span class="day-dot" aria-hidden="true"></span><div class="day-heading-content"><div><span class="eyebrow">{esc(day.get("label") or f"D{day_idx + 1}")} · {esc(day.get("date"))}</span><h2>{esc(day.get("title") or day.get("theme") or "当日安排")}</h2>{weather}{cost}</div><p>{esc(day.get("summary"))}</p></div></summary>
      <div class="day-content">{day_check(report, day_idx+1)}{postcard}{f'<p class="daily-route-preview"><b>今天这样走</b>{esc(" → ".join(highlights))}</p>' if highlights else ''}
      {''.join(events) if events else '<p class="empty">这一天还没有安排。</p>'}</div></details>'''


def render_portable_guide(data: dict[str, Any], report=None) -> str:
    """Derive an offline handbook without copying research cards into the PDF."""
    planning, trip = data.get("planning") or {}, data.get("trip") or {}
    days = data.get("days") or []
    for day in days:
        for event in day.get("events") or []:
            research_evidence.validate_event_prose(event)
    def index(key: str, id_key: str = "id") -> dict[str, dict[str, Any]]:
        return {str(item.get(id_key)): item for item in planning.get(key) or [] if item.get(id_key)}

    attractions, meals, restaurants = index("attractions"), index("meal_options"), index("restaurants")
    snapshots, lodgings = index("restaurant_snapshots", "snapshot_id"), index("lodging_options")
    routes = {**index("intercity_options"), **index("transport_edges")}
    booking_tasks = index("booking_tasks")

    def required_cost(event: dict[str, Any]) -> str:
        prices = []
        for item in event.get("cost_items") or []:
            if not (item.get("required") or item.get("pricing_role") == "baseline"):
                continue
            name = str(item.get("name") or "必要费用")
            quantity = f' ×{item["quantity"]}' if item.get("quantity") is not None else ""
            if item.get("subtotal"):
                prices.append(f'{name}{quantity}，合计 {item["subtotal"]}')
            elif item.get("unit_price"):
                prices.append(f'{name}{quantity}，单价 {item["unit_price"]}')
        summary = event.get("cost_summary") or event.get("cost")
        if summary:
            prices.append(str(summary))
        return "；".join(prices)

    def map_link(name: str, actions: list[dict[str, Any]], fallback: str = "", location: dict[str, Any] | None = None) -> str:
        location = location or {}
        if not fallback and str(location.get("poi_provider") or "").lower() in {"amap", "gaode", "高德"} and location.get("poi_id"):
            fallback = "https://uri.amap.com/poidetail?" + urlencode({"poiid": location["poi_id"]})
        url = next((str(a.get("url")) for a in actions if (a.get("type") == "map" or is_amap_restaurant_action(a)) and str(a.get("url") or "").startswith("https://")), fallback)
        if not url.startswith("https://"):
            return ""
        return f'<a class="portable-map" href="{esc(url)}" data-print-map="{esc(name)}">查看地点</a>'

    overview, day_sections = [], []
    for number, day in enumerate(days, 1):
        label = str(day.get("label") or f"D{number}")
        meta = " · ".join(str(value) for value in [label, day.get("date")] if value)
        highlights = day_highlights(day, meals, restaurants, routes)
        overview.append(f'<li><b>{esc(meta)} · {esc(day.get("title") or day.get("theme") or "当日安排")}</b><span>{esc(" → ".join(highlights))}</span></li>')
        events = []
        for event in day.get("events") or []:
            kind = event.get("type")
            route = routes.get(str(event.get("route_id"))) or {}
            attraction = attractions.get(str(event.get("attraction_id"))) or {}
            meal = meals.get(str(event.get("meal_id"))) or {}
            lodging = lodgings.get(str(event.get("lodging_id"))) or {}
            title, address = overview_location(event, route, meal, restaurants, lodging)
            if kind == "lodging":
                title = str(event.get("title") or title)
            facts: list[tuple[str, Any]] = []
            qr = ""
            if kind == "food_walk":
                walk = event.get("food_walk") or {}
                facts.extend(("逛吃", line) for line in food_walk_lines(event))
                qr = map_link(title, [], str((walk.get("entry") or {}).get("map_url") or ""))
            if kind == "attraction":
                execution, admission = event.get("execution") or {}, event.get("admission") or {}
                entry, exit_point = execution.get("entry") or {}, execution.get("exit") or {}
                location = attraction.get("location") or {}
                address = str(entry.get("physical_address") or entry.get("address") or location.get("physical_address") or location.get("address") or address)
                facts.extend([
                    ("入口", entry.get("name") or event.get("entrance")),
                    ("开放", admission.get("opening_hours")),
                    ("停止入场", admission.get("last_entry")),
                    ("预约 / 入园", "；".join(str(v) for v in [admission.get("reservation_method"), admission.get("entry_requirement")] if v)),
                    ("出口 / 离开", "；".join(str(v) for v in [exit_point.get("name"), f'最晚 {execution.get("leave_by")}' if execution.get("leave_by") else ""] if v)),
                    ("费用参考", required_cost(event)),
                    ("提醒", admission.get("notice")),
                    ("携带 / 准备", event.get("preparation")),
                    ("无法成行时", execution.get("fallback")),
                ])
                for task_id in event.get("booking_task_ids") or []:
                    task = booking_tasks.get(str(task_id)) or {}
                    facts.append(("预约期限", task.get("deadline")))
                qr = map_link(title, [*(event.get("action_links") or []), *(attraction.get("action_links") or [])], str(event.get("map_url") or ""), location)
            elif kind == "meal" and meal and meal.get("mode") == "area":
                facts.extend(area_meal_facts(meal))
                qr = map_link(title, (meal.get("area_dining") or {}).get("action_links") or [])
            elif kind == "meal" and meal:
                selected = str(meal.get("selected_candidate_id") or "")
                restaurant = restaurants.get(selected) or {}
                candidate = next((c for c in meal.get("candidates") or [] if str(c.get("restaurant_id")) == selected), {})
                snapshot = snapshots.get(str(candidate.get("snapshot_id"))) or {}
                operations = snapshot.get("operations") or {}
                per_person = next((s.get("per_person") for s in snapshot.get("platform_signals") or [] if s.get("per_person")), "")
                backup_text = []
                for candidate_id in meal.get("fallback_candidate_ids") or []:
                    backup = restaurants.get(str(candidate_id)) or {}
                    if backup.get("name"):
                        backup_text.append(" · ".join(str(v) for v in [backup.get("name"), (backup.get("location") or {}).get("physical_address")] if v))
                facts.extend([
                    ("特色菜", restaurant.get("signature_dishes")),
                    ("人均 / 营业", "；".join(str(v) for v in [per_person, operations.get("opening_hours")] if v)),
                    ("预约", actionable_reservation(operations.get("reservation"))),
                    ("切换条件", meal.get("fallback_rule")),
                    ("备选地点", "；".join(backup_text)),
                ])
                qr = map_link(title, amap_restaurant_actions(restaurant, {}))
            elif kind == "transport" and route:
                destination = route.get("destination") or {}
                address = str(destination.get("physical_address") or destination.get("address") or "")
                facts.extend([
                    ("乘车", route.get("route") or route.get("service_or_train")),
                    ("门到门", route.get("door_to_door_duration")),
                    ("费用参考", route.get("cost") or route.get("fare")),
                    ("备选", route.get("fallback")),
                ])
                if str(route.get("mode") or "").lower() in {"flight", "train", "rail"}:
                    qr = map_link(str(destination.get("name") or route.get("to") or title), route.get("action_links") or [])
            elif kind == "lodging" and lodging:
                if lodging.get("kind") == "area":
                    facts.extend(lodging_area_facts(lodging))
                else:
                    facts.extend([
                        ("酒店", lodging.get("name") or lodging.get("hotel_name")),
                        ("费用参考", lodging.get("price") or event.get("cost_summary")),
                        ("行李", lodging.get("luggage_storage") or lodging.get("luggage_storage_policy")),
                    ])
                qr = map_link(title, lodging.get("action_links") or [])
            else:
                facts.append(("安排", event.get("subtitle")))
            facts.extend(choice_lines(event))
            if kind != "attraction":
                facts.extend([("要点", event.get("details")), ("提醒", event.get("tips"))])
            time = "–".join(str(v) for v in [event.get("time"), event.get("end_time")] if v)
            events.append(f'''<article class="portable-event" data-portable-event="{esc(event.get("id"))}">
              <div class="portable-event-main"><header><time>{esc(time)}</time><h3>{esc(title)}</h3></header>
              {f'<p class="portable-address">{esc(address)}</p>' if address else ''}
              <dl class="portable-facts">{"".join(overview_fact(k, v) for k, v in facts)}</dl></div>{qr}</article>''')
        day_sections.append(f'''<section class="portable-day"><header class="portable-day-heading"><span>{esc(meta)}</span><h2>{esc(day.get("title") or day.get("theme") or "当日安排")}</h2><p>{esc(day.get("summary"))}</p></header>{day_check(report, number)}{"".join(events)}</section>''')
    preparation = render_preparation(planning).replace('id="prepare-view"', 'id="portable-preparation"').replace('data-itinerary-view="prepare"', '').replace('prepare-heading', 'portable-prepare-heading')
    trip_meta = " · ".join(str(v) for v in [trip.get("date_range"), trip.get("travelers")] if v)
    return f'''<section class="portable-guide" id="portable-guide" aria-label="随身简版旅行手册">
      <header class="portable-cover"><span class="eyebrow">旅行手册 · 随身简版</span><h1>{esc(trip.get("title"))}</h1><p>{esc(trip_meta)}</p><p>{esc(trip.get("budget"))}</p>{portable_budget(report)}
      <p>保留每日安排与执行提醒；完整路线和核验依据可在网页查看。地图链接和二维码需要联网，离线时请按地址查阅已下载的地图。</p></header>
      <ol class="portable-overview">{"".join(overview)}</ol>{"".join(day_sections)}{preparation}
      <p class="portable-footnote">资料核验时间：{esc(trip.get("updated_at") or "未注明")}。报价、班次、开放与预约须在出发前复核；规划信息不代表已预订。</p></section>'''
