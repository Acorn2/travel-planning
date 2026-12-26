"""Synthetic, non-driving trip for guide and schedule regressions."""
from copy import deepcopy
import unittest

from test_multi_source_research import audit, render, web_only_plan
from lib.destination_guide import guide_links
from lib.render_validation import validate_schedule


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.data = web_only_plan()
        self.planning = self.data["planning"]
        self.item = dict(id="lake", name="湖滨与断桥", summary="沿湖慢走 <散步>",
                         fit="想少坐车的人", tradeoff="步行多，雨天缩短",
                         source_ids=["s-restaurant-platform"], attraction_id="a1")
        self.other = dict(id="boat", name="湖上游船", summary="从船上看两岸",
                          fit="想少走路的人", tradeoff="需要预留候船时间",
                          source_ids=["s-restaurant-community"])
        self.chapter = dict(city="杭州", headline="步行还是坐船？", intro="从湖边开始。",
                            items=[self.item, self.other])
        self.planning["destination_guide"] = dict(version=1, cities=[self.chapter])

    def test_round_trip_and_standalone_option_do_not_change_plan(self):
        before = deepcopy(self.data)
        page = render.build(self.data)
        self.assertEqual(self.data, before)
        self.assertEqual(audit.audit(self.data)["blocking"], [])
        self.assertIn('href="#event-2"', page)
        self.assertIn('href="#guide-lake"', page)
        self.assertIn('for="itinerary-view-detail">前往每日行程 · 第 1 天 09:00', page)
        self.assertIn('沿湖慢走 &lt;散步&gt;', page)
        other = page.split('id="guide-boat"')[1].split('</article>')[0]
        self.assertIn("本次未安排", other)
        self.assertNotIn("guide-jump", other)
        self.assertNotIn('href="#guide-boat"', page)
        del self.planning["destination_guide"]
        self.assertNotIn('<section class="destination-guide">', render.build(self.data))

    def test_repeated_visits_reorder_then_remove_without_name_matching(self):
        first, second = self.data["days"]
        visit = first["events"][1]
        second["events"].insert(0, deepcopy(visit))
        self.assertEqual(guide_links(self.data)[0]["lake"], [(1, 2, "09:00"), (2, 5, "09:00")])
        first["events"].remove(visit)
        self.assertEqual(guide_links(self.data)[0]["lake"], [(2, 4, "09:00")])
        second["events"][0]["attraction_id"] = "a2"
        self.assertEqual(guide_links(self.data), ({}, {}))

    def test_branch_switch_and_embedded_meal(self):
        self.other.update(restaurant_id="restaurant-lingyin-a", name="灵隐杭帮面馆 A")
        self.assertEqual(guide_links(self.data)[0]["boat"], [(1, 4, "12:10")])
        self.planning["meal_options"][0]["selected_candidate_id"] = "restaurant-lingyin-b"
        self.assertNotIn("boat", guide_links(self.data)[0])
        self.other.update(restaurant_id="restaurant-longjing-tea", name="龙井村茶歇点")
        self.assertIn("boat", guide_links(self.data)[0])
        self.other["name"] = "另一分店"
        with self.assertRaisesRegex(ValueError, "分店"):
            guide_links(self.data)

    def test_reject_invalid_records_including_unscheduled(self):
        for fields in (dict(id="lake"), dict(source_ids=[]), dict(source_ids=["missing"]),
                       dict(fit=" "), dict(attraction_id="missing"), dict(scheduled=True),
                       dict(attraction_id="a1"), dict(restaurant_id="missing", attraction_id="a2")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.chapter["items"][1] = {**self.other, **fields}
                guide_links(self.data)
        self.chapter["items"][1] = self.other
        self.chapter["city"] = "其他城市"
        with self.assertRaisesRegex(ValueError, "城市"):
            guide_links(self.data)
        self.chapter["city"] = "杭州"
        self.planning["destination_guide"]["version"] = 99
        with self.assertRaisesRegex(ValueError, "version"):
            guide_links(self.data)

    def test_unread_source_on_alternative_fails_audit(self):
        source = next(s for s in self.data["sources"] if s["id"] == self.other["source_ids"][0])
        source["accessed"] = "snippet"
        self.assertIn("原页面", "".join(audit.audit(self.data)["blocking"]))

    def test_reject_other_entity_sources_and_cross_city_links(self):
        self.item["source_ids"] = self.other["source_ids"]
        with self.assertRaisesRegex(ValueError, "研究依据"):
            guide_links(self.data)
        self.item["source_ids"] = ["s-restaurant-platform"]
        self.data["route_proposals"][0]["cities"].append("另一站")
        self.data["days"][0]["city"] = "另一站"
        with self.assertRaisesRegex(ValueError, "事件城市"):
            guide_links(self.data)

    def test_readiness_legacy_text_and_blank(self):
        task = self.planning["readiness"][0]
        task.update(name="旧版检查名称", disclaimer=task.pop("summary"))
        page = render.build(self.data)
        self.assertIn("<h3>旧版检查名称</h3>", page)
        self.assertIn("<p>" + task["disclaimer"] + "</p>", page)
        task.update(summary="  ", disclaimer=" ")
        with self.assertRaisesRegex(ValueError, "可读"):
            render.build(self.data)


class CalendarTests(unittest.TestCase):
    def test_explicit_days_include_free_day(self):
        days = [dict(date=f"2026-03-0{i}", events=[]) for i in range(1, 6)]
        data = dict(trip=dict(date_range="2026-03-01 至 2026-03-05"), days=days)
        validate_schedule(data)
        days.pop(2)
        with self.assertRaisesRegex(ValueError, "完整覆盖"):
            validate_schedule(data)
        data["trip"]["date_range"] = "2026-03-01"
        with self.assertRaisesRegex(ValueError, "完整覆盖"):
            validate_schedule(data)
        data["days"] = days[:1]
        validate_schedule(data)

    def test_block_short_leg_and_handle_explicit_overnight_and_time_zones(self):
        data = web_only_plan()
        route = data["planning"]["transport_edges"][0]
        event = data["days"][0]["events"][0]
        route["door_to_door_minutes"] = 1500
        event.update(time="07:30", end_time="12:45")
        self.assertIn("315 分钟", "".join(audit.audit(data)["blocking"]))
        event.update(time="23:00", end_time="01:00", end_date="2026-10-18")
        data["days"][0]["events"] = [event]
        route["door_to_door_minutes"] = 120
        validate_schedule(data)
        self.assertNotIn("早于", "".join(audit.audit(data)["blocking"]))
        route["door_to_door_minutes"] = 121
        with self.assertRaisesRegex(ValueError, "120 分钟"):
            validate_schedule(data)
        del event["end_date"]
        with self.assertRaisesRegex(ValueError, "早于"):
            validate_schedule(data)
        event.update(departure_timezone="Asia/Tokyo", arrival_timezone="America/Los_Angeles")
        validate_schedule(data)
        self.assertIn("跨时区", "".join(audit.audit(data)["warnings"]))


class CityGuideTests(unittest.TestCase):
    def setUp(self):
        self.data = web_only_plan()
        self.planning = self.data["planning"]
        self.item = dict(kind="highlight", id="lake", name="湖边短走", summary="沿湖看桥",
                         fit="适合清早出门", tradeoff="雨大改室内", attraction_id="a1",
                         source_ids=["s-restaurant-platform"], reminder="记得带伞")
        self.chapter = dict(city="杭州", headline="一湖两岸", intro="沿湖选一段",
                            source_ids=self.item["source_ids"], items=[self.item], route_note="少换一次车")
        self.guide = dict(version=2, cities=[self.chapter])
        self.planning["destination_guide"] = self.guide

    def entry(self, kind, key, name, **extra):
        return dict(kind=kind, id=key, name=name, summary="示例", fit="适合步行",
                    tradeoff="先核时间", source_ids=["s-restaurant-platform", "s-restaurant-community"], **extra)

    def test_sparse_chapter_no_phantom_choice_photo_or_empty_section(self):
        before = deepcopy(self.data)
        page = render.build(self.data)
        self.assertEqual(self.data, before)
        self.assertIn('id="guide-lake"', page)
        self.assertIn('href="#event-2"', page)
        self.assertIn('href="#guide-lake"', page)
        self.assertIn("少换一次车", page)
        self.assertEqual(page.count("记得带伞"), 2)
        for text in ('class="atlas-photo"', 'id="chapter-0-flavor"', '本次未安排', '杭州攻略目录'):
            self.assertNotIn(text, page)
        self.chapter["question"] = "该选哪个？"
        with self.assertRaisesRegex(ValueError, "两种"):
            render.build(self.data)

    def test_shared_food_one_entry_separate_branches(self):
        a, b = self.planning["restaurants"][:2]
        food = self.entry("flavor", "dumpling", "小笼")
        self.chapter["items"].append(food)
        for r in [a, b]:
            self.chapter["items"].append(self.entry("restaurant", r["id"], r["name"],
                                                     restaurant_id=r["id"], flavor_ids=["dumpling"]))
        page = render.build(self.data)
        self.assertEqual(page.count('id="guide-dumpling"'), 1)
        self.assertEqual(page.count('href="#guide-dumpling"'), 2)
        self.assertIn('href="#guide-restaurant-lingyin-a"', page)
        self.assertNotIn('href="#guide-restaurant-lingyin-b"', page)
        food["name"] = "片儿川"
        with self.assertRaisesRegex(ValueError, "分店菜单"):
            guide_links(self.data)
        food["name"] = "小笼"
        self.chapter["items"].append(dict(food, id="again"))
        with self.assertRaisesRegex(ValueError, "同名风味"):
            guide_links(self.data)

    def test_area_window_requires_its_own_evidence_and_never_selects_a_shop(self):
        area = self.entry("dining", "lunch", "午餐街区", meal_id="m1")
        self.chapter["items"].append(area)
        with self.assertRaisesRegex(ValueError, "关联对象"):
            guide_links(self.data)
        meal = self.planning["meal_options"][0]
        meal.update(mode="area", area_dining={"source_ids": ["s-restaurant-map"]})
        meal.pop("selected_candidate_id")
        with self.assertRaisesRegex(ValueError, "区域"):
            guide_links(self.data)
        area["source_ids"] = ["s-restaurant-map"]
        self.assertEqual(guide_links(self.data)[0]["lunch"], [(1, 4, "12:10")])
        area["restaurant_id"] = "restaurant-lingyin-a"
        with self.assertRaisesRegex(ValueError, "条目类型"):
            guide_links(self.data)

    def test_two_cities_with_identical_names_do_not_share_visits(self):
        self.data["route_proposals"][0]["cities"].append("另一城")
        first, second = self.data["days"]
        first["city"], second["city"] = "杭州", "另一城"
        item = dict(self.item, id="other-lake", attraction_id="a2")
        self.guide["cities"].append(dict(self.chapter, city="另一城", items=[item]))
        forward, _ = guide_links(self.data)
        self.assertEqual(forward["lake"], [(1, 2, "09:00")])
        self.assertEqual(forward["other-lake"], [(2, 5, "09:30")])
        del second["city"]
        with self.assertRaisesRegex(ValueError, "注明"):
            guide_links(self.data)

    def test_event_link_and_rejected_unread_or_ambiguous_records(self):
        event = dict(id="evening", type="note", time="17:00", title="桥边散步")
        self.data["days"][1]["events"].append(event)
        item = self.entry("experience", "walk", "散步", event_id="evening")
        self.chapter["items"].append(item)
        self.assertEqual(guide_links(self.data)[0]["walk"], [(2, 8, "17:00")])
        for bad in [dict(kind="unknown"), dict(detail=" "), dict(event_id="e-d1-r1"),
                    dict(source_ids=[]), dict(scheduled=True)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.chapter["items"][1] = {**item, **bad}
                guide_links(self.data)
        self.chapter["items"].pop()
        self.chapter["source_ids"] = ["no-such-source"]
        with self.assertRaisesRegex(ValueError, "未登记"):
            render.build(self.data)

    def test_readiness_and_booking_share_deadline_order(self):
        self.planning["booking_tasks"][0].update(title="较晚办理", deadline="2026-10-15")
        self.planning["readiness"][0].update(name="提前检查", deadline="2026-10-12")
        page = render.render_preparation(self.planning)
        self.assertLess(page.index("提前检查"), page.index("较晚办理"))
