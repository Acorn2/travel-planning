# 工作区与装配计划

路径相对同一行程的 workspace。主 Agent 从 `brief.json`、`selected-route.json` 和 `state/research.json` 取本次输入。通过 `assign` 或 `assign-default` 建立任务，按模板填写 input_revision、template_version、template_digest；用 `archive` 保存来源、`submit` 校验任务结果，`merge` 汇总。用 `status` 查未完成项，`timing` 查实际耗时。原始观察保存在 evidence，运行时缓存与阅读回执在 state/execution，装配成品在 artifacts。

建立新工作区使用 `init --profile fast|standard|deep`，可用 `--xhs-mode optional|required` 与 `--xhs-profile standard|deep` 明确覆盖小红书策略。对已有行程用 `set-xhs-mode --mode ... --reason ... [--xhs-profile ...]`，保留观察并重新装配。历史工作区沿用原版本。

## 影响选择的需求

用 `init --brief-file` 写入 `travel_needs` 数组。每项有唯一 `id`、原意 `text` 和 `kind`。硬限制用 `constraint`，希望优先满足的条件用 `preference`，规划者估计的房间数、预算口径等用 `assumption`。只记录本次需要的条件。时间或体力有冲突，先删次要活动、重排车程，再复查硬限制。若用户未给具体时长，明确标明模拟值。

简单需求可以重复传入 `--constraints` 和 `--preferences`，也可在需求文件中填写同名数组。初始化时按类别和去掉首尾空白的原文去重，保留已有结构化条目的 ID、规则和研究依据。补充的条目同样进入研究分工和 `need_checks`。纯文本限制默认按日程核对，精确校验休息时段仍需填写 `rest` 规则。

```json
{"travel_needs":[
  {"id":"rail","kind":"constraint","text":"不自驾","rule":"no_driving"},
  {"id":"break","kind":"constraint","text":"午饭后休息一小时","rule":"rest","dates":["2026-12-05"],"start":"12:30","end":"15:00","minutes":60},
  {"id":"views","kind":"preference","text":"想在水边等光线变化"}
]}
```

不自驾时不选自驾路线、不加停车与补能问题。休息按当地同日时钟检查，每个指定日期至少有一个关联的 `rest` 事件在窗口内连续达到所需分钟。用餐、移动和排队不算休息，不把活动改名为休息凑时长。另核入住、开放和座位条件。没有对应规则的需求由规划者结合来源逐项判断。

在 `planning.need_checks` 中按需求 ID 填写，每条列出实际 `event_ids`（含交通事件）、已读 `source_ids` 和 `reason`，写清哪条事实改变了哪项选择。状态 `planned` 表示排程已落实，`pending` 表示条件待核，`conflict` 表示冲突。后两者必须有可向旅行者展示的 `unknown`，注明无法确认什么、何时舍弃。硬限制冲突会阻断装配审计。待核不等于满足。原始需求只留在工作区，页面显示影响和行动。旧数据没有这组需求时不必补录。

在决定行程节奏的活动上填写 `choice.priority`（`core` 或 `optional`）和 `choice.why`。普通事件直接填，景点写入 `attraction_events` 对应项的 `overrides.choice`。例子如下。

```json
{"choice":{"priority":"optional","why":"上午若已拍到满意的画面，下午可留在住处休息。","fallback":{"status":"idea","when":"遇雨","plan":"考虑附近展馆","unknown":"预约和往返时间未核，暂不安排。"}}}
```

只有核过 `booking`、`entry`、`exit`、`cost_change`、`source_ids`，且从本活动开始算起的 `minutes` 包含到达、游览和接回同日下一事件 `rejoin_id` 的全部时间，才可用 `status: ready`。核不清时用 `idea`，不计入预约、必去路线和预算。用工作区执行装配审计，检查结果的 `need_checks` 和警告，并人工查看原文是否支持每条理由，尤其留意无障碍、年龄限制和饮食条件。

## 费用、衔接与办理清单

新行程在 `planning` 下使用以下结构，数值、任务和事件 ID 按本次输入填写。没有预算上限就省略 `limit`。旧工作区未提供 `execution` 时保留旧版展示。

```json
{"execution":{"version":1,"people":2,"rooms":1,"vehicles":1,"currency":"CNY","limit":1000,
  "note":"住宿按一间双床房估算。","tradeoff":"若超出预算，先比较同片区房型。",
  "actions":{"hotel-check":{"event_id":"check-in","owner":"订房人","by":"2026-12-02T18:00","carry":"订单和入住证件","failure":"无法确认入住则另选同一区域可取消的房间。"}}}}
```

**逐笔计价。** 只使用排入日程的事件 `cost_items`。景点从选中的景点集合或其 `overrides.cost_items` 提供。保留来源、状态、名称与依据。用 `unit` 表示每人 `person`、每车 `vehicle`、每房每晚 `room_night` 或整笔 `once`。前三种按真实人数、车数或房间数重算。房费另填 `nights`，必要时逐条覆盖 `rooms`。其他单位可用 `times` 指定次数。整笔订单和特殊人群分别计价时用 `once` 和实际份数，写清覆盖人群。每项用同币种的数值、低高两项数组或 null 表示 `unit_price`，缺价不能写 0。未定价的交通、住宿或餐窗即使没有明细也会提示待核。

```json
{"cost_items":[
  {"name":"双床房","kind":"lodging","unit":"room_night","nights":2,"unit_price":300,"cost_id":"stay","scope":"trip","pricing_role":"baseline","paid":600,"status":"paid"},
  {"name":"早餐","kind":"meal","covered_by":"stay","pricing_role":"baseline"},
  {"name":"展览","kind":"optional_experience","unit":"person","unit_price":[30,50],"pricing_role":"optional"}
]}
```

只累加 `baseline`。可选消费、备选和未选分别用 `optional`、`alternative`、`unselected`。已付金额 `paid` 是本条合计已付，仍计入全程。给订单一个不含个人信息的本地 `cost_id`，被覆盖项目只填 `covered_by` 引用该项，不能再次付款。全程费用标 `scope: trip`，其余归当天。按币种分列，封面预算、数量和小计由程序重算。审计 JSON 的计算金额以百分之一货币单位保存，输入和页面均用元等主单位。用 `note` 写清假设，超支时用 `tradeoff` 给出具体取舍。检查其他文字，避免重复抄写总额。

**时间与体力。** 每个事件有唯一 ID、当地起止时刻。自由日保留日期和空事件数组。跨日写 `end_date`，跨时区明确始末 IANA 时区，资料不足须人工复核。接收下一段的事件用 `arrive_by` 写最晚到场时刻，用 `transfer_minutes` 填前一事件结束后还要花的移动时间，避免重复扣除门到门已包含的缓冲。用 `connection_note` 写估算依据，用 `time_risk` 提醒可能晚点时先舍弃什么。备选的 `switch_by` 为最晚决定时刻，未填则从原活动开始算，到接回点的耗时须包含转场，不能挤占提前到场时间。

只按明确上限填 `max_walk_meters`、`max_active_minutes`。步行用事件 `walk_meters` 和已读 `walk_source_ids`，未核段写 `walk_unknown`。连续安排按当日两次显式休息间的已排时长累计，包含交通与用餐，不计空档，跨日交通归出发日。长途中的短停需另说明。有严格上限时把途中休息拆成独立事件。全程步行缺证据时不能声称满足上限。

**纯电。** 标明交通段 `electric: true` 或在交通方式注明纯电。仅在已知出发及补足电量后相同的保守可用续航时填写 `usable_range_km`，不按日自动恢复。核对 `distance_meters` 和同向可达站，按沿途顺序在事件 `charging_stops` 填 `name / route_id / at_meters / reachable / minutes / source_ids`。里程相对本段起点，停留时间含进入、排队与充电。只有核过通行方向和可达性才能填 true。脚本只复算输入的里程和时间，不判断实时空闲、限流或现场可用性。

**出发前。** `actions` 按实际 `booking_tasks` 和 `readiness` 的唯一 ID 逐项对应。预约沿用关联事件，其他检查填 `event_id`。按 `by` 排个人办理计划。官方期限另存 `deadline`，来源不明时不猜。每项写明谁办、带什么、失败时采取什么行动。自动生成的预约使用 `book-<景点ID>`。按实际同行人和行程检查证件、住宿、交通、天气、设备及回程。未选景点不建预约，灵感如需核验须注明可选。

## 可运行的装配骨架

以下文件展示装配所需字段。使用已确认路线的真实 ID 和实际日期，保存为 state/itinerary-plan.json。在已有合并研究的工作区执行 `assemble_itinerary.py --workspace "$WS" --sync-research-sha --audit`。空事件与研究清单仅供启动装配，完成实际研究后才能通过最终审计。

```json
{"schema_version":"itinerary-plan/v1","research_state_sha256":"","trip":{"title":"周末行程","date_range":"2026-12-05","travelers":"2位成人","updated_at":"2026-12-02"},"workflow":{"phase":"confirmed_planning","selected_route_id":"chosen-route"},"collections":{},"days":[{"date":"2026-12-05","events":[]}],"planning":{"research_contract":{"version":1,"query_design_version":1,"capabilities":{},"queries":[],"decisions":[]}}}
```

`plan-upsert --workspace "$WS" --section days --input changed-day.json` 接受单个对象或数组；日期按 date，审查按 note_id，其余按 id，社区证据也可用实体、类型、主题与洞察组合键。同标识对象递归合并，输入中的数组整体替换。可以修改 attractions、meal_options、transport_edges、lodging_options、weather、community_evidence、xhs_comment_reviews。绑定任务或文件的集合保留来源，在 patches 或 append 中保存本次差异。

装配记录 assembly_normalizations 的 JSON 路径与前后值。时间补零、有效时序的节点重编号、缺失事件 ID、社区低置信度及官方复核标记可自动修正。调整研究摘要前确认 merge 中冲突已有裁决。检查 audit 的 blocking、warnings 与 diagnostics；时间重叠、缺餐、来源、预约或路线硬缺口必须修复。语义审查仍需人工判断资料是否适用。

## 目的地攻略与实际安排

新手账在 `state/itinerary-plan.json` 的 `planning.destination_guide` 中填写第 2 版。历史第 1 版保留一组比较和原首页，缺少攻略字段时仍可阅读原行程。下面的示例仅演示结构，每次重写内容并替换为本趟已核实的 ID。

```json
{
  "version": 2,
  "cities": [{
    "city": "已选城市",
    "headline": "沿同一条河，看老城的两面",
    "source_ids": ["market-guide", "boat-service"],
    "question": "上午逛老街，还是坐船看两岸？",
    "route_note": "住在老桥附近，步行能到市场。为赶上下午的预约，午饭后不再过河。",
    "intro": "同一片老城，步行能进小巷，坐船能看到完整的河岸。",
    "items": [
      {
        "id": "walk", "kind": "highlight", "name": "老街步行", "attraction_id": "old-street",
        "summary": "穿过早市，沿河走到老桥。", "fit": "喜欢边走边吃的人。",
        "tradeoff": "这次想逛早市，愿意多走一段路。", "source_ids": ["market-guide"]
      },
      {
        "id": "boat", "kind": "highlight", "name": "游船看老城",
        "summary": "从河面看两岸的老房子。", "fit": "想减少步行的人。",
        "tradeoff": "船班与早市冲突。如果同行者不方便走远，核实码头和班次后可换选。", "source_ids": ["boat-service"]
      }
    ]
  }]
}
```

- 城市取自已选路线的 `cities`，旧计划缺名单时用 `trip.destination`。条目 ID 在整份攻略中唯一，使用字母、数字、短横线和下划线。每项须有已读原文的正式来源，关联对象已有研究决策时至少共用一条依据。逐条人工核对原文是否支持具体说法，社区体验按当前工作区的评论规则审查。
- 每城先写印象，按需用 `season` 说明日期和天气如何影响选择，区分经验、原预报与待核事项。用 `route_note` 解释住宿取舍、哪段最紧和费用口径，显示在全程概览。只在有两项以上重点体验可比时写 `question`。每个条目的 `summary` 写场景，`fit` 写适用条件，`tradeoff` 写代价和这次取舍。`detail` 可展开读，`reminder` 写触发条件与处理动作，也出现在关联的当日活动旁。
- 每项只关联一个对象，不手填排程状态。同一对象只写一次，多城同名项目要有城市归属。旅游日期、已安排状态和跳转依据事件推导。没有对应实体的独立候选只写体验和证据，不要给未选项创建事件、预约、费用或路线。涉及时间、票价、分店的自然语言在改排后逐条复查。

| 条目 kind | 编写与关联要求 |
| --- | --- |
| `highlight` | 精选有差异的体验，按本次相关性排列。说明具体看点、进入与离开、停留和门到门代价、体力、天气、费用及可能的落差。有可靠反馈时区分个别体验与共识。按 `attraction_id` 关联景点，普通活动或逛吃用 `event_id` 关联 note 或 food_walk。仅实际排入的项目取对应水彩画。 |
| `experience` | 其他玩法和当地生活，注明地点、适合时段、亮点、取舍和换选条件。关联方式同上。尚未核实预约、费用或接回路线时只作未安排建议。 |
| `area` | 解释各区特色、距离或移动代价，能否顺路、住这里方便什么。仅作区域指南。 |
| `flavor` | 当地风味按城市合并同名菜，说明做法、口味、适合哪餐和不合适的人群。不能推断这趟一定吃得到。 |
| `dining` | 说明商圈位置、正餐、可顺带尝的小吃、用餐预算和备用。仅用 `meal_id` 关联具备对应区域来源的 area 餐窗。 |
| `restaurant` | 用 `restaurant_id` 和分店全名、分店来源，核对营业、排队、交通、按人数点单和价格分歧。可用 `flavor_ids` 关联同城食物，菜名须出现在该店 `signature_dishes` 中，人工核对原始菜单。仅真实餐窗主选分店标记为已安排。 |
| `tip` | 具体说明出错的条件与可行动的应对，缺证时说明核实办法。 |

- 只写证据支持的章节，保留一条也可以。没有可公开的条目时省略整份攻略。不会按地名、标题或相似店名自动猜测关联。不要把缺证包装成两家店的真实分歧。
- 调整排程后重新生成并复读推荐理由。确定缺证时不凑成一对，不沿用其他城市的体验。正文不复制内部笔记或私有判断记录。
- 明确的 ISO 单日或起止日期要求逐日覆盖，自由日保留日期和空事件列表。交通按 `time` 到 `end_time` 比较 `door_to_door_minutes`。同一时区跨日注明事件的 `end_date` 或路线的 `arrival_date`。跨时区填写 `departure_timezone` 和 `arrival_timezone` 并人工复核，不直接相减。行前项填写可读的 `summary`，旧数据兼容 `name` 和 `disclaimer`。

## 成品字段

- 必填字段为 `trip.title`、`days[]`、`day.date`、`day.events[]`、`event.id`、`event.time`、`event.type` 和 `event.title`。`confirmed_planning` 与 `final` 阶段的事件 ID 必须唯一。
- `workflow.phase` 使用 `proposal`、`awaiting_confirmation`、`confirmed_planning` 或 `final`。路线未确认时不得生成标记为 `final` 的完整日程。
- `route_proposals[]` 保存路线候选与状态；深度调研只能使用 `selected_route_id` 指向的已确认方案。启用 `xhs_detail_sampling_version=1` 时，该项含 `cities[]` 完整城市名单，由装配器从工作区 `selected-route.json` 导入。planning.xhs_research_mode 同步工作区的 optional/required；正式引用小红书或 required 模式才在 final 检查当前档位的逐城配额，并比较当前确认路线。optional 未引用时不要求数量配额，仍校验查询、降级理由及已读评论；不能单改模式或删版本绕过检查。
- 详细规划提供 `planning.attractions[]`、`planning.transport_edges[]` 和 `planning.readiness[]`；跨城旅行还要提供 `planning.intercity_options[]`。行前检查不适用项使用 `not_applicable`，不得留空。
- 日期尽量使用 ISO 格式；事件时间使用目的地当地时间。跨时区航班同时保存当地出发、到达日期和时区。
- 事件类型只允许 `attraction`、`transport`、`meal`、`lodging`、`rest` 、`food_walk` 或 `note`。
- `details`、`tips`、`images`、`sources` 及其他展示元数据为可选字段，不得代替结构化执行字段。
- `planning.daily_routes[]` 每个日期最多一条，包含 `id`、`date`、`title` 和按执行顺序排列的 `stops[]`。每站至少有 `name`，应通过 `event_id` 绑定当天事件；已核验坐标与高德 POI ID 可分别保留为 GCJ-02 `coordinates` 和 `poi_id`。从第二站起可用 `arrival_mode` 标注实际到达方式，未知时省略；旧版整日 `mode` 字段可保留为 `mixed`，页面不据此生成统一导航路线。完整旅行日应覆盖住宿出发点、所有实际景点、主选正餐及当晚住宿或结束点，不能只复制 `transport` 事件。

## 来源、快照与动态状态

新行程使用 `planning.research_contract.version=1`；餐厅使用 `restaurant_research_version=4` 和 `restaurant-source-snapshot/v2`。新来源区分获取渠道与原始信息类型，记录已读原页面和发布者；v2 餐厅快照通过 evidence[] 绑定身份、菜单、营业与体验证据，社区与评分可选。没有 POI 时以 location.verification 核对具体经营地址；路线允许有依据的区间估算。完整字段和示例见[多来源研究契约](research-sources.md)。v3 与 v1 快照保留旧验证，不能将其视为完成新标准。

- 可能变化的事实通过一个或多个 `source_ids` 引用来源。估算值明确包含“估算”“预计”或“约”。
- `sources[].kind` 建议使用 `official`、`transport_official`、`merchant`、`editorial`、`travel_guide`、`booking_platform`、`community` 或 `map`。社区内容只支持体验判断，不能单独证明营业、价格或交通规则。
- 重要动态字段通过 `claims[]` 保存字段级证据；`status` 使用 `verified`、`platform_reported`、`community_consensus`、`estimated` 或 `to_recheck`。
- `to_recheck` 对象至少提供一个可执行的 HTTPS `action_links[]`。链接标签包含地点、日期、车站或其他查询条件，`disclaimer` 说明待核字段和复核时间；不得只给无关首页。
- 飞猪、飞常准等动态交通与住宿查询写入 `planning.source_snapshots[]`，遵守 `schemas/travel-source-snapshot.schema.json`，并设置 `planning.inventory_contract_version=1`。候选通过 `inventory_refs[]` 的 `snapshot_id + offer_id + role` 关联，不得透传供应商私有响应。
- `inventory_refs[].role` 使用 `candidate_quote`、`operational_check` 或 `station_lookup`。中国铁路候选还要提供 `rail_verification`；最终阶段要求 `channel=12306` 且 `status=verified`，境外铁路使用相应运营方官方渠道。
- 快照的 `snapshot_kind` 使用 `quote`、`operational` 或 `lookup`；状态 `platform_reported` 表示本次返回记录，`no_results` 表示成功响应但结果为空，不能改写成供应商故障。
- 查询失败使用 `travel-source-error/v1`，遵守 `schemas/travel-source-error.schema.json`，不得伪装成空的成功快照。凭证、Cookie、授权头和临时令牌不得进入快照；原始响应只保留 SHA-256 哈希。
- `items[]` 内的 `offer_id` 非空且唯一。价格同时保留 `amount`、`currency`、`basis` 和原始 `display`；只有供应商实际返回的 HTTPS 地址才能进入 `action_link`。
- quote 默认 30 分钟、运行状态默认 15 分钟、lookup 默认 24 小时失效。已选候选过期时审查警告，`workflow.phase=final` 时作为阻断项。
- 酒店快照用 `query.requested_occupancy` 保存成人数与房间数；`supplier_capacity_filter_supported=false` 时，即使返回价格也只能称为报价候选。
- `readiness[].status` 使用 `verified`、`platform_reported`、`estimated`、`to_recheck` 或 `not_applicable`。

## 景点、预约与天气

- 进入日程的景点事件通过 `attraction_id` 引用景点记录。`best_time` 给出明确时段，`best_time_reason` 写出季节、光线、客流、演出、开放时间或返程交通等实际依据。
- 景点事件提供结构化 `admission`，分别记录 `opening_hours`、`last_entry`、`reservation_method`、`entry_requirement` 和 `notice`。景点实体分别保存 `official.physical_address`、`official.homepage_url`、`official.notice_url` 与 `official.checked_at`；需要预约时增加 `official.booking_url`，无需预约且无购票页时写 `official.booking_status=not_applicable`。
- 官方预约主要在微信公众号完成时，可增加 `official.wechat`，其中 `account_name`、`menu_path`、`checked_at` 必填，已核验到官方预约说明文章时再提供 `guide_url`。`guide_url` 只接受 `https://mp.weixin.qq.com`；未取得文章入口时页面提供复制公众号名称的降级动作，不猜测公众号主页、不生成二维码。
- 景点事件提供 `execution.entry`、`execution.exit` 和 `execution.checkpoints[]`。入口包含名称、导航定位词与选择理由；出口包含名称和定位词。二者作为路线计算的独立锚点保留，页面分别把它们投影到首、末 checkpoint，不另起展示区。
- 每个 checkpoint 至少包含 `id`、`order`、`time`、`end_time`、`kind`、`name`、`required` 和 `instruction`；按需要增加讲解、图片、上一节点移动、`meal_id`、内部交通、链接和失败备选。`kind` 使用 `entry`、`ticket_check`、`visit`、`experience`、`internal_transport`、`meal`、`rest`、`photo` 或 `exit`。
- `visit_order` 只用于旧数据摘要，不能代替 checkpoints。现场动作、避坑和天气备选写入对应 checkpoint；`narration` 只在该节点确有研究到的看点或讲解时填写，不得用全局默认句补齐。出发前必须完成的装备或证件要求写入 `preparation[]`。
- 景点事件通过 `weather_id` 引用 `planning.weather[]`。天气对象包含固定 `icon_code`、摘要、状态、查询时间和 `type=weather` 的入口；会改变动作的影响写入 checkpoint 备选。
- `icon_code` 使用 `clear_day`、`clear_night`、`partly_cloudy`、`cloudy`、`fog`、`drizzle`、`rain`、`heavy_rain`、`snow`、`thunderstorm`、`wind`、`dust`、`warning` 或 `unknown`。
- `reservation_required=true` 时提供 `booking_task_ids[]`。对应 booking task 用 `event_id` 和 `attraction_id` 双重绑定，并包含目标日期或场次、人数、产品、状态、放票时间或规则、下一动作、截止时间和官方入口。
- `booking_tasks[].priority` 使用 `book_now`、`book_when_open`、`recheck_later` 或 `optional`。前两类必须提供 HTTPS 操作入口；相对期限换算为实际日期或明确触发条件。

## 费用与预算

- `activities[].fee_type` 使用 `free`、`included`、`paid_required` 或 `paid_optional`，不得把基础门票和景区二次消费混为一个价格。
- 景点事件提供 `cost_items[]`，至少包含 `kind=base_ticket`。`kind` 使用 `base_ticket`、`required_transport`、`optional_experience`、`package`、`transport`、`lodging`、`meal` 或 `other`。
- 每项费用包含 `unit_price`、`quantity`、`subtotal`、`pricing_role`、`required`、`status` 和 `source_ids`。`pricing_role` 使用 `baseline`、`optional` 或 `alternative`；`status` 使用 `official_confirmed`、`platform_reported`、`estimated`、`to_recheck` 或 `free`。
- 套票使用 `kind=package` 和 `pricing_role=alternative`，不能与同组单票同时计入基线。`cost_summary` 说明当前按人或全体基线以及未计入项。
- 页面预算从事件 `cost_items[]` 派生，不把 `planning.budget.items[]` 维护为另一套真值。保留聚合预算时注明生成时间和派生范围。
- `budget.items[].status` 使用 `confirmed`、`estimated` 或 `optional`；总价说明按人还是按全体及未计入项。

## 交通、住宿与餐饮

`transport_edges` 与 `intercity_options` 保存稳定 ID、起终点、门到门时间、费用、缓冲、方式与备选；实际事件以 route_id 引用。已采用报价绑定快照与 offer，核查旅行日、席别、房型与人数。境内铁路使用 12306 核验。住宿默认区域锚点，区域交通用估算范围；用户已选具体酒店时以实际地址衔接。

`meal_options` 区分区域餐窗与门店比选。区域须写可定位地址、供应依据、预算和可执行的备用地点。门店主备绑定 restaurants、restaurant_snapshots、基准路线及到达／离开两段路线。事件以 meal_id 引用，餐窗实际时间不超过快照适用范围。逛吃用 food_walk，记录入口、出口、地方食物、出处及预算；仅明确标记午餐或晚餐时能承担该餐。

## 链接与图片

- `action_links[].type` 使用 `map`、`official`、`official_homepage`、`official_notice`、`official_booking`、`official_wechat`、`weather`、`weather_warning`、`ticket`、`train`、`bus`、`hotel`、`restaurant`、`guide`、`image_source` 或 `source`。
- 操作链接使用 HTTPS，包含平台名和适用提示；不得自行拼接购买详情链接。
- 图片替代文本准确描述内容，不直接使用文件名。checkpoint 图片还要包含作者或机构、许可、`source_url` 和查询时间，且主题对应当前节点。
- 大尺寸照片不得使用 Data URL，以免页面无法分享。
