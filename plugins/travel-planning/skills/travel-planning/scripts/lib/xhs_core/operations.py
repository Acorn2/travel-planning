"""Travel Planning read-only Xiaohongshu search and detail operations."""
import time

from .storage import collect_secrets
from .xhs_client import MCP_STOP_STATES, STOP_STATES, XhsError, search_with_recovery
from .xhs_content import parse_detail, parse_feed


def search_query(client, query, mode, secrets):
    requested = query["requested_filters"]
    feeds, submitted, confirmation, attempts = search_with_recovery(
        client, query["keyword"], requested, strict=mode == "strict")
    collect_secrets(feeds, secrets)
    query.update(submitted_filters=submitted, filter_confirmation=confirmation, attempts=attempts)
    rows, tokens = [], {}
    for feed in feeds:
        if feed.get("modelType", "note") != "note":
            continue
        row = parse_feed(feed)
        rows.append(row)
        token = feed.get("xsecToken") or feed.get("xsec_token")
        if isinstance(token, str) and token.strip():
            tokens[row["note_id"]] = token
    expected_type = submitted["note_type"]
    if expected_type != "all" and any(
            row["note_type"] not in ({"normal", "image"} if expected_type == "image" else {"video"})
            for row in rows):
        query["filter_confirmation"] = "unconfirmed"
    if query["filter_confirmation"] == "unconfirmed":
        if mode == "strict":
            raise XhsError("filter_unconfirmed")
    else:
        query["applied_filters"] = submitted
    query.update(note_count=len({r["note_id"] for r in rows}), raw_note_count=len(rows),
                 status="ok" if rows else "no_results")
    return rows, tokens


def fetch_details(args, remaining, tokens, progress, payload, client):
    client.require_login()
    consecutive_failures = 0
    for position, (index, note_id) in enumerate(remaining):
        try:
            if note_id not in tokens:
                raise XhsError("token_missing")
            response = client.call("get_feed_detail", {
                "feed_id": note_id, "xsec_token": tokens[note_id], "load_all_comments": True,
                "limit": args.max_comments, "click_more_replies": True,
                "reply_limit": args.reply_threshold, "scroll_speed": getattr(args, "scroll_speed", "normal"),
            })
            progress.remember(response, tokens[note_id])
            note, images = parse_detail(response, note_id, args.max_comments, args.reply_threshold,
                                        args.comment_sort, args.min_comment_likes)
            progress.save(index, note, images)
            consecutive_failures = 0
        except XhsError as error:
            if error.status == "task_timeout":
                raise
            progress.fail(index, error.status)
            if error.status in STOP_STATES or error.status in MCP_STOP_STATES or error.status == "request_timeout":
                raise
            consecutive_failures += 1
            if consecutive_failures == 2:
                payload.update(status="detail_failure_limit", message="连续两篇详情失败，已停止后续读取")
                break
