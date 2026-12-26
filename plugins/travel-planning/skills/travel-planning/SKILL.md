---
name: travel-planning
description: 调研和规划需要可靠动态信息的旅行，比较路线与交通，生成可执行的逐日行程、结构化 JSON 和响应式 HTML。适用于多日或多城市行程、详细路线研究及可分享页面；不用于代订、付款或修改订单。
---

# 旅行规划

交付有原始来源、可以逐日执行的行程 JSON 与单文件水彩手账。以下命令从插件根目录运行，`S=skills/travel-planning/scripts`，`WS` 为本次行程工作区。

1. 收集出发地、目的地、日期、人数、预算、兴趣、节奏和硬限制。默认 standard，可选 fast 或 deep。按[研究决策](references/pipeline.md#研究决策)把每个真实需求和会改变选择的问题记入 `brief.travel_needs`，通过 init --brief-file 创建独立工作区，检查返回的 research_priorities。保留否定、适用日期和同行差异，不从年龄推断行动能力。
2. 用公开网页轻量发现玩法与吃法，读原页面，保存真实查询。给出 2～3 个路线方案、交通、停留时间、成本区间和取舍。**等待用户确认路线**，或执行用户明确委托选择的路线。选中的 `cities[]` 只含实际游玩的城市。
3. 路线确认后读 `assign-default` 返回的 research_priorities，逐题指定负责人、研究深度和验收证据。宿主支持时并行 2～3 路只读研究。try_xhs 为真时主 Agent 立即执行下述第 5 步的批量开放搜索，收集候选后再确定主推对象。主 Agent 负责合并、冲突裁决与最终事实判断。[流水线与分工](references/pipeline.md)
4. 先开放发现，再核查具体对象。用运营方、官方公告或商家核对适用日期的开放、票价、预约与营业。地图用于定位与路程，社区用于体验。报价、库存、来源、用户等待时间必须有对应观察。[检索与核验](references/research-sources.md)
5. 按研究计划执行 `research_sources.py xhs-batch`，首次实际查询前自动检查并记录登录状态，无需另发登录检查。按首条真实查询判断搜索能力，不额外试搜。遇到本地暂停时按 recovery 提示停止，只有本人确认处理后才用 `xhs-login-status --resume-account` 复查。逐城用 `xhs-batch --preview` 核对开放查询和场景，再执行批量搜索。只对实际自驾路线考虑车辆问题。阅读正文与评论，按需实际看图，交叉核对影响行程的线索，保留每篇观察的语义决策。登录失效、验证或限流时停止请求，告知本人。可选来源失效时保留实测原因和替代依据，必选来源不可擅自取消。[小红书研究](references/xiaohongshu.md)
6. 合并本次研究，用 [攻略与装配契约](references/workspace-schema.md) 编写 `planning.destination_guide` 第 2 版。按城市组织区域、当季选择、差异最大的体验、地方风味、用餐去处和实用提醒。让读者不看日程就能选玩法、决定吃什么、理解放弃什么。分清区域与分店、推荐与已排，缺证就省略，不凑数量。编排真实事件后跑装配审计，核对依据、时长、费用、每日衔接和双向跳转。交付时说明未核实的内容。
   对每项需求填写 `planning.need_checks`。从可核实的差异出发，调整候选排序、停留时长、换乘、餐窗、住宿和预算。先排不可挪动的时段。用 `choice` 解释哪些活动值得保留、时间或体力不够先舍弃什么。同样保留的项目也要解释原因。核不清的备选只作灵感。交付前逐项查看带工作区的审计结果，明确告知冲突、假设和待核条件。
   新计划按[费用、衔接与办理清单](references/workspace-schema.md#费用衔接与办理清单)启用 `planning.execution`。逐日检查进出城、预约前到场、换乘、用餐和返程，复算整团预算、已付和待付。查明费用覆盖范围和计价单位，缺价单列。为实际预约及行前事项指定负责人、计划时间、物品和失败处理。备选写出何时决定、在哪里接回，只有足以赶上下一站才标可替换。先看审计中的 `execution`，再检查两种打印版和正文中的时段、费用及取舍一致，不能把计划时间当官方期限。
7. 先逐项对照研究计划与 need_checks.findings，看实际取舍有没有写进用户可见的攻略、日程和备选。缺证写 pending，说明影响。按真实事件制作水彩封面、体验图和有依据的食物贴纸，查看每张图后压缩并内联。验收手机、桌面、无脚本、分享与双版本打印。[视觉与页面](references/visual-and-page.md)
8. **先交付本地 HTML 等待审核。** 给出 `travel-plans/<trip-id>/index.html` 的绝对路径，说明事实缺口、复核时间及报价有效期。用户看过本次 HTML 并明确确认发布当前版本后，由 Agent 执行整站发布。修改内容需重新交付审核。成功后附历史页和本次详情页的完整 HTTPS 地址。[发布与回退](references/publishing.md)

常用命令：

```bash
python3 "$S/research_workspace.py" init --trip-id "$ID" --destination "$CITY" --date-range "$DATES" --travelers "$PARTY" --profile standard
python3 "$S/research_workspace.py" select-route --workspace "$WS" --route-file "$ROUTE"
python3 "$S/research_workspace.py" assign-default --workspace "$WS"
python3 "$S/research_workspace.py" merge --workspace "$WS"
python3 "$S/assemble_itinerary.py" --workspace "$WS" --audit
python3 "$S/prepare_visuals.py" --manifest "$WS/visuals/manifest.json" --itinerary "$WS/artifacts/itinerary.json"
python3 "$S/render_itinerary.py" "$WS/artifacts/itinerary.json" "$OUTPUT" --visuals "$WS/visuals/manifest.json"
```

保留私有研究材料和原始观察。临时签名链接、Cookie、令牌、身份资料、图片本机路径与评论全文不得进入最终页面和分发包。
