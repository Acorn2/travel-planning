"""Compute prices from scheduled items only. All internal amounts are integer cents."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CATEGORIES = {"transport": "交通", "lodging": "住宿", "meal": "餐饮", "base_ticket": "门票与接驳",
              "required_transport": "门票与接驳", "package": "门票与接驳", "other": "其他"}
ROLES = {"baseline": "基础", "alternative": "备选", "optional": "可选", "unselected": "未选"}


def cents(value):
    try:
        amount = Decimal(str(value).strip().removeprefix("¥"))
        if amount.is_finite() and 0 <= amount < 10**18 and amount * 100 == int(amount * 100):
            return int(amount * 100)
    except (InvalidOperation, ValueError):
        pass
    raise ValueError("金额须为非负数，最多两位小数")


def count(value, field):
    if type(value) is not int or value < 1:
        raise ValueError(f"{field} 须为正整数")
    return value


def price(bounds, currency="CNY"):
    def number(value):
        return f"{value // 100:,}" + (f".{value % 100:02}" if value % 100 else "")
    lo, hi = bounds
    return ("¥" if currency == "CNY" else currency + " ") + number(lo) + ("–" + number(hi) if hi != lo else "")


def add(pair, other):
    return [a + b for a, b in zip(pair, other)]


def quantity(item, config):
    unit = item.get("unit")
    times = count(item.get("times", 1), "计费次数")
    if unit == "person":
        n, label = config["people"], "人"
    elif unit == "vehicle":
        n, label = count(config.get("vehicles"), "车辆数"), "辆"
    elif unit == "room_night":
        n = count(item.get("rooms", config.get("rooms")), "房间数")
        nights = count(item.get("nights"), "住宿晚数")
        return n * nights, f"{n} 间 × {nights} 晚"
    elif unit == "once":
        return times, f"{times} 次"
    else:
        raise ValueError("费用缺少明确的计价单位")
    return n * times, f"{n} {label}" + (f" × {times} 次" if times != 1 else "")


def unit_bounds(item):
    raw = item.get("unit_price")
    if raw in (None, "待官方核验", "待核", "未取得"):
        return None
    bounds = [cents(v) for v in raw] if isinstance(raw, list) else [cents(raw)] * 2
    if len(bounds) != 2 or bounds[1] < bounds[0]:
        raise ValueError("单价范围须为从低到高的两个金额")
    return bounds


def budget(days, config):
    """Refresh derived quantities and subtotals on the working copy of the itinerary."""
    people = count(config.get("people"), "出行人数")
    base = config.get("currency", "CNY")
    if not isinstance(base, str) or not re.fullmatch("[A-Z]{3}", base):
        raise ValueError("预算币种须使用三位大写代码")
    limit = None if config.get("limit") is None else cents(config["limit"])
    currencies, rows, charges, included = {}, [], {}, []
    for number, day in enumerate(days, 1):
        for event in day.get("events", []):
            items = event.get("cost_items") or []
            if not items and event.get("type") in ("meal", "lodging", "transport"):
                items = [dict(name=event.get("title") or event["id"], unit="once", kind=event["type"],
                              pricing_role="optional" if (event.get("choice") or {}).get("priority") == "optional" else "baseline")]
            for item in items:
                if not isinstance(item, dict) or not item.get("name"):
                    raise ValueError("费用须注明名称")
                role = item.get("pricing_role")
                if role not in ROLES:
                    raise ValueError("费用须说明是否计入基础预算")
                code = item.get("currency", base)
                if not isinstance(code, str) or not re.fullmatch("[A-Z]{3}", code):
                    raise ValueError("币种须使用三位大写代码")
                key = item.get("cost_id")
                if key:
                    if key in charges:
                        raise ValueError("费用 cost_id 重复")
                    charges[key] = item
                if item.get("covered_by"):
                    included.append((number, event["id"], item))
                    continue
                if role == "baseline" and (event.get("choice") or {}).get("priority") == "optional":
                    raise ValueError("可省略活动的消费应单列，不计入基础预算")
                n, label = quantity(item, config)
                unit = unit_bounds(item)
                subtotal = [v * n for v in unit] if unit else None
                paid = cents(item.get("paid", 0))
                if paid and (role != "baseline" or (subtotal and paid > subtotal[0])):
                    raise ValueError("已支付金额超出基础费用或属于未选方案")
                if item.get("status") == "paid" and "paid" not in item:
                    if not subtotal or subtotal[0] != subtotal[1] or role != "baseline":
                        raise ValueError("请提供实际已支付金额")
                    paid = subtotal[0]
                item.update(quantity=n, currency=code, subtotal=price(subtotal, code) if subtotal else "待核",
                            required=role == "baseline")
                category = CATEGORIES.get(item.get("kind"), "其他")
                row = dict(day=number, event=event["id"], name=item["name"], role=role,
                           currency=code, category=category, amount=subtotal, paid=paid,
                           scope="trip" if item.get("scope") == "trip" else "day",
                           formula=f"{price(unit, code)} × {label}" if unit else f"单价待核 × {label}",
                           basis=item.get("basis", ""), sources=item.get("source_ids", []))
                rows.append(row)
                if role != "baseline":
                    continue
                group = currencies.setdefault(code, dict(total=[0, 0], paid=0, unknown=[], categories={}, daily={}))
                group["paid"] += paid
                if not subtotal:
                    group["unknown"].append(row["name"])
                    continue
                group["total"] = add(group["total"], subtotal)
                for section, field in (("categories", category), ("daily", "trip" if row["scope"] == "trip" else str(number))):
                    sums = group[section]
                    sums[field] = add(sums.get(field, [0, 0]), subtotal)
    for number, eid, item in included:
        order = charges.get(item["covered_by"])
        if (not order or order.get("covered_by") or order.get("pricing_role") != "baseline"
                or item.get("paid") or item.get("status") == "paid" or item.get("pricing_role") != "baseline"):
            raise ValueError("重复付款或无有效订单覆盖这笔费用")
        item.update(quantity=1, subtotal="已含在" + order["name"], required=True)
        rows.append(dict(day=number, event=eid, name=item["name"], role="covered",
                         formula=item["subtotal"], amount=None))
    for code, group in currencies.items():
        total = group["total"]
        group["remaining"] = None if group["unknown"] else [v - group["paid"] for v in total]
        group["average"] = None if group["unknown"] else [int((Decimal(v) / people).quantize(1, rounding=ROUND_HALF_UP)) for v in total]
        if code == base and limit is not None:
            group["difference"] = [v - limit for v in total]
    return dict(people=people, currencies=currencies, rows=rows, base=base,
                limit=config.get("limit"), tradeoff=config.get("tradeoff", ""), note=config.get("note", ""))


def budget_summary(report):
    lines = []
    for code, group in report["currencies"].items():
        prefix = "已知小计 " if group["unknown"] else "预计 "
        line = prefix + price(group["total"], code)
        if not group["unknown"] and report["people"] > 1:
            line += "，人均 " + price(group["average"], code)
        if group["unknown"]:
            line += "，另有待核费用"
        if "difference" in group:
            lo, hi = group["difference"]
            if lo > 0:
                line += "，超出预算" + ("至少 " if group["unknown"] else " ") + price([lo, hi], code)
            elif hi > 0:
                line += "，可能超出 " + price([hi, hi], code)
            elif not group["unknown"] and len(report["currencies"]) == 1:
                line += "，预算余量 " + price([-hi, -lo], code)
        lines.append(line)
    if any(code != report["base"] for code in report["currencies"]):
        lines.append("外币未折算，预算差额只含同币种费用")
    return "。".join(lines) or "暂无已核算的基础费用"
