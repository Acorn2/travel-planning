"""Parse note metadata and discussion threads, rank candidates and render research artifacts."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal

from .contract import InputError
from .storage import valid_id
from .xhs_client import XhsError

RANKS = ("relevance", "discussion", "comments", "likes", "collects")
COMMENT_SORTS = ("hot", "likes", "replies", "default")
COUNTS = {"likes": "likedCount", "comments": "commentCount", "collects": "collectedCount", "shares": "sharedCount"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def published_at(value):
    try:
        timestamp = int(value)
        if isinstance(value, bool) or timestamp <= 0:
            return None
        return datetime.fromtimestamp(timestamp / 1000 if timestamp > 10_000_000_000 else timestamp,
                                      timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def count(value):
    if type(value) is int:
        return value if value >= 0 else None
    match = re.fullmatch(r"(\d{1,15}(?:\.\d{1,6})?)\s*([万千wWkK]?)\+?", str(value or "").strip().replace(",", ""))
    if not match:
        return 0 if type(value) is float and value == 0 else None
    number, unit = match.groups()
    return int(Decimal(number) * {"万": 10000, "w": 10000, "千": 1000, "k": 1000, "": 1}[unit.lower()])


def mapping(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise XhsError("invalid_response")
    return value


def field(row, *keys):
    return next((row[key] for key in keys if key in row and row[key] is not None and row[key] != ""), None)


def text(value):
    if value is not None and not isinstance(value, str):
        raise XhsError("invalid_response")
    return value or ""


def author(row):
    return text(field(mapping(field(row, "user", "userInfo", "user_info")), "nickname", "nickName", "name"))


def metrics(interactions):
    values = {key: count(interactions.get(key)) for key in COUNTS}
    likes, comments = values["likes"], values["comments"]
    known = [value for value in values.values() if value is not None]
    return {**values, "interaction_total": sum(known) if known else None,
            "comment_to_like_ratio": comments / max(likes, 1) if comments is not None and likes is not None else None}


def note_metadata(note, note_id):
    interactions = mapping(note.get("interactInfo"))
    return {"note_id": note_id, "title": text(field(note, "title", "displayTitle")), "author": author(note),
            "note_type": text(note.get("type")), "published_at": published_at(field(note, "time", "publishTime")),
            "interactions": metrics({key: interactions.get(alias) for key, alias in COUNTS.items()}),
            "source_url": f"https://www.xiaohongshu.com/explore/{note_id}"}


def parse_feed(feed):
    note_id = feed.get("id")
    note = feed.get("noteCard")
    if not valid_id(note_id) or not isinstance(note, dict):
        raise XhsError("invalid_response")
    return note_metadata(note, note_id)


def check_note_identity(row, note_id, *, require_note=False):
    keys = ("noteId", "note_id", "feedId", "feed_id")
    if require_note:
        keys += ("id",)
    supplied = [row[key] for key in keys if key in row and row[key] not in (None, "")]
    if (require_note and not supplied) or any(value != note_id for value in supplied):
        raise XhsError("invalid_response")


def exact_count(value):
    if re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", str(value).strip()):
        return count(value)
    return None


REPLY_COUNT_KEYS = ("subCommentCount", "sub_comment_count", "replyCount", "reply_count")


def parse_comment(row, note_id):
    check_note_identity(row, note_id)
    return {"comment_id": text(field(row, "id", "commentId", "comment_id")), "author": author(row),
            "content": text(field(row, "content", "text", "commentContent")),
            "published_at": published_at(field(row, "createTime", "create_time", "time", "timestamp")),
            "likes": count(field(row, "likeCount", "like_count", "likedCount")),
            "reply_count": count(field(row, *REPLY_COUNT_KEYS))}


def object_list(value):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise XhsError("invalid_response")
    return value


def parse_threads(rows, note_id):
    threads, by_id, reply_ids = [], {}, set()
    # Prefer the top-level occurrence when a provider repeats it as a nested reply.
    top_ids = {text(field(item, "id", "commentId", "comment_id")).strip() for item in rows}
    raw_replies = 0
    for item in rows:
        comment = parse_comment(item, note_id)
        key = comment["comment_id"].strip()
        if key and key in by_id:
            thread = by_id[key]
            # Later copies can include previously unloaded replies.
            if comment["reply_count"] is not None:
                thread["reply_count"] = max(thread["reply_count"] or 0, comment["reply_count"])
        else:
            thread = {**comment, "replies": [], "replies_expanded": False, "replies_incomplete": False}
            threads.append(thread)
            if key:
                by_id[key] = thread
        if comment["reply_count"] is not None and exact_count(field(item, *REPLY_COUNT_KEYS)) is None:
            thread["replies_incomplete"] = True
        replies = field(item, "subComments", "sub_comments", "replies", "replyList")
        if replies is None:
            continue
        thread["replies_expanded"] = True
        for row in object_list(replies):
            raw_replies += 1
            reply = parse_comment(row, note_id)
            reply_id = reply["comment_id"].strip()
            if reply_id:
                if reply_id in reply_ids or reply_id in top_ids:
                    continue
                reply_ids.add(reply_id)
            thread["replies"].append(reply)
    for thread in threads:
        expected = thread["reply_count"]
        if expected is None or expected != len(thread["replies"]):
            thread["replies_incomplete"] = True
    collected_replies = sum(len(c["replies"]) for c in threads)
    return threads, {"raw_top_level": len(rows), "raw_replies": raw_replies,
                     "collected_top_level": len(threads), "collected_replies": collected_replies,
                     "duplicate_top_level": len(rows) - len(threads),
                     "duplicate_replies": raw_replies - collected_replies}


def comment_status(threads, raw_total, has_more, limit, reduced):
    total = exact_count(raw_total)
    observed = len(threads) + sum(len(c["replies"]) for c in threads)
    if not observed:
        if total == 0 and has_more is False:
            return "empty"
        return "incomplete" if count(raw_total) or has_more is True else "unknown"
    if any(c["reply_count"] is not None and c["reply_count"] != len(c["replies"]) for c in threads):
        return "incomplete"
    if total is not None and (total < observed or (total > observed and has_more is False)
                              or (total == observed and has_more is True)):
        return "incomplete"
    if has_more is True or (total is not None and total > observed):
        return "sampled" if len(threads) >= limit else "incomplete"
    if reduced:
        return "sampled"
    if (total is None or has_more is not False or any(c["replies_incomplete"] for c in threads)
            or any(not item["comment_id"].strip() for c in threads for item in [c, *c["replies"]])):
        return "unknown"
    return "complete"


def parse_detail(response, note_id, max_comments, reply_threshold, comment_sort="hot", min_comment_likes=0):
    if comment_sort not in COMMENT_SORTS:
        raise InputError("不支持的评论排序方式")
    if min_comment_likes < 0:
        raise InputError("评论点赞下限不能为负数")
    data = mapping(response.get("data", response))
    check_note_identity(response, note_id)
    if data is not response:
        check_note_identity(data, note_id)
    # The managed MCP echoes the requested feed_id even when the page lacks a note ID.
    note = mapping(data.get("note"))
    check_note_identity(note, note_id, require_note=True)
    metadata = note_metadata(note, note_id)
    metadata["description"] = text(note.get("desc")) or text(note.get("body"))
    raw_comments = field(data, "comments", "commentList", "comment_list")
    if raw_comments is None:
        raw_comments = field(note, "comments", "commentList", "comment_list")
    has_more = None
    if isinstance(raw_comments, dict):
        has_more = raw_comments.get("hasMore")
        rows = field(raw_comments, "list", "comments", "commentList", "comment_list", "items")
        explicit_empty = ("list" in raw_comments and raw_comments["list"] is None and has_more is False
                          and metadata["interactions"]["comments"] == 0)
        raw_comments = [] if explicit_empty else rows
    collected, counts = parse_threads(object_list(raw_comments), note_id)
    indexed_threads = list(enumerate(collected))

    def order(entry):
        orig_idx, comment = entry
        likes, reply_count = comment["likes"], comment["reply_count"]
        max_reply_likes = max((reply["likes"] for reply in comment["replies"] if isinstance(reply["likes"], int)),
                              default=0)
        if comment_sort == "likes":
            return (likes is None, -(likes or 0), -(reply_count or 0), -max_reply_likes, orig_idx)
        if comment_sort == "replies":
            return (reply_count is None, -(reply_count or 0), -(likes or 0), -max_reply_likes, orig_idx)
        hot_score = (likes or 0) * 4 + (reply_count or 0) * 3 + max_reply_likes * 2
        no_signal = likes is None and reply_count is None and max_reply_likes == 0
        return (no_signal, -hot_score, -(likes or 0), -(reply_count or 0), -max_reply_likes, orig_idx)

    if comment_sort != "default":
        indexed_threads.sort(key=order)
    filtered_out = 0
    if min_comment_likes > 0:
        kept = [(orig_idx, comment) for orig_idx, comment in indexed_threads
                if isinstance(comment["likes"], int) and comment["likes"] >= min_comment_likes]
        filtered_out = len(indexed_threads) - len(kept)
        indexed_threads = kept
    threads = [comment for _, comment in indexed_threads[:max_comments]]
    status = comment_status(collected, mapping(note.get("interactInfo")).get("commentCount"),
                            has_more, max_comments, len(threads) < len(collected))
    images = note.get("imageList")
    images = [] if images is None else object_list(images)
    return {
        "note": metadata, "comments": threads,
        "comment_collection": {
            **counts, "status": status, "truncated_comments": len(indexed_threads) - len(threads),
            "top_level_limit": max_comments, "reply_threshold": reply_threshold, "returned_top_level": len(threads),
            "returned_replies": sum(len(comment["replies"]) for comment in threads),
            "reported_total": metadata["interactions"]["comments"],
            "has_more": has_more if type(has_more) is bool else None,
            "unexpanded_reply_threads": sum(comment["replies_incomplete"] for comment in threads),
            "comment_sort": comment_sort,
            "min_comment_likes": min_comment_likes,
            "filtered_out_comments": filtered_out,
            "top_comment_likes": max((comment["likes"] for comment in threads if isinstance(comment["likes"], int)),
                                     default=None),
        },
        "image_reading": {"image_count": len(images), "indices": list(range(1, len(images) + 1)),
                          "body_missing": not bool(metadata["description"].strip())},
    }, images


def rank_candidates(rows, rank, min_comments=0, include_any=(), exclude_any=(), min_likes=0, threshold_mode="all"):
    if threshold_mode not in ("all", "any"):
        raise InputError("不支持的门槛组合模式")

    def matches(row):
        comments = row["interactions"]["comments"]
        likes = row["interactions"]["likes"]
        checks = []
        if min_comments > 0:
            checks.append((comments or 0) >= min_comments)
        if min_likes > 0:
            checks.append((likes or 0) >= min_likes)
        passes_threshold = True if not checks else (any(checks) if threshold_mode == "any" else all(checks))
        searchable = "\n".join((row["title"], row["author"], *row["keywords"])).casefold()
        return (passes_threshold
                and (not include_any or any(term.casefold() in searchable for term in include_any))
                and not any(term.casefold() in searchable for term in exclude_any))

    pool = [row for row in rows if matches(row)]
    if rank == "relevance":
        return sorted(pool, key=lambda row: row["relevance_order"])

    def order(row):
        data = row["interactions"]
        field_name = "comment_to_like_ratio" if rank == "discussion" else rank
        value = data[field_name]
        comments = data["comments"]
        return (value is None, -(value or 0), -(comments or 0), row["relevance_order"])

    return sorted(pool, key=order)


def restore_candidate(row):
    if not valid_id(row.get("note_id")):
        raise XhsError("invalid_response")
    keywords = row.get("keywords", [])
    position = row.get("relevance_order")
    if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
        raise XhsError("invalid_response")
    if type(position) is not int or position < 0:
        raise XhsError("invalid_response")
    indices = row.get("query_indices", [])
    if (not isinstance(indices, list) or any(type(i) is not int or i < 0 for i in indices)
            or len(set(indices)) != len(indices)):
        raise XhsError("invalid_response")
    return {"query_indices": indices, "note_id": row["note_id"], "title": text(row.get("title")), "author": text(row.get("author")),
            "note_type": text(row.get("note_type")), "published_at": text(row.get("published_at")) or None,
            "source_url": f"https://www.xiaohongshu.com/explore/{row['note_id']}",
            "interactions": metrics(mapping(row.get("interactions"))), "keywords": keywords,
            "relevance_order": position}


def one_line(value):
    return " ".join((value or "").split())


def metric_label(value):
    return "未知" if value is None else str(value)


def render_summary(payload):
    command = payload["command"]
    lines = [f"# 小红书研究 · {command}", "", f"状态：`{payload['status']}`", f"记录时间：{payload['checked_at']}"]
    if payload.get("message"):
        lines.extend(("", payload["message"]))
    if command == "rank":
        origin = payload.get("source", {})
        lines.append(f"搜索来源状态：{origin.get('status', 'unknown')}")
        lines.extend(f"- {warning}" for warning in origin.get("warnings", []))
    for query in payload.get("queries", []):
        sort_by = (query.get("requested_filters") or {}).get("sort_by")
        sort_suffix = f" ({sort_by})" if sort_by else ""
        lines.extend(("", f"- {one_line(query['keyword'])}{sort_suffix} · {query['status']} · 返回 {query['note_count']} 篇"))
    for warning in payload.get("warnings", []):
        lines.append(f"- {warning}")
    if command == "detail" and "publication_status" in payload:
        lines.append(f"已采到 {payload['detail_count']} 篇，已公开 {payload['published_count']} 篇，"
                     f"待完成 {payload['pending_count']} 篇。")
    for failure in payload.get("failures", []):
        lines.append(f"- 笔记 `{failure['note_id']}` · {failure['status']}")
    if command == "detail":
        for detail in payload["details"]:
            note = detail["note"]
            interactions = note.get("interactions", {})
            collection = detail["comment_collection"]
            lines.extend(("", f"- [{one_line(note['title']) or note['note_id']}](notes/{note['note_id']}.md)"
                          f" · 一级评论 {collection['returned_top_level']} · 回复 {collection['returned_replies']}"
                          f" · 最高评论点赞 {metric_label(collection.get('top_comment_likes'))}"
                          f" · 原帖点赞 {metric_label(interactions.get('likes'))}"
                          f" · 原帖评论 {metric_label(interactions.get('comments'))}"
                          f" · 评论采集 {collection.get('status', 'unknown')}"))
            for comment in detail["comments"][:3]:
                preview = one_line(comment["content"]) or "无文字"
                if len(preview) > 60:
                    preview = preview[:60] + "…"
                lines.append(f"  - 点赞 {metric_label(comment['likes'])} · 回复 {metric_label(comment['reply_count'])}"
                             f" · {one_line(comment['author']) or '匿名'}：{preview}")
    else:
        for record in payload["results"]:
            data = record["interactions"]
            lines.extend(("", f"- [{one_line(record['title']) or record['note_id']}]({record['source_url']})"
                          f" · 点赞 {metric_label(data['likes'])} · 评论 {metric_label(data['comments'])}"
                          f" · 评论/点赞 {metric_label(data['comment_to_like_ratio'])}"))
    if command == "detail":
        lines.extend(("", "评论与回复为有限样本，阅读讨论时请结合正文和回复上下文。"))
    return "\n".join(lines) + "\n"


def render_note(detail):
    note = detail["note"]
    interactions = note.get("interactions", {})
    collection = detail["comment_collection"]
    comment_meta = (f"一级评论 {collection['returned_top_level']} 条，回复 {collection['returned_replies']} 条。"
                    f"回复未完整取得的讨论串 {collection['unexpanded_reply_threads']} 条。"
                    f"排序方式：{collection.get('comment_sort', 'default')}。"
                    f"评论采集状态：{collection.get('status', 'unknown')}。")
    if collection.get("min_comment_likes", 0) > 0:
        comment_meta += (f"最低评论点赞门槛：{collection['min_comment_likes']}"
                         f"（已过滤 {collection.get('filtered_out_comments', 0)} 条）。")
    lines = [f"# {one_line(note['title']) or note['note_id']}", "", f"作者：{one_line(note['author']) or '未知'}",
             f"发布时间：{note['published_at'] or '未知'}",
             f"原帖热度：点赞 {metric_label(interactions.get('likes'))} · 评论 {metric_label(interactions.get('comments'))}"
             f" · 收藏 {metric_label(interactions.get('collects'))}",
             f"[原帖]({note['source_url']})", "",
             "## 正文", "", note["description"] or "本次未取得正文文字。", "", "## 评论与回复", "",
             comment_meta]
    for index, comment in enumerate(detail["comments"], 1):
        interaction = (f"点赞：{metric_label(comment['likes'])}"
                       f" · 平台显示回复数：{metric_label(comment['reply_count'])}")
        if comment.get("replies_incomplete"):
            interaction += "（回复未完全展开）"
        lines.extend(("", f"### {index}. {one_line(comment['author']) or '匿名'}",
                      "", comment["content"] or "无文字", "", interaction))
        for reply in comment["replies"]:
            lines.extend(("", f"- {one_line(reply['author']) or '匿名'} · 点赞 {metric_label(reply['likes'])}",
                          *("  " + line for line in (reply["content"] or "无文字").splitlines())))
    if detail["image_reading"]["image_count"]:
        lines.extend(("", f"图片 {detail['image_reading']['image_count']} 张，可按序号读取。"))
    return "\n".join(lines) + "\n"
