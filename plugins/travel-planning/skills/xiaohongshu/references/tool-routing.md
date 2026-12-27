# 工具路由

服务地址由插件固定为 `http://127.0.0.1:18061/mcp`。旅行研究通过包装器仅使用下列只读工具：

本机服务是否安装/在线只表示能力；本次行程是否必需由 xhs_research_mode 与最终引用决定。optional 未引用时无需数量配额，正式引用或 required 时执行逐城配额；预检 --require 不会修改行程模式，失败也不会自动降低用户要求。

| 意图 | MCP 工具 | 关键参数 |
| --- | --- | --- |
| 检查登录 | `check_login_status` | 无 |
| 搜索笔记 | `search_feeds` | `keyword`；可选 `filters.sort_by/note_type/publish_time` |
| 笔记详情与评论 | `get_feed_detail` | `feed_id`、`xsec_token`；MCP 原生默认前10条，旅行包装命令默认 `load_all_comments=true, limit=25, click_more_replies=true, reply_limit=30, scroll_speed=normal`（可选 `fast`）；参数是加载目标，不保证覆盖全部讨论 |

包装命令 `xhs-detail` 返回完整取得的 note.description、comments、review_threads、thread_manifest 与 comment_analysis，description_excerpt 仅为预览。v2 的 comment_insights/needs_recheck 为空，规则只提示阅读顺序，不自动生成共识或有价值数量；v2 逐篇提供 review_packet，v3 使用 xhs-review --all-pending 获取批量待审包，Agent 通过 xhs-review 的 --body-offset/--body-limit 和 --offset/--limit 分别读完本地正文与讨论串，按需实际查看图片，再提交语义洞察。

锁定版本的实际详情结构为 `data.comments.list[]`，其中一级评论通过 `subComments[]` 携带回复；不得将 `comments` 对象误读为空数组。已请求回复时，未知容器或无效数组元素直接报错；空数组与未展开的 null/缺省字段不属于格式异常，后者仍按报告的回复数记录覆盖缺口。`reply_limit` 是跳过过多回复讨论串的阈值，不是每串读取条数；超过50且影响判断的讨论可在预算内显式提高 `--reply-limit`（最高1000），无法读完须保留缺口。`comment_collection.unexpanded_reply_threads` 记录返回样本中回复未读全的串数；它不代表整个评论区的缺口总量。

图片笔记沿用详情中的 `imageList`。包装命令 `xhs-detail` 输出图片数量与序号，临时链接只在用户私有缓存保存；`xhs-images --note-id <id> --indices 1 2 3` 按需准备本地图片，再用 `view_image` 看图。没有正文也要判断是否需要图片内容；预算、复用和归档遵循 [图片笔记](image-notes.md)。

正式搜索使用旅行包装器，按[旅行研究流程](../../travel-planning/references/xiaohongshu.md)逐城执行 `xhs-batch` 和 `xhs-rank`。默认先开放发现吃、玩，再查看场景和近期体验。批次和 `xhs-discover` 默认请求半年内图文，单独 `xhs-search` 默认不附加筛选。综合与不限字段不传给服务。留意 `filter_quality` 和 `filter_evidence`，未确认结果不作为已筛选结果缓存。

服务返回页面等待超时或宽松模式筛选控件失败时，包装器实时复查登录，等待 2 秒后仅重试一次。超时保留原参数，控件失败则省略筛选并记录警告。严格模式不降级。网络请求超时、MCP 限流或拒绝访问均立即停止。平台验证、访问限制或登录失效会暂停账号，本人确认已处理后再用 `xhs-login-status --resume-account` 显式复查登录。禁止用普通刷新或直连查询代替。连接失败、格式异常与真实空结果不自动重试。

受管服务已通过本地补丁收敛为只读模式：移除通配 CORS 与全部 `/api/v1/*` REST 路由，仅保留 `/health` 与需要每次启动自动生成本地 Bearer Token 鉴权的 `/mcp` 端点，且仅注册上述 3 个只读工具，不暴露发布、评论、点赞、收藏或删 Cookie 等写操作。`.mcp.json` 通过 `./scripts/providers/xiaohongshu_mcp.py` 本地 stdio 桥接转发这 3 个只读工具，不向宿主暴露本地鉴权密钥。
