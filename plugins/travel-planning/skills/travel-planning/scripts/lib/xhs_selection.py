"""Order search cards by the decisions they can help research."""
from __future__ import annotations

import re
from collections import defaultdict
from .travel_needs import excludes_driving

PARKING = re.compile(r"停车|车位|停哪|停哪里")
CHARGING = re.compile(r"充电|补能|快充|慢充|空闲枪")
ACCESS = re.compile(r"换乘|接驳|安检|通行证|预约|入口|入园|码头|渡船|末班")
FACILITY = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}(?:停车场|充电站|服务区|换乘中心|游客中心|码头)")
GENERIC_FACILITY = re.compile(r"(?:附近|哪里|哪里有|找|哪里找|有没有|怎么找|推荐|求|有|各)(?:停车场|充电站)$")
VEHICLE_REVIEW = re.compile(r"试驾|提车|家充|反向虚标|底盘|车型|充电快")
MODEL_CODE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,4}\d{1,3}(?![A-Za-z0-9])")
HIGHWAY = re.compile(r"高速|(?<![a-z0-9])[gs]\d{2,4}(?![0-9])", re.I)
MEAL = re.compile(r"过早|早餐|夜宵|包子|米线|面馆|餐厅|小吃街|菜市场|牛肉面|[鱼虾蟹]|萝卜饺子|凉虾|砂锅|炒饭|炒菜")
FOOD_ROUNDUP = re.compile(r"小吃|老字号|美食攻略|合集|炫饭的一周|多家")
AIR_TRAVEL = re.compile(r"飞机|航空|航班|接机|送机")
MONTHLY_PARKING = re.compile(r"停车月卡|地库月卡|车位出租|车位月租|包月停车|元[ /／]*月|月卡")
LODGING = re.compile(r"住宿|住哪|民宿|酒店|宾馆")
CITY_LODGING = re.compile(r"(?:城区|市区)(?:为|作住宿|作基地|连住|住宿|的酒店)")
RESTAURANT_ENDING = r"虾殿|鱼庄|面馆|米线馆|饺子馆|菜馆|酒楼|饭庄|餐厅|大排档|小厨|包子店|火锅店"
MERCHANT = re.compile(rf"([\u4e00-\u9fffA-Za-z0-9]{{2,12}}(?:{RESTAURANT_ENDING}))(?:[（(]([^）)\n]{{1,16}})[）)])?")
# Require a bounded name. Standalone categories and vague captions are not merchant identities.
MERCHANT_PREFIX = re.compile(r".*(?:打卡|推荐|去吃|直奔|导航[到搜]?|就[吃去]|就是|这家|那家|首选|在|去|吃)")
GENERIC_MERCHANTS = {"本地", "宜昌", "这个", "一家", "老字号", "网红", "街边", "宝藏", "附近", "这家", "那家", "老牌"}
ROUTE_PARTS = re.compile(r"[－—–→、，,；;/｜|+＋\s]|或|以及|和|与")
ROUTE_TAIL = re.compile(r"(?:一日游|半日游|半日|短线|轻游|轻线|慢游|休闲|小逛|片区|观景|出发|返程|返回|游玩|参观)$")
AIRPORT = re.compile(r"机场|航站楼|乘机|赶飞机")


def gap_title_strength(title, gap):
    if gap["kind"] == "driving_access":
        if gap["place"] not in title:
            return 0
        if re.search(r"通行证|办证|检查站|换乘中心", title):
            return 4
        return 2 if ACCESS.search(title) else 0
    if "服务区" not in title:
        return 0
    origin, destination = re.escape(gap["origin"]), re.escape(gap["destination_city"])
    separator = r"\s*(?:到|至|去|往|[-—→])\s*"
    forward = re.search(origin + separator + destination, title)
    reverse = re.search(destination + separator + origin, title)
    if reverse and not forward and "双向" not in title:
        return 0
    if service_area := gap.get("service_area"):
        if service_area not in title:
            return 0
        heading = gap["heading"] + "方向"
        if "方向" in title and heading not in title and not forward and "双向" not in title:
            return 0
        if CHARGING.search(title):
            return 5 if heading in title or forward else 3
        return 1 if title.strip() == service_area else 0
    if not CHARGING.search(title):
        return 0
    road_parts = gap["road"].casefold().split()
    title = title.casefold()
    named_road = any(part in title for part in road_parts)
    if re.search(r"(?<![a-z0-9])g\d{2,4}", title) and not named_road:
        return 0
    return 3 if forward else 2 if named_road and (gap["origin"] in title or gap["destination_city"] in title) else 0


def gap_priorities(groups, sampled):
    """Favor an unrepresented question once, including when a note hits multiple queries."""
    covered = set()
    for note in sorted(sampled):
        matches = [(scores[note], group) for group, scores in groups.items()
                   if note in scores and group not in covered]
        if matches:
            covered.add(max(matches, key=lambda match: match[0])[1])
    priorities = {}
    for group, scores in groups.items():
        if group not in covered:
            for note, score in scores.items():
                priorities[note] = max(priorities.get(note, 0), score)
    return priorities


def route_context(route, brief, destination):
    order = route.get("order", [])
    route_text = " ".join(str(s) for s in order) if isinstance(order, list) else str(order)
    transport = " ".join(str(data.get("transport") or "") for data in (route, brief))
    anchors = set()
    for part in ROUTE_PARTS.split(re.sub(r"[（(][^）)]*[）)]", "", route_text)):
        name = ROUTE_TAIL.sub("", part)
        name = re.sub(r"^(?:先去|前往|游览|参观|游玩|抵达|返回|到)", "", name)
        if name not in {destination, destination + "城区", destination + "市区", "城区", "市区", "住宿",
                        "城区美食", "酒店", brief.get("origin")} and 3 <= len(name) <= 16:
            anchors.add(name)
    constraints = " ".join(str(brief.get(key) or "") for key in ("preferences", "constraints"))
    if excludes_driving(brief):
        constraints += " 不自驾"
    return tuple(sorted(anchors, key=lambda value: (-len(value), value))), " ".join((transport, route_text, constraints)), destination


def merchant_names(text):
    """Only group named merchants. Keep explicitly named branches distinct."""
    merchants = set()
    # Endings or boundaries keep generic prose from being interpreted as the name of a second merchant.
    content = re.sub(r"#[^#\r\n]+#", " ", text or "")
    for value, branch in MERCHANT.findall(content):
        name = MERCHANT_PREFIX.sub("", value)
        prefix = re.sub(rf"(?:{RESTAURANT_ENDING})$", "", name)
        if (not 2 <= len(prefix) <= 8 or prefix in GENERIC_MERCHANTS
                or any(term in prefix for term in ("好吃的", "必吃的", "推荐的", "景区", "附近", "到处"))):
            continue
        if re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,12}(?:店|分店)", branch):
            merchants.add(f"{name}（{branch}）")
        else:
            merchants.add(name)
    return sorted(merchants)


def same_merchant(left, right):
    left_name, _, left_branch = left.partition("（")
    right_name, _, right_branch = right.partition("（")
    return left_name == right_name and (not left_branch or not right_branch or left_branch == right_branch)


def assess(title, scope, anchors, transport, destination):
    hits = tuple(anchor for anchor in anchors if anchor in title)
    foot = excludes_driving({"transport": transport})
    airport_outside_route = (not foot and "自驾" in transport and AIRPORT.search(title)
                             and not (AIRPORT.search(transport) or AIR_TRAVEL.search(transport)) and not hits)
    if scope == "eat":
        if hits:
            return bool(airport_outside_route), 3, ("route_meal", hits[0])
        if merchant_names(title) or MEAL.search(title):
            kind = "breakfast" if re.search(r"过早|早餐|包子|米线|面馆|牛肉面", title) else "specific_meal"
            return bool(airport_outside_route), 2, (kind, "")
        if FOOD_ROUNDUP.search(title):
            return bool(airport_outside_route), 2, ("local_food", "")
        return bool(airport_outside_route), 1 if title else 0, ("general_meal", "")
    if airport_outside_route:
        return True, 0, ("airport", "")
    if foot and (PARKING.search(title) or CHARGING.search(title)):
        if not re.search(r"公交|地铁|步行|接驳|换乘|落客|轮椅|无障碍", title):
            return True, 0, ("vehicle", "")
        return False, 3 if hits else 1, ("route", hits[0] if hits else "")
    kind = next((name for name, pattern in (("charging", CHARGING), ("parking", PARKING), ("access", ACCESS))
                 if pattern.search(title)), "")
    facility = FACILITY.search(title)
    concrete = facility and not GENERIC_FACILITY.search(facility.group())
    if MONTHLY_PARKING.search(title) and not MONTHLY_PARKING.search(transport) and not (hits and concrete):
        return True, 0, ("monthly_parking", "")
    if LODGING.search(title) and CITY_LODGING.search(transport) and not (kind or concrete):
        return True, 0, ("lodging", "")
    if kind and (hits or concrete):
        return False, 4, (kind, hits[0] if hits else facility.group())
    if hits and not foot and "自驾" in title:
        return False, 4, ("access", hits[0])
    if hits:
        return False, 3, ("route", hits[0])
    highway_facility = "服务区" in title and HIGHWAY.search(title)
    vehicle_review = VEHICLE_REVIEW.search(title) or (
        not highway_facility and MODEL_CODE.search(title) and (CHARGING.search(title) or re.search(r"电耗|续航|掉电", title)))
    if vehicle_review:
        return True, 0, ("vehicle", "")
    if kind:
        if kind == "charging" and destination not in title:
            return False, 1, (kind, "")
        return False, 2, (kind, "")
    return False, 1 if title else 0, ("general", "")


def group_merchants(metadata, captures):
    grouped = defaultdict(set)
    for note, observation in captures.items():
        title = metadata.get(note, {}).get("title") or ""
        observed = observation.get("selection_merchants") or []
        for name in set(merchant_names("；".join(observed))).union(merchant_names(title)):
            grouped[name].add(note)
    return {name: sorted(notes) for name, notes in sorted(grouped.items())}


def prioritize(base_order, metadata, captures, scope, context):
    anchors, transport, destination = context
    sampled_merchants = group_merchants(metadata, captures)
    covered = defaultdict(int)
    covered_kinds = defaultdict(int)
    covered_anchors = defaultdict(int)
    for note in captures:
        title = metadata.get(note, {}).get("title") or ""
        _, _, focus = assess(title, scope, anchors, transport, destination)
        covered[focus] += 1
        covered_kinds[focus[0]] += 1
        for anchor in anchors:
            covered_anchors[anchor] += anchor in title

    flags, ranks = {}, []
    for index, note in enumerate(base_order):
        title = metadata.get(note, {}).get("title") or ""
        off_route, relevance, focus = assess(title, scope, anchors, transport, destination)
        names = merchant_names(title)
        matches = [[known for known in sampled_merchants if same_merchant(name, known)] for name in names]
        if off_route:
            flags[note] = {"reason": "off_route"}
        elif matches and all(matches):
            flags[note] = {"reason": "same_merchant",
                           "related_note_ids": sorted({n for group in matches for name in group
                                                       for n in sampled_merchants[name]})}
        anchor = focus[1]
        revisit = 2 if anchor in covered_anchors and covered_anchors[anchor] else min(1, covered[focus])
        ranks.append(((note in flags, -relevance + revisit, covered_kinds[focus[0]],
                       covered[focus], index), note))

    return [note for _, note in sorted(ranks)], flags
