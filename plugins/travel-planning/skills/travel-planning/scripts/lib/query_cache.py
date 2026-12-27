"""Execute and archive workspace-scoped source queries."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import execution_log
import xhs_comment_contract
import xhs_search_contract

from .source_common import SourceError, XHS_DATA_ROOT, XHS_TOKEN_CACHE, checked_at, xhs_mcp_url

SCRIPTS_DIR = Path(__file__).resolve().parent.parent

SOURCE_REVISION = hashlib.sha256(b"".join(path.read_bytes() for path in (
    SCRIPTS_DIR / "research_sources.py", SCRIPTS_DIR / "source_adapters.py", SCRIPTS_DIR / "execution_log.py",
    SCRIPTS_DIR / "xhs_comment_contract.py", SCRIPTS_DIR / "xhs_search_contract.py",
    SCRIPTS_DIR / "xhs_images.py",
    *sorted(path for path in (SCRIPTS_DIR / "lib").rglob("*.py") if not path.name.startswith("render_")),
))).hexdigest()

QUERY_PHASES = {
    "preflight": "preflight", "xhs-health": "preflight", "xhs-images": "research",
    "weather": "weather", "amap-place": "research", "amap-route": "transport",
    "osm-place": "research", "xhs-search": "research", "xhs-detail": "research",
    "xhs-login-status": "preflight", "xhs-sample": "research",
    "xhs-discover": "research",
}


def source_context(source_id: str | None) -> dict[str, Any]:
    if source_id == "xiaohongshu":
        endpoint = urlparse(xhs_mcp_url())
        # Connection identity excludes auth, query and fragment.
        return {"host": endpoint.hostname, "port": endpoint.port, "path": endpoint.path,
                "account": execution_log.fingerprint([str(XHS_DATA_ROOT), os.environ.get("XHS_TOKEN_CACHE", str(XHS_TOKEN_CACHE))])}
    if source_id == "amap-maps":
        return {"transport": "mcp_stdio"}
    return {"source": source_id}


def health_key(source_id: str) -> str:
    return execution_log.fingerprint({"category": "health", "source": source_id,
                                      "revision": SOURCE_REVISION, "context": source_context(source_id)})


def query_phase(args: argparse.Namespace) -> str:
    explicit = getattr(args, "phase", None)
    if explicit:
        return explicit
    command = getattr(args, "command", "query")
    if command.startswith(("flyai-", "variflight-")):
        return "lodging" if command == "flyai-hotel" else "transport"
    return QUERY_PHASES.get(command, "research")


def run_query(args: argparse.Namespace, tool: str, parameters: dict[str, Any], callback: Any,
              source_id: str | None = None, reuse_key: str | None = None,
              prove_health: bool = False) -> dict[str, Any]:
    workspace = getattr(args, "workspace", None)
    if not workspace:
        return callback()
    root = execution_log.workspace_root(workspace)
    if tool in {"xhs-search", "xhs-discover"}:
        try:
            args._search_design = xhs_search_contract.validate_search(args)
        except ValueError as error:
            raise SourceError(str(error)) from error
    key = reuse_key or execution_log.fingerprint({"tool": tool, "parameters": parameters,
        "revision": SOURCE_REVISION, "context": source_context(source_id)})
    metadata: dict[str, Any] = {}
    call_started = time.monotonic()
    operation = re.sub(r"[^a-z0-9_-]+", "-", tool.casefold()).strip("-")[:64] or "query"
    with execution_log.measured(root, query_phase(args), operation, "query", getattr(args, "task_id", None)) as entry:
        entry["query_key"] = key
        with execution_log.query_lock(root / "state/execution/locks" / f"{key}.lock"):
            record = None if getattr(args, "refresh", False) else execution_log.cached_result(root, key)
            if source_id == "xiaohongshu" and tool in {"check-login-status", "preflight-xiaohongshu"}:
                from .xhs_client import XHS_DATA_ROOT as home
                if (home / "state/research-pause.json").exists():
                    record = None
            if record:
                payload = record["payload"]
                entry["mode"] = "reused"
                metadata = {"mode": "reused", "query_key": key, "expires_at": record["expires_at"]}
            else:
                entry["mode"] = "fresh"
                started = time.monotonic()
                try:
                    payload = callback()
                except BaseException as error:
                    # Preserve archived evidence, but invalidate the memo/proof after a failed refresh.
                    execution_log.write_json(root / "state/execution/cache" / f"{key}.json", {"key": key, "invalidated_at": execution_log.stamp()})
                    if source_id:
                        execution_log.write_json(root / "state/execution/cache" / f"{health_key(source_id)}.json", {"invalidated_at": execution_log.stamp()})
                    if getattr(error, "recovery", {}).get("blocked_locally"):
                        entry["mode"] = "blocked_locally"
                    elif tool in {"xhs-search", "xhs-discover"}:
                        xhs_search_contract.store_search(root, {
                            "search_design": args._search_design, "query": {"keyword": args.keyword},
                            "checked_at": checked_at(), "search_status": "failed",
                            "observed_at_ns": time.time_ns(),
                            "failure_kind": getattr(error, "failure_kind", "query_failed"),
                            "search_attempts": getattr(error, "search_attempts", []),
                        }, getattr(args, "task_id", None))
                    raise
                execution_log.write_json(root / "state/execution/cache" / f"{key}.json", {"key": key, "invalidated_at": execution_log.stamp()})
                # A fallback without the requested filters is a different query.
                if payload.get("filter_quality") not in {"unconfirmed", "degraded"}:
                    execution_log.store_result(root, key, payload)
                metadata = {"mode": "fresh", "query_key": key}
                if prove_health and source_id and payload.get("status") in {"platform_reported", "community_reported", "no_results"}:
                    captured = (payload.get("freshness") or {}).get("checked_at") or payload.get("checked_at")
                    proof = {"status": "ready", "source_id": source_id, "scope": "observed_operation",
                             "operation": tool, "checked_at": captured,
                             "latency_ms": round((time.monotonic() - started) * 1000)}
                    if source_id == "xiaohongshu":
                        proof["search_availability"] = "available" if tool in {"xhs-search", "xhs-discover"} else "unconfirmed"
                    execution_log.store_result(root, health_key(source_id), proof)
                if payload.get("status") in {"error", "unavailable", "login_required"}:
                    entry["status"] = "failed"
                    if source_id:
                        execution_log.write_json(root / "state/execution/cache" / f"{health_key(source_id)}.json", {"invalidated_at": execution_log.stamp()})
            captured = (payload.get("freshness") or {}).get("checked_at") or payload.get("checked_at")
            metadata["original_checked_at"] = captured
            if execution_log.empty_result(payload):
                entry["status"] = "no_results"
    metadata["elapsed_ms"] = round((time.monotonic() - call_started) * 1000)
    if tool == "xhs-detail":
        xhs_comment_contract.store_capture(root, payload, getattr(args, "task_id", None))
    if tool in {"xhs-search", "xhs-discover"}:
        metadata["search_id"] = xhs_search_contract.store_search(root, payload, getattr(args, "task_id", None))
    args._execution = metadata
    return payload


def command_parameters(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "command", None) == "xhs-detail":
        return {key: getattr(args, key, default) for key, default in {
            "note_id": None, "all_comments": True, "include_replies": True, "comment_limit": 25,
            "reply_limit": 30, "scroll_speed": "normal", "capture_purpose": "research", "diagnostic_reason": None,
        }.items()}
    excluded = {"handler", "command", "workspace", "task_id", "phase", "refresh", "timeout", "consent_external_data"}
    return {key: value for key, value in vars(args).items() if key not in excluded and not key.startswith("_")}
