"""Shared source configuration, HTTP transport and time helpers."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from scripts.runtime_env import (
    SOURCE_KEYS, SourceEnvironmentError, load_source_environment, source_config_file,
)

OPEN_METEO_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"

OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"

AMAP_API = "https://restapi.amap.com"

AMAP_DOCS = "https://lbs.amap.com/api/webservice/guide/api/direction"

NOMINATIM_SEARCH = "https://nominatim.openstreetmap.org/search"

USER_AGENT = "travel-planning/1.0 (read-only public API client)"

SKILL_ROOT = Path(__file__).resolve().parents[2]

LOCAL_CONFIG_FILE = source_config_file(os.environ)

XHS_DEFAULT_URL = "http://127.0.0.1:18061/mcp"

XHS_DEFAULT_DATA_ROOT = Path.home() / ".local" / "share" / "travel-planning" / "xiaohongshu-mcp"

XHS_DATA_ROOT = Path(
    os.environ.get(
        "TRAVEL_XHS_MCP_HOME",
        str(XHS_DEFAULT_DATA_ROOT),
    )
).expanduser().resolve()

XHS_TOKEN_CACHE = XHS_DATA_ROOT / "state" / "search-tokens.json"

ALLOWED_LOCAL_CONFIG_KEYS = SOURCE_KEYS

TRANSPORT_COVERAGE_SORTS = (6, 7, 4, 3, 2)

TRANSPORT_SORT_LABELS = {
    2: "recommended",
    3: "price_asc",
    4: "duration_asc",
    6: "departure_early",
    7: "departure_late",
}

PREFLIGHT_SOURCES = (
    "amap-maps",
    "variflight-aviation",
    "variflight-tripmatch",
    "flyai",
    "open-meteo",
    "xiaohongshu",
)

WEATHER_CODES = {
    0: "晴",
    1: "大部晴朗",
    2: "局部多云",
    3: "阴",
    45: "雾",
    48: "雾凇",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "强毛毛雨",
    56: "轻微冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "轻微冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "小阵雨",
    81: "阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "强阵雪",
    95: "雷暴",
    96: "雷暴伴小冰雹",
    99: "雷暴伴强冰雹",
}


def weather_icon_code(code: int | None) -> str:
    if code == 0:
        return "clear_day"
    if code in {1, 2}:
        return "partly_cloudy"
    if code == 3:
        return "cloudy"
    if code in {45, 48}:
        return "fog"
    if code in {51, 53, 55, 56, 57}:
        return "drizzle"
    if code in {61, 63, 66, 80, 81}:
        return "rain"
    if code in {65, 67, 82}:
        return "heavy_rain"
    if code in {71, 73, 75, 77, 85, 86}:
        return "snow"
    if code in {95, 96, 99}:
        return "thunderstorm"
    return "unknown"


class SourceError(RuntimeError):
    """A source is unavailable or returned an invalid response."""


def load_local_config(path: Path = LOCAL_CONFIG_FILE) -> None:
    """Load the plugin-level allowlisted provider environment into this process."""
    try:
        environment = load_source_environment(
            os.environ,
            allowed_keys=ALLOWED_LOCAL_CONFIG_KEYS,
            config_path=path,
        )
    except SourceEnvironmentError as error:
        raise SourceError(str(error)) from error
    for key in ALLOWED_LOCAL_CONFIG_KEYS:
        if environment.get(key) and key not in os.environ:
            os.environ[key] = environment[key]


def checked_at() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def request_json(base_url: str, params: dict[str, Any], timeout: int = 20) -> Any:
    clean = {key: value for key, value in params.items() if value not in (None, "")}
    url = f"{base_url}?{urlencode(clean, doseq=True)}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise SourceError(f"HTTP {error.code}: {base_url}") from error
    except URLError as error:
        raise SourceError(f"无法访问 {base_url}: {error.reason}") from error
    except json.JSONDecodeError as error:
        raise SourceError(f"来源未返回有效 JSON: {base_url}") from error


def post_json(url: str, payload: dict[str, Any], timeout: int = 60) -> Any:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        message = f"HTTP {error.code}: {url}"
        try:
            body = json.loads(error.read().decode("utf-8"))
            detail = body.get("error") or body.get("message")
            code = body.get("code")
            if detail:
                message += f" · {code + ': ' if code else ''}{detail}"
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass
        raise SourceError(message) from error
    except URLError as error:
        raise SourceError(f"无法访问 {url}: {error.reason}") from error
    except json.JSONDecodeError as error:
        raise SourceError(f"来源未返回有效 JSON: {url}") from error


def xhs_mcp_url() -> str:
    raw = os.environ.get("XHS_MCP_URL", XHS_DEFAULT_URL).rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise SourceError("XHS_MCP_URL 只允许本机 loopback HTTP 地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise SourceError("XHS_MCP_URL 不能包含凭证、查询参数或片段")
    if not parsed.path.endswith("/mcp"):
        raise SourceError("XHS_MCP_URL 必须指向 /mcp 端点")
    return raw


def output(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
