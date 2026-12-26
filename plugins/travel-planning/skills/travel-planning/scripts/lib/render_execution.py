"""Reader-facing trip calculations. Full detail is native HTML, including without JS."""
from .render_common import esc
from .trip_budget import ROLES, budget_summary, cents, price


def payments(code, group):
    paid = price([group["paid"]] * 2, code)
    due = price(group["remaining"], code) if not group["unknown"] else "待核"
    return f'已付 {paid}　预计待付 {due}'


def portable_budget(report):
    if not report:
        return ""
    budget = report["budget"]
    lines = [payments(code, group) for code, group in budget["currencies"].items()]
    lines.extend((budget["note"], budget["tradeoff"]))
    return "".join(f"<p>{esc(line)}</p>" for line in lines if line)


def ledger(report, sources):
    if not report:
        return ""
    budget = report["budget"]
    head = budget_summary(budget)
    limit = budget["limit"]
    limit_text = price([cents(limit)] * 2, budget["base"]) if limit is not None else "未设上限"
    sections = []
    for code, group in budget["currencies"].items():
        sums = "".join(f'<div><dt>{esc(k)}</dt><dd>{price(v, code)}</dd></div>'
                       for k, v in group["categories"].items())
        shared = group["daily"].get("trip")
        lines = [payments(code, group)]
        if shared:
            lines.append(f'其中 {price(shared, code)} 为全程共用费用，已计入合计，不摊入每日。')
        if group["unknown"]:
            lines.append("单价待核，未计入小计的有" + "、".join(group["unknown"]) + "。")
        sections.append(f'<dl class="ledger-sums">{sums}</dl>' + "".join(f"<p>{esc(s)}</p>" for s in lines))
    lines = []
    for row in budget["rows"]:
        role = row["role"]
        amount = price(row["amount"], row["currency"]) if row["amount"] else ("已含" if role == "covered" else "待核")
        titles = [s["title"] for key in row.get("sources", []) if (s := sources.get(key))]
        label = "全程" if row.get("scope") == "trip" else f'D{row["day"]}'
        if role != "baseline":
            label = ROLES.get(role, f'D{row["day"]} · 已含')
        paid = f' · 已付 {price([row["paid"]] * 2, row["currency"])}' if row.get("paid") else ""
        evidence = " · ".join(filter(None, [row.get("basis"), "、".join(titles)]))
        lines.append(f'''<li><div><b>{esc(label)} · {esc(row["name"])}</b>
          <span>{esc(row["formula"] + paid)}</span><small>{esc(evidence)}</small></div><strong>{esc(amount)}</strong></li>''')
    notes = "".join(f"<p>{esc(s)}</p>" for s in (budget["note"], budget["tradeoff"]) if s)
    return f'''<section class="trip-ledger"><span class="notebook-kicker">全程费用 · {budget["people"]} 人　预算参考 {esc(limit_text)}</span>
        <h3>{esc(head)}</h3>{"".join(sections)}{notes}
        <details><summary>逐笔核算与费用依据</summary><ul>{"".join(lines)}</ul></details></section>'''


def duration(n):
    hours, minutes = divmod(n, 60)
    return " ".join(part for part in (f"{hours} 小时" if hours else "", f"{minutes} 分钟" if minutes else "") if part)


def day_check(report, number):
    if not report:
        return ""
    day = report["days"][number - 1]
    values = []
    for code, group in report["budget"]["currencies"].items():
        amount = group["daily"].get(str(number))
        if amount:
            values.append("当日已列 " + price(amount, code))
    if day["free"]:
        values.append("自由日，无固定活动")
    elif not values:
        values.append("未单列当日开销")
    for key, name in (("transport", "交通"), ("rest", "休息"), ("longest", "最长连续安排")):
        if day[key]:
            values.append(name + " " + duration(day[key]))
    if day["walking"]:
        values.append(f'已核步行 {day["walking"]} 米')
    notes = []
    for link in day["connections"]:
        timing = f'前后留 {link["gap"]} 分钟'
        if link["required"]:
            timing += f'，预留转场 {link["required"]} 分钟，余 {link["gap"]-link["required"]} 分钟'
        notes.append(f'{link["name"]} · {timing}。{link["note"]}')
    notes.extend(day["energy"] + day["checks"])
    if day["unknown_walk"]:
        notes.append("步行距离待核 · " + "、".join(day["unknown_walk"]))
    items = "".join(f"<li>{esc(note)}</li>" for note in notes)
    return f'<aside class="day-check"><b>{esc("　·　".join(values))}</b><ul>{items}</ul></aside>'


def action_details(action):
    if not action:
        return ""
    return f'''<div class="task-assignment"><b>计划 {esc(action["by"].replace("T", " "))} · {esc(action["owner"])}</b>
      <p>备好　{esc(action["carry"])}</p><p>办不成　{esc(action["failure"])}</p></div>'''
