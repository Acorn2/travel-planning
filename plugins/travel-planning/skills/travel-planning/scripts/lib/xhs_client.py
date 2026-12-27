"""Discover, sample and review Xiaohongshu travel notes."""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import execution_log
import xhs_comment_contract
import xhs_search_contract
from research_workspace import WorkspaceError, read_json as read_workspace_json
from source_adapters import AdapterError
from xhs_images import prepare_images

from . import xhs_availability as availability
from .xhs_core import operations
from .xhs_core.account import (
    clear_login_verified, login_cache_valid, record_interval, record_login_verified, wait_interval,
)
from .xhs_core.storage import collect_secrets, read_private_json, redact, token_scope, valid_id, write_json
from .xhs_core.xhs_client import (
    DEFAULT_FILTERS, MCP_STOP_STATES, STOP_STATES, MCPClient, XhsError, failure,
)

SEARCH_MIN_INTERVAL_SECONDS = 4.0
DETAIL_MIN_INTERVAL_SECONDS = 3.0


def _pacing_seconds(env_name: str, default: float) -> float:
    raw = os.environ.get(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
        if not 0 <= value <= 60:
            raise ValueError
        return value
    except ValueError:
        raise SourceError(f"{env_name} 需要为 0 到 60 之间的数字") from None
from .query_cache import command_parameters, health_key
from .source_common import SourceError, XHS_DATA_ROOT, XHS_TOKEN_CACHE, checked_at, xhs_mcp_url
from .xhs_content import (
    build_xhs_comment_insights, xhs_excerpt, xhs_failure_kind,
)


def _read_tokens(path):
    if not path.exists() and not path.is_symlink():
        return {"version": 1, "notes": {}}
    try:
        data = read_private_json(path)
    except ValueError as error:
        raise SourceError("无法读取小红书私密缓存，请核对文件归属和 0600 权限") from error
    if not isinstance(data, dict) or not isinstance(data.get("notes", {}), dict):
        raise SourceError("小红书临时令牌缓存格式无效")
    return data


def _store_tokens(path, tokens, query):
    # A travel workspace can select from multiple search batches.
    cache = _read_tokens(path)
    notes = cache.setdefault("notes", {})
    captured, endpoint = checked_at(), xhs_mcp_url()
    for note_id, token in tokens.items():
        notes[note_id] = {
            "xsec_token": token, "endpoint": endpoint, "query": query, "captured_at": captured,
            "scope_digest": token_scope(note_id, XHS_DATA_ROOT, endpoint),
        }
    write_json(path, cache)


def xhs_health(_: argparse.Namespace, *, probe_xhs) -> dict[str, Any]:
    transport = probe_xhs(15)
    return {
        "status": "ready",
        "provider": "xpzouying/xiaohongshu-mcp",
        "transport": transport, "scope": "transport", "search_availability": "unconfirmed",
        "checked_at": checked_at(),
    }


def xhs_login_status(args: argparse.Namespace, *, xhs_mcp_call) -> dict[str, Any]:
    resume = getattr(args, "command", None) == "xhs-login-status" and getattr(args, "resume_account", False)
    with availability.session() as active:
        try:
            active.acquire(XHS_DATA_ROOT, resume)
            timeout = getattr(args, "timeout", 15)
            if getattr(args, "command", None) == "xhs-login-status":
                active.transport(timeout).probe()
            client = ResearchClient(argparse.Namespace(timeout=timeout), xhs_mcp_call, None)
            MCPClient.require_login(client)
        except XhsError as exc:
            active.fail(exc)
            clear_login_verified(XHS_DATA_ROOT)
            if exc.status != "auth_required" or resume:
                raise availability.error_for(
                    exc.status, "login", signal=exc.signal, operation=exc.operation,
                    paused_at=exc.at, shared_pause=exc.external,
                ) from None
            logged_in = False
        else:
            active.authenticated = logged_in = True
            record_login_verified(XHS_DATA_ROOT, xhs_mcp_url())
    status = "authenticated" if logged_in else "login_required"
    return {
        "status": status, "search_availability": "unconfirmed" if logged_in else "blocked",
        **({} if logged_in else {"recovery": availability.recovery(status, "login")}),
        "provider": "xpzouying/xiaohongshu-mcp（非官方）",
        "session": {"logged_in": logged_in},
        "next_action": "resume_original_task" if resume else "run_planned_search" if logged_in else "login",
        "checked_at": checked_at(),
    }


class ResearchClient:
    """Expose travel job callbacks to the unmodified search and detail functions."""
    def __init__(self, args, call, login):
        self.args = args
        self.invoke = call
        self.login = login
        self.timings = []

    def require_login(self):
        if not self.timings:
            return self.login(query_args=self.args)
        try:
            self.login(query_args=self.args, refresh=True)
        except AdapterError as error:
            raise failure(str(error), error.failure_kind, operation="check_login_status") from None

    def call(self, tool, arguments):
        started = time.monotonic()
        try:
            return self.invoke(tool, arguments, timeout=getattr(self.args, "timeout", 110))
        except AdapterError as error:
            if getattr(error, "recovery", {}).get("blocked_locally"):
                raise
            sig = (getattr(error, "recovery", None) or {}).get("signal")
            err = failure(str(error), error.failure_kind, operation=tool)
            if sig and err.signal == err.status:
                err.signal = sig
            raise err from None
        finally:
            self.timings.append({"checked_at": checked_at(), "elapsed_ms": round((time.monotonic() - started) * 1000)})


def travel_note(row):
    metrics = row["interactions"]
    return {**row, "interactions": {"likes": metrics["likes"], "comments": metrics["comments"],
                                   "collections": metrics["collects"], "shares": metrics["shares"]}}


def attempts_for(records, timings):
    attempts = []
    for attempt, timing in zip(records, timings):
        status = attempt["status"]
        action = {"status": "success"} if status == "ok" else {
            "status": "failed", "failure_kind": availability.KINDS.get(status, status)}
        attempts.append({**attempt, **timing, **action})
    return attempts


def xhs_search(args: argparse.Namespace, *, cache_xhs_mcp_tokens, require_xhs_login, xhs_mcp_call) -> dict[str, Any]:
    try:
        search_design = xhs_search_contract.validate_search(args)
    except ValueError as error:
        raise SourceError(str(error)) from error
    if args.search_scope != "all" or args.location != "all":
        raise SourceError("当前小红书采集器仅支持排序、笔记类型和发布时间筛选")
    filters = {key: getattr(args, key) for key in (*DEFAULT_FILTERS, "search_scope", "location")}
    defaults = {key: "relevance" if key == "sort_by" else "all" for key in filters}
    requested = {key: (DEFAULT_FILTERS[key] if filters[key] == defaults[key] else filters[key])
                 for key in DEFAULT_FILTERS}
    query = {"keyword": args.keyword, "requested_filters": requested}
    secrets = availability.session_secrets()
    client = ResearchClient(args, xhs_mcp_call, require_xhs_login)
    require_xhs_login(query_args=args)
    try:
        rows, tokens = operations.search_query(client, query, getattr(args, "filter_mode", "lenient"), secrets)
    except XhsError as exc:
        error = availability.error_for(
            exc.status, "search", signal=exc.signal, operation=exc.operation or "search_feeds",
            paused_at=exc.at, shared_pause=exc.external,
        )
        if exc.status == "invalid_response":
            error = SourceError("小红书搜索列表或笔记卡格式无效")
            error.failure_kind = exc.status
        attempts = attempts_for(exc.attempts or query.get("attempts", []), client.timings)
        if attempts and attempts[-1]["status"] == "success":
            attempts[-1].update(status="failed", failure_kind=exc.status)
        if attempts and exc.signal and exc.signal != exc.status:
            attempts[-1]["signal"] = exc.signal
        error.search_attempts = attempts
        raise error from None
    attempts = attempts_for(query["attempts"], client.timings)
    dropped_filters = requested != query["submitted_filters"]
    submitted = defaults if dropped_filters else filters
    confirmation = query["filter_confirmation"]
    quality = "degraded" if dropped_filters else confirmation
    attempts[-1]["filter_confirmation"] = confirmation
    evidence = {"requested_filters": filters, "submitted_filters": submitted, "filter_confirmation": confirmation,
                "applied_filters": None if confirmation == "unconfirmed" else submitted}
    warnings = {
        "degraded": "筛选控件失败，已改用无筛选结果，须从详情核对原条件。",
        "unconfirmed": "未确认结果刷新或类型不匹配，不能按原筛选条件引用，须复核详情。",
    }
    rows = [travel_note(row) for row in redact(rows, secrets)]
    if any(not valid_id(row["note_id"]) for row in rows):
        raise SourceError("小红书候选笔记 ID 无效")
    cache_xhs_mcp_tokens(tokens, args.keyword)
    applied_filters = evidence["applied_filters"] or defaults
    attempts[-1]["status"] = "success" if rows else "no_results"
    normalized = rows[:args.limit]
    return {
        "status": "community_reported",
        "provider": "xpzouying/xiaohongshu-mcp（非官方）",
        "query": {"keyword": args.keyword, "filters": applied_filters,
                  **({"requested_filters": filters} if dropped_filters else {})},
        "search_availability": "available",
        "search_attempts": attempts,
        "filter_quality": quality,
        "filter_evidence": evidence,
        **({"warnings": [warnings[quality]]} if quality in warnings else {}),
        "results": normalized,
        "count": len(normalized),
        "returned_count": len(rows),
        "observed_at_ns": time.time_ns(),
        "candidate_note_ids": [row["note_id"] for row in rows],
        "candidates": xhs_search_contract.candidate_metadata(rows, applied_filters),
        "search_status": "success" if rows else "no_results",
        **({"search_design": search_design} if search_design else {}),
        "checked_at": checked_at(),
        "source": {
            "title": "小红书公开笔记搜索",
            "url": "https://www.xiaohongshu.com/explore",
            "kind": "community_search",
        },
        "disclaimer": "临时令牌只用于详情读取；社区内容必须与官方来源交叉核验。",
    }


class DetailProgress:
    def __init__(self, secrets):
        self.secrets = secrets
        self.failure = None

    def remember(self, response, token):
        self.secrets.add(token)
        collect_secrets(response, self.secrets)

    def save(self, index, note, images):
        self.note = redact(note, self.secrets)
        self.images = images

    def fail(self, index, status):
        self.failure = status


def xhs_detail(args: argparse.Namespace, *, cache_images, read_xhs_mcp_token_cache, require_xhs_login, xhs_mcp_call, xhs_mcp_token_cache_path) -> dict[str, Any]:
    if getattr(args, "capture_purpose", "research") == "diagnostic" and not str(getattr(args, "diagnostic_reason", "") or "").strip():
        raise SourceError("诊断抓取必须用 --diagnostic-reason 说明用途，不计入正式研究")
    scroll_speed = getattr(args, "scroll_speed", "normal")
    if (not getattr(args, "all_comments", True) or not getattr(args, "include_replies", True)
            or scroll_speed not in {"normal", "fast"}):
        raise SourceError("详情统一展开回复并使用 normal/fast 滚动，可用 --comment-limit 和 --reply-limit 控制数量")
    if not valid_id(args.note_id):
        raise SourceError("小红书笔记 ID 无效")
    cached = read_xhs_mcp_token_cache().get("notes", {}).get(args.note_id)
    scope = token_scope(args.note_id, XHS_DATA_ROOT, xhs_mcp_url())
    if (not isinstance(cached, dict) or not isinstance(cached.get("xsec_token"), str) or not cached["xsec_token"].strip()
            or cached.get("endpoint", xhs_mcp_url()) != xhs_mcp_url() or cached.get("scope_digest", scope) != scope):
        raise SourceError("未找到该笔记的临时访问令牌；请先用 xhs-search 搜索，再读取详情")
    comment_limit = getattr(args, "comment_limit", 25)
    reply_limit = getattr(args, "reply_limit", 30)
    if comment_limit < 1 or comment_limit > 100:
        raise SourceError("评论数量必须在 1 到 100 之间")
    if reply_limit < 1 or reply_limit > 1000:
        raise SourceError("回复阈值必须在 1 到 1000 之间")
    note_id = args.note_id
    progress = DetailProgress(availability.session_secrets())
    options = argparse.Namespace(max_comments=comment_limit, reply_threshold=reply_limit,
                                 comment_sort="hot", min_comment_likes=0, scroll_speed=scroll_speed)
    client = ResearchClient(args, xhs_mcp_call, require_xhs_login)
    try:
        operations.fetch_details(options, [(0, note_id)], {note_id: cached["xsec_token"]}, progress, {}, client)
        if progress.failure:
            raise XhsError(progress.failure)
    except XhsError as exc:
        if exc.status == "invalid_response":
            raise SourceError("详情缺少原帖身份、评论或回复结构无效，不能归档") from None
        raise availability.error_for(
            exc.status, "detail", signal=exc.signal, operation=exc.operation or "get_feed_detail",
            paused_at=exc.at, shared_pause=exc.external,
        ) from None
    note = travel_note(progress.note["note"])
    description = note["description"]
    comments = progress.note["comments"]
    comment_insights = build_xhs_comment_insights(comments)
    counts = progress.note["comment_collection"]
    images = progress.images
    image_count = len(images)
    digest = cache_images(xhs_mcp_token_cache_path().parent, note_id, images, progress.secrets)
    return {
        "status": "community_reported",
        "text_content_version": xhs_comment_contract.TEXT_CONTENT_VERSION,
        "content_review_version": 1,
        "provider": "xpzouying/xiaohongshu-mcp（非官方）",
        "note": {**note, "description_excerpt": xhs_excerpt(description)},
        "comments": comment_insights["normalized_comments"],
        "review_threads": comment_insights["review_threads"],
        "thread_manifest": comment_insights["thread_manifest"],
        "capture_purpose": getattr(args, "capture_purpose", "research"),
        "diagnostic_reason": getattr(args, "diagnostic_reason", None),
        "comment_insights": comment_insights["comment_insights"],
        "discussion_samples": comment_insights["discussion_samples"],
        "needs_recheck": comment_insights["needs_recheck"],
        "comment_analysis": comment_insights["comment_analysis"],
        "image_reading": {"image_count": image_count, "status": "not_read" if image_count else "no_images",
                          "body_missing": not bool(description.strip()),
                          "image_indices": list(range(1, image_count + 1)),
                          "image_manifest_digest": digest,
                          "next_action": "xhs-images" if image_count else None,
                          "requires_view_image": bool(image_count)},
        "comment_collection": {
            "mode": "expanded",
            "include_replies": True,
            "reply_limit": reply_limit,
            "scroll_speed": scroll_speed,
            **counts, "coverage": counts["status"],
            "unknown_reply_threads": sum(c["reply_count"] is None for c in comments),
            "limitations": ["数量上限是加载目标，不保证取得全部评论；保留实际返回数量",
                             "回复数超过阈值的讨论串可能未展开；不能据此推断不存在争议"],
        },
        "checked_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "disclaimer": "评论及回复为有限样本；规则洞察只是候选，须阅读讨论上下文并记录采纳或排除理由。完整评论区和临时令牌不归档，关键事实需官方复核。",
    }


def xhs_mcp_call(tool: str, arguments: dict[str, Any], timeout: int = 110) -> Any:
    with availability.session() as active:
        active.acquire(XHS_DATA_ROOT)
        pacing_kind = "search" if tool == "search_feeds" else "detail" if tool == "get_feed_detail" else None
        if pacing_kind == "search":
            wait_interval(XHS_DATA_ROOT, "search", _pacing_seconds("XHS_SEARCH_MIN_INTERVAL", SEARCH_MIN_INTERVAL_SECONDS))
        elif pacing_kind == "detail":
            wait_interval(XHS_DATA_ROOT, "detail", _pacing_seconds("XHS_DETAIL_MIN_INTERVAL", DETAIL_MIN_INTERVAL_SECONDS))
            active.detail_started = True
        try:
            return active.transport(timeout).call(tool, arguments)
        except XhsError as exc:
            if not exc.operation or exc.operation == "account":
                exc.operation = tool
            if exc.status not in {"note_unavailable", "filter_unavailable", "filter_unconfirmed"}:
                clear_login_verified(XHS_DATA_ROOT)
            if exc.status in STOP_STATES:
                active.fail(exc)
            raise
        finally:
            if pacing_kind is not None:
                record_interval(XHS_DATA_ROOT, pacing_kind)


def xhs_mcp_token_cache_path() -> Path:
    custom = os.environ.get("XHS_TOKEN_CACHE")
    return Path(custom).expanduser().absolute() if custom else XHS_TOKEN_CACHE


def cache_xhs_mcp_tokens(tokens: dict[str, str], query: str, *, xhs_mcp_token_cache_path) -> None:
    path = xhs_mcp_token_cache_path()
    with execution_log.query_lock(path.with_suffix(".lock")):
        _store_tokens(path, tokens, query)


def read_xhs_mcp_token_cache(*, xhs_mcp_token_cache_path) -> dict[str, Any]:
    return _read_tokens(xhs_mcp_token_cache_path())


def require_xhs_login(timeout=110, query_args=None, *, refresh=False, run_query, xhs_login_status):
    with availability.session() as active:
        if active.authenticated and not refresh:
            return
        if not refresh:
            try:
                paused = availability.pause_state(XHS_DATA_ROOT) is not None
            except (OSError, ValueError):
                paused = True
            if not paused and login_cache_valid(XHS_DATA_ROOT, xhs_mcp_url()):
                active.authenticated = True
                return
        login_args = argparse.Namespace(timeout=getattr(query_args, "timeout", timeout),
            workspace=getattr(query_args, "workspace", None), phase=getattr(query_args, "phase", None) or "preflight",
            task_id=getattr(query_args, "task_id", None), refresh=True)
        session = run_query(login_args, "check-login-status", {}, lambda: xhs_login_status(login_args),
                            "xiaohongshu", reuse_key=health_key("xiaohongshu"))
        if session.get("status") != "authenticated":
            clear_login_verified(XHS_DATA_ROOT)
            raise availability.error_for("auth_required", "login")
        active.authenticated = True


def xhs_state(args: argparse.Namespace) -> dict[str, Any]:
    try:
        root = execution_log.workspace_root(args.workspace)
        state = xhs_search_contract.observation_state(root)
        state["local_pause"] = availability.pause_state(XHS_DATA_ROOT)
        state["search_availability"] = "blocked" if state["local_pause"] else "unconfirmed"
        if (execution_log.read_json(root / "manifest.json") or {}).get("xhs_comment_research_version") in {2, 3}:
            plan = xhs_comment_contract.current_plan(root) or {}
            reviews = xhs_comment_contract.load_reviews(root, (plan.get("planning") or {}).get("xhs_comment_reviews") or [])
            progress = xhs_comment_contract.review_progress(reviews)
            state["comment_review"] = {**progress, "next_action": "xhs-review" if progress["pending_note_ids"] else None}
        return state
    except ValueError as error:
        raise SourceError(str(error)) from error


def xhs_sample(args: argparse.Namespace, *, run_query, xhs_detail) -> dict[str, Any]:
    """Sequentially read distinct open-discovery candidates until the quota is met or blocked."""
    try:
        root = execution_log.workspace_root(args.workspace)
        destination = getattr(args, "destination", None)
        xhs_search_contract.sampling_progress(root, destination)
    except (WorkspaceError, execution_log.ExecutionError, ValueError) as error:
        raise SourceError(str(error)) from error

    processed_this_run = 0
    fresh_detail_reads = 0
    reused_detail_reads = 0
    stopped_reason = None
    stopped_failure_kind = None
    recovery = None
    manifest = execution_log.read_json(root / "manifest.json") or {}
    review_between_reads = manifest.get("xhs_comment_research_version") in {2, 3}
    batch = getattr(args, "batch_size", 4) if manifest.get("xhs_comment_research_version") == 3 else 1
    named = [
        part.strip()
        for group in getattr(args, "note_ids", [])
        for part in group.split(",")
        if part.strip()
    ]
    if named:
        destination = destination or xhs_search_contract.sampling_progress(root)["destination"]
        searches = xhs_search_contract.active_searches(root, xhs_search_contract.records(root))
        pool = xhs_search_contract._candidate_ids(searches, destination)
        if set(named) - set(pool["eat"] + pool["play"]):
            raise SourceError("点名笔记须来自当前城市的成功发现、场景搜索或有依据的补查")
    failures = 0
    skipped = set()
    awaiting_review = False
    review_progress = None
    while True:
        progress = xhs_search_contract.sampling_progress(root, destination)
        if review_between_reads:
            plan = xhs_comment_contract.current_plan(root) or {}
            reviews = xhs_comment_contract.load_reviews(root, (plan.get("planning") or {}).get("xhs_comment_reviews") or [])
            review_progress = xhs_comment_contract.review_progress(reviews)
            if review_progress["pending_note_ids"] and (not processed_this_run or processed_this_run >= batch or progress["complete"]):
                awaiting_review = True
                break
        if progress["complete"]:
            break
        if progress["destination_complete"]:
            stopped_reason = "指定城市采样已达标，但已确认路线中的其他城市仍有缺口；请省略 --destination 继续逐城采样。"
            break

        latest = progress.get("latest_search_by_scope") or {}
        failed_searches = [scope for scope, record in latest.items() if record.get("status") == "failed"]
        if failed_searches:
            stopped_reason = "最新开放发现搜索失败；为避免在登录、风控或连接状态异常时继续请求，采样已停止。"
            stopped_failure_kind = latest[failed_searches[0]].get("failure_kind") or "search_failed"
            break

        available = progress["remaining_candidate_ids_by_scope"]
        if review_progress:
            unavailable_ids = {r["note_id"] for r in review_progress["unavailable_notes"]}
            available = {scope: [note_id for note_id in note_ids if note_id not in unavailable_ids]
                         for scope, note_ids in available.items()}
        deferred = progress.get("deferred_candidate_ids_by_scope") or {}
        available = {
            key: [note for note in ids if note not in skipped and (note in named or note not in deferred.get(key, {}))]
            for key, ids in available.items()
        }
        deficits = progress["deficit_by_scope"]
        exhausted_scopes = [scope for scope in ("eat", "play") if deficits[scope] > 0 and not available[scope]]
        if exhausted_scopes:
            stopped_reason = (
                progress["destination"] + " 以下主题仍有配额缺口，但未读取候选已用尽或被识别为偏离行程、同店重复：" + "/".join(exhausted_scopes)
                + "；请补充对应主题的开放发现搜索后重新运行。"
            )
            stopped_failure_kind = "candidate_exhausted"
            break
        priority = [scope for scope in ("eat", "play") if deficits[scope] > 0 and available[scope]]
        if manifest.get("xhs_comment_research_version") == 3:
            priority.sort(key=lambda scope: -deficits[scope])
        if not priority:
            priority = [scope for scope in ("eat", "play") if available[scope]]
            if priority:
                priority.sort(key=lambda scope: (progress["sampled_by_scope"][scope], 0 if scope == "eat" else 1))
        if not priority:
            stopped_reason = "已没有可读取的未采样候选；当前搜索返回不足以达到配额。"
            break

        scope = priority[0]
        note_id = next((n for n in named if any(n in ids for ids in available.values())), available[scope][0])
        detail_args = argparse.Namespace(
            command="xhs-detail", workspace=args.workspace, task_id=getattr(args, "task_id", None),
            phase=getattr(args, "phase", None), refresh=getattr(args, "refresh", False),
            note_id=note_id, all_comments=True, include_replies=True,
            comment_limit=25, reply_limit=30, scroll_speed="normal", timeout=getattr(args, "timeout", 110),
        )

        def read_detail() -> dict[str, Any]:
            payload = xhs_detail(detail_args)
            actual_id = str((payload.get("note") or {}).get("note_id") or "")
            if payload.get("status") != "community_reported" or actual_id != note_id:
                raise SourceError("详情返回的笔记身份或评论结构未通过核验")
            return payload

        try:
            run_query(
                detail_args,
                "xhs-detail",
                command_parameters(detail_args),
                read_detail,
                "xiaohongshu",
                prove_health=True,
            )
            failures = 0
            processed_this_run += 1
            if (getattr(detail_args, "_execution", {}) or {}).get("mode") == "reused":
                reused_detail_reads += 1
            else:
                fresh_detail_reads += 1
        except (WorkspaceError, execution_log.ExecutionError) as error:
            raise SourceError(f"本地研究工作区无法保存本次观察：{error}") from error
        except (AdapterError, SourceError, ValueError, TimeoutError) as error:
            recovery = getattr(error, "recovery", None)
            stopped_reason = (recovery or {}).get("message", "详情或评论读取失败；按采样策略停止后续请求。")
            stopped_failure_kind = getattr(error, "failure_kind", None) or xhs_failure_kind(str(error), "detail_read_failed")
            # Older workspace adapters may still return the pre-snapshot restriction names.
            terminal = STOP_STATES | MCP_STOP_STATES | set(availability.KINDS.values()) | {
                "request_timeout", "task_timeout", "account_busy", "verification_required",
                "access_restricted", "quota_exceeded",
            }
            if (stopped_failure_kind not in terminal and not (recovery or {}).get("paused")
                    and (recovery or {}).get("failure_stage") != "login"
                    and manifest.get("xhs_comment_research_version") == 3):
                xhs_comment_contract.upsert_decisions(root, [{"note_id": note_id, "checked_at": checked_at(),
                    "source_url": f"https://www.xiaohongshu.com/explore/{note_id}", "review_status": "unavailable",
                    "reason": stopped_failure_kind, "insight_decisions": []}])
                skipped.add(note_id)
                failures += 1
                if failures < 2:
                    stopped_reason = stopped_failure_kind = recovery = None
                    continue
            break

    final_progress = xhs_search_contract.sampling_progress(root, destination)
    report = {key: value for key, value in final_progress.items()
              if key not in {"remaining_candidate_ids_by_scope", "latest_search_by_scope"}}
    next_action = None
    if awaiting_review:
        next_action = "xhs-review"
    elif final_progress["destination_complete"] and not final_progress["complete"]:
        next_action = "xhs-sample"
    report.update({
        "status": "awaiting_review" if awaiting_review else "complete" if final_progress["complete"] else "incomplete",
        "next_action": recovery["next_action"] if recovery else next_action,
        "recovery": recovery,
        "processed_this_run": processed_this_run,
        "fresh_detail_reads_this_run": fresh_detail_reads,
        "reused_detail_reads_this_run": reused_detail_reads,
        "stopped_reason": stopped_reason,
        "failure_kind": stopped_failure_kind,
        **({"comment_review": review_progress} if review_progress is not None else {}),
    })
    if awaiting_review and manifest.get("xhs_comment_research_version") == 2:
        report["review_packet"] = xhs_comment_contract.review_packet(root, review_progress["pending_note_ids"][0])
    return report


def xhs_review(args: argparse.Namespace) -> dict[str, Any]:
    try:
        root = execution_log.workspace_root(args.workspace)
        batch_read = getattr(args, "all_pending", False)

        def read(note_id, progress=None):
            return xhs_comment_contract.review_packet(root, note_id, args.offset, args.limit,
                body_offset=args.body_offset, body_limit=args.body_limit, cursor=args.cursor,
                max_bytes=48000 if batch_read else (64000 if xhs_comment_contract.version_three(root) else xhs_comment_contract.MAX_PACKET_BYTES),
                progress=progress)
        note = getattr(args, "note_id", None)
        if batch_read:
            if note or args.cursor:
                raise ValueError("--all-pending 与单篇游标或 --note-id 互斥")
            plan = xhs_comment_contract.current_plan(root) or {}
            reviews = xhs_comment_contract.load_reviews(root, (plan.get("planning") or {}).get("xhs_comment_reviews", []))
            progress = xhs_comment_contract.review_progress(reviews)
            ids = progress["pending_note_ids"]
            # Per-note packets share this queue. Include the remaining IDs once in the envelope.
            counts = {**progress, "pending_note_ids": [], "unavailable_notes": []}
            report = {"packets": [], "remaining_note_ids": [], "remaining_count": len(ids)}
            def size():
                return len(json.dumps(report, ensure_ascii=False, indent=2).encode()) + 1

            for note_id in ids:
                packet = read(note_id, counts)
                packet.pop("pending_note_ids", None)
                packet.pop("unavailable_notes", None)
                report["packets"].append(packet)
                if size() > 62000:
                    report["packets"].pop()
                    break
            remaining = ids[len(report["packets"]):]
            report["remaining_count"] = len(remaining)
            for note_id in remaining:
                report["remaining_note_ids"].append(note_id)
                if size() > 64000:
                    report["remaining_note_ids"].pop()
                    break
            for packet in report["packets"]:
                if "body_reading" in packet:
                    xhs_comment_contract.record_read(root, packet)
            return report
        packet = read(note)
        if "body_reading" in packet:
            xhs_comment_contract.record_read(root, packet)
        return packet
    except ValueError as error:
        raise SourceError(str(error)) from error


def xhs_save_review(args):
    root = execution_log.workspace_root(args.workspace)
    entries = read_workspace_json(args.input)
    return xhs_comment_contract.upsert_decisions(root, entries if isinstance(entries, list) else [entries])


def xhs_images(args: argparse.Namespace, *, xhs_mcp_token_cache_path) -> dict[str, Any]:
    try:
        root = execution_log.workspace_root(args.workspace) if getattr(args, "workspace", None) else None
        capture = None
        digest = getattr(args, "expected_digest", None)
        if root and xhs_comment_contract.version_three(root):
            capture = xhs_comment_contract.latest_captures(root).get(args.note_id)
            if not capture or not capture.get("content_manifest"):
                raise ValueError("缺少可绑定的图片观察")
            observed = capture["content_manifest"]["image_manifest_digest"]
            if digest and digest != observed:
                raise ValueError("图片摘要与本次观察不一致")
            digest = observed
        with availability.session() as active:
            active.acquire(XHS_DATA_ROOT)
            result = prepare_images(xhs_mcp_token_cache_path().parent, args.note_id, args.indices, expected_digest=digest)
        if capture:
            xhs_comment_contract.record_read(root, capture, result["images"])
        return result
    except ValueError as error:
        raise SourceError(str(error)) from None
