from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "travel-planning" / "scripts" / "assemble_itinerary.py"
SPEC = importlib.util.spec_from_file_location("assemble_itinerary", MODULE_PATH)
assert SPEC and SPEC.loader
assemble_itinerary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(assemble_itinerary)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class AssembleItineraryTest(unittest.TestCase):
    def assemble_file(self, *, plan_path=None, output_path=None):
        arguments = ["assemble_itinerary.py", "--workspace", str(self.workspace)]
        if plan_path is not None:
            arguments.extend(["--plan", str(plan_path)])
        if output_path is not None:
            arguments.extend(["--output", str(output_path)])
        with patch.object(sys, "argv", arguments), redirect_stdout(io.StringIO()):
            self.assertEqual(assemble_itinerary.main(), 0)
        return json.loads((output_path or self.workspace / "artifacts/itinerary.json").read_text())

    def test_custom_output_is_used_instead_of_stale_default_json(self) -> None:
        contract = assemble_itinerary.xhs_comment_contract
        write_json(self.workspace / "manifest.json", {"workspace_version": 1, "xhs_comment_research_version": 2})
        previous = self.assemble_file()
        self.plan["planning"] = {"xhs_comment_reviews": [{
            "note_id": "failed", "source_url": "https://www.xiaohongshu.com/explore/failed",
            "checked_at": "2026-10-26T10:00:00Z", "review_status": "unavailable", "reason": "评论加载失败"}]}
        write_json(self.plan_path, self.plan)
        output = self.workspace.parent / "exports/custom.json"
        result = self.assemble_file(output_path=output)
        self.assertEqual(contract.workspace_issues(result, self.workspace), [])
        self.assertNotEqual(contract.review_digest(previous), contract.review_digest(result))
        self.assertNotIn(str(output), json.dumps(result))
        page = self.workspace / "artifacts/custom.html"
        html = '<html><head><meta name="xhs-review-digest" content="' + contract.review_digest(result) + '"></head></html>'
        page.write_text(html)
        contract.validate_page_evidence(page, html)
        provenance = json.loads((self.workspace / "state/xhs-comment-input.json").read_text())
        self.assertEqual(provenance["output_path"], str(output.resolve()))
        output.rename(output.with_name("moved.json"))
        with self.assertRaisesRegex(ValueError, "实际装配输出已不可读取"):
            contract.validate_page_evidence(page, html)

    def test_failed_output_write_preserves_previous_assembly_binding(self) -> None:
        self.assemble_file()
        provenance = self.workspace / "state/xhs-comment-input.json"
        previous = provenance.read_bytes()
        custom_plan = self.workspace.parent / "custom-plan.json"
        write_json(custom_plan, self.plan)
        # An existing directory cannot be used as a JSON output file.
        with self.assertRaises(IsADirectoryError):
            self.assemble_file(plan_path=custom_plan, output_path=self.workspace / "artifacts")
        self.assertEqual(provenance.read_bytes(), previous)

    def test_comment_captures_are_assembled_without_private_excerpts(self) -> None:
        record = {"schema_version": "travel-xhs-comment-review/v1", "note_id": "n1",
            "source_url": "https://www.xiaohongshu.com/explore/n1", "checked_at": "2026-10-14T10:00:00Z",
            "collection": {"mode": "expanded"}, "analysis": {"input_count": 1, "top_level_count": 1,
                "reply_count": 0, "eligible_count": 1, "filtered_count": 0, "group_count": 1},
            "comment_insights": [{"insight_id": "c1", "claim": "私有评论摘录"}], "review_status": "pending"}
        write_json(self.workspace / "evidence/main/xhs-comments/capture.json", record)
        self.plan["planning"] = {"xhs_comment_reviews": [{"note_id": "n1", "checked_at": record["checked_at"],
            "review_status": "reviewed", "reason": "已读评论纠错", "insight_decisions": [{"insight_id": "c1",
                "decision": "rejected", "reason": "不是本次游览区域"}]}]}
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["planning"]["xhs_comment_research_version"], 1)
        self.assertEqual(result["planning"]["xhs_comment_reviews"][0]["analysis"]["input_count"], 1)
        self.assertEqual(result["planning"]["xhs_comment_reviews"][0]["review_status"], "reviewed")
        self.assertNotIn("私有评论摘录", json.dumps(result, ensure_ascii=False))

    def test_new_workspace_cannot_disable_comment_gate(self) -> None:
        write_json(self.workspace / "manifest.json", {"xhs_comment_research_version": 1})
        self.plan["planning"] = {"xhs_comment_research_version": 0}
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["planning"]["xhs_comment_research_version"], 1)

    def test_sampling_cities_are_assembled_from_confirmed_route_not_plan_subset(self) -> None:
        write_json(self.workspace / "manifest.json", {"workspace_version": 1, "xhs_detail_sampling_version": 1})
        write_json(self.workspace / "selected-route.json", {"id": "route-1", "cities": ["成都", "重庆"]})
        self.plan["route_proposals"] = [{"id": "route-1", "cities": ["成都"]}]
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["route_proposals"][0]["cities"], ["成都", "重庆"])
        self.assertEqual(json.loads(self.plan_path.read_text())["route_proposals"][0]["cities"], ["成都"])

    def test_sampling_includes_confirmed_route_when_plan_omits_proposals(self) -> None:
        write_json(self.workspace / "manifest.json", {"workspace_version": 1, "xhs_detail_sampling_version": 1})
        write_json(self.workspace / "selected-route.json", {"id": "route-1", "name": "双城", "cities": ["成都", "重庆"]})
        self.plan["route_proposals"] = []
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["route_proposals"], [{"id": "route-1", "name": "双城", "status": "confirmed", "cities": ["成都", "重庆"]}])

    def test_sampling_rejects_confirmed_route_without_city_metadata(self) -> None:
        write_json(self.workspace / "manifest.json", {"workspace_version": 1, "xhs_detail_sampling_version": 1})
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "cities"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)

    def test_assembly_copies_canonical_source_mode_and_keeps_sampling_version(self) -> None:
        write_json(self.workspace / "selected-route.json", {"id": "route-1", "cities": ["杭州"]})
        for mode in ("optional", "required"):
            write_json(self.workspace / "manifest.json", {
                "workspace_version": 1, "xhs_detail_sampling_version": 1, "xhs_research_mode": mode})
            self.plan["planning"] = {"xhs_research_mode": "required" if mode == "optional" else "optional"}
            write_json(self.plan_path, self.plan)
            result = assemble_itinerary.assemble(self.workspace, self.plan_path)
            self.assertEqual(result["planning"]["xhs_research_mode"], mode)
            self.assertEqual(result["planning"]["xhs_detail_sampling_version"], 1)

    def test_comment_freshness_uses_actual_custom_plan_and_tracks_changes(self) -> None:
        contract = assemble_itinerary.xhs_comment_contract
        failure = {"note_id": "failed", "source_url": "https://www.xiaohongshu.com/explore/failed",
                   "checked_at": "2026-10-26T10:00:00Z", "review_status": "unavailable", "reason": "自定义计划中的失败原因"}
        self.plan["planning"] = {"xhs_comment_reviews": [failure]}
        default = {**self.plan, "planning": {"xhs_comment_reviews": [{**failure, "reason": "无关默认计划旧原因"}]}}
        write_json(self.plan_path, default)
        # Explicit --plan also supports a file outside the workspace.
        custom_path = self.workspace.parent / "custom-plan.json"
        write_json(custom_path, self.plan)
        result = self.assemble_file(plan_path=custom_path)
        self.assertEqual(contract.workspace_issues(result, self.workspace), [])
        self.assertNotIn(str(custom_path), json.dumps(result))
        self.assertEqual(contract.review_packet(self.workspace)["unavailable_notes"][0]["reason"], failure["reason"])
        self.plan["planning"]["xhs_comment_reviews"][0]["reason"] = "实际输入计划已更新"
        write_json(custom_path, self.plan)
        self.assertTrue(contract.workspace_issues(result, self.workspace))
        updated = self.assemble_file(plan_path=custom_path)
        self.assertEqual(contract.workspace_issues(updated, self.workspace), [])
        self.assertTrue(contract.workspace_issues(result, self.workspace))

    def test_missing_recorded_plan_does_not_fall_back_to_default(self) -> None:
        contract = assemble_itinerary.xhs_comment_contract
        custom = self.workspace.parent / "custom-plan.json"
        write_json(custom, self.plan)
        result = self.assemble_file(plan_path=custom)
        custom.rename(self.workspace.parent / "moved-plan.json")
        self.assertTrue(any("实际装配计划已不可读取" in issue for issue in contract.workspace_issues(result, self.workspace)))
        with self.assertRaisesRegex(ValueError, "实际装配计划已不可读取"):
            contract.review_packet(self.workspace)

    def test_search_observations_are_assembled_and_new_gate_cannot_be_disabled(self) -> None:
        write_json(self.workspace / "manifest.json", {"xhs_search_design_version": 1})
        record = {"schema_version": "travel-xhs-search/v1", "id": "xhs-test", "checked_at": "2026-10-14T10:00:00Z",
            "keyword": "宜昌美食推荐", "destination": "宜昌", "scope": "eat", "stage": "discovery", "status": "success",
            "returned_count": 3, "selected_count": 2, "candidate_note_ids": ["n1", "n2", "n3"]}
        write_json(self.workspace / "evidence/main/xhs-searches/one.json", record)
        write_json(self.workspace / "evidence/attractions/xhs-searches/same.json", record)
        self.plan["planning"] = {"xhs_search_design_version": 0}
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["planning"]["xhs_search_design_version"], 1)
        self.assertEqual(len(result["planning"]["xhs_search_records"]), 1)
        self.assertEqual(result["planning"]["xhs_search_records"][0]["returned_count"], 3)

    def test_assembly_rejects_nested_event_prose(self) -> None:
        for field in ("details", "tips"):
            self.plan["days"][0]["events"][0][field] = [{"plan": "原始对象"}]
            write_json(self.plan_path, self.plan)
            with self.subTest(field=field):
                with self.assertRaisesRegex(assemble_itinerary.AssemblyError, field):
                    assemble_itinerary.assemble(self.workspace, self.plan_path)
            del self.plan["days"][0]["events"][0][field]

    def test_attraction_overrides_cannot_bypass_prose_validation(self) -> None:
        self.plan["days"][0]["events"][0]["overrides"] = {"details": [{"plan": "原始对象"}]}
        write_json(self.plan_path, self.plan)
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "details"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name) / "trip"
        for name in ("results", "sources", "snapshots", "state", "artifacts"):
            (self.workspace / name).mkdir(parents=True, exist_ok=True)
        write_json(self.workspace / "manifest.json", {"workspace_version": 1})
        write_json(self.workspace / "selected-route.json", {"id": "route-1", "status": "confirmed"})
        research = {"schema_version": "travel-research-state/v2", "trip_id": "trip", "tasks": []}
        write_json(self.workspace / "state" / "research.json", research)
        digest = hashlib.sha256((self.workspace / "state" / "research.json").read_bytes()).hexdigest()
        write_json(self.workspace / "results" / "attractions.json", {
            "task_id": "attractions",
            "source_snapshot_ids": [],
            "entities": {
                "attractions": [{
                    "id": "museum", "name": "城市博物馆",
                    "official": {
                        "physical_address": "测试路1号", "homepage_url": "https://example.com/museum",
                        "notice_url": "https://example.com/museum/notices",
                    },
                    "operations": {"opening_hours": "09:00-17:00", "last_entry": "16:00"},
                    "entrance": {"name": "南门", "location_query": "城市博物馆南门"},
                    "exit": {"name": "东门", "location_query": "城市博物馆东门"},
                    "checkpoint_blueprint": [
                        {"id": "cp-a", "name": "入口"},
                        {"id": "cp-b", "name": "主展厅"},
                    ],
                    "reservation": {"required": False, "target_date": "2026-10-03"},
                    "cost_items": [{
                        "name": "基础票", "kind": "base_ticket", "pricing_role": "baseline",
                        "unit_price_cny": 0, "subtotal_cny": 0, "quantity": 2, "status": "free",
                    }],
                }]
            },
        })
        self.plan = {
            "schema_version": "itinerary-plan/v1",
            "research_state_sha256": digest,
            "trip": {
                "title": "测试行程", "date_range": "2026-10-03", "travelers": "2位成人",
                "updated_at": "2026-09-21",
            },
            "workflow": {"phase": "confirmed_planning", "selected_route_id": "route-1"},
            "collections": {
                "attractions": {
                    "task": "attractions", "path": "entities.attractions", "ids": ["museum"]
                }
            },
            "attraction_events": {
                "museum": {
                    "event_id": "event-museum", "start": "09:00", "end": "11:00",
                    "weather_id": "weather-1", "title": "城市博物馆",
                    "checkpoint_overrides": {"cp-b": {"required": False, "instruction": "时间不足可跳过"}},
                }
            },
            "days": [{
                "date": "2026-10-03",
                "events": [{"type": "attraction", "attraction_id": "museum"}],
            }],
        }
        self.plan_path = self.workspace / "state" / "itinerary-plan.json"
        write_json(self.plan_path, self.plan)

    def test_unscheduled_attraction_config_does_not_create_booking_task(self):
        self.plan["days"][0]["events"] = []
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertTrue(result["planning"]["attractions"])
        self.assertEqual(result["planning"]["booking_tasks"], [])

    def test_normalization_preserves_invalid_checkpoint_order_for_audit(self):
        event = {"type": "attraction", "execution": {"checkpoints": [
            {"order": 5, "time": "9:00", "end_time": "09:20"}, {"time": "09:10", "end_time": "09:30"}]}}
        changes = []
        assemble_itinerary.normalize_event(event, 1, 1, changes)
        points = event["execution"]["checkpoints"]
        self.assertEqual(points[0]["order"], 5)
        points[1]["time"] = "09:20"
        assemble_itinerary.normalize_event(event, 1, 1, changes)
        self.assertEqual([point["order"] for point in points], [1, 2])
        evidence = {"topic": "交通", "insight": "可能施工", "support_count": 1, "contradiction_count": 1,
                    "community_confidence": "medium"}
        assemble_itinerary.normalize_community({"community_evidence": [evidence]}, changes)
        self.assertEqual(evidence["community_confidence"], "low")
        self.assertTrue(evidence["needs_official_recheck"])
        self.assertIn("$.planning.community_evidence[0].needs_official_recheck", [r["json_path"] for r in changes])

    def test_upsert_normalize_sync_and_audit(self):
        import research_workspace
        self.plan["attraction_events"]["museum"].pop("event_id")
        self.plan["attraction_events"]["museum"]["start"] = "9:00"
        self.plan["research_state_sha256"] = "old"
        write_json(self.plan_path, self.plan)
        patch_file = self.workspace / "patch.json"
        write_json(patch_file, {"id": "museum", "name": "新馆名"})
        args = research_workspace.build_parser().parse_args(["plan-upsert", "--workspace", str(self.workspace),
                                                             "--section", "attractions", "--input", str(patch_file)])
        research_workspace.plan_upsert(args)
        argv = ["assemble", "--workspace", str(self.workspace), "--sync-research-sha", "--audit"]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
            code = assemble_itinerary.main()
        report = json.loads(out.getvalue())
        self.assertEqual(code, 2 if report["blocking"] else 0)
        data = json.loads((self.workspace / "artifacts/itinerary.json").read_text())
        event = data["days"][0]["events"][0]
        self.assertEqual((event["time"], event["id"]), ("09:00", "d1-attraction-1"))
        self.assertEqual(data["planning"]["attractions"][0]["name"], "新馆名")
        self.assertEqual(data["planning"]["booking_tasks"][0]["event_id"], event["id"])
        self.assertTrue(report["normalizations"])
        state = self.workspace / "state/research.json"
        write_json(state, {"global_state": {"conflicts": [{"field": "address"}]}})
        original = self.plan_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "未裁决"):
            assemble_itinerary.assemble(self.workspace, self.plan_path, sync_sha=True)
        self.assertEqual(original, self.plan_path.read_bytes())

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_food_walk_fallback_contract_is_checked_before_assembly(self) -> None:
        point = {"name": "测试街入口", "physical_address": "测试路1号", "coordinates": "111.28,30.69", "map_url": "https://example.com/map"}
        walk = {"meal_type": "午餐", "entry": point, "exit": point,
                "food_items": [{"name": "面食", "source_ids": ["food"]}, {"name": "蒸点", "source_ids": ["food"]}],
                "budget_per_person": 60}
        event = {"id": "street-meal", "type": "food_walk", "food_walk": walk}
        self.plan["days"][0]["events"] = [event]
        for fallback in ("下雨时到室内吃简餐", {"name": "室内餐饮区", "physical_address": "测试路2号", "plan": "下雨时吃简餐"}):
            walk["fallback"] = fallback
            write_json(self.plan_path, self.plan)
            result = assemble_itinerary.assemble(self.workspace, self.plan_path)
            self.assertEqual(result["days"][0]["events"][0]["food_walk"]["fallback"], fallback)
        for fallback in (" ", ["室内简餐"], 60, {"name": "室内餐饮区"}):
            with self.subTest(fallback=fallback):
                walk["fallback"] = fallback
                write_json(self.plan_path, self.plan)
                with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "street-meal"):
                    assemble_itinerary.assemble(self.workspace, self.plan_path)

    def test_assembles_selected_research_and_declarative_schedule(self) -> None:
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["workflow"]["selected_route_id"], "route-1")
        self.assertEqual([item["id"] for item in result["planning"]["attractions"]], ["museum"])
        event = result["days"][0]["events"][0]
        self.assertEqual(event["id"], "event-museum")
        self.assertEqual(event["execution"]["entry"]["name"], "南门")
        self.assertFalse(event["execution"]["checkpoints"][1]["required"])
        self.assertEqual(event["execution"]["checkpoints"][1]["instruction"], "时间不足可跳过")
        self.assertNotIn("narration", event["execution"]["checkpoints"][0])
        self.assertNotIn("narration", event["execution"]["checkpoints"][1])
        self.assertEqual(result["planning"]["booking_tasks"][0]["event_id"], "event-museum")

    def test_area_fallback_cannot_bypass_validation_through_overrides(self) -> None:
        meal = {"id": "area-lunch", "mode": "area", "research_depth": "basic", "depth_reason": "普通午餐",
                "decision_factors": ["routine"], "name": "商场午餐", "meal_type": "lunch",
                "applicable_date": "2026-10-03", "time_window": "12:00–13:00", "checked_at": "2026-09-21",
                "area_dining": {"name": "商场餐饮区", "physical_address": "测试路1号", "food_options": ["热食简餐"],
                    "budget_per_person": 60, "why_here": "就近用餐", "availability_basis": "测试商场餐饮记录",
                    "route_note": "步行到商场", "source_ids": ["food"],
                    "action_links": [{"type": "map", "url": "https://example.com/map"}],
                    "fallback": {"name": "商场内另一家餐厅", "physical_address": "测试路1号", "plan": "原店等位过久时换店"}}}
        self.plan["collections"]["meal_options"] = {"file": "results/meals.json", "path": "meals"}
        write_json(self.workspace / "results" / "meals.json", {"meals": [meal]})
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(result["planning"]["meal_options"][0]["area_dining"]["fallback"], meal["area_dining"]["fallback"])
        self.plan["meal_configs"] = {"area-lunch": {"overrides": {"area_dining": {"fallback": {"plan": " "}}}}}
        write_json(self.plan_path, self.plan)
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "area-lunch"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.plan.pop("meal_configs")
        self.plan["planning"] = {"meal_options": [{**meal, "area_dining": {**meal["area_dining"], "fallback": []}}]}
        write_json(self.plan_path, self.plan)
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "area-lunch"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)

    def test_keeps_researched_checkpoint_narration(self) -> None:
        task = json.loads((self.workspace / "results" / "attractions.json").read_text(encoding="utf-8"))
        task["entities"]["attractions"][0]["checkpoint_blueprint"][0]["narration"] = "观察主展厅入口保留的建筑构件。"
        write_json(self.workspace / "results" / "attractions.json", task)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        checkpoint = result["days"][0]["events"][0]["execution"]["checkpoints"][0]
        self.assertEqual(checkpoint["narration"], "观察主展厅入口保留的建筑构件。")

    def test_uses_verified_wechat_guide_for_booking_actions(self) -> None:
        task = json.loads((self.workspace / "results" / "attractions.json").read_text(encoding="utf-8"))
        attraction = task["entities"]["attractions"][0]
        attraction["reservation"] = {
            "required": True,
            "target_date": "2026-10-03",
            "action": "在微信公众号内预约",
        }
        attraction["official"]["wechat"] = {
            "account_name": "城市博物馆",
            "menu_path": "参观服务 → 预约",
            "guide_url": "https://mp.weixin.qq.com/s/museum-guide",
            "checked_at": "2026-09-22",
        }
        write_json(self.workspace / "results" / "attractions.json", task)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        event = result["days"][0]["events"][0]
        booking = result["planning"]["booking_tasks"][0]
        self.assertEqual(event["action_links"][0]["url"], "https://mp.weixin.qq.com/s/museum-guide")
        self.assertEqual(booking["action_links"][0]["type"], "official_wechat")
        self.assertEqual(booking["action_links"][0]["label"], "打开公众号预约说明")

    def test_rejects_plan_after_research_state_changes(self) -> None:
        write_json(self.workspace / "state" / "research.json", {
            "schema_version": "travel-research-state/v2", "trip_id": "trip", "tasks": ["changed"]
        })
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "plan 已过期"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)

    def test_rejects_missing_selected_entity(self) -> None:
        self.plan["collections"]["attractions"]["ids"] = ["missing"]
        write_json(self.plan_path, self.plan)
        with self.assertRaisesRegex(assemble_itinerary.AssemblyError, "缺少选定实体"):
            assemble_itinerary.assemble(self.workspace, self.plan_path)

    def test_deep_merge_replaces_lists_and_merges_objects(self) -> None:
        result = assemble_itinerary.deep_merge(
            {"nested": {"keep": 1, "replace": 2}, "items": [1, 2]},
            {"nested": {"replace": 3}, "items": [4]},
        )
        self.assertEqual(result, {"nested": {"keep": 1, "replace": 3}, "items": [4]})

    def test_includes_merged_community_evidence_and_conflicts(self) -> None:
        research = json.loads((self.workspace / "state" / "research.json").read_text(encoding="utf-8"))
        research["global_state"] = {
            "community_evidence": [{
                "target_entity_id": "museum",
                "target_entity_type": "attraction",
                "provider": "xiaohongshu",
                "checked_at": "2026-09-25T10:00:00+08:00",
                "topic": "排队与拥挤",
                "insight": "周末上午入口排队约20分钟",
                "support_count": 3,
                "contradiction_count": 0,
                "community_confidence": "medium",
                "needs_official_recheck": True,
                "source_ids": ["xhs-museum"],
            }],
            "community_evidence_conflicts": [{
                "target_entity_id": "museum",
                "target_entity_type": "attraction",
                "topic": "排队与拥挤",
                "selected_value": {"community_confidence": "low"},
            }],
        }
        write_json(self.workspace / "state" / "research.json", research)
        self.plan["research_state_sha256"] = hashlib.sha256((self.workspace / "state" / "research.json").read_bytes()).hexdigest()
        self.plan["planning"] = {
            "community_evidence": [{
                "target_entity_id": "museum",
                "target_entity_type": "attraction",
                "provider": "xiaohongshu",
                "checked_at": "2026-09-25T10:00:00+08:00",
                "topic": "入口",
                "insight": "从南门进入更顺",
                "support_count": 2,
                "contradiction_count": 0,
                "community_confidence": "medium",
                "needs_official_recheck": False,
                "source_ids": ["xhs-museum"],
            }]
        }
        write_json(self.plan_path, self.plan)
        result = assemble_itinerary.assemble(self.workspace, self.plan_path)
        self.assertEqual(len(result["planning"]["community_evidence"]), 2)
        self.assertEqual(len(result["planning"]["community_evidence_conflicts"]), 1)


if __name__ == "__main__":
    unittest.main()
