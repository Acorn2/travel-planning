#!/usr/bin/env python3
"""Read-only stdio MCP proxy for Travel Planning's authenticated local Xiaohongshu service."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PLUGIN_ROOT / "skills/travel-planning/scripts"
for entry in (str(PLUGIN_ROOT), str(SCRIPTS_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from lib import xhs_client  # noqa: E402
from lib.xhs_core.xhs_client import TOOLS as ALLOWED_TOOLS, XhsError  # noqa: E402
from source_adapters import AdapterError  # noqa: E402

TOOL_SPECS = [
    {
        "name": "check_login_status",
        "description": "检查小红书受管服务的只读登录状态（不返回凭证）",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "search_feeds",
        "description": "通过受管只读服务搜索小红书公开笔记列表（受账号锁、节流和暂停状态约束）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string"},
                "filters": {"type": "object"},
            },
            "required": ["keyword"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_feed_detail",
        "description": "通过受管只读服务读取小红书笔记正文与评论样本（需先从搜索获得临时令牌）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "feed_id": {"type": "string"},
                "xsec_token": {"type": "string"},
                "load_all_comments": {"type": "boolean"},
                "limit": {"type": "integer"},
                "click_more_replies": {"type": "boolean"},
                "reply_limit": {"type": "integer"},
                "scroll_speed": {"type": "string", "enum": ["normal", "fast"]},
            },
            "required": ["feed_id", "xsec_token"],
        },
        "annotations": {"readOnlyHint": True},
    },
]


def _reply(request_id: Any, *, result: Any = None, error: dict[str, Any] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return message


def handle_request(request: dict[str, Any], *, caller=None) -> dict[str, Any] | None:
    if not isinstance(request, dict):
        return _reply(None, error={"code": -32600, "message": "Invalid Request"})
    method = request.get("method")
    request_id = request.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        protocol = params.get("protocolVersion") if isinstance(params.get("protocolVersion"), str) else "2025-03-26"
        return _reply(
            request_id,
            result={
                "protocolVersion": protocol,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "travel-planning-xiaohongshu-readonly", "version": "1.0.0"},
            },
        )
    if method == "tools/list":
        return _reply(request_id, result={"tools": TOOL_SPECS})
    if method == "tools/call":
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        tool = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(tool, str) or tool not in ALLOWED_TOOLS:
            return _reply(request_id, error={"code": -32601, "message": f"Read-only proxy rejects tool: {tool}"})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _reply(request_id, error={"code": -32602, "message": "arguments must be an object"})
        invoke = caller or xhs_client.xhs_mcp_call
        try:
            payload = invoke(tool, arguments)
        except (AdapterError, XhsError, ValueError, RuntimeError) as exc:
            return _reply(
                request_id,
                result={"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            )
        return _reply(
            request_id,
            result={
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "structuredContent": payload if isinstance(payload, dict) else {"data": payload},
            },
        )
    return _reply(request_id, error={"code": -32601, "message": f"Method not found: {method}"})


def main() -> int:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            request = json.loads(raw)
        except ValueError:
            response = _reply(None, error={"code": -32700, "message": "Parse error"})
        else:
            response = handle_request(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
