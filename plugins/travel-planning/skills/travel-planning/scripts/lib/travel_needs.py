"""Link explicit trip requirements to evidence and actual scheduled events."""
from __future__ import annotations

import json
import re
from datetime import date, datetime


def text(value):
    return isinstance(value, str) and bool(value.strip())


def excludes_driving(brief):
    needs = [n for n in brief.get("travel_needs") or [] if isinstance(n, dict) and n.get("kind") != "assumption"]
    if any(n.get("rule") == "no_driving" for n in needs):
        return True
    raw = " ".join(str(brief.get(k) or "") for k in ("transport", "constraints", "preferences"))
    raw += " " + " ".join(str(n.get("text", "")) for n in needs)
    return bool(re.search(r"(?:不(?:想|要|会|能|打算|考虑|安排)?|拒绝|避免|禁止|无需)\s*(?:自驾|开车)|非自驾", raw))


def self_drive_mode(mode):
    return bool(re.search(r"自驾|自己开车|^(?:开车|driving|self_drive)$", str(mode))) and not excludes_driving({"transport": mode})


def read_needs(brief):
    needs = brief.get("travel_needs", [])
    if not isinstance(needs, list):
        raise ValueError("travel_needs 须为数组")
    result = {}
    for n in needs:
        if (not isinstance(n, dict) or not text(n.get("id")) or n["id"] in result
                or n.get("kind") not in ("constraint", "preference", "assumption")
                or not text(n.get("text")) or n.get("rule") not in (None, "rest", "no_driving")):
            raise ValueError("旅行需求须有唯一 id、类别、原意与有效规则")
        if n.get("rule") == "rest":
            dates = n.get("dates")
            if (not isinstance(dates, list) or not dates or not all(text(d) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in dates)
                    or len(set(dates)) != len(dates) or type(n.get("minutes")) is not int
                    or not 0 < n["minutes"] <= clock(n.get("end")) - clock(n.get("start"))):
                raise ValueError("休息规则需要日期、同日时段和可容纳的连续分钟数")
            for day in dates:
                date.fromisoformat(day)
        result[n["id"]] = n
    return result


def normalize_needs(brief, *, preferences=None, constraints=None):
    """Expand short-form inputs once at init, preserving explicit IDs and rules."""
    needs = read_needs(brief)
    seen = {(n["kind"], n["text"].strip()) for n in needs.values()}
    for field, kind, extra in (("preferences", "preference", preferences),
                               ("constraints", "constraint", constraints)):
        values = brief.get(field, [])
        if not isinstance(values, list) or not all(text(v) for v in [*values, *(extra or [])]):
            raise ValueError(f"{field} 须为非空文本组成的数组")
        brief[field] = list(dict.fromkeys(v.strip() for v in [*values, *(extra or [])]))
        index = 1
        for value in brief[field]:
            if (kind, value) in seen:
                continue
            while f"{kind}-{index}" in needs:
                index += 1
            key = f"{kind}-{index}"
            needs[key] = {"id": key, "kind": kind, "text": value}
            seen.add((kind, value))
    if needs:
        brief["travel_needs"] = list(needs.values())


def clock(value):
    time = datetime.strptime(str(value), "%H:%M")
    return time.hour * 60 + time.minute


def arrival_limit(event):
    start = clock(event.get("time"))
    limit = clock(event["arrive_by"]) if event.get("arrive_by") else start
    if limit > start:
        raise ValueError("最晚到场时间不得晚于活动开始")
    return limit


def check_choice(choice, event, following, sources):
    if (not isinstance(choice, dict) or choice.get("priority") not in ("core", "optional")
            or not text(choice.get("why"))):
        raise ValueError("个性化活动需标明核心或可省略，并说明原因")
    if "fallback" not in choice:
        return
    alt = choice["fallback"]
    if (not isinstance(alt, dict) or alt.get("status") not in ("idea", "ready")
            or not all(text(alt.get(k)) for k in ("when", "plan"))):
        raise ValueError("备选须说明触发条件、安排与核实状态")
    if alt["status"] == "idea":
        if not text(alt.get("unknown")):
            raise ValueError("未核实的灵感须写明缺口")
        return
    if (not all(text(alt.get(k)) for k in ("booking", "entry", "exit", "cost_change"))
            or "unknown" in alt or not following or not text(alt.get("rejoin_id"))
            or alt.get("rejoin_id") != following.get("id")
            or type(alt.get("minutes")) is not int or alt["minutes"] <= 0
            or not alt.get("source_ids")):
        raise ValueError("可替换方案须核对预约、进出口、费用变化、时长、来源和下一站")
    start = clock(event.get("time"))
    switch = clock(alt.get("switch_by", event.get("time")))
    if switch < start or switch + alt["minutes"] > arrival_limit(following):
        raise ValueError("备选含移动时间后赶不上下一站")
    verify_sources(alt["source_ids"], sources)


def verify_sources(ids, sources):
    # Evidence also loads the search contract, which imports the brief helpers.
    from research_evidence import validate_source

    if not isinstance(ids, list) or not ids or any(not text(k) or k not in sources for k in ids):
        raise ValueError("个性化判断须引用已阅读的登记来源")
    for key in ids:
        validate_source(sources[key])


def plan_research(brief, profile, mode):
    """Use the planner's semantic classification. Never guess interests from place names."""
    goals = {}
    excluded = brief.get("community_exclusion")
    if excluded is not None and (not text(excluded) or mode == "required"):
        raise ValueError("排除社区来源需明确用户依据，且不能与必选模式冲突")
    for key, need in read_needs(brief).items():
        if need["kind"] == "assumption":
            continue
        spec = need.get("research", {})
        if not isinstance(spec, dict):
            raise ValueError(f"{key} 的 research 应为对象")
        basis = spec.get("basis", "experience" if need["kind"] == "preference" else "schedule")
        channels = {"experience": ["web_search"], "official": ["official"],
                    "route": ["map"], "schedule": ["itinerary"]}
        if not text(basis) or basis not in channels:
            raise ValueError(f"{key} 需区分体验、官方规则、路线或日程依据")
        compare = basis == "experience" and profile != "fast"
        if compare and not excluded:
            channels[basis].append("xiaohongshu")
        defaults = [need["text"]]
        if compare and not text(spec.get("single_reason")):
            defaults = [f"{need['text']}，最值得优先安排什么？", f"{need['text']}，还有哪种不同的体验值得安排？"]
        questions = spec.get("questions", defaults)
        if not isinstance(questions, list) or not questions or not all(text(q) for q in questions):
            raise ValueError(f"{key} 须先列出会改变选择的研究问题")
        questions = [q.strip() for q in questions]
        if len(set(questions)) != len(questions):
            raise ValueError(f"{key} 的研究问题重复")
        if compare and len(questions) < 2 and not text(spec.get("single_reason")):
            raise ValueError(f"{key} 请拆分体验偏好的不同选择，只有一个适用机会时写 single_reason")
        goals[key] = {"basis": basis, "channels": channels[basis], "questions": questions,
                      "depth": "detailed" if compare or basis in ("official", "route") else "basic"}
        if text(spec.get("single_reason")):
            goals[key]["single_reason"] = spec["single_reason"]
    return {"goals": goals, "community_exclusion": excluded, "try_xhs": mode == "required" or any(
        "xiaohongshu" in goal["channels"] for goal in goals.values())}


def check_channel(data, workspace, plan):
    """A successful login is not a search. A failed login is not a skipped channel."""
    import xhs_search_contract as xhs
    planning = data["planning"]
    contract = planning.get("research_contract") or {}
    capability = (contract.get("capabilities") or {}).get("xiaohongshu")
    if plan["community_exclusion"] and (xhs.xhs_is_cited(data) or xhs.records(workspace)):
        raise ValueError("研究来源与用户排除社区的要求冲突")
    if not plan["try_xhs"]:
        return
    cities = xhs.required_destinations(workspace)
    searches = [s for s in xhs.active_searches(workspace, xhs.records(workspace))
                if s.get("destination") in cities]
    if capability not in ("ready", "unavailable"):
        raise ValueError("研究计划要求尝试小红书，不能标为未请求")
    if not searches:
        folder = workspace / "state/execution/spans"
        probes = [json.loads(path.read_text(encoding="utf-8")) for path in folder.glob("*.json")]
        latest = max((s for s in probes if s.get("category") == "query"
                      and s.get("operation") == "check-login-status" and s.get("mode") in ("fresh", "blocked_locally")),
                     key=lambda s: s["started_at"], default={})
        if capability != "unavailable" or latest.get("status") != "failed":
            raise ValueError("缺少本工作区小红书搜索记录、真实登录检查失败记录或账号暂停记录")
    available = {s["destination"] for s in searches if s.get("status") in ("success", "no_results")}
    if capability == "ready" and set(cities) - available:
        raise ValueError("研究计划包含尚无成功搜索或明确空结果的城市")
    if not xhs.xhs_is_cited(data):
        if not text(contract.get("xiaohongshu_fallback_reason")):
            raise ValueError("未采用小红书须说明本次失败或排除原因及替代依据")
        if (capability == "ready" and any(s.get("selected_count", 0) for s in searches)
                and not planning.get("xhs_comment_reviews")):
            raise ValueError("有小红书候选但未审读详情，不能只凭搜索列表结束研究")


def check_findings(goal, record, planning, events, sources):
    """Each promised choice needs its own scheduled subject and attributable evidence."""
    answers = record.get("findings", {})
    if not isinstance(answers, dict) or not answers.keys() <= set(goal["questions"]):
        raise ValueError("研究结论与事前问题不一致")
    missing = [q for q in goal["questions"] if q not in answers]
    if missing and record["status"] == "planned":
        raise ValueError(f"重点问题缺少结论，未核实时应标待核：{missing[0]}")
    contract = planning.get("research_contract") or {}
    queried = {sid for q in contract.get("queries", []) if q.get("status") == "success"
               for sid in q.get("source_ids", [])}
    decisions = {d["target_id"]: d for d in contract.get("decisions", []) if d.get("target_id")}
    bindings = {"meal_id": ("meal_options",), "route_id": ("transport_edges", "intercity_options"),
                "lodging_id": ("lodging_options",), "attraction_id": ("attractions",)}
    seen = set()
    for question, answer in answers.items():
        if not isinstance(answer, dict) or not text(answer.get("conclusion")):
            raise ValueError(f"{question} 缺少具体结论")
        eid = answer.get("event_id")
        if eid not in record["event_ids"]:
            raise ValueError(f"{question} 须对应本项需求的实际安排")
        event = events[eid][1]
        field = next((k for k in bindings if event.get(k)), None)
        ref = event.get(field)
        entity = next((item for name in bindings.get(field, ()) for item in planning.get(name, [])
                       if item.get("id") == ref), {})
        target = entity.get("selected_candidate_id") or ref or eid
        ids = answer.get("source_ids")
        verify_sources(ids, sources)
        if not set(ids) <= set(record["source_ids"]):
            raise ValueError(f"{question} 结论来源未纳入需求依据")
        if goal["basis"] == "schedule":
            continue
        decision = decisions.get(target, {})
        relevant = set(entity.get("source_ids", [])) | set(event.get("source_ids", []))
        for row in decision.get("evidence", []):
            relevant.update(row.get("source_ids", []))
        if not set(ids) & relevant & queried:
            raise ValueError(f"{question} 缺少本次查询与推荐对象共用的已读依据")
        if goal["basis"] in ("official", "route"):
            kinds = {"official", "transport_official", "merchant"} if goal["basis"] == "official" else {"map", "transport_official"}
            if not any(sources[sid].get("kind") in kinds for sid in set(ids) & relevant & queried):
                raise ValueError(f"{question} 需相应的权威或路线依据")
        if (goal["depth"] == "detailed" and (field in ("route_id", "meal_id") or "research_depth" in entity)
                and entity.get("research_depth") != "detailed"):
            raise ValueError(f"{question} 重点决策不能只用普通研究")
        if goal["basis"] == "experience" and goal["depth"] == "detailed":
            if target in seen or not text(answer.get("alternative")):
                raise ValueError(f"{question} 需不同重点对象和具体取舍")
            seen.add(target)
            evidence = {sid for row in decision.get("evidence", []) if row.get("aspect") == "experience"
                        for sid in row.get("source_ids", [])}
            if not evidence.intersection(ids).intersection(queried):
                raise ValueError(f"{question} 缺少推荐对象的体验研究依据")
    return {"basis": goal["basis"], "depth": goal["depth"], "channels": goal["channels"],
            "answered": len(answers), "missing": missing}


def check_personalization(data, workspace=None):
    """Return the private audit, never the original brief in the public HTML."""
    brief = {}
    if workspace and (workspace / "brief.json").is_file():
        brief = json.loads((workspace / "brief.json").read_text(encoding="utf-8"))
    needs = read_needs(brief)
    planning = data.get("planning") or {}
    checks = planning.get("need_checks", {})
    if not isinstance(checks, dict) or (workspace and checks.keys() != needs.keys()):
        raise ValueError("行程须逐项回应 brief.travel_needs，不得遗漏或增加需求")
    sources = {s.get("id"): s for s in data.get("sources") or [] if isinstance(s, dict)}
    routes = {r["id"]: r for k in ("transport_edges", "intercity_options")
              for r in planning.get(k) or [] if isinstance(r, dict) and r.get("id")}
    events = {}
    no_driving = excludes_driving(brief)
    for day in data["days"]:
        seq = day.get("events") or []
        for i, event in enumerate(seq):
            if no_driving and event.get("type") == "transport":
                mode = routes.get(event.get("route_id"), {}).get("mode") or event.get("mode") or ""
                if self_drive_mode(mode):
                    raise ValueError("不自驾的要求与交通段冲突")
            if "choice" in event:
                check_choice(event["choice"], event, seq[i+1] if i+1 < len(seq) else None, sources)
            if event.get("id"):
                events[event["id"]] = day.get("date"), event
    goals = {}
    if workspace and (workspace / "manifest.json").is_file():
        manifest = json.loads((workspace / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("research_priorities_version") == 1:
            plan = plan_research(brief, manifest["planning_profile"], manifest["xhs_research_mode"])
            goals = plan["goals"]
            check_channel(data, workspace, plan)
    report = []
    for key, record in checks.items():
        if not isinstance(record, dict) or not text(record.get("reason")):
            raise ValueError(f"需求 {key} 缺少决策依据")
        ids, status = record.get("event_ids"), record.get("status")
        if not isinstance(ids, list) or not ids or any(not text(k) or k not in events for k in ids):
            raise ValueError(f"需求 {key} 缺少实际活动或路段")
        verify_sources(record.get("source_ids"), sources)
        if (status not in ("planned", "pending", "conflict") or
                (status == "planned" and "unknown" in record) or
                (status != "planned" and not text(record.get("unknown")))):
            raise ValueError(f"需求 {key} 需区分已排、待核与冲突，写明未解决原因")
        need = needs.get(key, {})
        if need.get("kind") == "constraint" and status == "conflict":
            raise ValueError(f"硬限制 {key} 与日程冲突，须调整排程")
        if need.get("rule") == "rest":
            covered = set()
            for eid in ids:
                date, event = events[eid]
                if event.get("type") == "rest" and (
                    min(clock(event.get("end_time")), clock(need["end"])) -
                    max(clock(event.get("time")), clock(need["start"])) >= need["minutes"]
                ):
                    covered.add(date)
            missing = set(need["dates"]) - covered
            if missing and (status == "planned" or need["kind"] == "constraint"):
                raise ValueError(f"需求 {key} 未留出连续休息时间：{'、'.join(sorted(missing))}")
        result = {"id": key, "kind": need.get("kind"), **record}
        if key in goals:
            result["research"] = check_findings(goals[key], record, planning, events, sources)
        report.append(result)
    return report
