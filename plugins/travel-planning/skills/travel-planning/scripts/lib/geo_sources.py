"""Resolve places, routes, weather and manual verification links."""
from __future__ import annotations

import argparse
import os
from typing import Any
from urllib.parse import urlencode

from .source_common import (
    AMAP_API, AMAP_DOCS, NOMINATIM_SEARCH, OPEN_METEO_FORECAST, OPEN_METEO_GEOCODING, SourceError,
    WEATHER_CODES, checked_at, weather_icon_code,
)


def get_amap_key() -> str | None:
    return os.environ.get("AMAP_API_KEY") or os.environ.get("AMAP_MAPS_API_KEY")


def resolve_location(name: str, *, request_json) -> dict[str, Any]:
    data = request_json(
        OPEN_METEO_GEOCODING,
        {"name": name, "count": 1, "language": "zh", "format": "json"},
    )
    results = data.get("results") or []
    if not results:
        raise SourceError(f"未找到地点：{name}")
    result = results[0]
    return {
        "name": result.get("name"),
        "admin1": result.get("admin1"),
        "country": result.get("country"),
        "latitude": result.get("latitude"),
        "longitude": result.get("longitude"),
        "timezone": result.get("timezone"),
    }


def weather(args: argparse.Namespace, *, request_json, resolve_location) -> dict[str, Any]:
    if args.location:
        location = resolve_location(args.location)
        latitude, longitude = location["latitude"], location["longitude"]
    else:
        if args.latitude is None or args.longitude is None:
            raise SourceError("必须提供 --location，或同时提供 --latitude 和 --longitude")
        latitude, longitude = args.latitude, args.longitude
        location = {
            "name": args.name or f"{latitude},{longitude}",
            "latitude": latitude,
            "longitude": longitude,
        }

    daily_fields = [
        "weather_code",
        "temperature_2m_max",
        "temperature_2m_min",
        "precipitation_sum",
        "precipitation_probability_max",
        "wind_speed_10m_max",
        "wind_gusts_10m_max",
        "uv_index_max",
        "sunrise",
        "sunset",
    ]
    data = request_json(
        OPEN_METEO_FORECAST,
        {
            "latitude": latitude,
            "longitude": longitude,
            "daily": ",".join(daily_fields),
            "timezone": "auto",
            "forecast_days": args.days,
        },
    )
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    forecasts = []
    for index, date in enumerate(dates):
        row = {"date": date}
        for field in daily_fields:
            values = daily.get(field) or []
            row[field] = values[index] if index < len(values) else None
        row["summary"] = WEATHER_CODES.get(row["weather_code"], f'天气代码 {row["weather_code"]}')
        row["icon_code"] = weather_icon_code(row["weather_code"])
        forecasts.append(row)
    location_label = location.get("name") or f"{latitude},{longitude}"
    return {
        "status": "platform_reported",
        "provider": "Open-Meteo",
        "location": location,
        "timezone": data.get("timezone"),
        "daily_units": data.get("daily_units") or {},
        "forecasts": forecasts,
        "checked_at": checked_at(),
        "action_links": [
            {
                "type": "weather",
                "label": f"在 Windy 查看{location_label}天气",
                "provider": "Windy",
                "url": "https://www.windy.com/",
                "checked_at": checked_at(),
                "disclaimer": f"在站内定位 {latitude},{longitude}；出发前48小时复核",
            },
            {
                "type": "weather_warning",
                "label": "查看中央气象台预警",
                "provider": "中央气象台",
                "url": "https://www.nmc.cn/publish/alarm.html",
                "checked_at": checked_at(),
                "disclaimer": "中国境内预警以官方发布为准",
            },
        ],
        "sources": [
            {"title": "Open-Meteo Forecast API", "url": "https://open-meteo.com/en/docs", "kind": "weather_api"},
            {"title": "中央气象台预警", "url": "https://www.nmc.cn/publish/alarm.html", "kind": "manual_warning_check"},
        ],
        "disclaimer": "预报会变化；出发前 48 小时复核，中国境内预警以官方气象机构为准。",
    }


def amap_request(path: str, params: dict[str, Any], *, request_json) -> dict[str, Any]:
    key = get_amap_key()
    if not key:
        raise SourceError("未配置高德 Key；请设置 AMAP_API_KEY 或 AMAP_MAPS_API_KEY")
    data = request_json(f"{AMAP_API}{path}", {"key": key, **params})
    if str(data.get("status")) != "1":
        raise SourceError(f'高德 API 返回错误：{data.get("info") or "unknown"}')
    return data


def amap_place(args: argparse.Namespace, *, amap_request) -> dict[str, Any]:
    data = amap_request(
        "/v5/place/text",
        {"keywords": args.keywords, "region": args.city, "page_size": args.limit, "show_fields": "business"},
    )
    places = []
    for poi in (data.get("pois") or [])[: args.limit]:
        name = poi.get("name")
        location = poi.get("location")
        marker_url = None
        if name and location:
            marker_url = "https://uri.amap.com/marker?" + urlencode(
                {
                    "position": location,
                    "name": name,
                    "src": "travel-planning",
                    "coordinate": "gaode",
                    "callnative": 0,
                }
            )
        places.append(
            {
                "id": poi.get("id"),
                "name": name,
                "address": poi.get("address"),
                "location": location,
                "type": poi.get("type"),
                "business": poi.get("business"),
                "map_url": marker_url,
            }
        )
    return {
        "status": "platform_reported",
        "provider": "高德开放平台",
        "query": {"keywords": args.keywords, "city": args.city},
        "places": places,
        "checked_at": checked_at(),
        "source": {"title": "高德地图 Web 服务 API", "url": "https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch"},
        "disclaimer": "景区入口名称与开放状态仍需景区官方来源确认。",
    }


def osm_place(args: argparse.Namespace, *, request_json) -> dict[str, Any]:
    """Low-volume overseas place lookup through the public Nominatim endpoint."""
    data = request_json(
        NOMINATIM_SEARCH,
        {
            "q": args.query,
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": args.limit,
            "accept-language": args.language,
            "countrycodes": args.countrycodes,
        },
    )
    if not isinstance(data, list):
        raise SourceError("Nominatim 未返回有效地点列表")
    places = []
    for item in data[: args.limit]:
        lat, lon = item.get("lat"), item.get("lon")
        map_url = None
        if lat and lon:
            map_url = f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=18/{lat}/{lon}"
        places.append(
            {
                "osm_type": item.get("osm_type"),
                "osm_id": item.get("osm_id"),
                "name": item.get("name") or item.get("display_name"),
                "display_name": item.get("display_name"),
                "latitude": lat,
                "longitude": lon,
                "category": item.get("category"),
                "type": item.get("type"),
                "address": item.get("address") or {},
                "map_url": map_url,
            }
        )
    return {
        "status": "platform_reported",
        "provider": "Nominatim / OpenStreetMap",
        "query": {"text": args.query, "countrycodes": args.countrycodes},
        "places": places,
        "checked_at": checked_at(),
        "source": {"title": "OpenStreetMap Nominatim", "url": "https://nominatim.org/release-docs/latest/api/Search/"},
        "disclaimer": "仅用于低频地点候选检索；名称和坐标需与景区官网或地图平台交叉核对，入口开放状态以景区官方为准。",
    }


def route_options(mode: str, data: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    route = data.get("route") or {}
    raw_options = route.get("transits") if mode == "transit" else route.get("paths")
    options = []
    for item in (raw_options or [])[:limit]:
        option = {
            "distance_meters": item.get("distance"),
            "duration_seconds": item.get("duration"),
        }
        if mode == "transit":
            option.update(
                {
                    "cost": item.get("cost"),
                    "walking_distance_meters": item.get("walking_distance"),
                    "nightflag": item.get("nightflag"),
                    "segments": item.get("segments") or [],
                }
            )
        else:
            option.update(
                {
                    "strategy": item.get("strategy"),
                    "tolls": item.get("tolls"),
                    "steps": [
                        {
                            "instruction": step.get("instruction"),
                            "road": step.get("road"),
                            "distance_meters": step.get("distance"),
                            "duration_seconds": step.get("duration"),
                        }
                        for step in item.get("steps") or []
                    ],
                }
            )
        options.append(option)
    return options


def amap_route(args: argparse.Namespace, *, amap_request) -> dict[str, Any]:
    if args.mode == "transit" and not args.city:
        raise SourceError("公交/地铁路线必须提供 --city（城市名或 citycode）")
    path = {
        "walking": "/v3/direction/walking",
        "driving": "/v3/direction/driving",
        "transit": "/v3/direction/transit/integrated",
    }[args.mode]
    data = amap_request(
        path,
        {"origin": args.origin, "destination": args.destination, "city": args.city, "extensions": "all"},
    )
    navigation_url = "https://uri.amap.com/navigation?" + urlencode(
        {
            "from": f"{args.origin},起点",
            "to": f"{args.destination},终点",
            "mode": {"walking": "walk", "driving": "car", "transit": "bus"}[args.mode],
            "policy": 0,
            "src": "travel-planning",
            "callnative": 0,
        }
    )
    return {
        "status": "platform_reported",
        "provider": "高德开放平台",
        "query": {
            "mode": args.mode,
            "origin": args.origin,
            "destination": args.destination,
            "city": args.city,
        },
        "options": route_options(args.mode, data, args.limit),
        "navigation_url": navigation_url,
        "checked_at": checked_at(),
        "source": {"title": "高德路径规划 API", "url": AMAP_DOCS},
        "disclaimer": "时间是平台查询时估算；出发时用实时导航复核。",
    }


def manual_link(label: str, url: str, provider: str, disclaimer: str) -> dict[str, Any]:
    return {
        "type": "source",
        "label": label,
        "provider": provider,
        "url": url,
        "checked_at": checked_at(),
        "disclaimer": disclaimer,
        "manual_required": True,
    }


def fallback(args: argparse.Namespace) -> dict[str, Any]:
    conditions = {
        "date": args.date,
        "origin": args.origin,
        "destination": args.destination,
        "city": args.city,
        "keywords": args.keywords,
        "travelers": args.travelers,
        "fields": args.fields,
    }
    summary = "、".join(str(value) for value in conditions.values() if value)
    links: list[dict[str, Any]] = []
    if args.kind == "train":
        label = f"在 12306 查询：{args.origin or '出发站'} → {args.destination or '到达站'}"
        if args.date:
            label += f"·{args.date}"
        links.append(manual_link(label, "https://www.12306.cn/index/", "12306", f"核对车次、时刻、席别价格和查询时余票；{args.recheck}"))
    elif args.kind == "ctrip":
        product = args.product or "旅行产品"
        links.append(manual_link(f"在携程查询{product}：{summary or '请填写查询条件'}", "https://www.ctrip.com/", "携程", f"库存与价格以平台当时显示为准；{args.recheck}"))
    elif args.kind == "map":
        query = args.keywords or args.destination or args.city or "目的地"
        if args.map_provider == "google":
            url = "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query})
            links.append(manual_link(f"在 Google Maps 查询：{summary or query}", url, "Google Maps", f"复核入口、路线和实时耗时；{args.recheck}"))
        else:
            url = "https://uri.amap.com/search?" + urlencode(
                {"keyword": query, "city": args.city or "", "src": "travel-planning", "callnative": 0}
            )
            links.append(manual_link(f"在高德地图查询：{summary or query}", url, "高德地图", f"复核入口、路线和实时耗时；{args.recheck}"))
    elif args.kind == "weather":
        links.append(manual_link(f"在中国天气网查询：{summary or '目的地与日期'}", "https://www.weather.com.cn/", "中国天气网", f"复核预报、降雨和紫外线；{args.recheck}"))
        links.append(manual_link("查看中央气象台当前预警", "https://www.nmc.cn/publish/alarm.html", "中央气象台", f"确认是否存在有效预警；{args.recheck}"))
    elif args.kind == "attraction":
        if not args.url:
            raise SourceError("景区手动复核必须提供已定位的官方 --url，不能猜测首页或深链")
        links.append(manual_link(f"查看景区官方信息：{summary or args.keywords or '开放与票务'}", args.url, "景区官方", f"核对门票、开放/停止入场、预约、入口和临时公告；{args.recheck}"))
    elif args.kind == "xiaohongshu":
        query = args.keywords or args.destination or args.city or "目的地 当季 入口 避坑"
        links.append(manual_link(f"在小红书搜索：{query}", "https://www.xiaohongshu.com/explore", "小红书", f"需登录后输入该检索词；社区经验须与官方来源交叉核验；{args.recheck}"))
    return {
        "status": "to_recheck",
        "kind": args.kind,
        "query_conditions": {key: value for key, value in conditions.items() if value},
        "action_links": links,
        "checked_at": checked_at(),
    }
