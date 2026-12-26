#!/usr/bin/env python3
"""Query approved travel data sources and build manual verification fallbacks."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
PLUGIN_ROOT = SCRIPTS_DIR.parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))
import argparse
from contextlib import nullcontext
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

import execution_log
import xhs_comment_contract
import xhs_search_contract
from research_workspace import (
    INVENTORY_PRODUCTS_BY_DOMAIN, WorkspaceError, read_json as read_workspace_json,
    store_source_snapshot,
)
from scripts.providers.amap_mcp import (
    command as amap_mcp_command, load_config as load_amap_environment,
)
from scripts.runtime_env import (
    SOURCE_KEYS, SourceEnvironmentError, load_source_environment, source_config_file,
)
from source_adapters import (
    AdapterError, PROVIDERS, adapter, call_mcp_stdio,
    probe_mcp_stdio, provider_capabilities, provider_command, run_json_cli,
)
from xhs_images import cache_images, images_digest, prepare_images

from lib import geo_sources, source_cli, source_preflight, travel_providers, xhs_availability, xhs_batch, xhs_client
from lib.geo_sources import fallback, get_amap_key, manual_link, route_options
from lib.query_cache import (
    QUERY_PHASES, SOURCE_REVISION, command_parameters, health_key, query_phase, run_query,
    source_context,
)
from lib.source_cli import (
    add_external_query_options, add_flyai_flight_options, add_flyai_train_options, flight_number,
    iata_code, iso_date, positive_int,
)
from lib.source_common import (
    ALLOWED_LOCAL_CONFIG_KEYS, AMAP_API, AMAP_DOCS, LOCAL_CONFIG_FILE, NOMINATIM_SEARCH,
    OPEN_METEO_FORECAST, OPEN_METEO_GEOCODING, PREFLIGHT_SOURCES, SKILL_ROOT, SourceError,
    TRANSPORT_COVERAGE_SORTS, TRANSPORT_SORT_LABELS, USER_AGENT, WEATHER_CODES, XHS_DATA_ROOT,
    XHS_DEFAULT_DATA_ROOT, XHS_DEFAULT_URL, XHS_TOKEN_CACHE, checked_at, load_local_config, output,
    post_json, request_json, weather_icon_code, xhs_mcp_url,
)
from lib.source_preflight import _preflight_failure, capabilities
from lib.travel_providers import provider_coverage_query
from lib.xhs_availability import probe_xhs
from lib.xhs_client import (
    xhs_mcp_call, xhs_mcp_token_cache_path, xhs_review, xhs_save_review, xhs_state,
)
from lib.xhs_content import (
    XHS_COMMENT_ANCHOR_PATTERNS, XHS_COMMENT_DEFAULT_TOPIC, XHS_COMMENT_TOPIC_RULES,
    _xhs_comment_anchors, _xhs_comment_datetime, _xhs_comment_text, _xhs_numeric_value,
    build_xhs_comment_insights, classify_xhs_comment_topic, normalize_xhs_comment,
    normalize_xhs_comments, score_xhs_comment, unix_time, xhs_comment_items,
    xhs_excerpt, xhs_failure_kind, xhs_first_value, xhs_text,
)

load_local_config()


def xhs_health(_: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_health(_, probe_xhs=probe_xhs)


def xhs_login_status(args: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_login_status(args, xhs_mcp_call=xhs_mcp_call)


@xhs_availability.session()
def xhs_search(args: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_search(
        args, cache_xhs_mcp_tokens=cache_xhs_mcp_tokens, require_xhs_login=require_xhs_login,
        xhs_mcp_call=xhs_mcp_call,
    )


@xhs_availability.session()
def xhs_detail(args: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_detail(
        args, cache_images=cache_images, read_xhs_mcp_token_cache=read_xhs_mcp_token_cache,
        require_xhs_login=require_xhs_login, xhs_mcp_call=xhs_mcp_call,
        xhs_mcp_token_cache_path=xhs_mcp_token_cache_path,
    )


def cache_xhs_mcp_tokens(tokens: dict[str, str], query: str) -> None:
    return xhs_client.cache_xhs_mcp_tokens(tokens, query, xhs_mcp_token_cache_path=xhs_mcp_token_cache_path)


def read_xhs_mcp_token_cache() -> dict[str, Any]:
    return xhs_client.read_xhs_mcp_token_cache(xhs_mcp_token_cache_path=xhs_mcp_token_cache_path)


def require_xhs_login(timeout: int = 110, query_args: argparse.Namespace | None = None, *, refresh: bool = False) -> None:
    return xhs_client.require_xhs_login(
        timeout, query_args, refresh=refresh, run_query=run_query, xhs_login_status=xhs_login_status,
    )


@xhs_availability.session()
def xhs_sample(args: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_sample(args, run_query=run_query, xhs_detail=xhs_detail)


def xhs_images(args: argparse.Namespace) -> dict[str, Any]:
    return xhs_client.xhs_images(args, xhs_mcp_token_cache_path=xhs_mcp_token_cache_path)


def resolve_location(name: str) -> dict[str, Any]:
    return geo_sources.resolve_location(name, request_json=request_json)


def weather(args: argparse.Namespace) -> dict[str, Any]:
    return geo_sources.weather(args, request_json=request_json, resolve_location=resolve_location)


def amap_request(path: str, params: dict[str, Any]) -> dict[str, Any]:
    return geo_sources.amap_request(path, params, request_json=request_json)


def amap_place(args: argparse.Namespace) -> dict[str, Any]:
    return geo_sources.amap_place(args, amap_request=amap_request)


def osm_place(args: argparse.Namespace) -> dict[str, Any]:
    return geo_sources.osm_place(args, request_json=request_json)


def amap_route(args: argparse.Namespace) -> dict[str, Any]:
    return geo_sources.amap_route(args, amap_request=amap_request)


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
    skip_upstream: bool,
) -> dict[str, Any]:
    return source_preflight._mcp_preflight(
        source_id=source_id, command=command, environment=environment, expected_tools=expected_tools,
        smoke_tool=smoke_tool, smoke_arguments=smoke_arguments, required=required, timeout=timeout,
        skip_upstream=skip_upstream, call_mcp_stdio=call_mcp_stdio, probe_mcp_stdio=probe_mcp_stdio,
    )


def _amap_preflight(args: argparse.Namespace, required: bool) -> dict[str, Any]:
    return source_preflight._amap_preflight(args, required, _mcp_preflight=_mcp_preflight)


def _variflight_preflight(
    args: argparse.Namespace,
    provider_id: str,
    source_id: str,
    expected_tools: set[str],
    smoke_tool: str,
    smoke_arguments: dict[str, Any],
    required: bool,
) -> dict[str, Any]:
    return source_preflight._variflight_preflight(
        args, provider_id, source_id, expected_tools, smoke_tool, smoke_arguments, required,
        _mcp_preflight=_mcp_preflight, adapter=adapter,
    )


def _flyai_preflight(args: argparse.Namespace, required: bool) -> dict[str, Any]:
    return source_preflight._flyai_preflight(args, required, adapter=adapter)


def _weather_preflight(args: argparse.Namespace, required: bool) -> dict[str, Any]:
    return source_preflight._weather_preflight(args, required, request_json=request_json)


@xhs_availability.session()
def _xiaohongshu_preflight(args: argparse.Namespace, required: bool) -> dict[str, Any]:
    return source_preflight._xiaohongshu_preflight(
        args, required, probe_xhs=probe_xhs, xhs_login_status=xhs_login_status,
    )


def preflight(args: argparse.Namespace) -> dict[str, Any]:
    return source_preflight.preflight(
        args, _amap_preflight=_amap_preflight, _flyai_preflight=_flyai_preflight,
        _variflight_preflight=_variflight_preflight, _weather_preflight=_weather_preflight,
        _xiaohongshu_preflight=_xiaohongshu_preflight, run_query=run_query,
    )


def provider_query(
    args: argparse.Namespace,
    provider_id: str,
    product_type: str,
    tool: str,
    arguments: dict[str, Any],
    query: dict[str, Any],
) -> dict[str, Any]:
    return travel_providers.provider_query(
        args, provider_id, product_type, tool, arguments, query, adapter=adapter, run_query=run_query,
        store_source_snapshot=store_source_snapshot,
    )


def flyai_flight(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.flyai_flight(args, provider_query=provider_query)


def flyai_flight_coverage(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.flyai_flight_coverage(args, flyai_flight=flyai_flight)


def flyai_train(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.flyai_train(args, provider_query=provider_query)


def flyai_train_coverage(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.flyai_train_coverage(args, flyai_train=flyai_train)


def flyai_hotel(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.flyai_hotel(args, provider_query=provider_query)


def variflight_flight_search(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_flight_search(args, provider_query=provider_query)


def variflight_flight_number(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_flight_number(args, provider_query=provider_query)


def variflight_flight_price(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_flight_price(args, provider_query=provider_query)


def variflight_flight_comfort(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_flight_comfort(args, provider_query=provider_query)


def variflight_train(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_train(args, provider_query=provider_query)


def variflight_train_stations(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_train_stations(args, provider_query=provider_query)


def variflight_air_rail(args: argparse.Namespace) -> dict[str, Any]:
    return travel_providers.variflight_air_rail(args, provider_query=provider_query)


def build_parser() -> argparse.ArgumentParser:
    return source_cli.build_parser({
        "amap_place": amap_place,
        "amap_route": amap_route,
        "capabilities": capabilities,
        "fallback": fallback,
        "flyai_flight": flyai_flight,
        "flyai_flight_coverage": flyai_flight_coverage,
        "flyai_hotel": flyai_hotel,
        "flyai_train": flyai_train,
        "flyai_train_coverage": flyai_train_coverage,
        "osm_place": osm_place,
        "preflight": preflight,
        "variflight_air_rail": variflight_air_rail,
        "variflight_flight_comfort": variflight_flight_comfort,
        "variflight_flight_number": variflight_flight_number,
        "variflight_flight_price": variflight_flight_price,
        "variflight_flight_search": variflight_flight_search,
        "variflight_train": variflight_train,
        "variflight_train_stations": variflight_train_stations,
        "weather": weather,
        "xhs_batch": lambda args: xhs_batch.batch(args, xhs_search),
        "xhs_rank": xhs_batch.rank,
        "xhs_detail": xhs_detail,
        "xhs_health": xhs_health,
        "xhs_images": xhs_images,
        "xhs_login_status": xhs_login_status,
        "xhs_review": xhs_review,
        "xhs_sample": xhs_sample,
        "xhs_save_review": xhs_save_review,
        "xhs_search": xhs_search,
        "xhs_state": xhs_state,
    })


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "xhs-discover":
            args.keyword = xhs_search_contract.discovery_keyword(args.destination, args.topic)
        if args.command == "xhs-login-status":
            args.refresh = True
        lock_batch = args.command in {"xhs-batch", "xhs-sample", "xhs-login-status", "xhs-search",
                                      "xhs-discover", "xhs-detail", "xhs-images"} and not getattr(args, "preview", False)
        guard = xhs_availability.job() if lock_batch else nullcontext()
        with guard, execution_log.measured(getattr(args, "workspace", None), query_phase(args), args.command,
                                    task_id=getattr(args, "task_id", None)) as command_span:
            source_ids = {"weather": "open-meteo", "amap-place": "amap-api", "amap-route": "amap-api",
                          "xhs-search": "xiaohongshu", "xhs-discover": "xiaohongshu",
                          "xhs-detail": "xiaohongshu", "osm-place": "osm"}
            if args.command in source_ids:
                source_id = source_ids[args.command]
                payload = run_query(args, args.command, command_parameters(args), lambda: args.handler(args),
                                    source_id, prove_health=source_id in {"open-meteo", "xiaohongshu"})
            elif args.command == "xhs-login-status":
                payload = run_query(args, "check-login-status", {}, lambda: args.handler(args),
                                    "xiaohongshu", reuse_key=health_key("xiaohongshu"))
            else:
                payload = args.handler(args)
            if args.command in {"xhs-search", "xhs-discover"} and getattr(args, "_execution", {}).get("mode") == "reused":
                payload = {**payload, "search_availability": "cached"}
            failed = ((args.command == "xhs-images" and payload.get("status") != "ready_for_reading")
                      or (args.command == "xhs-sample" and payload.get("status") not in {"complete", "awaiting_review"})
                      or (args.command == "xhs-batch" and payload.get("status") not in {"complete", "preview"})
                      or (args.command == "preflight" and payload.get("status") == "unavailable"))
            if failed:
                command_span["status"] = "failed"
        if args.command != "preflight" and getattr(args, "_execution", None):
            payload = {**payload, "execution": args._execution}
        output(payload)
        return 2 if failed else 0
    except AdapterError as error:
        output(
            {
                "schema_version": "travel-source-error/v1",
                "status": "error",
                "failure_kind": error.failure_kind,
                **({"recovery": error.recovery,
                    "search_availability": "blocked" if error.recovery["paused"] else "unconfirmed"}
                   if hasattr(error, "recovery") else {}),
                "message": str(error),
                "checked_at": checked_at(),
                **({"search_attempts": error.search_attempts} if getattr(error, "search_attempts", None) else {}),
            }
        )
        return 2
    except OSError:
        output({"status": "error", "message": "无法访问本地运行目录或工作区，请检查权限"})
        return 2
    except (SourceError, WorkspaceError, execution_log.ExecutionError, ValueError) as error:
        output({"status": "error", "message": str(error), "checked_at": checked_at(),
                **({"recovery": error.recovery, "search_availability": "unconfirmed"} if hasattr(error, "recovery") else {}),
                **({"failure_kind": error.failure_kind} if getattr(error, "failure_kind", None) else {}),
                **({"search_attempts": error.search_attempts} if getattr(error, "search_attempts", None) else {})})
        return 2


if __name__ == "__main__":
    sys.exit(main())
