"""Travel entry points with isolated account state and synthetic MCP responses."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_research_sources import research_sources as s
from test_xhs_comments import upstream_response

contract = s.xhs_search_contract


def response(*notes, confirmed=True):
    return {"filter_confirmation": "confirmed" if confirmed else "unconfirmed", "feeds": [
        {"id": key, "xsecToken": "private-access-value", "noteCard": {"displayTitle": "攻略 " + key,
         "type": "normal", "user": {"nickname": key}, "interactInfo": {
             "commentCount": str(count), "likedCount": "10", "collectedCount": "2"}}} for key, count in notes]}


class BatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "private"
        self.home.mkdir()
        for name, data in {"manifest": {"workspace_version": 1, "xhs_detail_sampling_version": 1,
                "xhs_sample_profile": "standard", "xhs_comment_research_version": 3},
                "brief": {"destination": "宜昌", "preferences": ["纯电自驾", "带宠物"]},
                "selected-route": {"id": "route", "cities": ["宜昌"]}}.items():
            s.execution_log.write_json(self.root / (name + ".json"), data)
        for mock in [patch.object(s.xhs_client, "XHS_DATA_ROOT", self.home),
                     patch.dict(s.os.environ, {"XHS_TOKEN_CACHE": str(self.home / "tokens.json")}),
                     patch.object(s.time, "sleep")]:
            mock.start()
            self.addCleanup(mock.stop)

    def cli(self, command, *flags, code=0):
        args = ["research_sources.py", command, "--workspace", str(self.root), *flags]
        if command not in {"xhs-login-status", "xhs-detail", "xhs-review", "xhs-save-review", "xhs-state"}:
            args.extend(["--destination", "宜昌"])
        with patch.object(sys, "argv", args), patch.object(s, "output") as out:
            actual = s.main()
            data = out.call_args.args[0]
            self.assertEqual(actual, code, data)
            self.assertNotIn("private-access-value", json.dumps(data))
            return data

    def test_preview_and_invalid_late_query_do_not_call_service(self):
        with patch.object(s, "xhs_mcp_call") as call:
            preview = self.cli("xhs-batch", "--preview")
            self.assertEqual(preview["planned_count"], 6)
            self.assertEqual(preview["deferred_scenes"], ["pet"])
            self.assertIn("宜昌自驾停车", [q["keyword"] for q in preview["queries"]])
            file = self.root / "queries.json"
            file.write_text(json.dumps([{"keyword": "宜昌旅游推荐", "topic": "play"},
                                        {"keyword": "宜昌某餐厅", "topic": "eat"}]))
            self.cli("xhs-batch", "--query-file", str(file), code=2)
            self.cli("xhs-search", "--topic", "eat", "--search-stage", "scene",
                     "--keyword", "宜昌自驾停车", code=2)
            call.assert_not_called()

    def test_partial_resume_merges_provenance_and_offline_rank(self):
        file = self.root / "queries.json"
        file.write_text(json.dumps([
            {"keyword": "宜昌旅游推荐", "topic": "play", "sort_by": ["relevance", "latest", "latest"]},
            {"keyword": "宜昌自驾停车", "topic": "play", "sort_by": "latest"}]))
        opts = ["--query-file", str(file), "--filter-mode", "strict"]
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=[
            response(("one", 50)), response(), s.AdapterError("runtime_unavailable", "unavailable"),
            response(("one", 50), ("two", 4))]) as service:
            first = self.cli("xhs-batch", *opts, code=2)
            self.assertEqual((first["completed_count"], first["pending_count"]), (2, 1))
            self.cli("xhs-batch", *opts, "--resume", "--publish-time", "week", code=2)
            final = self.cli("xhs-batch", *opts, "--resume")
            self.assertEqual(final["resumed_count"], 2)
            self.assertEqual(final["candidate_count"], 2)
            self.assertEqual(len(final["candidates"][0]["matches"]), 2)
            self.assertEqual(self.cli("xhs-batch", *opts, "--resume")["resumed_count"], 3)
            ranked = self.cli("xhs-rank", "--rank", "discussion", "--min-comments", "10")
            self.assertEqual([r["note_id"] for r in ranked["candidates"]], ["one"])
            self.assertEqual(service.call_count, 4)
        records = contract.records(self.root)
        self.assertEqual(len(records), 4)
        self.assertNotIn("private-access-value", json.dumps(records))
        self.assertEqual((self.home / "tokens.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(records[-1]["scene"], "driving")
        data = {"workflow": {"phase": "final"}, "planning": {"xhs_search_design_version": 1, "xhs_search_records": records}}
        self.assertEqual(contract.audit_searches(data)[0], [])
        records[-1]["keyword"] = "宜昌特定景区"
        self.assertTrue(contract.audit_searches(data)[0])

    def test_route_gaps_use_shared_budget_and_do_not_promote_generic_charging(self):
        route = {"id": "route", "cities": ["宜昌"], "xhs_route_gaps": [
            {"destination": "宜昌", "kind": "driving_access", "place": "三峡大坝"},
            {"destination": "宜昌", "kind": "highway_charging", "road": "G50",
             "origin": "武汉", "destination_city": "宜昌"},
            {"destination": "宜昌", "kind": "highway_charging", "road": "G50",
             "origin": "宜昌", "destination_city": "武汉"},
        ]}
        path = self.root / "selected-route.json"
        s.execution_log.write_json(path, route)
        preview = self.cli("xhs-batch", "--preview")
        gaps = preview["queries"][-4:]
        self.assertEqual(preview["planned_count"], 10)
        self.assertTrue(all(q["route_gap"]["route_id"] == "route" for q in gaps))
        self.assertNotEqual(gaps[2]["keyword"], gaps[3]["keyword"])
        details = []

        def cards(*notes):
            payload = response(*[(key, 100 - i) for i, (key, _) in enumerate(notes)])
            for feed, (_, title) in zip(payload["feeds"], notes):
                feed["noteCard"]["displayTitle"] = title
            return payload

        targeted = {
            gaps[0]["keyword"]: cards(("dam", "三峡大坝自驾通行证和游客换乘中心")),
            gaps[1]["keyword"]: cards(("dam", "三峡大坝自驾通行证和游客换乘中心")),
            gaps[2]["keyword"]: cards(("city", "宜昌充电排队"), ("out", "武汉到宜昌 G50 服务区快充")),
            gaps[3]["keyword"]: cards(("out", "武汉到宜昌 G50 服务区快充"), ("back", "宜昌到武汉 G50 服务区快充")),
        }

        def service(tool, arguments, **kwargs):
            if tool == "search_feeds":
                keyword = arguments["keyword"]
                if keyword in targeted:
                    return targeted[keyword]
                if keyword == "宜昌美食推荐":
                    return response(*[(f"meal{i}", i) for i in range(4)])
                return cards(("park", "南湖公园停车场自驾"))
            self.assertEqual(tool, "get_feed_detail")
            note = arguments["feed_id"]
            details.append(note)
            return {"note": {"noteId": note, "desc": "示例", "interactInfo": {"commentCount": 0}},
                    "comments": {"list": [], "hasMore": False}}

        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=service) as live:
            result = self.cli("xhs-batch")
            self.assertEqual(result["completed_count"], 10)
            self.assertEqual(self.cli("xhs-batch", "--resume")["resumed_count"], 10)
            for index in range(2):
                self.assertEqual(self.cli("xhs-sample")["processed_this_run"], 4)
                packets = self.cli("xhs-review", "--all-pending")["packets"]
                decisions = [{**{k: pkt[k] for k in ("note_id", "capture_id", "checked_at")},
                              "review_status": "reviewed", "reason": "固定测试内容", "insight_decisions": []}
                             for pkt in packets]
                decision_path = self.root / f"gap-review-{index}.json"
                s.execution_log.write_json(decision_path, decisions)
                self.cli("xhs-save-review", "--input", str(decision_path))
            final = self.cli("xhs-sample")
            self.assertEqual(live.call_count, 18)

        self.assertEqual(final["sampled_by_scope"], {"eat": 4, "play": 4})
        self.assertEqual(len(details), 8)
        self.assertEqual(set(details[1::2]), {"dam", "out", "back", "park"})
        records = contract.records(self.root)
        data = {"workflow": {"phase": "final"},
                "planning": {"xhs_search_design_version": 1, "xhs_search_records": records}}
        self.assertEqual(contract.audit_searches(data)[0], [])
        route.pop("xhs_route_gaps")
        s.execution_log.write_json(path, route)
        self.assertEqual(len(contract.active_searches(self.root, records)), 6)
        records[-1]["keyword"] = "另一条高速"
        self.assertTrue(contract.audit_searches(data)[0])

    def test_named_service_area_extends_a_completed_batch_without_replaying_it(self):
        gap = {"destination": "宜昌", "kind": "highway_charging", "road": "G50",
               "origin": "武汉", "destination_city": "宜昌"}
        route = {"id": "route", "cities": ["宜昌"], "xhs_route_gaps": [gap]}
        path = self.root / "selected-route.json"
        s.execution_log.write_json(path, route)
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call",
                return_value=response(("note", 3))) as live:
            initial = self.cli("xhs-batch")
            gap.update(service_area="潜江服务区", heading="重庆")
            s.execution_log.write_json(path, route)
            extended = self.cli("xhs-batch", "--resume")
        self.assertEqual(initial["completed_count"], 7)
        self.assertEqual(extended["resumed_count"], 7)
        self.assertEqual(extended["completed_count"], 8)
        self.assertEqual(live.call_count, 8)
        self.assertEqual(live.call_args.args[1]["keyword"], "潜江服务区 重庆方向 充电")

    def test_filter_mismatch_is_not_saved_as_confirmed_or_cached(self):
        bad = response(("video", 1))
        bad["feeds"][0]["noteCard"]["type"] = "video"
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", return_value=bad) as service:
            for _ in range(2):
                payload = self.cli("xhs-discover", "--topic", "eat")
                self.assertEqual(payload["filter_quality"], "unconfirmed")
                self.assertIsNone(payload["filter_evidence"]["applied_filters"])
                self.assertEqual(payload["query"]["filters"]["note_type"], "all")
            self.assertEqual(service.call_count, 2)

    def test_strict_neither_downgrades_nor_caches_tokens(self):
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=[
                s.AdapterError("filter_unavailable", "筛选控件"), response(("one", 4), confirmed=False)]) as call:
            for failure in ("filter_unavailable", "filter_unconfirmed"):
                data = self.cli("xhs-discover", "--topic", "play", "--filter-mode", "strict", code=2)
                self.assertEqual(data["failure_kind"], failure)
            self.assertEqual(call.call_count, 2)
        self.assertFalse((self.home / "tokens.json").exists())
        self.assertTrue(all(not r["candidate_note_ids"] for r in contract.records(self.root)))

    def test_failed_protocol_probe_does_not_clear_pause_or_send_login(self):
        pause = self.home / "state/research-pause.json"
        s.execution_log.write_json(pause, {"status": "risk_control"})
        with patch.object(s.xhs_client.MCPClient, "probe", side_effect=s.xhs_client.XhsError("contract_mismatch")), \
             patch.object(s.xhs_client.MCPClient, "call") as call:
            self.assertEqual(self.cli("xhs-login-status", "--resume-account", code=2)["failure_kind"], "contract_mismatch")
            call.assert_not_called()
            self.assertEqual(s.execution_log.read_json(pause)["status"], "risk_control")

    def test_endpoint_limits_and_network_timeouts_stop_without_account_pause(self):
        for status in ("mcp_rate_limited", "request_timeout", "mcp_access_denied"):
            with self.subTest(status=status), patch.object(s.xhs_client.MCPClient, "call", side_effect=[
                    {"text": "已登录"}, s.xhs_client.XhsError(status)]) as call:
                result = self.cli("xhs-batch", "--refresh", code=2)
                self.assertEqual(result["failure_kind"], status)
                self.assertEqual(call.call_count, 2)
                self.assertFalse((self.home / "state/research-pause.json").exists())

    def test_cached_token_cannot_follow_account_directory_change(self):
        with patch.object(s.xhs_client.MCPClient, "call", side_effect=[
                {"text": "已登录"}, response(("first", 2))]) as call:
            self.cli("xhs-discover", "--topic", "eat")
            with patch.object(s.xhs_client, "XHS_DATA_ROOT", self.home / "another-account"):
                self.cli("xhs-detail", "--note-id", "first", code=2)
            self.assertEqual(call.call_count, 2)

    def test_account_pause_survives_commands_until_explicit_success(self):
        with patch.object(s.xhs_client.MCPClient, "probe"), patch.object(s.xhs_client.MCPClient, "call", side_effect=[
            {"text": "已登录"}, s.xhs_client.XhsError("risk_control", "captcha_visible"),
            {"text": "未知"}, {"text": "已登录"}, response(("one", 1))]) as call:
            data = self.cli("xhs-batch", code=2)
            self.assertEqual(data["next_action"], "inspect_restriction")
            self.assertEqual(data["recovery"]["signal"], "captcha_visible")
            self.assertEqual(self.cli("xhs-state")["local_pause"]["signal"], "captcha_visible")
            self.cli("xhs-batch", "--resume", code=2)
            self.assertEqual(call.call_count, 2)
            self.cli("xhs-login-status", "--refresh", code=2)
            self.assertEqual(call.call_count, 2)
            self.cli("xhs-login-status", "--resume-account", code=2)
            self.assertTrue((self.home / "state/research-pause.json").exists())
            resumed = self.cli("xhs-login-status", "--resume-account")
            self.assertEqual(resumed["search_availability"], "unconfirmed")
            self.assertFalse((self.home / "state/research-pause.json").exists())
            # Recent successful resume reuses the 5-minute login TTL instead of re-checking login immediately.
            self.cli("xhs-discover", "--topic", "play")
            self.assertEqual(call.call_count, 5)

    def test_scene_sampling_retains_latest_order_and_all_comments(self):
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=[
                response(("eat", 8)), response(("play", 7)), response(("new", 0), ("old", 800))]):
            self.cli("xhs-discover", "--topic", "eat")
            self.cli("xhs-discover", "--topic", "play")
            self.cli("xhs-search", "--topic", "play", "--keyword", "宜昌自驾停车", "--sort-by", "latest",
                     "--search-stage", "scene")
        progress = contract.sampling_progress(self.root)
        self.assertEqual(progress["remaining_candidate_ids_by_scope"]["play"], ["play", "new", "old"])
        raw = upstream_response()
        raw["data"]["note"]["noteId"] = "new"
        rows = raw["data"]["comments"]["list"]
        rows.append(deepcopy(rows[0]))
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", return_value=raw) as call:
            result = self.cli("xhs-sample", "--note-ids", "new", "--batch-size", "1")
            self.assertEqual(result["group_coverage"]["driving"]["details"], 1)
            self.assertEqual(result["sampled_total"], 1)
            packet = self.cli("xhs-review", "--note-id", "new")
            self.assertEqual(packet["collection"]["duplicate_top_level"], 1)
            self.assertEqual(packet["collection"]["returned_replies"], 2)
            self.assertIn("请问东门", json.dumps(packet, ensure_ascii=False))
            self.cli("xhs-sample")
            self.assertEqual(call.call_count, 1)

    def test_standard_profile_samples_four_play_groups_and_resumes_after_review(self):
        details = []

        def service(tool, arguments, **kwargs):
            if tool == "search_feeds":
                prefix = {"宜昌美食推荐": "eat", "宜昌旅游推荐": "play", "宜昌刚回来": "recent",
                          "宜昌旅游避坑": "pitfalls", "宜昌自驾停车": "driving"}[arguments["keyword"]]
                return response(*[(prefix + str(i), 40 - i) for i in range(5)])
            self.assertEqual(tool, "get_feed_detail")
            note = arguments["feed_id"]
            details.append(note)
            return {"note": {"noteId": note, "desc": "示例", "interactInfo": {"commentCount": 0}},
                    "comments": {"list": [], "hasMore": False}}

        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=service):
            self.cli("xhs-batch", "--scene", "driving")
            for batch in range(2):
                self.assertEqual(self.cli("xhs-sample")["status"], "awaiting_review")
                packets = self.cli("xhs-review", "--all-pending")["packets"]
                self.assertEqual(len(packets), 4)
                decisions = []
                for packet in packets:
                    self.assertEqual(packet["collection"]["status"], "empty")
                    decisions.append({**{k: packet[k] for k in ("note_id", "capture_id", "checked_at")},
                        "review_status": "reviewed", "reason": "测试正文无旅行信息，评论区为空", "insight_decisions": []})
                file = self.root / f"decisions-{batch}.json"
                file.write_text(json.dumps(decisions))
                self.cli("xhs-save-review", "--input", str(file))
            final = self.cli("xhs-sample")
        self.assertEqual(final["status"], "complete")
        self.assertEqual(final["sampled_by_scope"], {"eat": 4, "play": 4})
        self.assertEqual(len(details), len(set(details)))
        self.assertEqual({k: v["details"] for k, v in final["group_coverage"].items()},
                         {"eat": 4, "play": 1, "recent": 1, "pitfalls": 1, "driving": 1})

    def test_anchored_followup_is_eligible_and_filter_evidence_is_audited(self):
        sources = self.root / "sources"
        sources.mkdir()
        (sources / "main.jsonl").write_text(json.dumps({"id": "origin", "url": "https://example.org/food"}))
        with patch.object(s, "require_xhs_login"), patch.object(s, "xhs_mcp_call", side_effect=[
            response(("one", 90)), response(("two", 1))]):
            self.cli("xhs-discover", "--topic", "eat")
            self.cli("xhs-search", "--topic", "eat", "--search-stage", "detail", "--keyword", "示例餐厅营业",
                     "--target-source-id", "origin")
        records = contract.records(self.root)
        self.assertIn("two", contract.sampling_progress(self.root)["remaining_candidate_ids_by_scope"]["eat"])
        data = {"workflow": {"phase": "final"}, "planning": {
            "xhs_search_design_version": 1, "xhs_search_records": records}}
        self.assertEqual(contract.audit_searches(data)[0], [])
        records[0]["filter_evidence"]["submitted_filters"]["note_type"] = "all"
        self.assertTrue(contract.audit_searches(data)[0])

    def test_missing_mismatched_note_or_foreign_thread_fails_before_image_cache(self):
        with patch.object(s, "require_xhs_login"), patch.object(s, "read_xhs_mcp_token_cache",
                return_value={"notes": {"note1": {"xsec_token": "private-access-value"}}}), patch.object(s, "cache_images") as cache:
            for level in ("missing", "data", "note", "comment", "reply"):
                raw = upstream_response()
                data = raw["data"]
                comment = data["comments"]["list"][0]
                if level == "missing":
                    del data["note"]["noteId"]
                else:
                    {"data": data, "note": data["note"], "comment": comment,
                     "reply": comment["subComments"][0]}[level]["note_id"] = "another"
                with self.subTest(level=level), patch.object(s, "xhs_mcp_call", return_value=raw):
                    self.cli("xhs-detail", "--note-id", "note1", code=2)
            cache.assert_not_called()
        self.assertEqual(s.xhs_comment_contract.latest_captures(self.root), {})

    def test_search_and_detail_pacing_applies_to_live_calls_only(self):
        detail_reply = {"note": {"noteId": "n1", "desc": "正文", "interactInfo": {"commentCount": 0}},
                        "comments": {"list": [], "hasMore": False}}
        detail_reply_2 = {"note": {"noteId": "n2", "desc": "正文2", "interactInfo": {"commentCount": 0}},
                          "comments": {"list": [], "hasMore": False}}
        with patch.object(s.xhs_client.MCPClient, "call", side_effect=[
                {"text": "已登录"}, response(("n1", 5)), response(("n2", 5)), detail_reply, detail_reply_2]), \
             patch("time.monotonic", return_value=100.0), patch("time.sleep") as sleep:
            self.cli("xhs-discover", "--topic", "eat")
            self.cli("xhs-discover", "--topic", "play")
            # Reusing cached search must not sleep.
            self.cli("xhs-discover", "--topic", "play")
            self.cli("xhs-detail", "--note-id", "n1")
            self.cli("xhs-detail", "--note-id", "n2")
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [4.0, 3.0])
        self.assertEqual((self.home / "state/last-search.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.home / "state/last-detail.json").stat().st_mode & 0o777, 0o600)

    def test_optional_shared_account_home_honors_external_pause_without_clearing_it(self):
        shared = self.root / "shared-account"
        peer_pause = shared / "state/research-pause.json"
        peer_pause.parent.mkdir(mode=0o700, parents=True)
        s.xhs_client.write_json(peer_pause, {"status": "risk_control", "signal": "access_frequency",
                                             "operation": "search_feeds", "owner": "gift-compass"})
        with patch.dict(s.os.environ, {"TRAVEL_XHS_ACCOUNT_HOME": str(shared)}), \
             patch.object(s.xhs_client.MCPClient, "probe"), patch.object(s.xhs_client.MCPClient, "call") as call:
            state = self.cli("xhs-state")
            self.assertTrue(state["local_pause"]["shared_pause"])
            self.assertEqual(state["local_pause"]["signal"], "access_frequency")
            blocked = self.cli("xhs-batch", code=2)
            self.assertTrue(blocked["recovery"]["shared_pause"])
            resumed = self.cli("xhs-login-status", "--resume-account", code=2)
            self.assertTrue(resumed["recovery"]["shared_pause"])
            call.assert_not_called()
            self.assertTrue(peer_pause.exists())

    def test_managed_service_auth_is_private_endpoint_bound_and_not_forwarded(self):
        auth = self.home / "state/service-auth.json"
        auth.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = "a" * 64
        with patch.object(s.xhs_availability, "XHS_DATA_ROOT", self.home):
            with s.xhs_availability.session() as active:
                active.home = self.home
                s.xhs_client.write_json(auth, {"endpoint": s.XHS_DEFAULT_URL, "key": key})
                client = active.transport(15)
                with patch.object(client.opener, "open") as send:
                    auth.chmod(0o644)
                    with self.assertRaises(s.xhs_client.XhsError) as err:
                        client._exchange("notifications/initialized", notification=True)
                    self.assertEqual(err.exception.status, "mcp_auth_failed")
                    send.assert_not_called()
                    auth.chmod(0o600)
                    client._exchange("notifications/initialized", notification=True)
                    self.assertEqual(send.call_args.args[0].get_header("Authorization"), "Bearer " + key)
            with patch.dict(s.os.environ, {"XHS_MCP_URL": "http://127.0.0.1:19999/mcp"}), s.xhs_availability.session() as ext:
                ext.home = self.home
                ext_client = ext.transport(15)
                self.assertIsNone(ext_client.auth_file)
                with patch.object(ext_client.opener, "open") as send:
                    ext_client._exchange("notifications/initialized", notification=True)
                    self.assertIsNone(send.call_args.args[0].get_header("Authorization"))
