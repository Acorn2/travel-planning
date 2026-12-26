"""Probe selected travel data sources."""
from __future__ import annotations

import argparse
import os
import time
from typing import Any

from scripts.providers.amap_mcp import (
    command as amap_mcp_command, load_config as load_amap_environment,
)
from scripts.runtime_env import SourceEnvironmentError
from source_adapters import (
    AdapterError, PROVIDERS, provider_capabilities, provider_command, run_json_cli,
)

from .geo_sources import get_amap_key
from .query_cache import health_key
from .xhs_availability import error_for
from .source_common import (
    LOCAL_CONFIG_FILE, OPEN_METEO_FORECAST, PREFLIGHT_SOURCES, SourceError, checked_at, xhs_mcp_url,
)


def capabilities(_: argparse.Namespace) -> dict[str, Any]:
    return {
        "attraction_official": {
            "adapter_available": True,
            "live_query_available": False,
            "integration": "公共搜索定位官方页 + 证据归档 + 官方 HTTPS 复核链接",
            "fields": ["门票", "开放时间", "停止入场", "预约", "入口", "临时公告"],
        },
        "weather": {
            "available": True,
            "provider": "Open-Meteo",
            "credential_required": False,
            "fields": ["近期预报", "降雨", "风速", "紫外线", "日出", "日落", "图标代码", "天气查看入口", "预警复核入口"],
            "warning_fallback": "https://www.nmc.cn/publish/alarm.html",
        },
        "map": {
            "available": True,
            "providers": [
                {
                    "name": "高德开放平台",
                    "available": bool(get_amap_key()),
                    "scope": "中国境内 POI 与路径",
                    "credential_required": True,
                    "transport": "官方 stdio MCP + Web 服务 API",
                    "mcp_server": "amap-maps",
                    "mcp_package": "@amap/amap-maps-mcp-server@0.0.8",
                    "skill": "$amap-maps",
                },
                {"name": "Nominatim / OpenStreetMap", "available": True, "scope": "境外地点与入口候选检索", "credential_required": False},
            ],
            "accepted_env": ["AMAP_API_KEY", "AMAP_MAPS_API_KEY"],
            "local_config_file": str(LOCAL_CONFIG_FILE),
            "fields": ["POI/入口", "步行", "公交/地铁", "驾车", "门到门基础耗时"],
        },
        "train": {
            "adapter_available": True,
            "live_query_available": provider_capabilities()["fliggy_flyai"]["live_query_available"],
            "provider": "飞猪 FlyAI / 飞常准 Tripmatch；12306 最终复核",
            "integration": "授权平台只读查询 + 12306 官方查询页用户会话交接",
            "reason": "不调用或逆向 12306 非公开接口；平台结果不能替代 12306 最终余票与出票确认",
            "manual_url": "https://www.12306.cn/index/",
        },
        "ctrip": {
            "adapter_available": True,
            "live_query_available": False,
            "provider": "携程",
            "integration": "平台查询页用户会话交接",
            "reason": "未配置获授权的官方数据接口",
            "manual_url": "https://www.ctrip.com/",
        },
        "travel_inventory": {
            "snapshot_schema": "travel-source-snapshot/v1",
            "providers": provider_capabilities(),
            "consent_required_per_query": False,
            "query_policy": "已配置的只读供应商查询在深度规划中直接执行，不逐次请求用户确认",
            "boundary": "只读查询；不提交订单、不占座、不付款；价格、库存和运行状态需在下单前复核",
            "generic_flyai_skill": "$flyai（航班、火车、酒店、景点、活动和旅行产品）",
        },
        "xiaohongshu": {
            "adapter_available": True,
            "live_query_requires": ["固定版本本地 MCP 已安装并启动", "用户本人已扫码登录"],
            "provider": "xpzouying/xiaohongshu-mcp（非官方，固定 v2.5.0）",
            "transport": "MCP Streamable HTTP + 独立无头浏览器",
            "fields": ["近期玩法", "昼夜体验", "入口体验", "拥挤与避坑", "包车和行李体验"],
            "setup": "python3 skills/xiaohongshu/scripts/setup.py install",
            "start": "python3 skills/xiaohongshu/scripts/setup.py start",
            "endpoint": xhs_mcp_url(),
            "travel_default": "read_only",
        },
        "checked_at": checked_at(),
    }


def _preflight_failure(
    source_id: str,
    kind: str,
    required: bool,
    error: Exception,
    started_at: float,
) -> dict[str, Any]:
    failure_kind = error.failure_kind if isinstance(error, AdapterError) else "unavailable"
    return {
        "source_id": source_id,
        "kind": kind,
        "required": required,
        "status": "unavailable",
        "failure_kind": failure_kind,
        "message": str(error),
        "latency_ms": round((time.monotonic() - started_at) * 1000),
    }


def _mcp_preflight(
    *,
    source_id: str,
    command: list[str],
    environment: dict[str, str],
    expected_tools: set[str],
    smoke_tool: str,
    smoke_arguments: dict[str, Any],
    required: bool,
    timeout: int,
    skip_upstream: bool, call_mcp_stdio, probe_mcp_stdio) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        transport = probe_mcp_stdio(command, environment, timeout, expected_tools)
        if skip_upstream:
            upstream = {"status": "skipped", "reason": "--skip-upstream"}
            status = "degraded"
        else:
            call_mcp_stdio(command, smoke_tool, smoke_arguments, environment, timeout)
            upstream = {"status": "ready", "tool": smoke_tool}
            status = "ready"
        return {
            "source_id": source_id,
            "kind": "mcp_stdio",
            "required": required,
            "status": status,
            "transport": transport,
            "upstream": upstream,
            "latency_ms": round((time.monotonic() - started_at) * 1000),
        }
    except (AdapterError, OSError, RuntimeError, SourceEnvironmentError) as error:
        return _preflight_failure(source_id, "mcp_stdio", required, error, started_at)


def _amap_preflight(args: argparse.Namespace, required: bool, *, _mcp_preflight) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        environment = load_amap_environment(os.environ.copy())
        if not environment.get("AMAP_MAPS_API_KEY"):
            raise AdapterError("credential_missing", "未配置 AMAP_MAPS_API_KEY 或 AMAP_API_KEY")
        command = amap_mcp_command()
    except (AdapterError, OSError, RuntimeError, SourceEnvironmentError) as error:
        return _preflight_failure("amap-maps", "mcp_stdio", required, error, started_at)
    return _mcp_preflight(
        source_id="amap-maps",
        command=command,
        environment=environment,
        expected_tools={"maps_weather", "maps_text_search"},
        smoke_tool="maps_weather",
        smoke_arguments={"city": args.city},
        required=required,
        timeout=args.timeout,
        skip_upstream=args.skip_upstream,
    )


def _variflight_preflight(
    args: argparse.Namespace,
    provider_id: str,
    source_id: str,
    expected_tools: set[str],
    smoke_tool: str,
    smoke_arguments: dict[str, Any],
    required: bool, *, _mcp_preflight, adapter) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        provider = adapter(provider_id)
        environment = provider.environment()
        spec = PROVIDERS[provider_id]
        if spec.credential_env and not environment.get(spec.credential_env):
            raise AdapterError("credential_missing", f"未配置 {spec.credential_env}")
        command = provider_command(spec)
    except (AdapterError, OSError, RuntimeError, SourceEnvironmentError) as error:
        return _preflight_failure(source_id, "mcp_stdio", required, error, started_at)
    return _mcp_preflight(
        source_id=source_id,
        command=command,
        environment=environment,
        expected_tools=expected_tools,
        smoke_tool=smoke_tool,
        smoke_arguments=smoke_arguments,
        required=required,
        timeout=args.timeout,
        skip_upstream=args.skip_upstream,
    )


def _flyai_preflight(args: argparse.Namespace, required: bool, *, adapter) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        provider = adapter("fliggy_flyai")
        environment = provider.environment()
        command = provider_command(PROVIDERS["fliggy_flyai"])
        if args.skip_upstream:
            upstream = {"status": "skipped", "reason": "--skip-upstream"}
            status = "degraded"
        else:
            run_json_cli(
                command + ["keyword-search", "--query", f"{args.city} 景点"],
                environment,
                args.timeout,
            )
            upstream = {"status": "ready", "command": "keyword-search"}
            status = "ready"
        return {
            "source_id": "flyai",
            "kind": "cli_to_vendor_mcp_api",
            "required": required,
            "status": status,
            "runtime": {"status": "ready", "pinned_version": PROVIDERS["fliggy_flyai"].version},
            "upstream": upstream,
            "latency_ms": round((time.monotonic() - started_at) * 1000),
        }
    except (AdapterError, OSError, RuntimeError, SourceEnvironmentError) as error:
        return _preflight_failure("flyai", "cli_to_vendor_mcp_api", required, error, started_at)


def _weather_preflight(args: argparse.Namespace, required: bool, *, request_json) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        if args.skip_upstream:
            return {
                "source_id": "open-meteo",
                "kind": "public_api",
                "required": required,
                "status": "degraded",
                "upstream": {"status": "skipped", "reason": "--skip-upstream"},
                "latency_ms": round((time.monotonic() - started_at) * 1000),
            }
        payload = request_json(
            OPEN_METEO_FORECAST,
            {
                "latitude": 39.9042,
                "longitude": 116.4074,
                "daily": "weather_code",
                "forecast_days": 1,
                "timezone": "auto",
            },
            timeout=args.timeout,
        )
        if not isinstance(payload, dict) or not payload.get("daily"):
            raise SourceError("Open-Meteo 健康探测未返回 daily 数据")
        return {
            "source_id": "open-meteo",
            "kind": "public_api",
            "required": required,
            "status": "ready",
            "upstream": {"status": "ready"},
            "latency_ms": round((time.monotonic() - started_at) * 1000),
        }
    except (OSError, RuntimeError, SourceError) as error:
        return _preflight_failure("open-meteo", "public_api", required, error, started_at)


def _xiaohongshu_preflight(args: argparse.Namespace, required: bool, *, probe_xhs, xhs_login_status) -> dict[str, Any]:
    started_at = time.monotonic()
    try:
        transport = probe_xhs(args.timeout, online=not args.skip_upstream)
        if args.skip_upstream:
            session = {"status": "skipped", "reason": "--skip-upstream"}
            status = "degraded"
        else:
            session = xhs_login_status(argparse.Namespace(timeout=args.timeout))
            if session.get("status") != "authenticated":
                raise error_for("login_required", "login")
            status = "ready"
        return {
            "source_id": "xiaohongshu",
            "kind": "mcp_streamable_http",
            "scope": "transport" if args.skip_upstream else "login",
            "search_availability": "unconfirmed",
            "required": required,
            "status": status,
            "transport": transport,
            "session": session,
            "latency_ms": round((time.monotonic() - started_at) * 1000),
        }
    except (AdapterError, OSError, RuntimeError, SourceError) as error:
        if isinstance(error, AdapterError) and not hasattr(error, "recovery"):
            error = error_for(error.failure_kind, "transport")
        problem = _preflight_failure("xiaohongshu", "mcp_streamable_http", required, error, started_at)
        info = getattr(error, "recovery", {})
        return {**problem, "recovery": info, "search_availability": "blocked" if info.get("paused") else "unconfirmed"}


def preflight(args: argparse.Namespace, *, _amap_preflight, _flyai_preflight, _variflight_preflight, _weather_preflight, _xiaohongshu_preflight, run_query) -> dict[str, Any]:
    if not getattr(args, "phase", None):
        args.phase = "preflight"
    required = set(args.require or [])
    selected = set(PREFLIGHT_SOURCES) if getattr(args, "all_sources", False) else set(getattr(args, "source", None) or []) | required
    probes = {
        "amap-maps": lambda: _amap_preflight(args, "amap-maps" in required),
        "variflight-aviation": lambda: _variflight_preflight(args, "variflight_aviation", "variflight-aviation",
            {"getFutureWeatherByAirport", "searchFlightsByDepArr"}, "getFutureWeatherByAirport",
            {"airport": args.airport}, "variflight-aviation" in required),
        "variflight-tripmatch": lambda: _variflight_preflight(args, "variflight_tripmatch", "variflight-tripmatch",
            {"searchTrainStations", "searchTrainTicketsByCity"}, "searchTrainStations",
            {"query": args.city}, "variflight-tripmatch" in required),
        "flyai": lambda: _flyai_preflight(args, "flyai" in required),
        "open-meteo": lambda: _weather_preflight(args, "open-meteo" in required),
        "xiaohongshu": lambda: _xiaohongshu_preflight(args, "xiaohongshu" in required),
    }
    checks = []
    for source_id in PREFLIGHT_SOURCES:
        if source_id not in selected:
            continue
        def probe(source_id=source_id):
            result = probes[source_id]()
            result["checked_at"] = checked_at()
            return result
        if args.skip_upstream:
            # An offline handshake must not consume or create a live health proof.
            result = probe()
            result["execution"] = {"mode": "fresh", "offline": True}
        else:
            result = dict(run_query(args, "preflight-" + source_id, {}, probe, source_id,
                                    reuse_key=health_key(source_id)))
            result["execution"] = getattr(args, "_execution", {"mode": "fresh"})
        result["required"] = source_id in required
        if source_id == "xiaohongshu" and result.get("status") == "authenticated":
            result.update(status="ready", source_id=source_id, scope="login", operation="check-login-status")
        if source_id == "xiaohongshu" and result.get("search_availability") == "available":
            result["search_availability"] = "cached"
        if "latency_ms" in result:
            result["probe_latency_ms"] = result["latency_ms"]
        result["latency_ms"] = result["execution"].get("elapsed_ms", result.get("latency_ms", 0))
        checks.append(result)
    required_failures = [check["source_id"] for check in checks if check["required"] and check["status"] != "ready"]
    status = ("not_requested" if not checks else "unavailable" if required_failures else
              "degraded" if any(check["status"] != "ready" for check in checks) else "ready")
    return {
        "schema_version": "travel-source-preflight/v1", "status": status,
        "selected_sources": sorted(selected), "skipped_sources": sorted(set(PREFLIGHT_SOURCES) - selected),
        "required_sources": sorted(required), "required_failures": required_failures,
        "checks": checks, "checked_at": checked_at(),
    }
