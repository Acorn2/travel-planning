"""Parse public note metadata and organize bounded discussion samples."""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

import execution_log

from .source_common import SourceError
from .xhs_availability import classify as xhs_failure_kind


def unix_time(value: Any) -> str | None:
    try:
        timestamp = int(value)
    except (TypeError, ValueError):
        return None
    if timestamp > 10_000_000_000:
        timestamp //= 1000
    try:
        return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return None


def xhs_excerpt(value: Any, limit: int = 320) -> str | None:
    if not isinstance(value, str):
        return None
    clean = re.sub(r"\s+", " ", value).strip()
    return clean if len(clean) <= limit else clean[:limit].rstrip() + "…"


def xhs_text(value: Any) -> str | None:
    """Keep the acquired text intact; excerpts are only for summaries, never review."""
    if value is None or isinstance(value, str):
        return value
    raise SourceError("小红书正文或评论文本格式变化，不能将解析失败记为空内容")


def xhs_first_value(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if mapping.get(key) not in (None, ""):
            return mapping[key]
    return None


def xhs_comment_items(value: Any, *, kind: str = "评论") -> list[dict[str, Any]]:
    if value is None:
        return []  # The upstream uses null for replies that have not been expanded.
    if isinstance(value, list):
        if any(not isinstance(item, dict) for item in value):
            raise SourceError(f"小红书{kind}数组含无效元素，不能静默丢弃")
        return value
    if isinstance(value, dict):
        for key in ("list", "comments", "commentList", "comment_list", "items"):
            if key in value:
                if not isinstance(value[key], list):
                    break
                return xhs_comment_items(value[key], kind=kind)
    raise SourceError(f"小红书{kind}列表格式变化，不能将解析失败记为0条")


def normalize_xhs_comment(
    comment: dict[str, Any],
    include_replies: bool = False,
) -> dict[str, Any]:
    user = (
        comment.get("user")
        or comment.get("userInfo")
        or comment.get("user_info")
        or {}
    )
    if not isinstance(user, dict):
        user = {}
    replies = []
    if include_replies:
        reply_value = next((comment[key] for key in
            ("subComments", "sub_comments", "replies", "replyList") if key in comment), None)
        replies = xhs_comment_items(reply_value, kind="回复")
    normalized = {
        "comment_id": xhs_first_value(comment, "id", "commentId", "comment_id"),
        "author": xhs_first_value(user, "nickname", "nickName", "name"),
        "content": xhs_text(xhs_first_value(comment, "content", "text", "commentContent")),
        "published_at": unix_time(
            xhs_first_value(comment, "createTime", "create_time", "time", "timestamp")
        ),
        "likes": xhs_first_value(comment, "likeCount", "like_count", "likedCount"),
        "reply_count": xhs_first_value(
            comment,
            "subCommentCount",
            "sub_comment_count",
            "replyCount",
            "reply_count",
        ),
    }
    if include_replies:
        normalized["replies"] = [
            {**normalize_xhs_comment(reply, include_replies=False),
             "parent_comment_id": normalized["comment_id"],
             "parent_excerpt": xhs_excerpt(normalized["content"], limit=180)}
            for reply in replies
        ]
    return normalized


def normalize_xhs_comments(
    detail: dict[str, Any],
    include_replies: bool = False,
) -> list[dict[str, Any]]:
    comments = xhs_comment_items(
        xhs_first_value(detail, "comments", "commentList", "comment_list")
    )
    if not comments:
        note = detail.get("note") or {}
        if isinstance(note, dict):
            comments = xhs_comment_items(
                xhs_first_value(note, "comments", "commentList", "comment_list")
            )
    return [
        normalize_xhs_comment(comment, include_replies=include_replies)
        for comment in comments
    ]


XHS_COMMENT_TOPIC_RULES = (
    ("推广或疑似广告", r"广告|推广|合作|团购|带货|私信|优惠券|扫码|加微信|代购"),
    ("开放、施工与搬迁", r"施工|维修|修路|围挡|封路|关闭|封闭|搬迁|开放时间|停止入场|恢复开放"),
    ("预约、购票与检票", r"预约|门票|购票|检票|取票|身份证|实名|预约满"),
    ("价格", r"票价|价格|人均|收费|免费|花了|花费|贵|便宜|元|¥|￥"),
    ("交通与停车", r"停车|停车场|地铁|公交|打车|出租|自驾|接驳|换乘|堵车|班车"),
    ("入口与路线", r"东门|西门|南门|北门|入口|出口|路线|步行|爬坡|台阶|绕行"),
    ("排队与拥挤", r"排队|拥挤|人多|人少|空旷|等候|等了|排了|分钟"),
    ("天气影响", r"下雨|下雪|大风|天气|暴晒|日落|日出|雾|能见度|积水"),
    ("餐厅口味与服务", r"好吃|难吃|口味|味道|份量|分量|出餐|座位|服务|排队吃饭|人均"),
    ("老人、儿童与无障碍", r"老人|老年人|孩子|儿童|婴儿车|轮椅|无障碍|推车|亲子"),
    ("安全与风险", r"危险|不安全|小心|落石|打滑|防滑|事故|急救|高反|警察"),
)


XHS_COMMENT_DEFAULT_TOPIC = "其他"


XHS_COMMENT_ANCHOR_PATTERNS = (
    ("东门", r"东门"),
    ("西门", r"西门"),
    ("南门", r"南门"),
    ("北门", r"北门"),
    ("入口", r"入口|进门"),
    ("出口", r"出口|出门"),
    ("施工", r"施工|维修|修路|围挡|封路"),
    ("开放", r"开放|恢复|通行"),
    ("关闭", r"关闭|封闭|不能进|不让进"),
    ("预约", r"预约|实名"),
    ("门票", r"门票|票价|购票|检票"),
    ("停车", r"停车|停车场"),
    ("公共交通", r"地铁|公交|打车|出租|接驳|换乘"),
    ("排队", r"排队|拥挤|等候|等了|排了"),
    ("人少", r"人少|空旷|不挤"),
    ("人多", r"人多|拥挤|很挤"),
    ("餐饮", r"餐厅|吃饭|口味|味道|份量|分量|出餐|座位|服务"),
    ("天气", r"下雨|下雪|大风|暴晒|日落|日出|雾|积水"),
    ("无障碍", r"老人|孩子|儿童|婴儿车|轮椅|无障碍|推车"),
)


def _xhs_numeric_value(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().replace(",", "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*(万|千|k)?", text, re.IGNORECASE)
    if not match:
        return 0.0
    number = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit == "万":
        number *= 10000
    elif unit in {"千", "k"}:
        number *= 1000
    return number


def _xhs_comment_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) or (
        isinstance(value, str) and value.strip().isdigit()
    ):
        timestamp = _xhs_numeric_value(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        try:
            parsed = datetime.fromtimestamp(timestamp).astimezone()
        except (OSError, OverflowError, ValueError):
            return None
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.strptime(text, "%Y-%m-%d")
            except ValueError:
                return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed.astimezone()


def _xhs_comment_text(comment: dict[str, Any]) -> str:
    return str(comment.get("content") or "").strip()


def classify_xhs_comment_topic(content: Any) -> str:
    """Assign one conservative travel-research topic to a comment."""
    text = str(content or "").strip()
    if not text:
        return XHS_COMMENT_DEFAULT_TOPIC
    for topic, pattern in XHS_COMMENT_TOPIC_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            return topic
    return XHS_COMMENT_DEFAULT_TOPIC


def _xhs_comment_anchors(content: Any) -> set[str]:
    text = str(content or "").strip()
    return {
        anchor
        for anchor, pattern in XHS_COMMENT_ANCHOR_PATTERNS
        if re.search(pattern, text, re.IGNORECASE)
    }


def score_xhs_comment(
    comment: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Score comment usefulness without treating popularity as truth."""
    text = _xhs_comment_text(comment)
    topic = classify_xhs_comment_topic(text)
    current = (now or datetime.now().astimezone()).astimezone()
    published = _xhs_comment_datetime(comment.get("published_at"))
    reasons: list[str] = []
    flags: list[str] = []

    relevance = 30 if topic != XHS_COMMENT_DEFAULT_TOPIC else 5
    if relevance == 30:
        reasons.append("命中旅行决策主题")
    else:
        flags.append("主题不明确")

    recency = 0
    if published:
        age_days = max(0.0, (current - published).total_seconds() / 86400)
        if age_days <= 7:
            recency = 25
        elif age_days <= 30:
            recency = 20
        elif age_days <= 90:
            recency = 14
        elif age_days <= 180:
            recency = 8
        else:
            recency = 3
        reasons.append(f"发布时间距今约{int(age_days)}天")
    else:
        flags.append("缺少可解析发布时间")

    specificity_markers = (
        (r"\d", "包含数字或时长"),
        (r"\d{1,2}月|\d{1,2}日|昨天|今天|本周|周末|工作日|早上|晚上", "包含具体时间"),
        (r"东门|西门|南门|北门|入口|出口|停车场|地铁|公交|餐厅|景区|夜市|小吃街|饭庄|菜馆|东站|游客中心|豆浆|砂锅|肥鱼|份量|太咸|太辣", "包含具体地点或对象"),
        (r"建议|最好|需要|必须|不要|可以|实际|现场|到了|进场|离开", "包含可执行动作"),
    )
    specificity_hits = sum(bool(re.search(pattern, text)) for pattern, _ in specificity_markers)
    parent = str(comment.get("parent_excerpt") or "")
    if parent and re.search(r"不用|需要|可以|取消|改成|已经|关闭|开放|不对|不是|没必要|不值", text):
        if topic == XHS_COMMENT_DEFAULT_TOPIC:
            topic = classify_xhs_comment_topic(parent)
            relevance = 30 if topic != XHS_COMMENT_DEFAULT_TOPIC else 5
        specificity_hits = max(specificity_hits, 1)
    specificity = min(20, specificity_hits * 5)
    reasons.extend(label for pattern, label in specificity_markers if re.search(pattern, text))
    if specificity == 0:
        flags.append("缺少具体事实")

    firsthand = 0
    if re.search(r"我|我们|亲测|实测|现场|刚去|去过|到过|当天|这次", text):
        firsthand = 15
        reasons.append("有亲历或现场信号")
    elif re.search(r"看到|听说|朋友|据说", text):
        firsthand = 5
        flags.append("亲历程度较弱")
    else:
        flags.append("缺少亲历信号")

    likes = _xhs_numeric_value(comment.get("likes"))
    replies = _xhs_numeric_value(comment.get("reply_count"))
    engagement = min(6, int(math.log10(likes + 1) * 3))
    engagement += min(4, int(math.log10(replies + 1) * 3))
    if engagement:
        reasons.append("有互动反馈")

    has_question = bool(
        re.search(r"请问|求问|想问|求推荐|有人知道|有没有|有什么|哪里|哪家|怎么样|好不好|是不是|怎么去|多少钱啊|吗|？|\?", text)
    )
    # A question mark also appears in corrections and rhetorical questions.
    factual_signal = bool(re.search(r"亲测|实测|现场|刚去|去过|到过|当天|昨天|今天|实际|我.*(?:去|等|排|花)", text))
    is_question = has_question and not (factual_signal and specificity_hits >= 2)
    is_promotion = topic == "推广或疑似广告"
    is_generic = bool(
        len(text) <= 18
        and not specificity_hits
        and not re.search(r"我|我们|亲测|实测|现场", text)
    )
    if is_question:
        flags.append("求问型评论")
    if is_promotion:
        flags.append("推广或疑似广告")
    if is_generic:
        flags.append("泛泛表达")

    penalty = (12 if is_question else 0) + (20 if is_promotion else 0) + (10 if is_generic else 0)
    score = max(0, min(100, relevance + recency + specificity + firsthand + engagement - penalty))
    return {
        "topic": topic,
        "score": score,
        "reasons": reasons,
        "flags": flags,
        "published": published,
        "likes": likes,
        "reply_count": replies,
        "anchors": sorted(_xhs_comment_anchors(text)),
    }


def build_xhs_comment_insights(
    comments: list[dict[str, Any]], now: datetime | None = None,
) -> dict[str, Any]:
    """Prepare every bounded thread for semantic review; scores only order reading."""
    threads = []
    manifest = []
    normalized = []
    seen = set()
    filtered = duplicates = total = replies = 0
    for index, original in enumerate(comments):
        root = dict(original)
        root["comment_id"] = str(root.get("comment_id") or "local-" + execution_log.fingerprint(
            {"position": index, "content": root.get("content")})[:20])
        children = []
        for reply_index, original_reply in enumerate(root.get("replies") or []):
            reply = dict(original_reply)
            reply["comment_id"] = str(reply.get("comment_id") or "local-" + execution_log.fingerprint(
                {"parent": root["comment_id"], "position": reply_index, "content": reply.get("content")})[:20])
            reply.update(parent_comment_id=root["comment_id"], parent_excerpt=xhs_excerpt(root.get("content"), 180))
            children.append(reply)
        root["replies"] = children
        normalized.append(root)
        members = [{k: v for k, v in root.items() if k != "replies"}, *children]
        identities = []
        priority = 0
        for member in members:
            total += 1
            replies += bool(member.get("parent_comment_id"))
            identity = (root["comment_id"], member["comment_id"])
            duplicate = identity in seen
            seen.add(identity)
            skip = "duplicate" if duplicate else "empty" if not _xhs_comment_text(member) else None
            filtered += bool(skip)
            duplicates += duplicate
            if not duplicate:
                identities.append({"comment_id": member["comment_id"],
                    "content_characters": len(member.get("content") or ""),
                    "parent_comment_id": member.get("parent_comment_id"),
                    "content_digest": execution_log.fingerprint({"content": member.get("content"),
                        "published_at": member.get("published_at")})})
            hint = score_xhs_comment(member, now=now)
            priority = max(priority, hint["score"])
            member["reading_hint"] = {"score": hint["score"], "topic": hint["topic"], "flags": hint["flags"]}
            if skip:
                member["mechanical_skip"] = skip
        # A repeated root is the same discussion, never a second independent signal.
        previous = next((t for t in threads if t["thread_id"] == root["comment_id"]), None)
        if previous:
            previous["comments"].extend(m for m in members if m.get("mechanical_skip") != "duplicate")
            next(m for m in manifest if m["thread_id"] == root["comment_id"])["comment_refs"].extend(identities)
        else:
            threads.append({"thread_id": root["comment_id"], "reading_priority": priority, "comments": members})
            manifest.append({"thread_id": root["comment_id"], "comment_refs": identities})
    threads.sort(key=lambda t: t["reading_priority"], reverse=True)
    return {
        "normalized_comments": normalized,
        "review_threads": threads, "thread_manifest": manifest,
        "comment_insights": [], "needs_recheck": [],
        "discussion_samples": [
            {"comment_id": c["comment_id"], "excerpt": xhs_excerpt(c.get("content"), 180),
             "parent_comment_id": c.get("parent_comment_id"), "parent_excerpt": c.get("parent_excerpt")}
            for t in threads for c in t["comments"]
        ][:20],
        "comment_analysis": {
            "method": "thread_semantic_v2", "input_count": total,
            "top_level_count": len(comments), "reply_count": replies,
            "eligible_count": total - filtered, "filtered_count": filtered,
            "duplicate_count": duplicates, "group_count": 0,
            "scoring": "分数只提示阅读顺序；eligible_count 是待语义判断样本数，不代表有价值或可信",
        },
    }
