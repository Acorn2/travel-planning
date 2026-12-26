"""Regression cases for route relevance and restaurant reuse during sampling."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_research_sources import research_sources as sources
from lib.xhs_selection import gap_title_strength, group_merchants, merchant_names, prioritize, route_context


class XhsSelectionTest(unittest.TestCase):
    def setUp(self):
        self.context = route_context(
            {"order": ["武汉—宜昌城区（15日）", "三峡大坝或博物馆半日", "三峡人家或西陵峡短线"],
             "transport": "自驾往返"},
            {"origin": "武汉", "transport": "纯电动车"},
            "宜昌",
        )

    def test_waypoints_and_named_facilities_outweigh_card_order(self):
        self.assertIn("三峡大坝", self.context[0])
        self.assertNotIn("宜昌城区", self.context[0])
        order, deferred = prioritize(
            ["airport", "vehicle", "model", "general", "entry", "parking", "charge"],
            {
                "airport": {"title": "宜昌三峡机场停车，直达航站楼"},
                "vehicle": {"title": "智己LS6充电快，自驾宜昌体验"},
                "model": {"title": "9.7万公里iX3，快充8次423元"},
                "general": {"title": "宜昌达人综合攻略"},
                "entry": {"title": "三峡大坝自驾，游客换乘中心怎么进"},
                "parking": {"title": "自驾来宜昌过早｜南湖公园停车场"},
                "charge": {"title": "武汉到宜昌，潜江服务区充电站"},
            },
            {},
            "play",
            self.context,
        )
        self.assertEqual(order[:3], ["entry", "parking", "charge"])
        self.assertEqual(set(deferred), {"airport", "vehicle", "model"})

    def test_short_stay_skips_monthly_parking_and_lodging_promotions(self):
        cards = {
            "monthly": {"title": "宜昌车主速看！160元/月地库停车+快慢充"},
            "hotel": {"title": "三峡大坝住宿挖到宝，自驾出行太省心"},
            "station": {"title": "三峡大坝游客换乘中心停车"},
        }
        context = route_context({"order": ["三峡大坝"], "transport": "自驾，城区为住宿基地"}, {}, "宜昌")
        order, deferred = prioritize(list(cards), cards, {}, "play", context)
        self.assertEqual(order[0], "station")
        self.assertEqual(set(deferred), {"monthly", "hotel"})

    def test_charging_gap_requires_a_route_or_a_named_service_area(self):
        gap = {"kind": "highway_charging", "road": "G50", "origin": "武汉", "destination_city": "宜昌"}
        self.assertEqual(gap_title_strength("高速服务区充电比油车还贵", gap), 0)
        self.assertEqual(gap_title_strength("G50 宜昌到武汉 服务区快充", gap), 0)
        self.assertGreater(gap_title_strength("G50 武汉到宜昌 服务区快充", gap), 0)
        named = {**gap, "service_area": "潜江服务区", "heading": "重庆"}
        self.assertGreater(gap_title_strength("潜江服务区", named), 0)
        self.assertGreater(gap_title_strength("潜江服务区重庆方向快充", named),
                           gap_title_strength("潜江服务区", named))
        self.assertEqual(gap_title_strength("潜江服务区上海方向快充", named), 0)

    def test_airport_parking_remains_eligible_when_route_uses_airport(self):
        context = route_context({"order": ["宜昌三峡机场接机"], "transport": "自驾接机"}, {}, "宜昌")
        _, deferred = prioritize(["airport"], {"airport": {"title": "三峡机场停车"}}, {}, "play", context)
        self.assertEqual(deferred, {})

    def test_group_same_merchant_without_collapsing_explicit_other_branch(self):
        acquired = {"seen": {"selection_merchants": ["华祥虾殿（华祥店）"]}}
        proposed = {
            "same": {"title": "来宜昌吃华祥虾殿（华祥店）"},
            "another": {"title": "华祥虾殿（学院街店）｜夜宵"},
            "several": {"title": "华祥虾殿（华祥店）与谭家小厨"},
            "unknown": {"title": "宜昌真正好吃的民间米其林"},
        }
        order, deferred = prioritize(list(proposed), proposed, acquired, "eat", self.context)
        self.assertEqual(deferred, {"same": {"reason": "same_merchant", "related_note_ids": ["seen"]}})
        self.assertEqual(order[-1], "same")
        self.assertEqual(merchant_names("建议去吃（华祥虾殿）"), ["华祥虾殿"])
        self.assertEqual(merchant_names("宜昌美食攻略；不用跑完景区再到处找餐厅"), [])
        self.assertEqual(merchant_names("建议去吃（华祥虾殿） #宜昌旅游攻略宜昌大排档#"), ["华祥虾殿"])
        self.assertEqual(group_merchants({"same": {"title": "华祥虾殿（华祥店）"}},
                                          {**acquired, "same": {}}),
                         {"华祥虾殿（华祥店）": ["same", "seen"]})

    def test_reuses_merchant_only_from_the_matching_observation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "state/execution/cache"
            body = {"note_id": "seen", "title": "来吃", "description": "推荐（华祥虾殿） #宜昌大排档#"}
            identity = sources.execution_log.fingerprint({"note": body, "image_reading": None})
            captures = {"seen": {"checked_at": "2026-12-26T12:00:00+08:00", "note_context_digest": identity}}
            stale_payload = {"checked_at": "2026-12-26T12:00:00+08:00", "note": {**body, "description": "谭家小厨"}}
            sources.execution_log.write_json(cache / "invalid-entry.json", [])
            sources.execution_log.write_json(cache / "no-match.json", {"payload": stale_payload})
            sources.xhs_search_contract.restore_merchant_hints(root, captures)
            self.assertNotIn("selection_merchants", captures["seen"])
            sources.execution_log.write_json(cache / "match.json", {"payload": {**stale_payload, "note": body}})
            sources.xhs_search_contract.restore_merchant_hints(root, captures)
            self.assertEqual(captures["seen"]["selection_merchants"], ["华祥虾殿"])

    def test_defers_repeated_waypoint_when_it_has_already_been_read(self):
        notes = {
            "seen": {"title": "三峡大坝游客换乘中心怎么去"},
            "repeat": {"title": "三峡大坝游客换乘中心停车"},
            "other": {"title": "三峡人家游客中心换乘"},
        }
        ordered, _ = prioritize(["repeat", "other"], notes, {"seen": {}}, "play", self.context)
        self.assertEqual(ordered, ["other", "repeat"])
