"""Portable synthetic trips exercise the fourth-stage contract, independent of sample data."""
from copy import deepcopy
import unittest

import audit_itinerary
import render_itinerary
from lib.travel_needs import check_personalization
from lib.trip_budget import budget, budget_summary
from lib.trip_execution import execution_review

SOURCE = dict(id="map", kind="map", acquisition="mcp", accessed="full", title="地图", publisher="地图",
              url="https://example.invalid/place", checked_at="2026-01-01T12:00:00+08:00")


def event(key, start, end, kind="note", **values):
    return dict(id=key, time=start, end_time=end, title=key, type=kind, **values)


def fee(name, unit, amount, role="baseline", **values):
    return dict(name=name, kind="other", unit_price=amount, unit=unit, pricing_role=role, **values)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(people=2, rooms=1, vehicles=1, limit=1)
        self.costs = [fee("房", "room_night", 300, nights=2, status="paid", cost_id="room", scope="trip"),
                      fee("车", "vehicle", 100), fee("票", "person", 50),
                      fee("体验", "person", 150, "optional"), fee("包车", "once", 800, "alternative"),
                      fee("放弃的演出", "once", 500, "unselected")]
        self.days = [dict(events=[event("a", "10:00", "11:00", cost_items=self.costs)])]

    def total(self):
        return budget(self.days, self.config)["currencies"]["CNY"]

    def test_acceptance_case_and_party_size(self):
        result = self.total()
        self.assertEqual(result["total"], [80000, 80000])
        self.assertEqual(result["paid"], 60000)
        self.assertEqual(result["remaining"], [20000, 20000])
        self.assertEqual(result["average"], [40000, 40000])
        self.assertEqual(result["daily"], {"trip": [60000, 60000], "1": [20000, 20000]})
        self.assertIn("超出预算 ¥799", budget_summary(budget(self.days, self.config)))
        self.config["people"] = 3
        self.assertEqual(self.total()["total"], [85000, 85000])
        self.assertEqual(self.costs[2]["subtotal"], "¥150")

    def test_unknown_range_multiple_currencies_and_covered_orders(self):
        self.costs.extend([fee("含早", "person", 25, covered_by="room"),
                           fee("餐", "person", ["20.10", "40.30"], times=2, paid=5),
                           fee("境外开支", "once", 4, currency="EUR")])
        groups = budget(self.days, self.config)["currencies"]
        self.assertEqual(groups["CNY"]["remaining"], [27540, 35620])
        self.assertEqual(groups["EUR"]["total"], [400, 400])
        self.assertNotIn("difference", groups["EUR"])
        self.costs.append(fee("接驳", "once", None))
        self.assertIsNone(self.total()["remaining"])
        self.assertIsNone(self.total()["average"])
        self.assertIn("已知小计", budget_summary(budget(self.days, self.config)))
        self.assertIn("接驳", self.total()["unknown"])

    def test_invalid_costs(self):
        for bad in (dict(unit_price=-1), dict(unit_price=[90, 20]), dict(unit_price="NaN"),
                    dict(covered_by="no-order"), dict(cost_id="room"), dict(paid=101), dict(times=0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                budget([dict(events=[dict(id="x", cost_items=self.costs + [{**fee("测试", "once", 90), **bad}])])],
                       self.config)

    def test_unpriced_leg_is_not_treated_as_free(self):
        self.days[0]["events"].append(event("taxi", "11:00", "11:30", "transport"))
        self.assertEqual(self.total()["unknown"], ["taxi"])
        self.assertIsNone(self.total()["remaining"])


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.first = event("train", "22:00", "07:00", "transport", route_id="r", end_date="2026-01-02")
        self.next = event("exhibit", "07:45", "09:30", arrive_by="07:30", transfer_minutes=30)
        self.route = dict(id="r", door_to_door_minutes=540, source_ids=["map"])
        self.config = dict(version=1, people=2)
        self.data = dict(trip=dict(title="冬季旅行"), sources=[SOURCE],
                         planning=dict(execution=self.config, transport_edges=[self.route]),
                         days=[dict(date="2026-01-01", events=[self.first]),
                               dict(date="2026-01-02", events=[self.next]),
                               dict(date="2026-01-03", events=[])])

    def test_overnight_free_day_and_timezone(self):
        days = execution_review(self.data)["days"]
        self.assertEqual(days[0]["transport"], 540)
        self.assertTrue(days[2]["free"])
        self.next["transfer_minutes"] = 31
        with self.assertRaisesRegex(ValueError, "转乘缓冲"):
            execution_review(self.data)
        self.next["transfer_minutes"] = 30
        self.route.update(departure_timezone="Asia/Tokyo", arrival_timezone="America/Vancouver")
        self.assertEqual(execution_review(self.data)["days"][0]["transport"], 26 * 60)
        self.route.pop("arrival_timezone")
        day = execution_review(self.data)["days"][0]
        self.assertEqual(day["transport"], 0)
        self.assertIn("跨时区", day["checks"][0])

    def test_walk_and_activity_cap(self):
        self.config.update(max_walk_meters=600)
        self.assertEqual(execution_review(self.data)["days"][1]["unknown_walk"], ["exhibit"])
        self.next.update(walk_meters=601, walk_source_ids=["map"])
        with self.assertRaisesRegex(ValueError, "步行距离"):
            execution_review(self.data)
        self.next.update(walk_meters=400)
        self.config.update(max_active_minutes=539)
        with self.assertRaisesRegex(ValueError, "连续活动"):
            execution_review(self.data)

    def test_direction_and_remaining_charge(self):
        self.first["electric"] = True
        self.route["distance_meters"] = 160000
        self.assertIn("待核", execution_review(self.data)["days"][0]["energy"][0])
        self.config["usable_range_km"] = 100
        with self.assertRaisesRegex(ValueError, "超过可用续航"):
            execution_review(self.data)
        stop = dict(at_meters=90000, route_id="reverse", name="服务区", minutes=30, reachable=True, source_ids=["map"])
        self.first["charging_stops"] = [stop]
        with self.assertRaisesRegex(ValueError, "通行方向"):
            execution_review(self.data)
        stop["route_id"] = "r"
        self.route["driving_duration_minutes"] = 511
        with self.assertRaisesRegex(ValueError, "补能停留"):
            execution_review(self.data)
        self.route["driving_duration_minutes"] = 510
        self.assertIn("30 公里", execution_review(self.data)["days"][0]["energy"][0])
        self.data["days"][2]["events"].append(event("back", "08:00", "17:00", "transport", route_id="r", electric=True))
        with self.assertRaisesRegex(ValueError, "超过可用续航"):
            execution_review(self.data)

    def test_action_must_be_in_time_and_relevant(self):
        self.data["planning"]["booking_tasks"] = [dict(id="b", event_id="exhibit")]
        with self.assertRaisesRegex(ValueError, "清单"):
            execution_review(self.data)
        action = dict(by="2026-01-02T07:31", owner="本人", carry="证件", failure="取消")
        self.config["actions"] = {"b": action}
        with self.assertRaisesRegex(ValueError, "晚于"):
            execution_review(self.data)
        action["by"] = "2026-01-01T19:00"
        execution_review(self.data)
        self.assertEqual(self.data["planning"]["booking_tasks"][0]["target_date"], "2026-01-02")
        task = self.data["planning"]["booking_tasks"][0]
        task["deadline"] = "2026-01-01T18:30"
        with self.assertRaisesRegex(ValueError, "期限"):
            execution_review(self.data)
        task.update(deadline="2026-01-02", target_session="07:15")
        with self.assertRaisesRegex(ValueError, "固定预约"):
            execution_review(self.data)

    def test_ready_alternative_must_meet_early_arrival_even_when_switching_late(self):
        alt = dict(status="ready", when="雨天", plan="坐车", entry="北", exit="南", booking="免约",
                   cost_change="不加价", minutes=25, switch_by="07:05", rejoin_id="exhibit", source_ids=["map"])
        self.data["days"][1]["events"].insert(0, event("walk", "07:00", "07:10",
                                                        choice=dict(priority="optional", why="散步", fallback=alt)))
        check_personalization(self.data)
        alt["switch_by"] = "07:06"
        with self.assertRaisesRegex(ValueError, "赶不上"):
            check_personalization(self.data)

    def test_render_and_audit_recalculate_instead_of_trusting_cover(self):
        data = dict(trip=dict(title="展览", budget="错误总价"), planning=dict(execution=self.config),
                    days=[dict(date="2026-01-01", events=[event("票", "09:00", "10:00",
                          cost_items=[fee("成人票", "person", 25)])])])
        before = deepcopy(data)
        page = render_itinerary.build(data)
        self.assertIn("预计 ¥50", page)
        self.assertNotIn("错误总价", page)
        self.assertEqual(data, before)
        self.assertEqual(audit_itinerary.audit(data)["execution"]["budget"]["currencies"]["CNY"]["total"], [5000]*2)
