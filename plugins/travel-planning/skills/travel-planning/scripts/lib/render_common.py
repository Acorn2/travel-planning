"""Shared presentation formatting, artwork and event components."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import research_evidence
from .trip_budget import price, unit_bounds


TYPES = {
    "attraction": ("景点", "◇"), "transport": ("交通", "↗"),
    "meal": ("餐饮", "◌"), "lodging": ("住宿", "⌂"),
    "rest": ("休息", "—"), "note": ("提示", "i"), "food_walk": ("逛吃", "◌"),
}

WEATHER_ICONS = {
    "clear_day": "☀️", "clear_night": "🌙", "partly_cloudy": "🌤️", "cloudy": "☁️",
    "fog": "🌫️", "drizzle": "🌦️", "rain": "🌧️", "heavy_rain": "🌧️",
    "snow": "🌨️", "thunderstorm": "⛈️", "wind": "💨", "dust": "🌪️",
    "warning": "⚠️", "unknown": "🌤️",
}

LEGACY_CHECKPOINT_PLACEHOLDERS = {
    "先完成核心点，再根据排队、天气和体力决定是否停留。",
}

DUPLICATE_MEAL_SUMMARY_FIELDS = {
    "location", "signature_dishes", "per_person", "opening_hours",
    "queue_note", "why_here", "fallback",
}

PROVIDER_DISPLAY_NAMES = {
    "amap": "高德",
    "gaode": "高德",
    "高德地图": "高德",
    "xiaohongshu": "小红书",
    "meituan": "美团",
}

FRONTEND_ASSET_ROOT = Path(__file__).resolve().parents[2] / "assets" / "frontend"

VISUAL_MIME_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

MAX_VISUAL_BYTES = 2_000_000


def load_frontend_asset(name: str, closing_tag: str) -> str:
    """Load a compiled Vue asset and keep it safe for inline HTML delivery."""
    path = FRONTEND_ASSET_ROOT / name
    if not path.is_file():
        raise RuntimeError(
            f"缺少已编译的页面资源：{path}。请在插件 web 目录运行 npm ci && npm run build。"
        )
    return path.read_text(encoding="utf-8").replace(
        f"</{closing_tag}", f"<\\/{closing_tag}"
    )


def esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def compact_date_range(value: Any) -> str:
    """Keep the trip dates readable in the narrow magazine cover facts grid."""
    raw = str(value or "")
    match = re.fullmatch(
        r"(\d{4})-(\d{2})-(\d{2})\s*[—–~至]\s*(\d{4})-(\d{2})-(\d{2})",
        raw,
    )
    if not match:
        return raw
    start_year, start_month, start_day, end_year, end_month, end_day = match.groups()
    end = f"{end_month}.{end_day}" if start_year == end_year else f"{end_year}.{end_month}.{end_day}"
    return f"{start_year}.{start_month}.{start_day}—{end}"


def has_reusable_image_credit(image: dict[str, Any]) -> bool:
    """Only promote attributed, licensed event images into editorial covers."""
    return bool(
        str(image.get("url") or "").startswith("https://")
        and str(image.get("source_url") or "").startswith("https://")
        and image.get("license")
        and (image.get("source_label") or image.get("author"))
    )


def load_visual_manifest(path: Path) -> dict[str, Any]:
    """Embed optional, reviewed artwork so the delivered itinerary stays one file."""
    root = path.resolve().parent
    manifest = json.loads(path.read_text(encoding="utf-8"))

    def load_asset(item: Any) -> dict[str, Any]:
        if not isinstance(item, dict) or not item.get("path"):
            return {}
        if not item.get("alt") or not item.get("credit"):
            raise ValueError("视觉素材必须提供替代文本和页面可见的来源说明")
        relative = Path(str(item["path"]))
        candidate = (root / relative).resolve()
        if relative.is_absolute() or not candidate.is_relative_to(root):
            raise ValueError(f"视觉素材必须位于清单目录内：{relative}")
        mime = VISUAL_MIME_TYPES.get(candidate.suffix.lower())
        if not mime or not candidate.is_file():
            raise ValueError(f"视觉素材格式或路径无效：{relative}")
        raw = candidate.read_bytes()
        if len(raw) > MAX_VISUAL_BYTES:
            raise ValueError(f"视觉素材超过 2 MB：{relative}")
        ratio = item.get("aspect_ratio", 1.5)
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 0.1 <= ratio <= 10:
            raise ValueError("aspect_ratio 必须是 0.1 到 10 之间的数字")
        crop = item.get("crop")
        if crop is not None:
            if not isinstance(crop, dict):
                raise ValueError("crop 必须包含 columns、rows 和 index")
            columns, rows, index = (crop.get(key) for key in ("columns", "rows", "index"))
            if not all(type(value) is int for value in (columns, rows, index)) or not (
                1 <= columns <= 8 and 1 <= rows <= 8 and 0 <= index < columns * rows
            ):
                raise ValueError("crop 网格或索引无效")
        return {
            "src": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}",
            "alt": str(item.get("alt") or "旅行氛围插画"),
            "credit": str(item.get("credit") or ""),
            "aspect_ratio": ratio,
            "crop": crop,
        }

    return {
        "cover": load_asset(manifest.get("cover")),
        "food": load_asset(manifest.get("food")),
        "experiences": {
            str(title): load_asset(item)
            for title, item in (manifest.get("experiences") or {}).items()
        },
        "days": {str(date): load_asset(item) for date, item in (manifest.get("days") or {}).items()},
        "food_items": {str(name): load_asset(item) for name, item in (manifest.get("food_items") or {}).items()},
    }


def prepare_artwork(visuals: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Keep local bitmaps once, outside the Vue mount, with reusable SVG crops."""
    symbols: dict[str, str] = {}

    def prepare(asset: dict[str, Any]) -> dict[str, Any]:
        src = str(asset.get("src") or "")
        if not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+", src):
            return dict(asset)
        ratio = float(asset.get("aspect_ratio", 1.5))
        width, height = ratio * 100, 100
        symbol_id = "wc-art-" + hashlib.sha256(f"{ratio}:{src}".encode()).hexdigest()[:20]
        symbols[symbol_id] = f'<symbol id="{symbol_id}" viewBox="0 0 {width:g} {height}"><image href="{src}" width="{width:g}" height="{height}" preserveAspectRatio="xMidYMid slice"/></symbol>'
        crop = asset.get("crop") or {}
        columns, rows, index = (crop.get("columns", 1), crop.get("rows", 1), crop.get("index", 0))
        box = f"{(index % columns) * width / columns:g} {(index // columns) * height / rows:g} {width / columns:g} {height / rows:g}"
        return {**asset, "symbol_id": symbol_id, "view_box": box, "width": width, "height": height}

    prepared = {key: prepare(visuals.get(key) or {}) for key in ("cover", "food")}
    for key in ("experiences", "days", "food_items"):
        prepared[key] = {name: prepare(asset) for name, asset in (visuals.get(key) or {}).items()}
    library = '<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" aria-hidden="true" style="position:absolute;overflow:hidden"><defs>' + "".join(symbols.values()) + "</defs></svg>" if symbols else ""
    return prepared, library


def first_event_visual(days: list[dict[str, Any]]) -> dict[str, str]:
    events = [event for day in days for event in day.get("events") or []]
    for event_type in ("attraction", None):
        for event in events:
            if event_type and event.get("type") != event_type:
                continue
            for image in event.get("images") or []:
                if has_reusable_image_credit(image):
                    url = str(image["url"])
                    credit = " · ".join(str(image.get(key)) for key in ("source_label", "author", "license") if image.get(key))
                    return {
                        "src": url,
                        "alt": str(image.get("alt") or event.get("title") or "旅行实景"),
                        "credit": credit,
                        "source_url": str(image.get("source_url") or ""),
                    }
    return {}


def render_visual(asset: dict[str, Any], class_name: str, *, eager: bool = False, source_link: bool = True) -> str:
    src = str(asset.get("src") or "")
    if not (src.startswith("https://") or re.match(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$", src)):
        return ""
    loading = "eager" if eager else "lazy"
    credit = f'<figcaption>{esc(asset["credit"])}</figcaption>' if asset.get("credit") else ""
    picture = f'<img src="{esc(src)}" alt="{esc(asset.get("alt"))}" loading="{loading}" decoding="async">'
    if re.fullmatch(r"wc-art-[a-f0-9]{20}", str(asset.get("symbol_id") or "")):
        picture = f'<svg class="wc-painting" viewBox="{esc(asset["view_box"])}" preserveAspectRatio="xMidYMid slice" role="img" aria-label="{esc(asset.get("alt"))}"><use href="#{asset["symbol_id"]}" width="{asset["width"]:g}" height="{asset["height"]:g}"/></svg>'
    source_url = str(asset.get("source_url") or "")
    if source_link and source_url.startswith("https://"):
        picture = f'<a href="{esc(source_url)}" target="_blank" rel="noopener noreferrer">{picture}</a>'
    return f'<figure class="{class_name}">{picture}{credit}</figure>'


def provider_display_name(value: Any) -> str:
    """Use traveler-facing provider names without leaking internal IDs."""
    text = str(value or "").strip()
    return PROVIDER_DISPLAY_NAMES.get(text.casefold(), text)


def transport_mode_display_name(value: Any) -> str:
    text = str(value or "").strip()
    return {"flight": "航班", "train": "铁路", "rail": "铁路"}.get(text.casefold(), text)


def traveler_status(value: Any) -> str:
    """Research verification is not a booking confirmation."""
    text = str(value or "").strip()
    labels = {
        "to_recheck": "需确认", "verified": "信息已核验",
        "official_confirmed": "官方信息已核验", "platform_reported": "平台查询结果",
        "estimated": "估算", "not_applicable": "无需处理", "quote_only": "报价候选，未预订",
        "pending": "待办理", "book_now": "请提前办理", "confirmed": "已确认",
        "booked": "已预订", "reserved": "已预约", "completed": "已完成",
        "cancelled": "已取消", "unavailable": "信息未取得", "free": "免费",
    }
    return labels.get(text, "状态需确认" if re.fullmatch(r"[a-z_]+", text) else text)


def approximate_minutes(value: Any) -> str:
    try:
        number = float(value)
        if math.isfinite(number) and number >= 0:
            return f"约{math.ceil(number)}分钟"
    except (TypeError, ValueError):
        pass
    return "时间需复核"


def is_routine_event(event: dict[str, Any]) -> bool:
    """Only compress routine actions; a park visit classified as rest stays prominent."""
    if event.get("choice") or event.get("type") not in {"rest", "note"}:
        return False
    title = str(event.get("title") or "")
    return bool(re.search(
        r"^早餐(?:与|$)|^酒店休息$|^休息$|出站取行李|实名进站与候车|出站与找地铁入口|值机.*安检|^取行李并前往机场$",
        title,
    )) and not any(event.get(key) for key in ("admission", "execution", "images", "booking_task_ids"))


def render_list(items: list[Any], class_name: str = "detail-list") -> str:
    if not items:
        return ""
    return f'<ul class="{class_name}">' + "".join(f"<li>{esc(x)}</li>" for x in items) + "</ul>"


def render_actions(actions: list[dict[str, Any]], extra_html: str = "") -> str:
    """将已核验的 HTTPS 外部入口渲染为跳转按钮。"""
    links = []
    for action in actions or []:
        url = str(action.get("url") or "")
        if not url.startswith("https://"):
            continue
        hint = " · ".join(x for x in [provider_display_name(action.get("provider")), action.get("checked_at"), action.get("disclaimer")] if x)
        links.append(f'<a class="action-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer" title="{esc(hint)}">{esc(action.get("label") or "打开链接")} ↗</a>')
    content = "".join(links) + extra_html
    return f'<div class="actions">{content}</div>' if content else ""


def render_wechat_action(wechat: dict[str, Any]) -> str:
    """Render a verified WeChat reservation guide or a copy-to-search fallback."""
    if not wechat:
        return ""
    account_name = str(wechat.get("account_name") or "").strip()
    if not account_name:
        return ""
    menu_path = str(wechat.get("menu_path") or "").strip()
    hint = " · ".join(
        item for item in (
            f"公众号：{account_name}",
            f"微信内路径：{menu_path}" if menu_path else "",
            f"核验于 {wechat.get('checked_at')}" if wechat.get("checked_at") else "",
        ) if item
    )
    guide_url = str(wechat.get("guide_url") or "")
    if guide_url.startswith("https://"):
        return (
            f'<a class="action-link action-link-wechat" href="{esc(guide_url)}" target="_blank" '
            f'rel="noopener noreferrer" title="{esc(hint)}">公众号预约 ↗</a>'
        )
    return (
        f'<button class="action-link action-link-wechat" type="button" '
        f'data-wechat-account="{esc(account_name)}" data-wechat-menu="{esc(menu_path)}" '
        f'title="{esc(hint)}">复制公众号名称</button>'
        '<span class="wechat-account-status" role="status" aria-live="polite"></span>'
    )


def merge_actions(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge event and research links without duplicating the same URL/label."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in groups:
        for action in group or []:
            key = str(action.get("url") or "")
            if key not in seen:
                seen.add(key)
                merged.append(action)
    return merged


def render_route_handoff(route: dict[str, Any]) -> str:
    """Hand an exact destination to the traveler's preferred navigation device."""
    map_action = next(
        (
            action for action in route.get("action_links") or []
            if action.get("type") == "map"
            and urlparse(str(action.get("url") or "")).scheme == "https"
        ),
        None,
    )
    destination = route.get("destination") or {}
    destination_name = str(destination.get("name") or route.get("to") or "").strip()
    if not destination_name:
        return ""
    map_route = route.get("map_route") or {}
    map_mode = map_route.get("mode")
    handoff_label = "下一站 · 导航目的地" if map_mode == "car" else "下一站 · 到达地点"
    guidance = (
        "在手机或车机中核对目的地后，按实时导航和现场指引行驶。"
        if map_mode == "car" else
        "核对乘车站点、出入口和现场指引后继续行程。"
    )
    poi_id = destination.get("poi_id") or map_route.get("destination_id")
    provider = str(destination.get("poi_provider") or map_route.get("provider") or "").lower()
    if provider and provider not in {"amap", "gaode", "高德", "高德地图"}:
        poi_id = None
    if route.get("status") == "estimated":
        guidance = "路线耗时为估算，已按区间上界加缓冲安排；" + guidance
    map_url = (
        "https://uri.amap.com/poidetail?" + urlencode({"poiid": str(poi_id)})
        if poi_id else str((map_action or {}).get("url") or "")
    )
    link_label = "在高德打开地点" if poi_id else "在高德查看路线" if urlparse(map_url).hostname == "uri.amap.com" else "查看地点与路线"
    address = destination.get("physical_address") or destination.get("address") or ""
    link = (
        f'<a class="route-destination-link" href="{esc(map_url)}" target="_blank" '
        f'rel="noopener noreferrer">{link_label} ↗</a>'
        if map_url.startswith("https://") else ""
    )
    return f'''<section class="route-handoff" aria-label="导航目的地">
      <span class="route-handoff-label">{handoff_label}</span>
      <strong class="route-destination-name">{esc(destination_name)}</strong>
      {f'<span class="route-destination-address">{esc(address)}</span>' if address else ''}
      <div class="route-handoff-actions"><button type="button" class="route-copy" data-copy-destination="{esc(destination_name)}">复制目的地</button>{link}</div>
      <span class="route-copy-fallback">长按上方地点名称可复制到导航设备。</span>
      <span class="route-copy-status" role="status" aria-live="polite"></span>
      <small>{guidance}</small>
    </section>'''


def render_cost_items(
    items: list[dict[str, Any]],
    summary: str = "",
    *,
    embedded: bool = False,
) -> str:
    """Render the executable price breakdown inside the related event card."""
    if not items and not summary:
        return ""
    rows = []
    for item in items or []:
        role = item.get("pricing_role") or ("baseline" if item.get("required") else "optional")
        role_label = {"baseline": "计入基线", "optional": "可选", "alternative": "互斥方案", "unselected": "未选"}.get(role, role)
        unit_price = item.get("unit_price")
        if item.get("unit") in ("person", "vehicle", "room_night", "once") and (bounds := unit_bounds(item)):
            unit_price = price(bounds, item.get("currency", "CNY"))
        if item.get("covered_by"):
            role_label, unit_price = "已计入全程", "不重复计价"
        kind_label = {
            "base_ticket": "基础门票", "required_transport": "必需接驳", "optional_experience": "可选体验",
            "package": "套票", "transport": "交通", "lodging": "住宿", "meal": "餐饮", "other": "其他",
        }.get(item.get("kind"), item.get("kind"))
        status_label = {
            "official_confirmed": "官方确认", "platform_reported": "平台查询价",
            "estimated": "预算估算", "to_recheck": "待复核", "free": "免费",
        }.get(item.get("status"), item.get("status"))
        rows.append(f'''<li class="cost-row"><div><strong>{esc(item.get("name") or "费用")}</strong>
          <span>{esc(kind_label)} · {esc(role_label)} · {esc(status_label)}</span></div>
          <div class="cost-value"><strong>{esc(unit_price or "未取得")}</strong><span>{esc(item.get("quantity"))} · {esc(item.get("subtotal"))}</span></div></li>''')
    class_name = "admission-cost" if embedded else "cost-breakdown"
    heading = "票价与费用" if embedded else "费用明细"
    return f'''<section class="{class_name}"><h4>{heading}</h4><ul>{"".join(rows)}</ul>
      {f'<p class="cost-summary">{esc(summary)}</p>' if summary else ''}</section>'''


def render_facts(items: list[tuple[str, Any]]) -> str:
    rows = "".join(f'<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>' for label, value in items if value)
    return f'<dl class="event-facts">{rows}</dl>' if rows else ""


def actionable_reservation(value: Any) -> str | None:
    """Return only reservation guidance that can change an advance plan."""
    text = str(value or "").strip()
    if not text or any(marker in text for marker in ("未取得", "未返回", "未知", "待复核")):
        return None
    return text


def amap_restaurant_actions(
    restaurant: dict[str, Any],
    route_evaluation: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build one canonical AMap detail link from a verified AMap POI."""
    location = restaurant.get("location") or {}
    provider = str(location.get("poi_provider") or "").casefold()
    poi_id = str(location.get("poi_id") or "").strip()
    coordinates = str(location.get("coordinates") or "").strip()
    if provider not in {"amap", "gaode", "高德", "高德地图"} or not poi_id:
        return []
    common = {
        "provider": "高德地图",
        "checked_at": location.get("poi_verified_at"),
        "disclaimer": "评分、营业与门店状态以高德实时页为准",
    }
    return [{
        **common,
        "type": "restaurant",
        "label": "在高德查看门店",
        "url": "https://uri.amap.com/poidetail?" + urlencode({
            "poiid": poi_id,
            "src": "travel-planning",
            "callnative": "1",
        }),
    }]


def is_amap_restaurant_action(action: dict[str, Any]) -> bool:
    """Identify extra AMap store/navigation actions superseded by the canonical card link."""
    url = str(action.get("url") or "")
    parsed = urlparse(url)
    host = parsed.netloc.casefold().split(":", 1)[0]
    return host == "amap.com" or host.endswith(".amap.com")


def amap_nearby_restaurant_action(meal: dict[str, Any]) -> dict[str, Any] | None:
    """Open a Gaode restaurant search around the meal's verified route anchor."""
    anchor = meal.get("previous_anchor") or {}
    coordinates = str(anchor.get("coordinates") or "").strip()
    if not coordinates:
        return None
    explicit = next(
        (
            action for action in meal.get("action_links") or []
            if action.get("type") == "restaurant_search"
            and str(action.get("url") or "").startswith("https://ditu.amap.com/search?")
        ),
        None,
    )
    if explicit:
        return {
            **explicit,
            "label": f'在高德查看{anchor.get("name") or "当前地点"}附近餐厅',
            "provider": "高德",
        }
    try:
        longitude, latitude = (float(value) for value in coordinates.split(",", 1))
    except (TypeError, ValueError):
        return None
    geoobj = "|".join((
        f"{longitude - 0.025:.6f}", f"{latitude - 0.018:.6f}",
        f"{longitude + 0.025:.6f}", f"{latitude + 0.018:.6f}",
    ))
    return {
        "type": "restaurant_search",
        "label": f'在高德查看{anchor.get("name") or "当前地点"}附近餐厅',
        "provider": "高德",
        "checked_at": meal.get("checked_at"),
        "disclaimer": "营业、排队和门店状态以高德实时页为准",
        "url": "https://ditu.amap.com/search?" + urlencode({
            "query": "餐厅",
            "geoobj": geoobj,
            "_src": "around",
            "zoom": "15",
            "SPQ": "true",
        }),
    }


def render_restaurant_route_leg(leg: dict[str, Any]) -> str:
    """Render an explicit route endpoint pair with its map link in the heading."""
    origin = leg.get("origin") or {}
    destination = leg.get("destination") or {}
    route_label = f'{esc(origin.get("name"))} → {esc(destination.get("name"))}'
    map_url = str(leg.get("map_url") or "")
    if map_url.startswith("https://"):
        link_title = "在高德查看路线" if urlparse(map_url).hostname == "uri.amap.com" else "查看路线依据"
        route_heading = f'<a class="restaurant-route-link" href="{esc(map_url)}" target="_blank" rel="noopener noreferrer" title="{link_title}"><strong>{route_label} ↗</strong></a>'
    else:
        route_heading = f'<strong>{route_label}</strong>'
    return f'''<div class="restaurant-route-leg">
      {route_heading}
      <span>{esc(origin.get("physical_address"))} → {esc(destination.get("physical_address"))}</span>
      <small>{(esc(leg.get("distance_meters")) + "米 · ") if leg.get("distance_meters") is not None else ""}{"估算含缓冲 · " if leg.get("status") == "estimated" else ""}门到门{esc(approximate_minutes(leg.get("door_to_door_minutes")))}</small>
    </div>'''


def render_restaurant_candidate(
    restaurant: dict[str, Any],
    snapshot: dict[str, Any],
    route_evaluation: dict[str, Any],
    role: str,
    nearby_action: dict[str, Any] | None = None,
) -> str:
    """Render one source-backed restaurant candidate without blending platform scores."""
    location = restaurant.get("location") or {}
    operations = snapshot.get("operations") or {}
    signals = []
    for signal in snapshot.get("platform_signals") or []:
        if signal.get("status") == "unavailable":
            value = f'未取得（{signal.get("unavailable_reason") or "需手动复核"}）'
        else:
            rating = f'{signal.get("rating")}/{signal.get("scale")}' if signal.get("rating") is not None else "评分未取得"
            reviews = f'{signal.get("review_count")}条评价' if signal.get("review_count") is not None else "评价量未取得"
            value = f'{rating} · {reviews}'
        signals.append(f'<li><strong>{esc(provider_display_name(signal.get("platform")))}</strong><span>{esc(value)}</span><small>查询于 {esc(signal.get("checked_at"))}{(" · " + esc(signal.get("per_person"))) if signal.get("per_person") else ""}</small></li>')
    community = snapshot.get("community_consensus") or {}
    community_platform = provider_display_name(community.get("platform") or "社区")
    community_text = ""
    community_urls = {
        str(item.get("url") or "")
        for item in community.get("references") or []
        if str(item.get("url") or "").startswith("https://")
    }
    if community:
        community_links = "".join(
            f'<a href="{esc(item.get("url"))}" target="_blank" rel="noopener noreferrer">{esc(item.get("title") or "查看原帖")}{(" · " + esc(item.get("author"))) if item.get("author") else ""} ↗</a>'
            for item in community.get("references") or []
            if str(item.get("url") or "").startswith("https://")
        )
        manual_links = "".join(
            f'<a href="{esc(item.get("url"))}" target="_blank" rel="noopener noreferrer">{esc(item.get("label") or "在小红书搜索这家门店")} ↗</a>'
            for item in community.get("manual_action_links") or []
            if str(item.get("url") or "").startswith("https://")
        )
        if community.get("status") == "unavailable":
            community_text = f'''<div class="restaurant-community"><b>{esc(community_platform)}门店搜索</b>{f'<div class="restaurant-community-links">{manual_links}</div>' if manual_links else ''}</div>'''
        else:
            positive = "、".join(str(x) for x in community.get("positive") or []) or "未形成一致优点"
            negative = "、".join(str(x) for x in community.get("negative") or []) or "未形成一致风险"
            sample_note = " · 样本有限" if community.get("status") == "partial" else ""
            feedback_label = "样本反馈" if community.get("status") == "partial" else "常见反馈"
            community_text = f'''<div class="restaurant-community"><b>{esc(community_platform)}推荐 · {esc(str(community.get("notes_considered") or 0))} 篇近期门店原帖{sample_note}</b><p>{feedback_label}：{esc(positive)}；留意：{esc(negative)}</p>{f'<div class="restaurant-community-links">{community_links}</div>' if community_links else ''}</div>'''
    if snapshot.get("schema_version") == "restaurant-source-snapshot/v2":
        evidence_links = snapshot.get("evidence_links") or []
        lines = "".join(f'<p>{esc(item.get("summary"))}{" · 部分依据" if item.get("status") == "partial" else " · 到店前复核" if item.get("status") == "to_recheck" else ""}</p>' for item in snapshot.get("evidence") or [])
        links = "".join(f'<a href="{esc(item.get("url"))}" target="_blank" rel="noopener noreferrer">{esc(item.get("title") or "查看依据")} ↗</a>' for item in evidence_links)
        community_text = f'<div class="restaurant-community"><b>推荐与核验依据</b>{lines}<div class="restaurant-community-links">{links}</div></div>'
    visual = ""
    media = restaurant.get("media") or []
    display_images = [item for item in media if item.get("kind") == "display_image" and item.get("url")]
    if display_images:
        normalized = [{
            "url": item.get("url"), "alt": item.get("alt"), "source_url": item.get("source_url"),
            "source_label": item.get("source_label"), "author": item.get("author"),
            "license": item.get("license_or_permission"),
        } for item in display_images]
        visual = render_event_images(normalized[:2], str(restaurant.get("name") or "餐厅实景"))
    preview_actions = [{"type": "image_source", "label": item.get("alt") or "查看餐厅相册", "provider": item.get("source_label"), "url": item.get("source_url")} for item in media if item.get("kind") == "link_preview"]
    route_legs = []
    for leg_name in ("from_previous", "to_next"):
        leg = route_evaluation.get(leg_name) or {}
        route_legs.append(render_restaurant_route_leg(leg))
    route_facts = render_facts([
        ("额外绕行", approximate_minutes(route_evaluation.get("detour_minutes"))),
        ("停车/上下客", operations.get("parking")),
    ])
    heading = f'''<span class="restaurant-role">{esc(role)}</span><div><h4>{esc(restaurant.get("name"))}</h4><p>{esc(" · ".join(str(x) for x in restaurant.get("cuisine") or []))}</p></div><span class="restaurant-toggle" aria-hidden="true"></span>'''
    canonical_amap_actions = amap_restaurant_actions(restaurant, route_evaluation)
    supplementary_actions = [
        action for action in merge_actions(
            preview_actions,
            restaurant.get("action_links") or [],
            snapshot.get("action_links") or [],
        )
        if str(action.get("url") or "") not in community_urls
        and not (canonical_amap_actions and is_amap_restaurant_action(action))
    ]
    candidate_actions = merge_actions(
        canonical_amap_actions,
        supplementary_actions,
        [nearby_action] if nearby_action else [],
    )
    per_person = operations.get("per_person") or next((signal.get("per_person") for signal in snapshot.get("platform_signals") or [] if signal.get("per_person")), None)
    approach = (route_evaluation.get("from_previous") or {}).get("door_to_door_minutes")
    body = f'''<div class="restaurant-candidate-body">
      {render_facts([("特色菜", "、".join(str(x) for x in restaurant.get("signature_dishes") or [])), ("人均参考", per_person), ("准确位置", location.get("physical_address")), ("营业", operations.get("opening_hours")), ("到店耗时", approximate_minutes(approach) if approach is not None else None), ("预约方式", actionable_reservation(operations.get("reservation")))])}
      {render_actions(candidate_actions)}
      <details class="restaurant-more"><summary>查看前后路线与口碑依据</summary>{visual}
        <div class="restaurant-routes" aria-label="餐厅前后路线">{"".join(route_legs)}</div>{route_facts}
        {f'<ul class="restaurant-signals">{"".join(signals)}</ul>' if signals else ''}{community_text}
      </details></div>'''
    variant = "recommended" if role == "综合推荐" else "restaurant-candidate-backup"
    expanded = " open" if role == "综合推荐" else ""
    return f'''<details class="restaurant-candidate {variant}"{expanded}><summary class="restaurant-candidate-head">{heading}</summary>{body}</details>'''


def render_meal_candidates(
    meal: dict[str, Any],
    restaurants: dict[str, dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
    route_evaluations: dict[str, dict[str, Any]],
) -> str:
    if meal.get("mode") == "area":
        area = meal.get("area_dining") or {}
        return render_facts(area_meal_facts(meal)) + render_actions(area.get("action_links") or [])
    candidates = sorted(meal.get("candidates") or [], key=lambda item: int(item.get("rank") or 999))
    if not candidates:
        return ""
    selected = meal.get("selected_candidate_id")
    selected_candidate = next(
        (item for item in candidates if str(item.get("restaurant_id") or "") == str(selected or "")),
        candidates[0],
    )
    restaurant_id = str(selected_candidate.get("restaurant_id") or "")
    nearby_action = amap_nearby_restaurant_action(meal)
    recommended_card = render_restaurant_candidate(
        restaurants.get(restaurant_id) or {},
        snapshots.get(str(selected_candidate.get("snapshot_id") or "")) or {},
        route_evaluations.get(str(selected_candidate.get("route_evaluation_id") or "")) or {},
        "综合推荐",
        nearby_action,
    )
    candidates_by_restaurant = {
        str(item.get("restaurant_id") or ""): item for item in candidates
    }
    backup_cards = []
    for fallback_id in meal.get("fallback_candidate_ids") or []:
        fallback_candidate = candidates_by_restaurant.get(str(fallback_id))
        if not fallback_candidate or str(fallback_id) == restaurant_id:
            continue
        backup_cards.append(render_restaurant_candidate(
            restaurants.get(str(fallback_id)) or {},
            snapshots.get(str(fallback_candidate.get("snapshot_id") or "")) or {},
            route_evaluations.get(str(fallback_candidate.get("route_evaluation_id") or "")) or {},
            "备选",
        ))
    return f'''<section class="restaurant-comparison" data-meal-id="{esc(meal.get('id'))}"><div class="restaurant-comparison-head"><span class="section-label">餐厅推荐</span></div>
      <div class="restaurant-grid">{recommended_card}</div>
      {f'<p class="meal-fallback">{esc(meal.get("fallback_rule"))}</p>' if meal.get("fallback_rule") else ''}
      {f'<div class="restaurant-backup-carousel" aria-label="备选餐厅，展开查看">{"".join(backup_cards)}</div>' if backup_cards else ''}</section>'''


def render_weather_badge(weather: dict[str, Any] | None) -> str:
    """Render weather as a compact linked status instead of another fact row."""
    if not weather:
        return ""
    links = [item for item in weather.get("action_links") or [] if str(item.get("url") or "").startswith("https://")]
    link = next((item for item in links if item.get("type") == "weather"), links[0] if links else None)
    if not link:
        return ""
    summary = " · ".join(str(value) for value in [weather.get("summary"), weather.get("temperature"), weather.get("warning")] if value)
    label = f'查看{weather.get("location") or "当地"}天气：{summary or "天气详情"}'
    icon = WEATHER_ICONS.get(str(weather.get("icon_code") or "unknown"), WEATHER_ICONS["unknown"])
    if weather.get("basis_type") == "seasonal":
        icon = "◌"
    return f'''<a class="weather-badge" href="{esc(link.get('url'))}" target="_blank" rel="noopener noreferrer" aria-label="{esc(label)}" title="{esc(label)}"><span aria-hidden="true">{icon}</span></a>'''


def render_admission_panel(event: dict[str, Any], booking_tasks: list[dict[str, Any]], attraction: dict[str, Any]) -> str:
    """Group all go/no-go admission information in one scannable block."""
    admission = event.get("admission") or {}
    if not admission:
        return ""
    official = attraction.get("official") or {}
    official_actions = []
    provider = attraction.get("name") or "景区官方"
    homepage_url = official.get("homepage_url")
    notice_url = official.get("notice_url")
    booking_url = official.get("booking_url")
    if homepage_url:
        official_actions.append({"type": "official_homepage", "label": "景区官网", "provider": provider, "url": homepage_url})
    if booking_url:
        booking_label = "官方预约说明" if official.get("booking_status") == "official_channel_listed" else "官方预约"
        if notice_url == booking_url:
            booking_label = "官方预约与公告"
        official_actions.append({"type": "official_booking", "label": booking_label, "provider": provider, "url": booking_url})
    if notice_url and notice_url != booking_url:
        official_actions.append({"type": "official_notice", "label": "临时公告", "provider": provider, "url": notice_url})
    wechat = official.get("wechat") or {}
    wechat_guide_url = str(wechat.get("guide_url") or "")
    booking_actions = merge_actions(official_actions, *(task.get("action_links") or [] for task in booking_tasks))
    if wechat_guide_url:
        booking_actions = [
            action for action in booking_actions
            if str(action.get("url") or "") != wechat_guide_url
        ]
    wechat_action = render_wechat_action(wechat)
    rows = [
        ("开放", admission.get("opening_hours")),
        ("停止入场", admission.get("last_entry")),
        ("预约方式", admission.get("reservation_method")),
        ("核验/入园", admission.get("entry_requirement")),
    ]
    facts = "".join(
        f'<div><span>{esc(label)}</span><strong>{esc(value)}</strong></div>'
        for label, value in rows if value
    )
    notice = admission.get("notice")
    preparation = "、".join(str(item) for item in event.get("preparation") or [])
    booking_html = render_booking_tasks(booking_tasks)
    cost_html = render_cost_items(
        event.get("cost_items") or [],
        event.get("cost_summary") or "",
        embedded=True,
    )
    return f'''<section class="admission-panel"><div class="section-label">开放与预约</div><div class="admission-grid">{facts}</div>
      {f'<p>{esc(notice)}</p>' if notice else ''}{f'<p class="preparation"><b>出发前准备</b>{esc(preparation)}</p>' if preparation else ''}
      {booking_html}{render_actions(booking_actions, wechat_action)}{cost_html}</section>'''


def render_checkpoints(
    event: dict[str, Any],
    meals: dict[str, dict[str, Any]],
    restaurants: dict[str, dict[str, Any]],
    restaurant_snapshots: dict[str, dict[str, Any]],
    meal_route_evaluations: dict[str, dict[str, Any]],
) -> str:
    """Render an attraction as a nested, time-based entry-to-exit itinerary."""
    execution = event.get("execution") or {}
    checkpoints = sorted(execution.get("checkpoints") or [], key=lambda item: item.get("order", 0))
    if not checkpoints:
        legacy = event.get("visit_order") or []
        checkpoints = [
            {"order": index, "name": name, "required": True, "instruction": "按顺序游览"}
            for index, name in enumerate(legacy, start=1)
        ]
    if not checkpoints:
        return ""
    rows = []
    entry = execution.get("entry") or {}
    exit_point = execution.get("exit") or {}
    last_index = len(checkpoints) - 1
    for index, point in enumerate(checkpoints):
        movement = point.get("move_from_previous") or {}
        move_text = " · ".join(str(value) for value in [movement.get("mode"), movement.get("duration")] if value)
        requirement = "必达" if point.get("required") else "可选"
        point_images = render_event_images((point.get("images") or [])[:3], str(point.get("name") or "景点节点")).replace('class="image-strip"', 'class="checkpoint-images"', 1)
        narration = str(point.get("narration") or "").strip()
        if narration in LEGACY_CHECKPOINT_PLACEHOLDERS:
            narration = ""
        entry_html = ""
        exit_html = ""
        if index == 0:
            entry_detail = " · ".join(
                str(value) for value in (entry.get("location_query"), entry.get("reason")) if value
            )
            entry_html = (
                f'<div class="checkpoint-endpoint checkpoint-entry"><span>入口</span>'
                f'<strong>{esc(entry.get("name"))}</strong>'
                f'{f"<small>{esc(entry_detail)}</small>" if entry_detail else ""}</div>'
            )
        if index == last_index:
            exit_label = f'{execution.get("leave_by")} 前离开' if execution.get("leave_by") else "出口"
            location = exit_point.get("location_query")
            location_html = f"<small>{esc(location)}</small>" if location else ""
            exit_html = (
                f'<div class="checkpoint-endpoint checkpoint-exit"><span>{esc(exit_label)}</span>'
                f'<strong>{esc(exit_point.get("name"))}</strong>'
                f'{location_html}</div>'
            )
        checkpoint_meal = meals.get(str(point.get("meal_id") or "")) if point.get("meal_id") else None
        meal_html = ""
        if checkpoint_meal:
            meal_html = render_meal_candidates(
                checkpoint_meal, restaurants, restaurant_snapshots, meal_route_evaluations,
            )
        rows.append(f'''<li class="checkpoint checkpoint-{esc(point.get('kind') or 'visit')}">
          <div class="checkpoint-time"><strong>{esc(point.get("time") or "顺序")}</strong>{f'<span>– {esc(point.get("end_time"))}</span>' if point.get("end_time") else ''}</div>
          <div class="checkpoint-content">{entry_html}{f'<p class="checkpoint-move">从上一点：{esc(move_text)}</p>' if move_text else ''}
            <div class="checkpoint-title"><strong>{esc(point.get("name"))}</strong><em>{requirement}</em></div>
            {f'<p class="checkpoint-instruction">{esc(point.get("instruction"))}</p>' if point.get("instruction") else ''}
            {f'<p class="checkpoint-narration"><b>现场看点</b>{esc(narration)}</p>' if narration else ''}
            {point_images}{meal_html}{render_actions(point.get("action_links") or [])}
            {f'<small>无法执行时：{esc(point.get("fallback"))}</small>' if point.get("fallback") else ''}
            {exit_html}
          </div></li>''')
    return f'''<section class="checkpoint-list"><div class="section-label">景区内怎么玩</div><ol>{"".join(rows)}</ol>
      {f'<p class="execution-fallback">整体备选：{esc(execution.get("fallback"))}</p>' if execution.get("fallback") else ''}</section>'''


def render_booking_tasks(tasks: list[dict[str, Any]]) -> str:
    """Render reservation instructions inside the attraction admission panel."""
    if not tasks:
        return ""
    cards = []
    for task in tasks:
        facts = render_facts([
            ("抢什么", task.get("product") or task.get("title")),
            ("人数", task.get("quantity")),
            ("何时操作", task.get("next_action_at") or task.get("sales_open_at")),
            ("放票规则", task.get("release_rule")),
            ("截止", task.get("deadline")),
            ("当前状态", traveler_status(task.get("status"))),
            ("具体动作", task.get("action")),
        ])
        cards.append(f'''<article><h5>{esc(task.get("title") or "预约/抢票")}</h5>{facts}</article>''')
    return f'<section class="admission-booking"><h4>预约行动</h4>{"".join(cards)}</section>'


def render_event_images(images: list[dict[str, Any]], title: str) -> str:
    figures = []
    for image in images:
        url = str(image.get("url") or "")
        if not url.startswith("https://"):
            continue
        picture = f'<img src="{esc(url)}" alt="{esc(image.get("alt") or title)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.closest(\'figure\').remove()">'
        source_url = str(image.get("source_url") or "")
        if source_url.startswith("https://"):
            picture = f'<a href="{esc(source_url)}" target="_blank" rel="noopener noreferrer">{picture}</a>'
        attribution = " · ".join(
            str(value) for value in [image.get("source_label"), image.get("author"), image.get("license")]
            if value
        )
        figures.append(f'<figure class="image-item">{picture}{f"<figcaption>{esc(attribution)}</figcaption>" if attribution else ""}</figure>')
    return f'<div class="image-strip">{"".join(figures)}</div>' if figures else ""


def render_community_refs(items: list[dict[str, Any]]) -> str:
    cards = []
    for item in items or []:
        source_url = str(item.get("source_url") or "")
        if not source_url.startswith("https://"):
            continue
        interactions = item.get("interactions") or {}
        metrics = " · ".join(
            label for label in [
                f'赞 {interactions.get("likes")}' if interactions.get("likes") not in (None, "") else "",
                f'评 {interactions.get("comments")}' if interactions.get("comments") not in (None, "") else "",
                f'藏 {interactions.get("collections")}' if interactions.get("collections") not in (None, "") else "",
            ] if label
        )
        cards.append(f'''<a class="community-card" href="{esc(source_url)}" target="_blank" rel="noopener noreferrer"><strong>{esc(item.get("title") or "查看社区参考")}</strong><span>{esc(item.get("author"))}{(" · " + esc(metrics)) if metrics else ""}</span>{f'<small>{esc(item.get("reason"))}</small>' if item.get("reason") else ''}</a>''')
    if not cards:
        return ""
    return f'''<section class="community-refs"><h4>小红书近期体验参考</h4><p>用于体感、拥挤和避坑判断；开放、票价、预约及交通规则仍以官方来源为准。</p><div>{"".join(cards)}</div></section>'''


def dining_fallback_text(value: Any, *, allow_legacy_text: bool = False) -> str:
    research_evidence.validate_dining_fallback(value, allow_legacy_text=allow_legacy_text)
    if isinstance(value, str):
        return value.strip()
    return f"{value['name'].strip()}（{value['physical_address'].strip()}）：{value['plan'].strip()}"


def food_walk_lines(event: dict[str, Any]) -> list[str]:
    walk = event.get("food_walk")
    research_evidence.validate_food_walk_structure(walk)
    return [
        f"从 {(walk.get('entry') or {}).get('name')}（{(walk.get('entry') or {}).get('physical_address')}）进入，至 {(walk.get('exit') or {}).get('name')}（{(walk.get('exit') or {}).get('physical_address')}）离开",
        "想吃：" + "、".join(str(item.get("name") or "") for item in walk.get("food_items") or []),
        f"人均预算约 {walk.get('budget_per_person')} 元（估算，实际以摊位标价为准）",
        "无法逛吃时：" + dining_fallback_text(walk["fallback"], allow_legacy_text=True),
        *([str(walk["pet_note"])] if walk.get("pet_note") else []),
    ]


def area_meal_facts(meal: dict[str, Any]) -> list[tuple[str, Any]]:
    area = meal.get("area_dining") or {}
    return [
        ("用餐区域", area.get("name")), ("位置", area.get("physical_address")),
        ("吃法", "、".join(area.get("food_options") or [])),
        ("预算预留", f'人均约 {area.get("budget_per_person")} 元（区域安排，未选具体门店）'),
        ("适配", area.get("why_here")), ("供给依据", area.get("availability_basis")),
        ("交通估算", area.get("route_note")),
        ("用餐备选", dining_fallback_text(area.get("fallback"))),
    ]
