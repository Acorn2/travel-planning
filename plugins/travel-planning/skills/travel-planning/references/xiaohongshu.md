# 小红书研究与逐帖审查

恢复工作区先用 `xhs-state --workspace "$WS"` 看已确认城市、各主题最新搜索、详情与待审清单。历史失败只代表当时。搜索批次自动检查登录，仅单独诊断时用 `xhs-login-status`；普通刷新不会清除账号暂停。

## 可用性与恢复

`xhs-health` 仅核对本地协议，`xhs-login-status` 实查登录。两者均不能证明搜索可用。直接执行计划中的第一条查询。只有真实搜索成功或明确返回空列表才记作 `search_availability=available`。历史记录为 `cached`，尚无证据为 `unconfirmed`，命中暂停为 `blocked`。审查时只有实际成功或明确空结果才能作为该城市的可用证据。不要把本地暂停写成新的平台请求。

| 失败类型 | 处理 |
|---|---|
| runtime_unavailable | 核对插件服务状态，不要求再次扫码 |
| login_required | 停服务，用户在登录窗口扫码，再启动 |
| restriction_unknown | 平台验证或访问限制，暂停并在 `recovery.signal` / `setup.py diagnostics` 中标注具体信号，由本人核对平台提示 |
| mcp_rate_limited / mcp_access_denied / mcp_auth_failed | 本次停止，核对 MCP 服务限制或接入配置 |
| invalid_response / request_timeout | 格式异常或请求超时，不能算作空结果。请求超时立即停止 |

`recovery.failure_stage` 标明检测时的阶段。历史暂停没有明确类型时保留未知。本人处理前不调用恢复命令、不切换服务。采集服务后台运行，只有登录工具提供扫码窗口。复查只证明 MCP 协议及登录状态，批次按原参数续跑，采样中断则先处理待审内容，再用原参数执行 `xhs-sample`。可选来源受限时说明缺口及替代证据，必选来源维持原要求。

## 规划查询与续跑

确认路线后，逐城核对同行人、交通方式和限制。默认搜索美食、玩法、近期游记和避坑，standard 自动补最多两个匹配场景，deep 再加本地吃法和美食避坑。预览列出未纳入的 `deferred_scenes`。从 brief 提取的场景只是建议，注意“不开车”等否定语义。重复传 `--scene` 可以替换自动匹配的场景，例如 `--scene driving --scene ev`。普通查询不拼旅行天数。

```bash
python3 "$S/research_sources.py" xhs-batch --workspace "$WS" --destination "$CITY" --preview
python3 "$S/research_sources.py" xhs-batch --workspace "$WS" --destination "$CITY"
python3 "$S/research_sources.py" xhs-rank --workspace "$WS" --destination "$CITY" --rank discussion --limit 12
```

- 批次绑定城市、任务、实际查询、筛选条件和本地运行环境。中断后以原参数加 `--resume`，包含真实空结果的已完成组合不重发。完整重查用 `--refresh`，旧观察保留。搜索与详情共用账号锁。遇到登录失效或平台验证、访问限制，立即停止，待本人确认已处理后运行 `xhs-login-status --resume-account`，成功后再恢复。恢复断点不代表旧笔记凭证仍有效。
- 批次和 `xhs-discover` 默认请求半年内图文。对筛选有硬要求时加 `--filter-mode strict`，未确认或控件失败时不收候选。默认宽松模式可接收 `unconfirmed` 或 `degraded` 结果，只能作为线索。检查每次搜索的 `filter_evidence`，分别记录请求、提交、刷新确认及实际生效的条件。刷新确认仍需结合详情核查发布时间和类型。
- 自定义 `--query-file` 替换默认清单。示例为 `[{"topic":"eat","keyword":"宜昌美食推荐","sort_by":"most_collected"},{"topic":"play","keyword":"宜昌旅游攻略","sort_by":["relevance","latest"]},{"topic":"play","keyword":"宜昌自驾停车","sort_by":"latest"}]`。仅允许开放词和内置场景，按关键词与排序去重后每批最多 12 组。研究契约中每组实际查询单独记一条，场景发现归入 `discovery`，底层观察保留 `stage=scene` 与场景名。
- 单独补搜仍用 `xhs-discover --topic eat|play` 或 `xhs-search --topic play --search-stage scene --keyword "宜昌自驾停车"`，均指定城市与工作区。具体对象用 `xhs-search --search-stage detail --target-source-id`，仅用户明确指定时填写 `--user-request`。

已确认路线有办证、接驳或沿途补能等未决问题时，在路线文件的 `xhs_route_gaps` 数组记录它们，再通过 `select-route` 生效。默认 `xhs-batch` 在开放搜索与场景查询之后追加每城最多六组缺口查询，并沿用批次筛选、断点和候选去重。标准档和深度档都遵循整批 12 组上限，默认附加场景空间不足时列于 `deferred_scenes`。只为实际研究的方向填一条补能问题，往返则分别填写两条。已从地图定位服务区与道路标牌方向时，可加 `service_area` 和 `heading`，同时搜索线路与具体站点。只新增具体站点且原查询计划保留为同一前缀时，用 `--resume` 续搜，已完成的查询不会重发。显式 `--query-file` 仍使用该文件的完整清单。

```json
[
  {"destination":"宜昌","kind":"driving_access","place":"三峡大坝"},
  {"destination":"宜昌","kind":"highway_charging","road":"G50","origin":"武汉","destination_city":"宜昌","service_area":"潜江服务区","heading":"重庆"},
  {"destination":"宜昌","kind":"highway_charging","road":"G50","origin":"宜昌","destination_city":"武汉","service_area":"潜江服务区","heading":"上海"}
]
```

## 选样与阅读

`xhs-rank` 仅离线读取本城历史观察，按笔记 ID 合并并列出 `keywords` 和 `matches`。可加 `--topic eat|play`、`--rank relevance|collects|discussion|likes|comments`、`--include-any`、`--exclude-any`、`--min-comments`、`--min-likes` 与 `--threshold-mode any|all`。讨论排序使用评论数除以至少为 1 的点赞数，缺失值排后。重排不改自动采样规则。注意低互动新帖、真实体验、争议及同一作者重复内容，勿把同一笔记的多次命中算成多份证据。

```bash
python3 "$S/research_sources.py" xhs-sample --workspace "$WS" --destination "$CITY" --batch-size 4
python3 "$S/research_sources.py" xhs-review --workspace "$WS" --all-pending
python3 "$S/research_sources.py" xhs-save-review --workspace "$WS" --input decisions.json
```

吃、玩分别完成开放搜索后，场景与有依据的补查都可参加选样。自动选样参考已确认路线的地点、交通方式和搜索卡片标题。优先具体停车场、补能点、景区入口和换乘，以及与已确认路线有关的游览问题。未覆盖的地点与问题优先于反复命中的同一地点。热度、作者与榜单用于同类候选之间的排序。

缺口补搜共用原档位的游玩配额。标题包含匹配景区的办证、换乘信息，或包含对应道路的服务区充电线索时，优先给尚未覆盖的问题一个名额。具体服务区的查询允许精确同名标题作为低优先级线索，明确反方向的标题不给该方向加权。泛泛的充电描述保持普通排序。查询或标题命中只代表待查候选。审查时把充电站名、道路、可驶入方向分别同地图核对，实时空闲需再查运营方。办证入口、换乘点与适用日期按景区公告核对。

与自驾路线无关的机场停车、仅讨论车型的帖子、未提出长租需求时的停车月卡、与已确认住宿区域无关的酒店宣传，以及标题能匹配到已读同店的笔记，会列在 `deferred_candidate_ids_by_scope`，不占自动采样名额。同店记录关联已读笔记；已读笔记中识别出同店的，在 `same_merchant_groups` 合并查看。明确标注为不同分店的保留。笔记卡未给店名时先按标题具体程度和主题选样，详情取得明确店名后才可用于后续归组。店名歧义须核对原文。需要查看某个候选的反例或分店时，可用 `--note-ids id1,id2` 显式指定。检查 `group_coverage` 的候选数与详情数，未覆盖的关键限制须补查或写明缺口。达到配额后仍需复核的原帖使用 `xhs-detail`。详情中断后重新运行 `xhs-sample`，已有待审观察先审完，未取得的笔记不算完成。单篇失败后需要重读时用 `xhs-detail --note-id ... --refresh`。

笔记自身必须返回匹配的 ID，评论和回复如携带笔记归属也须匹配。`comment_collection.status` 区分 `empty`、`sampled`、`incomplete`、`unknown` 与 `complete`，仅描述这次返回的数据。核对去重前后的数量、已知未展开和回复数未知的讨论串。保留低赞问题和原始问答，不给评论设置最低赞数。

采样标准档每城至少 8 篇独立笔记，吃、玩各至少 4 篇；深度档 15 篇，各至少 5 篇。旧采样 v1 工作区缺档位时沿用深度配额。optional 且未引用小红书时允许其他来源完成研究；required 或最终引用原帖、评论、餐厅口碑时逐城核验配额。不可用后放弃采用须写明 `xiaohongshu_fallback_reason`。

详情默认读取最多 25 条一级评论，按热度排序，回复阈值 30，滚动速度默认 `normal`（可选 `fast`）。用 `--comment-limit`、`--reply-limit` 和 `--scroll-speed` 调整。连续联网搜索默认间隔至少 4 秒、连续详情读取至少 3 秒，登录校验 5 分钟内自动复用（缓存命中不等待）。搜索和详情单次请求默认 110 秒，可用 `--timeout` 调整，任务总时限 900 秒。只汇报实际取得数量。v3 每批 1～8 篇，默认 4。普通详情失败连续两篇后停止，登录失效、平台限制、MCP 拒绝或限流、网络请求超时立即停止。未取得的笔记不计入配额。

## 阅读回执与结论

`--all-pending` 最多返回 64,000 字节，剩余 ID 用 `--note-id` 展开。对每个包按 `body_reading.next_offset` 继续正文（`--body-offset`），按 `next_cursor` 继续评论（`--cursor`）。回执只覆盖实际返回的字符范围。必要图片用 `xhs-images --workspace "$WS" --note-id "$NOTE" --indices 1 --expected-digest "$DIGEST"` 获取并实际查看，图片笔记尤其要记录图中关键信息。无法恢复完整缓存则定向重读并绑定新观察。

v3 单篇输入示意，时间和摘要从实际阅读包复制：

```json
{"note_id":"example-note","checked_at":"2026-10-15T08:00:00+08:00","capture_id":"本次观察摘要","review_status":"reviewed","reason":"已读正文与有限评论，讨论未涉及此次路线","insight_decisions":[]}
```

有语义洞察时记录 insight_id、subject、claim、comment_ids、decision、reason。采纳另写 planning_effect，待核写 recheck_action。可选 image_notes 使用 image_index、status、reason，已看图另写 summary。单帖、批量均可保存；脚本写入 state/xhs-reviews.json，同 ID 优先于计划内记录。装配按 checked_at 和 capture_id 核对最新观察，审计从回执核实覆盖。正文或评论导出只证明取得，语义判断仍由研究者完成。诊断观察不得充作正式研究。

旧 v1/v2 仍按旧观察契约读取。下例仅用于 v2 对照：

```json
{
  "content_review": {
    "body_digest": "原观察正文摘要",
    "body_ranges": [[0, 4000], [4000, 7000]],
    "comment_ranges": {"根评论ID1": [[0, 600]], "回复ID1": [[0, 900]]},
    "image_manifest_digest": "原观察图片清单摘要",
    "images": [
      {"image_index": 1, "status": "reviewed", "summary": "图中入口位于北侧，与正文旧入口有区别", "reason": "用于核对进出路线"},
      {"image_index": 2, "status": "not_needed", "reason": "纯风景照片，无补充文字或决策信息"}
    ],
    "reason": "已读完整正文和评论，北侧入口的变化需要官方复核"
  }
}
```

采纳及待核洞察通过 `community_evidence[]` 的 `comment_note_id/comment_insight_ids[]` 绑定正式原帖来源与目标实体。每条社区证据的 `support_count` 上限，按其绑定的全部采纳及待核洞察所引评论汇总、去重独立讨论串；不同洞察引用同一根评论及其回复仍只算一串，未绑定、未知或已排除洞察不能增加上限。这只是上限，仍需 Agent 排除转述、同一作者和机器摘要。涉及开放、预约、价格、交通和安全须回官方核验，待核内容不写成确定规则。仅绑定证据不等于已经改变行程，必须核对安排与 `planning_effect` 一致。
