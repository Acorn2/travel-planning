"""Synthetic non-driving and multi-generation plans, no network or destination rules."""
from argparse import Namespace
import json
from pathlib import Path
import tempfile
import unittest

from test_multi_source_research import web_only_plan, render, workspace
from lib.travel_needs import check_personalization, plan_research, read_needs
from lib.render_sections import day_focus_items, day_highlights
from lib.xhs_batch import plan
from lib.xhs_selection import assess, route_context


class TravelNeedsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.brief = {"travelers": "带孩子和老人", "constraints": ["不自驾", "要午休"],
                      "travel_needs": [dict(id="rest", kind="constraint", text="午饭后休息",
                                            rule="rest", start="12:30", end="15:00", minutes=60,
                                            dates=["2026-10-17"])]}
        self.write("brief", self.brief)
        self.data = web_only_plan()
        self.record = dict(reason="回酒店午休", status="planned", event_ids=["nap"],
                           source_ids=["s-restaurant-platform"])
        self.data["planning"]["need_checks"] = {"rest": self.record}
        self.rest = dict(type="rest", id="nap", time="13:30", end_time="14:45", title="休息")
        self.data["days"][0]["events"].append(self.rest)

    def write(self, key, value):
        (self.root / (key + ".json")).write_text(json.dumps(value))

    def test_no_driving_preview_excludes_parking_even_with_old_route_gaps(self):
        self.write("manifest", {"workspace_version": 1, "xhs_detail_sampling_version": 1})
        route = {"id": "rail", "cities": ["杭州"], "transport": "高铁",
                 "xhs_route_gaps": [{"destination": "杭州", "kind": "driving_access", "place": "湖滨步道"}]}
        self.write("selected-route", route)
        rows, _ = plan(Namespace(destination="杭州", scene=None, query_file=None), self.root)
        queries = [r["keyword"] for r in rows]
        self.assertIn("杭州带爸妈", queries)
        self.assertIn("杭州亲子游", queries)
        self.assertNotRegex(" ".join(queries), "自驾|停车|充电")
        anchors, context, city = route_context(route, self.brief, "杭州")
        self.assertTrue(assess("杭州公园停车场", "play", anchors, context, city)[0])
        self.assertTrue(assess("杭州公园停车场入口", "play", anchors, context, city)[0])
        self.assertFalse(assess("从停车场到公园的无障碍接驳", "play", anchors, context, city)[0])
        with self.assertRaisesRegex(workspace.WorkspaceError, "不自驾"):
            workspace.select_route(Namespace(workspace=str(self.root), route_file=str(self.root/"selected-route.json")))
        route.pop("xhs_route_gaps")
        route["transport"] = "高铁到站后换乘地铁，不自驾"
        self.write("selected-route", route)
        result = workspace.select_route(Namespace(workspace=str(self.root), route_file=str(self.root/"selected-route.json")))
        self.assertEqual(result["status"], "selected")
        self.data["planning"]["transport_edges"][0]["mode"] = "纯电自驾"
        with self.assertRaisesRegex(ValueError, "不自驾"):
            check_personalization(self.data, self.root)

    def test_optional_activities_survive_day_summaries(self):
        day = {"events": [{"type": "note", "title": "费用说明"},
                          {"type": "note", "title": "公园听鸟",
                           "choice": {"priority": "optional", "why": "先确认能坐下"}}]}
        self.assertEqual(day_focus_items(day, {}, {})[0], ["可省略 · 公园听鸟"])
        self.assertEqual(day_highlights(day, {}, {}, {}), ["可省略 · 公园听鸟"])

    def test_only_explicit_continuous_rest_counts(self):
        checks = check_personalization(self.data, self.root)
        self.assertEqual(checks[0]["kind"], "constraint")
        for start, end, kind in (("13:00", "13:59", "rest"), ("14:15", "15:30", "rest"),
                                  ("13:30", "14:45", "meal")):
            self.rest.update(time=start, end_time=end, type=kind)
            with self.subTest(start=start), self.assertRaisesRegex(ValueError, "连续休息"):
                check_personalization(self.data, self.root)
        self.rest.update(time="13:30", end_time="14:30", type="rest")
        self.brief["travel_needs"][0]["dates"].append("2026-10-18")
        self.write("brief", self.brief)
        with self.assertRaisesRegex(ValueError, "2026-10-18"):
            check_personalization(self.data, self.root)

    def test_no_missing_or_falsely_resolved_requirements(self):
        self.record["unknown"] = "入住房间未确认"
        with self.assertRaisesRegex(ValueError, "待核"):
            check_personalization(self.data, self.root)
        self.record.update(status="pending")
        self.assertIn("入住房间未确认", render.render_preparation(self.data["planning"]))
        self.record.update(status="conflict")
        with self.assertRaisesRegex(ValueError, "硬限制"):
            check_personalization(self.data, self.root)
        self.record.update(status="pending", event_ids=["missing"])
        with self.assertRaisesRegex(ValueError, "实际活动"):
            check_personalization(self.data, self.root)
        self.data["planning"]["need_checks"].clear()
        with self.assertRaisesRegex(ValueError, "逐项"):
            check_personalization(self.data, self.root)
        self.brief["travel_needs"] *= 2
        with self.assertRaisesRegex(ValueError, "唯一"):
            read_needs(self.brief)

    def test_alternative_must_rejoin_on_time_and_keep_evidence(self):
        event, next_event = self.data["days"][0]["events"][1:3]
        alt = dict(status="ready", when="闭馆", plan="改看桥", minutes=120, booking="免约",
                   entry="东口", exit="南口", cost_change="不加钱", rejoin_id=next_event["id"],
                   source_ids=["s-restaurant-platform"])
        event["choice"] = dict(priority="optional", why="午休优先", fallback=alt)
        page = render.build(self.data)
        self.assertIn("可省略", page)
        self.assertIn("可替换", page)
        for change in [dict(minutes=121), dict(booking=""), dict(rejoin_id="nap"),
                       dict(source_ids=["bad"]), dict(unknown="接驳未核")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                event["choice"]["fallback"] = {**alt, **change}
                render.build(self.data)
        event["choice"]["fallback"] = dict(status="idea", when="下雨", plan="另找展馆", unknown="入口待查")
        self.assertIn("备选待核", render.build(self.data))


class ResearchPriorityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.brief = {"destination": "湖区", "travel_needs": [
            dict(id="view", kind="preference", text="喜欢摄影", research={
                "basis": "experience", "questions": ["日出", "傍晚"]})]}
        self.manifest = dict(research_priorities_version=1, planning_profile="standard",
                             xhs_research_mode="optional")
        self.src = dict(id="web", kind="travel_guide", title="沿岸游记", publisher="摄影社",
                        acquisition="web_search", accessed="full", checked_at="2026-12-10",
                        url="https://example.org/read")
        self.check = dict(event_ids=["pier", "hill"], status="planned", source_ids=["web"], reason="按光线分两次",
                          findings={q: dict(event_id=e, conclusion="保留"+e, source_ids=["web"], alternative="舍弃远处")
                                    for q, e in zip(["日出", "傍晚"], ["pier", "hill"])})
        self.contract = dict(capabilities={"xiaohongshu": "not_requested"},
                             queries=[dict(status="success", source_ids=["web"])],
                             decisions=[dict(target_id=e, evidence=[dict(aspect="experience", source_ids=["web"])])
                                        for e in self.check["event_ids"]])
        self.data = dict(days=[dict(date="2026-12-13", events=[
            dict(id=e, type="note", experience=True) for e in self.check["event_ids"]])],
            sources=[self.src], planning=dict(need_checks={"view": self.check}, research_contract=self.contract))

    def audit(self):
        for name, value in [("brief", self.brief), ("manifest", self.manifest)]:
            (self.root / (name + ".json")).write_text(json.dumps(value))
        return check_personalization(self.data, self.root)[0]["research"]

    def test_skipping_experience_or_fabricating_unavailability_is_blocked(self):
        with self.assertRaisesRegex(ValueError, "未请求"):
            self.audit()
        self.contract.update(capabilities={"xiaohongshu": "unavailable"},
                             xiaohongshu_fallback_reason="登录失败，采用公开游记")
        with self.assertRaisesRegex(ValueError, "失败记录"):
            self.audit()
        folder = self.root / "state/execution/spans"
        folder.mkdir(parents=True)
        probe = dict(category="query", operation="check-login-status", mode="fresh", started_at="2026-12-10", status="failed")
        (folder / "one.json").write_text(json.dumps(probe))
        self.assertEqual(self.audit()["answered"], 2)
        probe.update(started_at="2026-12-11", status="success")
        (folder / "two.json").write_text(json.dumps(probe))
        with self.assertRaisesRegex(ValueError, "搜索记录"):
            self.audit()

    def test_explicit_exclusion_still_requires_distinct_decisions(self):
        self.brief["community_exclusion"] = "用户要求只看公开网页"
        self.assertEqual(self.audit()["channels"], ["web_search"])
        self.check["findings"]["傍晚"]["event_id"] = "pier"
        with self.assertRaisesRegex(ValueError, "不同重点"):
            self.audit()
        self.check["findings"].pop("傍晚")
        with self.assertRaisesRegex(ValueError, "缺少结论"):
            self.audit()
        self.check.update(status="pending", unknown="日落机位受限")
        self.assertEqual(self.audit()["missing"], ["傍晚"])

    def test_route_and_official_require_relevant_sources(self):
        spec = self.brief["travel_needs"][0]["research"]
        for basis, kind in [("route", "map"), ("official", "official")]:
            spec["basis"] = basis
            with self.assertRaisesRegex(ValueError, "权威或路线"):
                self.audit()
            self.src["kind"] = kind
            self.assertEqual(self.audit()["answered"], 2)
        spec["basis"] = "schedule"
        self.assertEqual(self.audit()["channels"], ["itinerary"])

    def test_basic_entity_is_insufficient_for_requested_depth(self):
        self.brief["community_exclusion"] = "只看公开网页"
        self.data["days"][0]["events"][0].update(route_id="boat", type="transport")
        self.data["planning"]["transport_edges"] = [dict(id="boat", research_depth="basic", source_ids=["web"])]
        with self.assertRaisesRegex(ValueError, "普通研究"):
            self.audit()

    def test_short_trip_and_profiles(self):
        spec = self.brief["travel_needs"][0]["research"]
        spec["questions"] = ["日出"]
        self.assertFalse(plan_research(self.brief, "fast", "optional")["try_xhs"])
        with self.assertRaisesRegex(ValueError, "single_reason"):
            plan_research(self.brief, "standard", "optional")
        spec["single_reason"] = "转车只留清晨两小时"
        self.assertTrue(plan_research(self.brief, "standard", "optional")["try_xhs"])
        self.brief["community_exclusion"] = "只用官网"
        with self.assertRaises(ValueError):
            plan_research(self.brief, "deep", "required")
