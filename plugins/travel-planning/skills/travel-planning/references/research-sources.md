# 检索与核验

## 先发现，再核对

用自然语言分别查询目的地的玩法与吃法。先打开原文，再按同行人兴趣、体力与日期淘汰候选。具体对象从发现资料或用户指定而来。搜索摘要、平台首页和转载不能作为独立亲历证据。网页搜索是基础步骤，高德与小红书可用时仍须读取公开原文。

景点向运营方核对日期、开放、临时公告、票种与预约。记录实际入口、出口、必达节点、内部移动、最晚离开时间与降雨备选。餐厅核对同一分店的完整地址、菜单、营业与预算，地图 POI 和官方资料分别绑定。社区体验有冲突时降低置信度并复查。完整旅行日安排午、晚餐；机场、火车等豁免需要覆盖该餐窗的真实安排。

高德按城市和准确锚点查询，附近搜索使用坐标与半径；境外按当地文字查公开地图或 OSM。通勤分别核对起终点、换乘、步行与行李缓冲。天气按活动地点和日期检查，预报期以外保留临近日期复核任务。航空、铁路与酒店只在需要相应比较时调用飞常准或 FlyAI，保留查询参数、观察时间、币种和条件。供应商失败提供可访问的人工核验入口。住宿默认按区域与夜数给预算预留，指定酒店按真实地址衔接；明确比选房源时核对成人数、房间数、床型和取消条件。

## 来源归档

沿用 `sources/<task-id>.jsonl` 和顶层 `sources[]`。新来源记录：

```json
{
  "id": "main-merchant-menu",
  "title": "具体分店菜单与门店说明",
  "url": "https://example.invalid/branch/menu",
  "kind": "merchant",
  "provider": "商家官网",
  "publisher": "该门店经营方",
  "acquisition": "web_search",
  "accessed": "full",
  "checked_at": "2026-10-11T10:00:00+08:00",
  "published_at": null,
  "origin_url": "https://example.invalid/branch/menu",
  "independence_key": "merchant-branch-menu",
  "freshness": "dynamic"
}
```

示例域名均为契约示意，不是可采用旅行来源。`acquisition` 是找到并取得原页面的渠道：`web_search/browser/mcp/api/user`。`kind` 是原始信息类型，不能写成 web_search。`publisher` 记录原始发布者，`origin_url` 指向原文，`independence_key` 将同文、同作者同一次经历和转载归为同一组；共识默认按原始发布者分组，同一作者多篇内容不算多个独立作者。independence_key 标识原始作者或机构，不以获取工具或文章编号分组。不要通过另设 key 将同 URL 拆成不同证据。未读的摘要、不可达页面不提交成已采用来源。

## 新行程契约

在 `state/itinerary-plan.json.planning` 中写入并随装配保留：

```json
{
  "research_contract": {
    "version": 1,
    "query_design_version": 1,
    "capabilities": {"web_search": "ready", "xiaohongshu": "unavailable", "amap": "unavailable"},
    "queries": [{
      "id": "web-eat-discovery-01", "stage": "discovery", "purpose": "发现符合本次美食偏好的地方吃法和候选",
      "channel": "web_search", "provider": "web", "tool": "web.search", "scope": "eat",
      "query": "目的地美食推荐", "parameters": {"q": "目的地美食推荐"},
      "checked_at": "2026-10-11T10:00:00+08:00", "status": "success",
      "outcome": "原页面提供一个门店线索；继续核对菜单、营业和用餐路线，不据此形成口碑共识",
      "source_ids": ["main-merchant-menu"]
    }],
    "decisions": [{
      "target_id": "restaurant-stable-id",
      "user_value": "具体菜品与用户偏好、同行限制的适配",
      "tradeoff": "采用理由与相比其他候选付出的时间、费用及体力",
      "consensus": false,
      "conflicts": [],
      "evidence": [{
        "aspect": "experience", "summary": "资料实际支持的具体体验；单一资料不得写成口碑共识",
        "status": "partial", "reason": "只有一份公开资料，尚无独立亲历评价",
        "source_ids": ["main-merchant-menu"], "checked_at": "2026-10-11"
      }]
    }]
  }
}
```

新工作区的 `query_design_version=1` 要求每次调用保留 id、stage、purpose、provider、tool、parameters、outcome；query 必须与实际关键词参数一致。获取方式 channel 与具体平台 provider 分开：小红书 MCP 是 channel=mcp、provider=xiaohongshu，高德 MCP 是 channel=mcp、provider=amap；网页搜索是 channel=web_search、provider=web。浏览器取得原网页可绑定网页搜索记录；MCP 取得的原文不能挂到网页搜索记录下，已采用的小红书或高德 MCP 来源须有对应平台查询。parameters 只保存非敏感实际输入。

查询记录 `scope=play/eat/operations/route/general`，包含游玩和餐饮的行程须分别执行 play 与 eat 网页研究；不是只搜一次无关网页就算参与。查询 `status=success/no_results/failed`，失败或无结果须有 `reason`。新记录中 discovery 搜索成功但尚未读候选时可暂缺 source_ids，outcome 说明候选与下一步，不能冒充已核验证据；详情和核验成功必须引用已读来源，读取后回填发现记录。旧记录仍要求成功查询引用已读来源。网页搜索 ready 时必须存在实际网页查询；不可用时写 web_unavailable_reason。查询词质量、日期是否正确、是否补齐用户需要和未采用内容的理由由语义审查确认，不能用自动通过证明关键词合适。

非景点的实际体验事件标记 `experience=true`。每个采用景点、实际体验（非日常休息）、主推餐厅和逛吃事件记录决策；备选的适配与切换保存在餐窗。`conflicts` 非空时须 `resolution`，不能静默选择。`consensus=true` 至少两份独立原始体验证据；两个工具取同一原文或多个转载不足以证明共识。

`evidence[]` 的主题可用 `identity/menu/operations/admission/experience/route`，状态为 `verified/platform_reported/community_reported/partial/estimated/to_recheck`。每项保存具体 summary、source_ids、checked_at，按需记录 applicable_date。partial/estimated/to_recheck 写明 reason；to_recheck 还须 recheck_at 与 HTTPS action_links。采用景点的 admission 与餐厅的 operations 不接受未解决状态。影响当前采用的其他硬条件标记 `critical=true`，未解决则不能通过，须补研究或改安排。verified 开放/营业必须有适用的官方、运营方或商家依据，地图返回信息是 platform_reported，社区不能替代经营承诺。

## 餐厅 v4 与路线

新餐厅配置 `restaurant_research_version=4`，使用 `restaurant-source-snapshot/v2`。保留原有实体、餐窗、候选、主备、快照、基准与双腿路线的分层，不复制候选摘要。

- 餐厅实体必须有真实名称、具体经营地址、特色菜、合法图片或原页面链接预览、操作入口与来源。location.verification 包含 checked_at、source_ids；没有 POI 仍须商家、官方或地点平台的地址证据。取得 POI 时原有 provider/id/核验与原始来源绑定仍必填；取得坐标时声明 GCJ-02 或 WGS84，不猜坐标。
- v2 快照保留 applicable_date、time_window、operations、checked_at、expires_at、action_links、source_ids，并提供 evidence[]，至少覆盖 identity、menu、operations、experience。评分与 community_consensus 是可选补充，无小红书不填虚假笔记对象；无评分不生成综合分。体验证据少可标 partial，推荐文字相应克制。
- 正常餐窗有主推与备选、连续 rank、选择理由、切换规则、前后锚点和唯一 baseline。锚点有名称与具体地址，取得坐标时核对坐标系。
- 所有路线明确 status。精算提供地图或运营方证据。estimated 提供 basis、duration_range_minutes=[下界,上界]、buffer_minutes 与来源，door_to_door_minutes 至少为上界加缓冲。候选和基准使用相同方式、策略与出发时间，双腿端点核对地址，绕行从保守排程值计算并满足最大约束；估算不是实际测得距离。没有距离时省略，不从直线距离伪造行车数据。
- 吃法线索必须绑定实际餐窗/逛吃事件；未采用线索与正式推荐分开标注。页面使用现有详情和来源区，链接显示实际来源平台，不将所有依据命名为小红书或高德。

## 缺餐例外与审查

普通餐按[研究深度](pipeline.md)使用有来源的区域餐窗，是实际用餐安排而非 meal_exemption；重要餐与供给受限餐仍深入研究具体补给。不能把核心美食、饮食限制或硬时间冲突降为普通区域建议。门店主备与绕行门槛只针对具体候选，区域餐窗单独检查位置、供给、时间、预算和失败补给。

新契约不接受自由文本 meal_exemptions。每项结构化记录 kind（onboard/service_area/restricted_supply/user_arranged）、reason、plan、source_ids、recheck_at。user_arranged 使用 user_confirmation={archive_ref, quoted_instruction, confirmed_at} 引用当前工作区 evidence/main/*.json 的用户明确安排档案，可省略外部 source_ids；其他类型必须有完整已读来源。user_arranged 必须有已归档的用户明确安排，不代表 Agent 可以让用户临时自选。服务区与景区受限补给说明能吃什么、在哪个阶段、失败补给；“酒店附近自选”“营业待核”不是有效豁免。

自动脚本检查查询参与、原页面读取声明、来源引用、去重、身份、路线数学、估算缓冲、冲突记录与字段覆盖；不能证明 Agent 实际读过正文或推荐一定有价值。主 Agent 另执行语义审查：按[跨渠道搜索设计](research-sources.md)核对首轮开放发现、关键词是否无理由带入天数、具体对象的发现来源、原文候选和结果取舍；实际天数用于排程；同时检查证据是否真正支持结论、时效与主体是否一致、推荐是否适合用户、体验是否重复、核心安排是否值得成本、硬条件是否有具体失败方案。

验收同时覆盖工具齐全仍搜网页、仅网页、单辅助能力、所有外部来源失效、同文转载、分店冲突、关键缺口、实际餐窗与区间路线。协议夹具验证不等于真实旅行资料验收。旧版契约仍可读但不会自动获得新标准的通过声明；重新研究时显式写入新契约并通过审查。


# 行前就绪检查

路线确认后、精确排日程前执行。目标是把“路线在纸面上可行”推进到“旅行者能安全衔接、知道何时预订和何时复核”。结果写入 `planning.readiness[]` 与 `planning.booking_tasks[]`。

## 条件触发规则

### 所有行程

- 检查旅行日期是否撞上法定节假日、地方节庆、大型赛事/演出、宗教时段、每周闭馆日、季节停运或维护期。公共节假日列表不能替代城市活动和单个景点公告。
- 记录当地紧急电话、旅游或非紧急求助入口、住宿/承运方应急联系方式。号码必须来自官方来源并带 `checked_at`；页面不能暗示系统可代替用户呼叫。
- 收集步行承受度、无障碍需求、老人儿童、饮食禁忌/过敏、海拔与高温耐受、夜间出行限制。缺少这些信息时只做低风险默认，不得假设“无障碍需求”。
- 对退房到入住、跨城换乘、景区寄存和一日包车写清大件行李在哪里。车站寄存、酒店寄存或司机保管都必须说明营业时间、容量/件数限制和备选。
- 给出与季节、温差、降雨、紫外线、蚊虫、徒步或雪地相匹配的精简衣物与装备清单；健康风险只作准备提示，不作诊断。
- 将动态项目分为 `book_now`、`book_when_open`、`recheck_later`、`optional`。有容量风险的可退订方案优先，非退订项目应在路线和关键日期稳定后再买。

住宿默认按[住宿区域规划](research-sources.md)由用户选店。未选酒店时不搜应急联系方式或声称酒店寄存、提前入住、停车与充电已确认；只列影响行程的选店条件。明确依赖这些服务的衔接须有缓冲和替代方案；其余酒店待选不阻断区域方案交付。

### 境外或跨境行程

- 入境与签证只用目的地政府、移民部门、使领馆等官方来源，并以旅行者护照、停留目的和日期为输入。不得凭记忆下结论。
- 每个过境机场都要检查是否需要入境、过境签、重新托运行李、跨机场、机场夜间关闭或过夜住宿。分开出票默认按“可能需要自行提取并重新托运”核验。
- 记录护照有效期/空白页、入境材料、旅行登记或健康要求。医疗和疫苗建议转介官方卫生机构或合格专业人士。
- 记录官方旅行安全提示、保险的医疗/取消/高风险活动/租车责任范围及紧急援助电话；只说明保单可核验内容，不替用户判断一定获赔。
- 货币换算必须写汇率来源、币种和日期；预算同时保留原币与用户常用币，说明银行卡境外手续费、动态货币转换和现金需求。
- 记录 eSIM/SIM、语音电话需求、漫游、插头、电源、常用支付与交通 App、离线地图和重要文件备份。需要司机或旅行团电话确认时，数据流量卡不能自动视为足够。
- 跨时区行程的日期、航班到达日和酒店入住夜必须逐项对齐。红眼航班后降低首日强度，并确认凌晨入住或行李寄存。

## 交通专项检查

- 每个航班方案记录票价是否含税、是否按人、手提/托运行李额度及额外费用、机场和航站楼、当地出发/到达日期与时区、退改条件。
- 分开出票、自行中转或跨机场时，记录最小缓冲、行李路径、入境/安检路径和错过后一段的责任承担；不能只比较票面价格。
- 铁路和大巴记录实名/证件要求、开售窗口、行李规则、夜间到达后的末班接驳。
- 租车或包车记录车辆/司机资质、保险责任、押金、油路桥停车、异地还车/返空、司机食宿、超时费、儿童座椅、冬季装备和取消规则。小红书只用于发现体验问题，再回到合同或平台核实。

## 分阶段复核

天气按[研究深度](pipeline.md)研究。优先复用同地点一次查询中的实际日期预报；季节对象可覆盖多个适用日期，单日预报不可扩写。天气敏感活动深化相关字段与实际调整方案；远期普通活动保留季节风险和临近复核，不用当前预报填未来日期。

根据行程日期生成实际日期，不机械照抄相对时间：

- `T-30～T-14`：签证/证件、保险、热门门票、节假日与大型活动、交通开售、包车书面报价。
- `T-7`：中期天气、景区临时公告、交通运行、住宿与接送确认、装备清单。
- `T-3`：预警、降雨/高温/降雪、车次航班变化、餐厅与预约、司机/接送书面确认。
- `T-1`：实时交通、入口、停止入场、电子票/证件、行李方案和紧急联系方式离线备份。

长期未来日期无法核验到具体营业时间时，记录“季节性规律 + 核验日期”，并创建临近出发的复核任务，不把规律写成该日已确认事实。
T-7 之前的逐日天气只作为低置信度风险信号，用来准备室内或缩短版备选，不得仅凭一次远期模型结果取消基础行程或写成确定天气；进入 T-7 后再根据连续更新调整执行顺序。

## 数据与呈现

`planning.readiness[]` 每项至少包含：

- `id`、`category`、`status`、`summary`。
- 适用时增加 `deadline`、`checked_at`、`source_ids`、`action_links`。
- `status` 使用 `verified`、`platform_reported`、`estimated`、`to_recheck` 或 `not_applicable`。
- `to_recheck` 必须带能执行复核的 HTTPS `action_links[]`，链接标签写出地点、日期和待核字段。

不把护照号、保单号、电话、真实订单号等敏感信息写入共享研究目录或最终 HTML；只保留“用户需携带/核对”的任务描述。
