<div align="center">

# Travel Planning

**出发前在电脑上规划，路上用手机翻看。一本手账里，有目的地攻略，也有适合你的每日安排。**

A Codex plugin for travel research, itinerary planning, and watercolor travel journals.

[![Codex Plugin](https://img.shields.io/badge/Codex-Plugin-10a37f)](plugins/travel-planning/skills/travel-planning/SKILL.md) [![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab)](#运行要求) [![MCP](https://img.shields.io/badge/MCP-Integrated-236c48)](#数据源配置) [![License](https://img.shields.io/badge/License-PolyForm%20Noncommercial-blue)](LICENSE)

[**在线翻阅《陪爸妈看长江》 →**](https://merry-sunshine-eaa71d.netlify.app/trips/yichang-2026-10-15/) · [快速安装](#快速安装) · [开始使用](#开始使用) · [作者其他作品](https://hreshhao.com/products/)

<a href="https://merry-sunshine-eaa71d.netlify.app/trips/yichang-2026-10-15/">
  <img src="assets/readme/demo-desktop.png" width="100%" alt="打开《陪爸妈看长江》在线手账。一家三口从武汉自驾去宜昌，五天四晚。">
</a>

</div>

## 它能做什么

Travel Planning 是一款在电脑上使用的 Codex 旅行规划插件。告诉它你想去哪儿、和谁同行、最在意什么。它会先比较 2～3 条路线。你选定路线后，它再查资料、排时间，把结果做成一份能在手机上打开的 HTML 手账。

- **挑选目的地体验。** 先看住在哪片方便、哪些景点值得专程去、当地有什么好吃的。攻略里会区分这趟已安排的项目和留给下次的选择。
- **按同行人的需要排每一天。** 把预约、换乘、用餐和休息放在同一条时间线上。点开已安排的体验，可以直接跳到当天，查看几点出门、哪一段可以省。
- **看懂钱花在哪里。** 按人数、房间数和晚数估算整趟开销，分开列出全程共用费用和每日花费。价格没查到的项目单独标明。
- **提前想好变动时怎么办。** 行前清单写清谁来办、何时办、带什么。可替换的活动会说明最晚何时决定、怎么接回下一站。

手账会保留资料来源和待确认事项。它不会实时监控天气、余票或你的位置，也不会自动改排行程。出发前请再核对开放、交通和预约信息。[了解功能与使用边界](plugins/travel-planning/PRODUCT.md)

## Demo 效果

### [陪爸妈看长江 · 武汉出发，宜昌五日](https://merry-sunshine-eaa71d.netlify.app/trips/yichang-2026-10-15/)

> 十月想开车带爸妈从武汉去宜昌，玩五天。三个人预算 7,000 元，想看长江、吃当地菜。爸妈希望少走路，午饭后能回酒店睡个午觉。

**同样是看长江，哪两处值得留时间？** 第二天去大坝看船闸，第三天在滨江公园坐着看船。三峡人家需要换景区车、坐渡船，再走一段路，回城午休就晚了。这次把它留在攻略里，没排进日程。

<img src="assets/readme/demo-guide.png" width="100%" alt="目的地攻略对比大坝观景和滨江公园小坐，列出折返时间、步行条件和对应日期">

**四晚住两间房，7,000 元够吗？** 两间房四晚预计 2,800～3,600 元，加上餐饮、交通、接驳和其他预留，三人合计约 5,950～6,750 元。如果房价已含早餐，还可以从这笔估算中扣掉单列的 300 元。

<img src="assets/readme/demo-overview.png" width="100%" alt="全程概览按五类汇总开销，显示预算余量和改住家庭房的条件">

**拿起手机，看看明天怎么走。** 第三天早上如果下雨或找不到座位，09:30 前就能决定留在酒店。第一天能不能按时午睡，则要在订房时先问清楚。

<table>
<tr>
<th width="50%">每日行程 · 下雨怎么换安排</th>
<th width="50%">出发准备 · 入住和预约怎么确认</th>
</tr>
<tr>
<td align="center" valign="top"><img src="assets/readme/demo-mobile-day.png" width="320" alt="手机上的第三天行程，江边小坐可换成在酒店泡茶看照片，午饭照旧"></td>
<td align="center" valign="top"><img src="assets/readme/demo-mobile-prepare.png" width="320" alt="手机上的行前清单，列出酒店入住和三峡大坝预约的负责人、计划时间与备选办法"></td>
</tr>
</table>

截图来自线上 Demo，行程日期为 2026 年 10 月 15 日至 19 日。水彩插画由 AI 生成，价格为规划估算，酒店和景区均未预订。

## 快速安装

### 运行要求

| 环境 | 要求 |
| --- | --- |
| Codex CLI | 支持 `codex plugin` 命令 |
| Python | 3.10 或更高版本 |
| Node.js | 22.14.0 或更高版本，`npm`、`npx` 可用 |
| 宿主能力 | 网页搜索与原页面阅读；水彩图片需要可用的生图与看图能力 |
| 小红书（可选） | 支持 macOS Apple Silicon、Linux x86_64；首次安装需联网、`curl` 和 `patch`，自动使用隔离 Go 工具链构建固定源码与搜索补丁 |

当前已验证的安装路径是 **Codex 本地 marketplace**。仓库保留 Claude Code 和通用宿主清单，尚未验收它们的一键安装流程。

### 安装到 Codex

克隆到持久目录，以下命令均从仓库根目录执行：

```bash
git clone https://github.com/Acorn2/travel-planning.git
cd travel-planning

codex plugin marketplace add "$PWD" --json
codex plugin add travel-planning@local --json
codex plugin list
```

列表中应出现 `travel-planning@local`，状态为 `installed, enabled`。**安装或升级后新建一个 Codex 会话**，让 Skill 与 MCP 配置重新加载。

<details>
<summary><strong>已经注册 marketplace，或使用安装 ZIP？</strong></summary>

如果 `local` marketplace 已注册，无需重复执行 `marketplace add`。拉取新版源码后重新执行 `codex plugin add travel-planning@local --json`，然后新建会话。

安装 ZIP 时，先解压到持久目录。该目录下应同时存在 `.agents/plugins/marketplace.json` 和 `plugins/travel-planning/`，再进入该目录执行安装命令；CLI 接收的是目录，不是 ZIP 文件。安装包仅包含运行资源；修改源码或运行开发测试需克隆仓库。

</details>

## 开始使用

### 规划一趟旅行

在新的 Codex 会话里输入下面这段话，把日期和出行条件换成你自己的。

```text
使用 $travel-planning 帮我规划 2027 年 10 月 15 日到 19 日的宜昌五日游。
我从武汉自驾，和爸妈一共 3 个大人，预算 7000 元，想住两间房。
想看长江、尝尝当地菜。希望少走路，午饭后至少休息一小时。
如果接驳太折腾或者赶不回酒店，告诉我可以舍去哪一站。

先给我 2～3 个路线方案，等我确认后再深度调研。
最后生成可以在手机阅读、分享和打印的旅行手账，先给本地 HTML 审核。
```

如果有订好的车票、必须到场的时间或不能吃的食物，也一起写进去。手账默认先保存在本地，只有你审核并明确确认后才会发布。

### 单独查询一种信息

| 你可以这样说 | 对应能力 |
| --- | --- |
| 使用 `$amap-maps` 比较成都东站到宽窄巷子的地铁和打车路线。 | 地点定位与路线比较 |
| 使用 `$flyai` 查询指定日期北京到成都的航班候选，只做只读比较。 | 航班、铁路和旅行产品搜索 |
| 使用 `$variflight` 核验指定航班的运行与舒适度信息。 | 航班运行、价格及空铁联运 |
| 使用 `$xiaohongshu` 搜索近期成都早餐体验，不发布、不互动。 | 社区体验与避坑线索 |

### 你会得到什么

| 交付物 | 内容 |
| --- | --- |
| 本地旅行手账 | `travel-plans/<trip-id>/index.html`，内联样式和交互，可独立打开 |
| 结构化行程 | `.travel-research/<trip-id>/artifacts/itinerary.json`，保留研究结果与执行安排 |
| 审查结果 | `.travel-research/<trip-id>/state/audit.json`，列出阻断问题和待核实事项 |
| PDF | 通过页面“保存 PDF”选择随身简版或完整资料版，由浏览器打印生成 |
| 在线分享（可选） | 你审核并确认发布后，生成固定 HTTPS 链接与二维码 |

页面包含“玩什么·吃什么 / 全程概览 / 每日行程 / 出发准备”四个视图。禁用 JavaScript 时仍可阅读与切换主要视图；图片能力不可用时可交付明确标注的可读草稿。

## 数据源配置

**按需配置，不必一次配齐。** 公开网页研究是默认流程，高德和小红书用于补充，未配置它们也可以使用其他可用来源。

新行程默认使用 standard 档。fast 档适合普通区域餐和一张封面的轻量行程，默认跳过小红书。standard 档保留重点餐饮比选与 3～4 张插画，deep 档默认启用深度小红书采样并制作 4～6 张插画。

- **按偏好选择渠道**：标准档遇到体验型偏好时主动检查小红书登录并尝试搜索。明确要求只用公开网页时尊重该限制。可选来源无法使用或未采纳时说明原因和替代依据，未引用时无需凑满数量。官方规则、实际路线和日程松紧分别按运营方、地图和具体排程核对。重点问题逐一对照实际安排、来源和取舍，未解决的列为待核。
- **引用后执行配额**：最终来源、社区证据或餐厅口碑中引用了小红书，或你明确要求必须使用小红书时，标准档按已确认路线每城至少读 8 篇独立笔记，吃、玩各至少 4 篇。深度档每城至少 15 篇，吃、玩各至少 5 篇。未达标会阻断最终交付。
- **已读内容仍须审查**：无论最终是否采用，每篇实际取得的正文、必要图片和评论都要保留审查结论；搜索成功不代表已经读帖，服务失败也不能记为已完成。

长正文、长评论和回复支持续读；新抓取须记录正文与评论的完整覆盖，以及逐图看图结论或跳过原因。只读首段、只填写评论结论，均不能作为整篇研究完成。

你可以直接说“只用公开网页完成规划”或“这次必须参考小红书”。明确要求必须使用后，工具失败不会自动改成可选；需要改变要求时，Skill 记录原因并重新审查当前版本。

旧版已启用配额但未记录来源模式的工作区保留原必需模式；需要调整时，Skill 按本次明确要求记录变更原因，再重新装配、审查和渲染，不自动改写历史行程。

| 来源 | 用途 | 配置 |
| --- | --- | --- |
| 宿主网页搜索与阅读 | 官方资料、公开攻略、商家信息和原文核验 | 无插件专用 Key |
| 高德地图 | 中国境内地址、POI、路线、距离与天气 | `AMAP_API_KEY` |
| 飞猪 FlyAI | 航班、铁路、旅行产品；具体酒店按需比较 | `FLYAI_API_KEY` |
| 飞常准 | 航班运行与价格、铁路、空铁联运 | `VARIFLIGHT_API_KEY` |
| 小红书 | 近期玩法、美食和避坑体验 | 用户本人扫码登录 |
| OpenStreetMap / Open-Meteo | 境外地点与近期天气 | 无需 Key |

住宿默认提供区域范围、选址理由、入住夜数与预算预留；具体酒店由你选择，明确需要酒店比选时才查询报价和库存。

<details>
<summary><strong>配置高德、飞猪或飞常准凭证</strong></summary>

推荐放在用户目录，避免进入仓库或安装包：

```bash
mkdir -p ~/.config/travel-planning
cp plugins/travel-planning/config/sources.example.env \
  ~/.config/travel-planning/sources.local.env
chmod 600 ~/.config/travel-planning/sources.local.env
```

编辑该文件，仅填写需要使用的字段：

```dotenv
AMAP_API_KEY=
FLYAI_API_KEY=
VARIFLIGHT_API_KEY=
```

申请入口：[高德](https://console.amap.com/dev/flow/detail?type=0) · [飞猪 FlyAI](https://flyai.open.fliggy.com/console) · [飞常准](https://ai.variflight.com/keys)。

自定义配置文件时，在启动 Codex 前设置 `TRAVEL_SOURCES_CONFIG=/absolute/path/to/sources.local.env`。源码开发也可使用已被忽略的 `plugins/travel-planning/config/sources.local.env`。

</details>

<details>
<summary><strong>可选启用小红书</strong></summary>

插件自带小红书搜索模块、构建器和运行时补丁，不需要另装 `xiaohongshu-search-skill` 或 Chrome 扩展。确认路线后可按城市搜索近期游记、避坑、当地吃法与自驾、亲子等出行场景，合并多榜单命中，离线挑选笔记。中断后可从未完成的查询继续。筛选未确认会提示复核，严格模式拒收这组候选。

首次使用时，在解压目录或仓库根目录执行以下命令。

```bash
python3 plugins/travel-planning/skills/xiaohongshu/scripts/setup.py install
python3 plugins/travel-planning/skills/xiaohongshu/scripts/setup.py login
python3 plugins/travel-planning/skills/xiaohongshu/scripts/setup.py start
python3 plugins/travel-planning/skills/xiaohongshu/scripts/setup.py status
```

扫码与账号确认由你本人完成。二进制、Cookie 和运行状态保存在 `~/.local/share/travel-planning/xiaohongshu-mcp/`。旅行服务固定监听 `127.0.0.1:18061`，与其他项目的原版默认端口隔离；安装器校验源码和工具链 SHA256，应用 `search-ready-v5`（含细粒度风控诊断与只读鉴权路由）补丁后本地构建，不安装全局 Go。服务每次启动自动生成本地随机 Bearer 鉴权密钥、移除通配 CORS 和全部发布/互动/删 Cookie 写接口，仅开放 3 个只读工具，`.mcp.json` 通过本地只读 stdio 桥接自动鉴权转发。

从更早的补丁版本升级时，先用 `setup.py stop` 停止已核对身份的旧服务，再执行 `install`、`start` 和 `status`。原登录目录保留。服务在线、登录成功与搜索可用分别判断。只有本次实际搜索返回有效列表或明确空结果，才有本次搜索可用的证据。不会为了预检多发一条搜索。

只有登录工具会打开扫码窗口。采集服务在后台运行，登录校验默认复用 5 分钟（遇暂停或超时自动失效重查），连续联网搜索默认间隔至少 4 秒、详情读取至少 3 秒且评论滚动默认使用 `normal`，同一批次共用一个 MCP 会话。**请勿用同一小红书账号在本机多个基于 `xiaohongshu-mcp` 的工具目录分别扫码登录或并发检索**（多指纹与交叉会话极易互相顶号触发风控）；若本机装有其他同类工具，请错开使用并停止闲置服务，或按需通过 `TRAVEL_XHS_ACCOUNT_HOME` 挂载共享串行锁与暂停目录。

登录失效或平台要求验证、限制访问时，插件会记录细粒度信号（如 `access_frequency`、`captcha_visible`、`device_verification`、`security_verification`、`access_restricted`）并立即暂停，可用 `python3 plugins/travel-planning/skills/xiaohongshu/scripts/setup.py diagnostics` 只读查看。请先核对平台提示。只有确认登录失效才需要停服务、扫码、重启。本人确认已处理后，运行 `python3 plugins/travel-planning/skills/travel-planning/scripts/research_sources.py xhs-login-status --resume-account`。复查通过后，用原 `xhs-batch` 命令加 `--resume` 继续。普通刷新不能解除暂停。若 MCP 端点限流，当前任务会停止，请等待服务恢复。

后续用 `setup.py start / stop / status` 管理服务。若 `stop` 提示旧 PID 或进程身份不匹配，先通过系统进程工具核对旧服务，确认停止后再启动，不直接按旧 PID 强制结束进程。

</details>

<details>
<summary><strong>检查接入状态与排查降级</strong></summary>

```bash
python3 plugins/travel-planning/skills/travel-planning/scripts/research_sources.py capabilities
python3 plugins/travel-planning/skills/travel-planning/scripts/research_sources.py preflight \
  --city "上海" --source amap-maps --source xiaohongshu
```

`capabilities` 只说明配置与能力存在；`preflight` 只检查显式选择的来源。必须可用的来源使用 `--require`，失败时返回非零；可选来源允许降级。未选择来源返回 `not_requested`，不表示全部工具已可用。

插件已安装但会话中找不到 Skill：新建会话。提示缺少 Key：核对配置路径和变量名。小红书返回 `login_required`：先停止服务，再由本人登录，最后重新启动。

</details>

## 分享与使用边界

本地 HTML 无需发布即可使用。需要发给同行者时：

1. 在**自己的旅行项目**根目录将 [.env.example](.env.example) 复制为 `.env`，在本机填写 `NETLIFY_AUTH_TOKEN` 与 `NETLIFY_SITE_ID`。
2. 审核当前 HTML，明确回复“这版已审核，确认发布到我配置的 Netlify 站点”。
3. Skill 完成打包、部署与匿名验证，再交付可分享链接；修改内容后需要重新审核和确认。

你的站点由自己的配置决定，不使用本 README 的 Demo 站点。真实 `.env` 不提交、不分发，也不进入前端。完整设置和排障见 [发布指南](plugins/travel-planning/skills/travel-planning/references/publishing.md)。

插件不代订、占座、付款或修改订单。开放时间、价格、余票与天气仍需临行确认；来源缺口会保留状态、备选与复核动作，不把缺证信息当成已确认事实。

## 开发与贡献

安装插件不需要构建前端。维护源码时，使用仓库根目录的命令：

```bash
# 修改 web/src/ 后同步编译资源
make frontend

# Python 与分享逻辑回归
python3 -m unittest discover -s plugins/travel-planning/tests
node --test plugins/travel-planning/web/tests/share.test.js

# 生成本地 marketplace ZIP
make package
```

构建资源位于 `plugins/travel-planning/skills/travel-planning/assets/frontend/`。ZIP 用于安装，不包含测试、`web/` 前端源码与构建文件、仓库的 Makefile 和打包工具；编译后的前端、数据契约、运行脚本与 README 配图会随包提供。打包会过滤真实配置、私有运行数据和忽略文件，符号链接会使打包停止。

<details>
<summary><strong>仓库结构与进一步阅读</strong></summary>

```text
.
├── .agents/plugins/marketplace.json   # Codex marketplace 入口
├── assets/readme/                    # 对外演示截图
├── plugins/travel-planning/
│   ├── .codex-plugin/plugin.json     # Codex 插件清单
│   ├── .mcp.json                     # MCP Server 声明
│   ├── config/sources.example.env    # 数据源凭证模板
│   ├── scripts/providers/           # Provider 启动器
│   ├── skills/                      # 主 Skill 与数据源 Skills
│   ├── tests/                       # Python 回归
│   └── web/                         # Vue/Vite 源码
├── .env.example                     # 仅含发布配置占位值
├── scripts/package_plugin.py        # 安装包生成器
└── Makefile
```

五个 Skill 中，`travel-planning` 负责跨来源编排；`xiaohongshu`、`flyai`、`amap-maps`、`variflight` 负责专用数据源。

- [主 Skill 与执行入口](plugins/travel-planning/skills/travel-planning/SKILL.md)
- [规划档位、研究深度与并行分工](plugins/travel-planning/skills/travel-planning/references/pipeline.md)
- [研究来源与核验要求](plugins/travel-planning/skills/travel-planning/references/research-sources.md)
- [小红书发现、采样与逐帖审查](plugins/travel-planning/skills/travel-planning/references/xiaohongshu.md)
- [工作区命令与行程数据结构](plugins/travel-planning/skills/travel-planning/references/workspace-schema.md)
- [水彩素材、页面交互与双版本打印](plugins/travel-planning/skills/travel-planning/references/visual-and-page.md)
- [本地审核与整站发布](plugins/travel-planning/skills/travel-planning/references/publishing.md)

`plugin-creator` 可用时，也可运行它的 `validate_plugin.py plugins/travel-planning`。提交前检查源码与文档中的凭证、个人数据和截图；保留相关回归证据。欢迎提交能复现的问题、安装反馈或附有验证结果的改进。

</details>

## 许可证与致谢

本项目采用 [PolyForm Noncommercial License 1.0.0](LICENSE)，允许个人学习、研究、实验等非商业用途；商业用途需另行获得授权。第三方前端资源说明见 [THIRD-PARTY-NOTICES](plugins/travel-planning/skills/travel-planning/assets/THIRD-PARTY-NOTICES.txt)。

基于 [mater1996/travel-planning](https://github.com/mater1996/travel-planning) 持续开发。感谢地图、交通、天气与社区数据源，以及 Vue、Vite 和 qrcode-generator；各平台内容及商标归原权利人所有。

README 的展示顺序参考 [video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft)，使用本项目自己的功能说明与 Demo 截图。

---

## 作者与更多作品

Travel Planning 由 [Hresh赫什](https://hreshhao.com/) 持续构建。我是一名用 AI 把想法做成产品的独立开发者，从需求、设计到上线实践产品，也记录 AI 开发、效率工具与产品冷启动的过程。

除了旅行规划，我还做了一些解决日常问题、探索个人兴趣的产品：

| 产品 | 用来做什么 |
| --- | --- |
| [收链 / LinkBox](https://hreshhao.com/products/linkbox/) | iOS 链接收纳工具，先保存、后整理，支持标签、搜索与去重，数据默认保存在本机。 |
| [TabNest](https://hreshhao.com/products/tabnest/) | Chrome 新标签页工作台，管理标签、整理书签、保存和恢复工作会话。 |
| [ReadCover / 阅读掩护](https://hreshhao.com/products/readcover/) | 支持 TXT / EPUB 的本地阅读工具，提供 Word 风格界面、失焦保护与老板键。 |
| [通辽宇宙知识库](https://hreshhao.com/products/tongliao-universe/) | 串联小约翰可汗视频中的人物、国家、历史、梗与配乐，方便回查出处和关联线索。 |
| [儿童 3D 自然博物馆](https://hreshhao.com/products/nature-museum/) | 面向儿童与陪伴者的自然观察网站，通过 3D 模型、旁白和故事一起认识自然。 |

**[查看完整产品作品集 →](https://hreshhao.com/products/)** · [访问个人网站](https://hreshhao.com/)

更多 iOS App、网页工具、浏览器扩展和微信小程序的介绍与当前状态，都集中放在作品集中。
