"""City chapters for the notebook. All scheduled links come from guide_links."""
from .render_common import esc, render_visual

SECTIONS = (
    ("highlight", "重点体验", "最想留出时间的体验"),
    ("area", "区域与住宿", "在哪儿落脚，哪些地方顺路"),
    ("experience", "更多玩法", "再多留一点时间"),
    ("flavor", "当地味道", "当地人的餐桌"),
    ("dining", "用餐区域", "在哪一带吃，怎么接上行程"),
    ("restaurant", "具体门店", "值得记下的店"),
    ("tip", "实用提醒", "动身之前再看一眼"),
)


def references(ids, sources):
    links = "".join(
        f'<li><a href="{esc(sources[s]["url"])}" target="_blank" rel="noopener noreferrer">'
        f'{esc(sources[s]["title"])} ↗</a> · {esc(sources[s]["checked_at"][:10])}</li>' for s in ids
    )
    return f'<details class="atlas-refs"><summary>查看依据</summary><ul>{links}</ul></details>'


def render_item(item, positions, sources, events, visuals, flavors):
    kind = item["kind"]
    days = " · ".join(dict.fromkeys(f"D{d}" for d, _, _ in positions))
    status = {"area": "区域指南", "flavor": "风味参考 · 供应待核", "tip": "出行提示"}.get(kind, "本次未安排")
    if positions:
        status = ("已安排区域用餐 · " if kind == "dining" else "已安排 · ") + days
    media = ""
    if kind == "highlight" and positions:
        event = events[positions[0][1] - 1]
        assets = visuals.get("experiences") or {}
        media = render_visual(assets.get(event.get("id")) or assets.get(event.get("title")) or {}, "atlas-photo")
    jumps = "".join(
        f'<a class="day-open-link guide-jump" href="#event-{number}">查看第 {day} 天 {esc(time)} 的安排 ↗</a>'
        f'<label class="day-open-fallback guide-jump" for="itinerary-view-detail">每日行程 · 第 {day} 天 {esc(time)}</label>'
        for day, number, time in positions
    )
    more = ""
    if item.get("detail"):
        more = f'<details class="atlas-detail"><summary>再读一点</summary><p>{esc(item["detail"])}</p></details>'
    dishes = "".join(f'<a href="#guide-{esc(key)}">{esc(flavors[key])} ↗</a>' for key in item.get("flavor_ids", []))
    reminder = f'<p class="atlas-warning">{esc(item["reminder"])}</p>' if item.get("reminder") else ""
    return f'''<article id="guide-{esc(item['id'])}" tabindex="-1" class="atlas-item{' is-planned' if positions else ''}">
      {media}<div class="atlas-copy"><span class="atlas-status">{status}</span>
      <h4>{esc(item["name"])}</h4><p>{esc(item["summary"])}</p>
      <p class="atlas-fit">{esc(item["fit"])}</p><p class="atlas-choice">{esc(item["tradeoff"])}</p>
      {dishes}{more}{reminder}
      <div class="atlas-actions">{jumps}{references(item["source_ids"], sources)}</div></div></article>'''


def city_guide(guide, links, sources, days, visuals):
    events = [e for d in days for e in d.get("events", [])]
    chapters = []
    for index, city in enumerate(guide["cities"]):
        nav, sections = [], []
        flavors = {i["id"]: i["name"] for i in city["items"] if i["kind"] == "flavor"}
        for kind, label, title in SECTIONS:
            items = [i for i in city["items"] if i["kind"] == kind]
            if not items:
                continue
            anchor = f"chapter-{index}-{kind}"
            nav.append(f'<a href="#{anchor}">{esc(label)}</a>')
            if kind == "highlight":
                title = city.get("question") or title
            art = ""
            if kind == "flavor" and len(guide["cities"]) == 1:
                art = render_visual(visuals.get("food") or {}, "atlas-food")
            cards = "".join(render_item(i, links.get(i["id"], []), sources, events, visuals, flavors) for i in items)
            sections.append(f'''<section class="atlas-section atlas-{kind}" id="{anchor}" tabindex="-1">
              <h3><span>{len(sections)+1:02d}</span>{esc(title)}</h3>
              <div class="atlas-layout">{art}<div class="atlas-grid">{cards}</div></div></section>''')
        season = f'<p class="atlas-season">{esc(city["season"])}</p>' if city.get("season") else ""
        heading = "focus-heading" if not index else f"chapter-{index}"
        toc = f'<nav aria-label="{esc(city["city"])}攻略目录">{"".join(nav)}</nav>' if len(nav) > 1 else ""
        chapters.append(f'''<section class="destination-guide atlas">
          <span class="notebook-kicker">{esc(city["city"])} · 目的地攻略</span>
          <h2 id="{heading}">{esc(city["headline"])}</h2><p class="guide-intro">{esc(city["intro"])}</p>
          {season}{references(city["source_ids"], sources)}{toc}{"".join(sections)}
        </section>''')
    return f'''<section id="focus-view" data-itinerary-view="focus" aria-labelledby="focus-heading">
      {"".join(chapters)}<div class="notebook-closing">
      <a href="#overview-view" class="day-open-link" data-open-view="overview">看看这趟怎么走 ↗</a>
      <label class="day-open-fallback" for="itinerary-view-overview">查看全程概览 ↗</label></div></section>'''


def route_notes(guide, trip):
    notes = "".join(f'<p><b>{esc(c["city"])}</b>　{esc(c["route_note"])}</p>'
                    for c in guide["cities"] if c.get("route_note"))
    if trip.get("budget"):
        notes += f'<p><b>预算</b>　{esc(trip["budget"])}</p>'
    return f'<div class="atlas-route">{notes}</div>' if notes else ""
