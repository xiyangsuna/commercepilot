# 借用清单（第二轮深度优化汇总，2026-12-14）

铁律（用户定版）：GitHub/官方开放平台有现成实现就直接集成，自研只写薄适配层；自研项注明「无成熟项目覆盖」核查结论。逐线明细见各线借用决策文档，本表为汇总索引。

## 已集成（包依赖/MCP 登记，未复制第三方源码）

| 层 | 采用项目 | 许可证 | 集成方式 | 明细 |
|---|---|---|---|---|
| 模型网关 | LiteLLM（BerriAI/litellm）provider 目录全量 | MIT | 26 家预设注册表商家化封装（基址/鉴权/能力标记/中文探活/场景路由） | docs/model-providers.md |
| Claude Code | Anthropic 官方 API（主）+ 本地 claude CLI（可选 provider） | — | 双路径，CLI 限制明示 | docs/model-providers.md |
| Qoder | 官方 qodercli 无头模式 `-p -o json`（PAT 鉴权） | 官方 CLI（npm @qoder-ai/qodercli） | 薄适配层：官方 SDK qoder-agent-sdk 面向 Agent 会话不适用单步 chat，故用 CLI 脚本面；工具走提示词 JSON 协议、credits 台账 | docs/model-providers.md |
| 通知·Slack | slack_sdk 3.51.0（官方） | MIT | WebhookClient+Block Kit+验签 | docs/connectors/borrow-decisions.md |
| 通知·WhatsApp | pywa 4.7.0 | MIT | Cloud API 发送，回调验签按官方文档薄实现 | 同上 |
| 通知·Discord | discord-webhook 1.4.1 + cryptography | MIT / Apache-2.0+BSD | 发送/embeds+Ed25519 验签 | 同上 |
| 通知·微信/企微 | wechatpy 1.8.18 | MIT | 模板/应用消息+token 缓存+回调验签解密 | 同上 |
| 通知·Email | Python 标准库 smtplib/email | PSF | SMTP+MIME | 同上 |
| 配置加密 | cryptography Fernet | Apache-2.0/BSD | 连接器与模型密钥加密落库 | 同上 |
| 工具面·飞书 | lark-openapi-mcp（飞书官方） | MIT | 登记 MCP 工具面可选 | 同上 |
| PM 平台 | 各平台官方 OpenAPI/SDK 薄适配（Notion/Jira/Trello/Asana 等官方 API） | 各平台条款 | 统一 Connector 接口（connect_test/create_task/sync_status/comment） | docs/connectors/pm-overview.md |
| 办公·文档渲染 | python-docx / python-pptx / reportlab 等成熟库 | MIT/BSD | Word/PPT/PDF 生成薄封装，数据溯源站内 | docs/office-capabilities.md |
| 数据源·价格 | 苏宁 DS 公开价格接口 | 公开接口 | 薄客户端，带价样本 20 条 | docs/data-sources.md |
| 数据源·聚合 | RSSHub（SMZDM 路由） | AGPL-3.0（仅调用公开实例 API，未引入代码） | 公开实例路由调用，带价 15 条 | docs/data-sources.md |
| 数据源·热点 | NewsNow 公开 API | MIT（仅调用公开 API） | 120 条 6/7 路由 | docs/data-sources.md |
| 数据源·跨境价 | Open Prices 公开 API | 开放数据 | 1 条样本 | docs/data-sources.md |
| 版本·前端 diff | jsdiff（npm diff 9.0.0） | BSD-3-Clause | diffLines 行级高亮 | backend/evidence/deep2-versioning/borrow-decisions.md |
| 版本·后端 diff/哈希 | Python 标准库 difflib/hashlib | PSF | unified diff + sha256 | 同上 |
| 动态·虚拟列表/动画 | @tanstack/react-virtual、motion、dnd-kit 等（以 package.json 为准） | MIT | 长列表虚拟化/布局动画/拖拽 | backend/evidence/deep2-dynamic/ |
| 治理·组件 | 复用项目设计系统（shadcn 风格 ui + shared） | 项目内 | 治理页同风格组合 | backend/evidence/deep2-governance/borrow-decisions.md |

## 自研薄层（无成熟项目覆盖核查结论）

| 项 | 查过的候选 | 结论 |
|---|---|---|
| 自主循环调度（LoopEngine） | OpenAI Agents SDK Runner | Runner 黑盒装不下四道缰绳逐轮账本 → 自研调度工具注册表（docs/architecture-loop-decision.md） |
| Telegram/QQ/Teams 通知 | aiogram、python-telegram-bot、qq-botpy、pymsteams、botbuilder | 异步框架不契合同步平面/许可证/通道退役 → 官方 API 薄适配（docs/connectors/borrow-decisions.md） |
| 通知重试队列 | arq（依赖 Redis）、tenacity（进程内） | 单商家本地部署无 Redis 保证 → SQLite 投递账本+退避队列 |
| 统一多资产版本注册表 | django-reversion、SQLAlchemy-Continuum、Langfuse Prompt 版本 | 均绑定单一 ORM/单一资产 → 自研快照+指针薄层 |
| 结构化字段 diff 展示契约 | DeepDiff | 计算可覆盖但展示契约需转换层，成本相当 → 自研薄递归 |
| 治理权限矩阵/组织树 | Casbin、react-arborist | 核查后未引入：单商家轻量权限点模型与既有角色矩阵同源更贴合，升级路径已注明（backend/evidence/deep2-governance/borrow-decisions.md） |
| 登录墙类数据源方法 | 淘宝/京东/拼多多 Cookie/签名伪装类开源项目 | 红线拒绝：只用公开免登录方法（docs/data-sources.md 不借用清单） |

## 许可证声明

全部借用以包依赖或公开 API 调用方式集成，未复制第三方源码进仓库；各包许可证见上表与各线明细文档。前端 npm 依赖（diff、@tanstack/react-virtual、motion、dnd-kit 等）均为 MIT/BSD 系，见 frontend/package.json。

## Agent-first 改造借用决策（2026-12-15）

| 层 | 采用 | 许可证/依据 | 集成方式 |
|---|---|---|---|
| 任务调度 | Arq（既有集成） | MIT | Outbox→Arq 派发，job_id=run_id+attempt_id 去重；无 Arq 时任务队列兜底 |
| 事件流 | FastAPI StreamingResponse + PG 事件表 | 框架既有 | 单运行 SSE 按 seq 重放；不引入 Kafka/新消息中间件（单商家规模 PG+Redis 足够） |
| Outbox/租约/fencing | 事务 Outbox 与租约模式（业界通用模式） | 模式非代码 | 薄自研于既有 db.conn 抽象（无成熟库与现有双模式 DB 层契合，引入框架级 outbox 库耦合过重） |
| 统计区间 | Wilson 区间/标准库统计 | PSF | 基线对照与门禁显著性标注 |
| 前端 diff/虚拟列表 | jsdiff、@tanstack/react-virtual（既有） | BSD/MIT | 审批 Diff 与长列表复用 |

## Freefall 集成借用决策（2026-12-16）

研读对象：walidboulanouar/freefall（GitHub 连接器只读研读，未运行其
安装脚本/二进制，未整仓 vendoring）。许可证 MIT；活跃度：仓库持续
提交（main 分支多模块演进：brain/decide/mcp/server/clients），含
BENCHMARKS 与测试；契合度：其「语音+屏幕实时电脑操作」与本项目
「商家后台浏览器操作」同属 computer-use，但本项目已有工具网关/
审批/证据/预算体系，故只借设计模式、薄适配接入既有体系。

| Freefall 模式 | 借/不借 | 本项目落地 |
|---|---|---|
| dry-run 默认安全门（Config.dry_run=True，CLI 须 --live 且确认才真执行，DryRunOnly 异常） | 借 | run 级 dry_run 标志贯通 supervisor：commit 工具只产 dry_run_preview artifact 零副作用；browser.click/fill 的 dry_run 预览返回计划与预期效果 |
| planner+decider 两级分工（provider 规划 + decider 快速决策，含 local 离线启发式回退） | 借 | PLANNER_MODEL/DECIDER_MODEL 配置项；_role_client(planner/decider)，decider 做工具选择小步，未配置时 single_model_fallback 诚实标注，记账沿用既有 usage 口径带 model_role |
| 流式动作+每步帧观察（brain loop 帧环 wait_for 下一帧确认效果） | 借（形态） | 每步动作前后截图取证落 evidence（sha256 关联 run/tool_call），动作后回读 snapshot 确认 |
| 代码级安全门（发送/删除/付款/密码前确认） | 借 | 映射既有 side_effect 分级：browser.open_page/snapshot/preview=read，click/fill=commit+approval_required，经 tools_robust 网关审批门 |
| Esc 两次全停 | 借（映射） | browser_tools interrupt 注册表 + 既有 pause/cancel 控制面 |
| MCP server（FastMCP，外部 Agent 经同一安全门驱动） | 借（对齐） | BROWSER_MCP_DESCRIPTORS 与 connectors MCP 描述符同格式暴露，annotations 标 side_effect/approval/safety_gate，同一网关执行不另开通道 |
| SwiftUI 桌面端/语音/STT/屏幕捕获 | 不借 | 本项目为 Web 商家运营台，无桌面端与语音场景；引入即重复造轮子且扩大攻击面 |
| 桌面二进制/DMG/安装脚本 | 不借（红线） | 安全边界禁止运行；仅只读研读 |
| 自主全桌面操作（任意应用） | 不借 | 数据红线：仅商家授权域名白名单（BROWSER_ALLOWLIST_DOMAINS），不绕登录墙/验证码/伪造账号，登录态由用户提供 storage_state 文件 |

浏览器驱动选型：Playwright 官方（Apache-2.0）同步 API 薄适配
（requirements 声明、惰性导入，未装返回 needs_config）；browser-use
（MIT）为 LLM 自主浏览框架，与既有工具网关/审批体系重叠且自主性
过强，不引入其运行时，仅借其 indexed elements 的 ref 交互形态
（自研薄实现于 PlaywrightDriver.snapshot）。未复制 Freefall 源码；
模式借鉴处已在 browser_tools.py 头注释署名。

### Freefall 深度集成补充（2026-12-16 深度轮）

用户强调重点集成、深度而非浅借鉴。本轮深度研读其 decide/
safety/brain/mcp/providers/clock 模块后补齐（映射表见
docs/codex-workbench-freefall.md）：

| Freefall 机制 | 深度落地 | 与首轮差异 |
|---|---|---|
| Decider 类型化问题契约（predicate/choice/score + 答集校验 + MalformedDecision 失败关闭） | `decide()` 统一入口：结构化 JSON 校验（完整/类型/越界）、畸形回复失败关闭（风险按高、分诊转人工、路由保序）、超时丢弃迟到答案走启发式 | 首轮只有工具选择小步；本轮三类判断（路由/风险分级/审批分诊）全走同一契约 |
| SafetyGate 顺序与 floor/fast_path（阈值 0.6、超时 2.5s、目标名地板） | `decider_risk_grade`：规格基线+目标/参数风险词地板（只扫目标不扫描述样板）+decider 分取 max；高风险增强审批且禁用会话授权自动放行；fast_path 映射 fast_track/fast_allow（后者商家 opt-in） | 首轮只有 side_effect 静态分级；本轮动态分级决定审批强度 |
| Brain loop 帧环与 step_done（Frame seq、wait_change_after、再观察确认） | 浏览器帧环（frame_seq+sha256 哈希链、tool.progress 帧引用）+ `browser.loop` 观察→动作→再观察；LoopEngine 步末 step_done 判定（咨询性，证据门为准） | 首轮只有前后截图；本轮帧序可回放、链可校验、循环成工具 |
| KillSwitch 端到端（Esc 全停、迟到动作不触发写） | run 取消令牌回调中断浏览器会话 + 写动作前复检 + 迟到丢弃（commit 记 unknown） | 首轮中断注册表与控制面并行未打通；本轮取消即中断 |
| MCP server 同门暴露（FastMCP 工具面与站内同一安全门） | `connectors/mcp_server.py` stdio JSON-RPC：tools/list 带 safety annotations，commit 调用落待审批（预览+分级+分诊）不直接执行，批准后经审批引擎原子执行 | 首轮只有描述符对齐；本轮真实 MCP server 且有审批拦截测试 |
| 离线 fake decider/provider 测试方式 | FakeDeciderClient（脚本化答案/模拟延迟/畸形回复）覆盖路由/分级/分诊/超时/失败关闭 | 新增 `tests/test_freefall_deep.py` 27 项 |

未落地项及原因（诚实标注）：Decisions API/Jev/Nemotron 后端
（无服务/key，structured 路径覆盖）、连续屏幕流变化门（按需
取帧足够）、逐行命令即时执行（计划须先授权校验）、六时钟
独立遥测表（以 latency/duration/帧时间戳近似）、语音/桌面端/
坐标车道（无场景）。

### Freefall 连接器集成（2026-12-16，Agent 体验重做线 A）

用户要求把 Freefall 做成工具注册表里的正式工具/连接器（不再只
借模式）。研读其 `src/freefall/mcp/__init__.py`（FastMCP，9 工具：
observe/run_task/task_status/tasks/act/point/decide/stop/set_mode；
stdio `freefall mcp` 与 Streamable HTTP `freefall mcp --http
127.0.0.1:8766` + Bearer token）与 `commands.py` 行命令语法后，
以**协议接入**集成（MIT，未复制源码、未运行其安装脚本/二进制，
Freefall 由用户在 Mac 自行安装）：

| 项 | 落点 |
|---|---|
| MCP 客户端（stdio 子进程无 shell / HTTP 回环+令牌） | `backend/app/connectors/freefall_connector.py`（FreefallMCPClient，initialize/tools/list/tools/call） |
| 工具面（11 工具：health/observe/preview/act/point/run_task/task_status/tasks/decide/stop/set_mode） | 结构化白名单动作→Freefall 行命令（click/type/press/scroll/元素 #N 等）；不生成 say/copy/绘图动词，无任意命令通道 |
| 治理对接 | tools_robust 网关（权限域/审计/超时）；commit 工具 approval_required 不可绕；应用/域名白名单；dry-run 预览零副作用；动作前后截图证据（sha256 帧链）；agent_cancel 取消联动 freefall_stop |
| 管理端配置 | `agent_admin` freefall_governance/update/test（gov_config 落库+版本历史）：启用/传输/命令或地址/两级模型映射/风险地板/应用+域名白名单/模式门控；前端运行治理新增 Freefall Tab |
| needs_config | 未装/未配/不可达诚实返回 needs_config/unreachable + 安装指引（`docs/connectors/freefall.md`），运营端状态可见 |
| 验收 | 协议级假 MCP server（按 Freefall 工具 schema 应答，自研重写）全链路：注册→健康→配置版本→dry-run→审批→执行→证据；真实 PG 跑绿（`tests/test_freefall_connector.py` 23 项）。真实联调条件：Mac 装 Freefall 后填 MCP 命令/地址即可 |

借用决策：Freefall 本体以协议接入（运行时由用户安装），本项目
只写 MCP 客户端薄适配与治理层；其 SwiftUI 桌面端/语音/STT 仍
不借（无场景）。测试假 server 的工具面/语法对齐 Freefall 仓库
（MIT，署名见测试文件头）。

## Codex 式工作台前端借用决策（2026-12-16）

| 项目 | 许可证/活跃度 | 契合度 | 决策 |
|---|---|---|---|
| assistant-ui/assistant-ui（@assistant-ui/react 0.15.40） | MIT；约 13.6k 星，2026-12 仍频繁发版；peer react ^18\|\|^19 与本项目 React 19.3.1 兼容 | 高：external-store runtime 正好适配本项目领域事件流（seq 保序、计划、审批、证据、steer） | 直接集成。useExternalStoreRuntime + Thread/Message/Composer 原语承载对话流、工具行、ToolGroup 折叠、流式光标、Web Speech 听写；自研薄适配层 AssistantChat.tsx（RunViewState→ThreadMessageLike 映射）。一处偏离：其队列 steer 语义与后端即时 steer 不符，发送用 submitMode="none" 直达后端。代价：工作台路由 chunk gzip 23.2kB→137kB（路由懒加载） |
| dgesteves/signoff-ui | MIT v0.14.1；2026-10 创建约 17 星；peer 依赖 ai ^6\|\|^7 + @assistant-ui/react | 中：DiffReview 为文件 hunk 级 accept/reject，与本项目「产物版本/hash 绑定整单批准」契约不匹配 | 借交互模式不借包：统一 Diff（行号+等宽+增删计数、统一/并排切换）、批准范围分段控件（仅本次/本线程同类工具）、键盘 Y/E/N、风险徽标与影响范围行。理由：peer 依赖链重且语义不匹配 |
| formulahendry/acp-ui | MIT，约 520 星 | 低：Vue+Tauri 技术栈无法集成 React 组件 | 借呈现模式：会话列表时间分组（今天/昨天/更早）、运行中呼吸状态点、模式/模型 pill、工具紧凑行 |
| Vercel AI SDK UI（@ai-sdk/react） | Apache-2.0，活跃 | 中：UI Message Stream 协议与本项目领域事件流不匹配 | 未采用：assistant-ui external-store 适配成本更低、语义更贴 |

视觉对齐 Codex App 蓝本 + assistant-ui 设计语言：克制浅色、细边框+
微阴影、8px 间距体系、三档排版、等宽字体仅工具参数与 diff、工具行
hover 展开、状态点呼吸动画、空状态与骨架屏、移动端抽屉边栏。未复制
Codex 商标/图标/专有素材。

## 数据拉取集成与真实性硬门借用决策（2026-12-16）

用户要求：数据拉取查 GitHub 项目集成保证数据真实。父代理铁律核查
后选定两项，本线落地如下（未复制第三方源码，均为包依赖/模式借鉴）。

| 项目 | 许可证/活跃度 | 契合度 | 借了什么 | 没借/禁用 |
|---|---|---|---|---|
| unclecode/crawl4ai | Apache-2.0；约 89k 星；持续发版（0.6+ 线，2026-12 仍活跃） | 高：LLM 友好网页抓取+结构化抽取（JsonCssExtractionStrategy/CSS schema、markdown 生成），正补「公开商品/竞品/榜单页无 API 时的数据拉取」缺口 | pip 依赖集成（requirements `crawl4ai>=0.6.0,<1.0`，惰性导入）：AsyncWebCrawler + JsonCssExtractionStrategy 通用商品卡片 schema 作抽取层；自研薄适配层（backend/app/sources/crawl4ai_source.py）负责 URL 安全门/robots/限流/证据标注/落库缓存，接入既有 sources 注册与 domestic_price 回退链 | 其 stealth/undetected 浏览器模式、代理与指纹相关配置一律不启用：BrowserConfig 只设 headless+明示 UA；不绕登录墙/验证码/反爬，检出即拒绝 |
| browser-use/browser-use | MIT；约 123k 星；活跃维护 | 中：LLM 自主浏览 Agent 框架，与本项目既有工具网关/审批/证据体系重叠，自主性过强，不引入运行时 | 仅借交互模式（自研薄实现于 browser_tools.py，BROWSER_POLICY 机器可读清单）：indexed elements（元素 index+ref 稳定引用）、元素签名失效校验（页面变化后旧 ref 拒绝）、动作规划（browser.plan 先规划逐步预期效果、commit 步标审批）、每步观察回读；快照强化 tag/type/可见性/禁用态，密码值掩码、href 脱敏 | 禁用清单（红线）：stealth/指纹伪装、过 bot 墙、验证码破解、代理轮换、UA 伪装、登录墙绕过；浏览器工具仍只用于公开页面与用户授权商家后台（白名单+审批门控不变） |

真实性硬门（自研薄层，无成熟项目覆盖本项目证据等级口径）：
证据分 api_direct（API 直连）/ web_extracted（网页抽取·待核验）/
merchant_config / manual_import / demo 五级（sources/evidence_truth.py）。
抽取证据带 source_url+fetched_at+content_hash+置信度+抽取方式标记；
结论硬门：无真实证据不结论；含关键数字的独立证据不可溯源不采信；
网页抽取证据无已核验独立源交叉时不支撑 go（结论等级标注待核验，
候选层最高 watch）。回归测试见 backend/tests/test_crawl4ai_source.py
（无证据不结论 / 单抽取源不 go / 交叉核验放行 / 数字溯源）。

联调条件：本机未装 crawl4ai 时逻辑层以 fake fetcher 全绿，真实抓取
路径标 needs_config；联调需 pip install crawl4ai + crawl4ai-setup
（装浏览器）+ 配置 CRAWL4AI_ALLOWLIST_DOMAINS 与
CRAWL4AI_SEARCH_URL_TEMPLATES 后对白名单公开页实抓复验。

## Agent 记忆系统借用决策（2026-12-16，线6）

研读对象（GitHub 连接器只读研读，未运行安装脚本，未整仓 vendoring）：

| 项目 | 许可证/活跃度 | 契合度 | 决策 |
|---|---|---|---|
| mem0ai/mem0 | Apache-2.0；约 70.5k 星，2026-12-16 仍更新（连接器核查） | 高（记忆层定位一致），但默认管线强依赖 LLM 提取与自有向量存储配置 | 借模式不引入运行时：提取→更新决策（ADD/UPDATE/DELETE/NOOP）、按 owner 作用域、元数据过滤；提取改规则+结构化字段优先（无 LLM 也能工作），存储落既有 PG/pgvector |
| letta-ai/letta | Apache-2.0；活跃（MemGPT 谱系） | 中：core/archival 分层契合商家画像，但其 Agent 运行时与本项目编排重叠 | 借分层模式：类目/成本/偏好=常驻画像（计划阶段优先注入+召回加权），决策/否决/结论=可检索归档（按语义召回） |
| langchain-ai/langgraph（Store） | MIT；活跃 | 高：namespace/key/value + 语义检索契约与既有 LangGraph 编排同源 | 借存储契约形态：(owner_id, category, mem_key) 三元组、冲突以最新为准、引用带来源与时间 |
| getzep/zep | Apache-2.0；活跃 | 低：时序知识图谱需图数据库与额外服务，单商家规模过重 | 不引入；仅借「事实被新事实取代」的 superseded 语义（旧记忆保留审计、不再召回） |

落地（薄适配，自研仅记忆域逻辑）：复用既有 `db.conn` 双模式与
`agent_memory_rules.should_write_memory` 门控（verified/receipt/correction）；
向量表 `merchant_memory_vectors` 沿用 `knowledge_vectors` 的
vector(512)+HNSW 模式（embedding 模型可用时索引，无模型时确定性
关键词+2-gram 召回并诚实标注 recall_method）。新增红线：敏感字段
（密钥/令牌/身份证号/银行卡/私钥/JWT）写入时拦截并记审计；记忆引用
必须带来源线程与时间且明示「非业务证据」。未复制第三方源码。

## Agent 体验重做 UX 借用决策（2026-12-16，线3）

背景：用户实测判定工作台「只是页面做的像」，要求学习官方 Agent 的代码与呈现。
调研全文见 `docs/agent-ux-research.md`。本轮按「能直接集成的直接集成、能移植的移植并署名」落地：

| 来源 | 借用方式 | 许可证 | 落到哪 | 说明 |
|---|---|---|---|---|
| assistant-ui/assistant-ui `@assistant-ui/react@0.15.40`（2026-12-16 核查 npm latest 即 0.15.40，锁定版即最新，React 19 兼容，无需升级） | **直接集成**（既有包依赖，本轮用满官方机制） | MIT | `frontend/src/components/agent/AssistantChat.tsx` | 工具渲染走官方 `makeAssistantToolUI` 按工具名注册 Tool UI 渲染器（`ToolCallMessagePartProps`），未注册工具走同款 ToolCard 兜底；分组走官方 `MessagePrimitive.GroupedParts`（groupBy 路径 + GroupPart 的 status/counts/timing），reasoning+tool-call+反思/Critic/证据归入 group-thought（ChainOfThought 语义）；数据段走 `makeAssistantDataUI` 注册命名渲染器；等待指示走 GroupedParts 官方 `indicator` 槽；Viewport 用官方 `scrollToBottomOnRunStart/OnThreadSwitch` + ScrollToBottom；Composer 用官方 ComposerPrimitive。薄适配层只做事件→parts 映射与人话派生（`toolHuman.ts`）。注：`makeAssistantToolUI` 在 0.15.40 已标记 deprecated（官方建议 toolkit entry 的 render），当前版本仍可用，后续升级时迁 toolkit 注册形态 |
| openai/codex@`1d81b7db0f9f5e63556f922043a321676a1ae1a7`（2026-12-16 HEAD，GitHub 连接器实读 `sdk/typescript/src/items.ts`、`plan_tool.rs`、`request_user_input.rs`、`status_indicator_widget.rs`） | **移植呈现结构**（模式级移植，署名注释在文件头含提交号） | Apache-2.0 | `RunStatusLine.tsx`、`PlanView.tsx`、`QuestionCard.tsx` | 单行状态行结构+耗时格式 `fmt_elapsed_compact`（0s/1m 00s/1h 00m 00s）移植自 `codex-rs/tui/src/status_indicator_widget.rs`；计划清单原地更新与增量标注移植自 `history_cell/plans.rs` + `plan_tool.rs`（update_plan 极简清单、只说增量）；提问答后固化为结果条目（Questions answered/total）移植自 `history_cell/request_user_input.rs`。Rust TUI 代码不可直接集成，移植的是结构、格式与契约，未逐字复制源码 |
| Claude Code（Agent SDK 官方文档 https://code.claude.com/docs/en/agent-sdk/user-input ，2026-12-15 更新） | **借数据契约**（按其结构实现） | 文档公开（模式借鉴，无代码复制） | `QuestionCard.tsx`、`runReducer.ts` 的 `parsePendingQuestion` | 提问数据形态对齐 AskUserQuestion：questions[]（question/header≤12 字/options 2-4 项 label+description/multiSelect）+ Other 自由文本即答复值；执行真暂停、答完原地续跑。审批六回应（批准/改后批准/批准并记住/拒绝/建议替代/转向）由既有 ActionApprovalCard + GrantsPanel 承接（拒绝反馈文本覆盖「建议替代」） |
| Qoder Quest（闭源产品，官方文档 docs.qoder.com/user-guide/quest/overview + 公开资料；GitHub 无官方开源 UI 组件可集成） | **借模式** | 专有（仅模式） | `QuestionCard.tsx`、`AssumedBanner.tsx`、`RunStatusLine.tsx` | 需求澄清多选题卡（2-4 项+推荐徽标+Other）；默认答案自动采用三通道（自动选默认/手动选择/跳过）→「按推荐继续」+超时自动填充明示条+「改一下」steer；任务状态四态 Action Required → 状态行「等你回答/等你批准」；to-do 实时更新 → 计划同屏推进 |
| OpenHands / Cline / Cursor | 借模式 | MIT / Apache-2.0 / 专有（仅模式） | `QuestionCard.tsx` 入镜逻辑、`ActionApprovalCard.tsx` | 暂停点主动入镜（OpenHands Agent 推视图思想）；逐动作审批卡预览+理由+改后批准（Cline）；Plan 先问后做（Cursor） |

明确不借：Codex/Claude 的终端键盘全集与 TUI 渲染层、OpenHands 六标签 IDE 工作区、任何原始思维链展示（只呈现执行摘要）。

## 自我更新流水线集成（线 B）

| 层 | 采用项目 | 许可证 | 集成方式 | 明细 |
|---|---|---|---|---|

<!-- self-update:prop_e239323a3296 -->
| 自我更新·工具与协议 | tkem/cachetools | MIT | 包依赖 cachetools 8.0.5 | 自我更新流水线提案 prop_e239323a3296，沙箱证据见管理端「自我更新」 |
<!-- /self-update:prop_e239323a3296 -->

## 替代路线引擎借用决策（2026-12-16，韧性轮线 1）

目标：任务任一步失败/证据不足/工具不可用时自动生成并尝试替代
路线（换数据源/换工具/换查询策略/换执行策略/换模型角色），
路线切换发 route.switched/attempted/exhausted 事件，全部穷尽才
有界收尾。落地：`backend/app/agent_routes.py`（路线规划+执行器），
证据修复（agent_evidence_repair）整合为路线类型之一（旧
evidence.repair_attempted/repaired 事件继续发出）。

| 候选 | 许可证/活跃度 | 借/不借 | 本项目落地 |
|---|---|---|---|
| LangGraph（langchain-ai/langgraph）条件边 add_conditional_edges、重试环、recursion_limit 有界终止、RetryPolicy | MIT；活跃（1.x LTS，持续发布） | 借模式，不引入运行时 | 「状态（缺口/失败）→ 条件选路 → 尝试 → 回到充分性判定」的确定性环（RouteExecutor.run）+ 全局尝试预算 max_total_attempts 与 deadline（recursion_limit 映射）；本项目运行底座（run store/事件流/审批/预算）与 LangGraph 图运行时重复，引入第二套运行时会双写状态，故移植模式；项目其它图（agents/graph 等）已用 LangGraph 本体 |
| Semantic Router（aurelio-labs/semantic-router）Route 打分 + score_threshold 选路、无路可走返回 None | MIT；活跃（1.x 校准置信度线持续提交） | 借模式，不引入运行时 | 确定性收益/成本打分 score_route（expected_gain × 触发匹配 ÷ 成本因子）+ MIN_ROUTE_SCORE 阈值过滤低收益路线；路线触发是结构化缺口分类（9 类 GAP）而非自由文本意图，embedding 路由只会引入模型依赖与不可解释打分，故不引入其运行时 |
| tenacity（进程内重试） | Apache-2.0 | 不借（既有结论延续） | 单工具退避重试已由 tools_robust 承担；跨数据源/跨工具绕行是路线层问题，tenacity 覆盖不了选路与收益评估 |
| Crawl4AI（既有集成） | Apache-2.0（既有） | 复用 | 换数据源路线「国内源（公开抽取链路）」经 selection.analyze 的 Crawl4AI 公开页抽取源取证，证据带 source+data_time+hash 硬门不变 |

未复制上述项目源码；模式借鉴已在 agent_routes.py 头注释署名。
自研部分（无成熟项目覆盖）：路线收益/成本口径与商家证据硬门
绑定、路线事件契约（route.*）、与 evidence_repair 旧事件的
兼容映射——成熟路由库均不提供证据门与审批语义，需薄自研。

## 工具调用优化借用决策（2026-12-16，Agent 韧性轮·线3）

| 层 | 采用 | 许可证/依据 | 集成方式 |
|---|---|---|---|
| 语义路由 | Semantic Router（aurelio-labs/semantic-router）模式 | MIT（GitHub 核查：活跃维护、3.9k+ stars、FastEmbed/HF/OpenAI 多编码器） | 借「Route=目标+示例话术、编码→余弦→阈值、混合稀疏+稠密」模式；**不引入其运行时**——本项目已有 fastembed+bge-small-zh-v1.5（512 维）与 pgvector 设施，重复引入编码栈即重复造轮子。薄适配于 `backend/app/agent_tool_routing.py`：工具描述+能力标签+参数名即 route 话术，编码复用 knowledge 的 fastembed 单例，不可用时确定性哈希 n-gram 兜底并诚实标注 method；叠加历史成功率贝叶斯加权（Beta(2,2) 先验，落库统计） |
| 工具评测 | ToolBench/ToolLLM（OpenBMB/ToolBench）评测模式 | Apache-2.0（GitHub 核查：ICLR'24，工具检索+ToolEval） | 借评测模式：工具选择命中率/参数一次成功率/平均调用数，单工具与多工具场景分开测；未复制其代码与数据，任务集为 CommercePilot 真实工具面 10 条标注任务（`TASK_SET`），结果落 `backend/evidence/agent-resilience/tool-metrics.json` |
| 并行/单飞 | asyncio + concurrent.futures（标准库） | PSF | 同一步无依赖 read/draft 并发、单飞去重、结果保序；commit 永不入并行组（审批门不变） |
| 结果压缩 | 自研薄层 | 无成熟项目覆盖核查：通用摘要库（sumy 等）面向自然语言文本，不保结构化关键字段与证据溯源（来源/时间/哈希）硬门 → 自研结构感知压缩（关键字段+溯源字段强制保留+自检回填，原文 blob 落库可回查，压缩率/保留率可测） | `compress_result` |

## 执行韧性轮借用汇总（2026-12-16，线5 汇总）

本轮（单路阻断→替代路线引擎）各线借用决策汇总如下，细节见各线
章节；线2（思考/推理优化）借用记录由其线补齐后协调者合并本表。

| 线 | 借用要点 | 章节 |
|---|---|---|
| 线1 路线引擎 | LangGraph 条件边/重试环/recursion_limit 模式（不引入运行时）、Semantic Router 打分+阈值模式、Crawl4AI 复用；tenacity 不借 | 「替代路线引擎借用决策」 |
| 线3 工具调用优化 | Semantic Router 模式（复用 fastembed+pgvector，不引入运行时）、ToolBench 评测模式、asyncio 并行/单飞、结果压缩自研薄层 | 「工具调用优化借用决策」 |
| 线5 管理端与文档 | 无新增第三方依赖：管理端面板复用既有治理配置版本机制（GovConfigMeta+影响预检+审计）与共享组件（MetricCard/DataTable/SectionCard）；运营端路线条目复用已集成的 assistant-ui `makeAssistantDataUI` 命名渲染器与 `toolHuman` 人话层模式（与 v20 体验轮同一借用，不重复登记）；指标口径对齐线3 ToolBench 模式（命中率/参数一次成功率带分母） | 本节 |

自研部分（无成熟项目覆盖）：路线收益/成本口径与证据硬门绑定、
route.* 事件契约、绕路决策审计聚合与路线策略治理（管理端只治理
不执行业务）——成熟路由/治理框架均不提供本项目证据门与审批语义，
薄自研。未复制第三方源码。

## 思考能力优化借用决策（2026-12-16，Agent 韧性轮·线2）

研读对象：LangGraph reflection 模式（langchain-ai/langgraph 官方
reflection 教程：generate→reflect→revise 循环）、Reflexion
（Shinn et al. 2023, arXiv:2303.11366，语言化自我反思+反思
记忆）、Plan-and-Execute/ReWOO（计划先行+计划自检形态）。
许可证：LangGraph MIT；Reflexion 为论文方法（官方实现 MIT）。
契合度：三者均为「模式/方法」而非可直接嵌入的运行时——本项目
已有 Supervisor/LangGraph 骨架与证据/审批硬门，引入其运行时会
与既有执行面重叠，故只借设计模式、确定性薄实现（离线可测，
LLM 规划路径产出的计划同样过思考层自检），未复制第三方源码。

| 模式 | 借/不借 | 本项目落地（backend/app/agent_thinking.py） |
|---|---|---|
| LangGraph reflection 循环（生成→反思→修订） | 借（形态） | 步末结构化反思 `reflect_step`：缺什么（具体证据种类）/哪条路线补（线1 `agent_routes.ROUTE_KINDS`）/置信度（0-1 带依据）→ 驱动补查/纠错/重规划，非一次性结论 |
| Reflexion 反思记忆（语言化反思持久化、失败后修正策略） | 借（形态） | 断言登记表 `ClaimRegistry` + 假设登记表 `AssumptionRegistry`：前步结论可核查登记，新证据冲突触发 `reflection.correction` 并修订断言（旧值留 history）；假设推翻触发 `assumption.refuted` + 受影响步版本化重规划 |
| Plan-and-Execute 计划自检 | 借（形态） | `evaluate_plan`/`improve_plan`：子问题覆盖自检（多域子问题全域覆盖）、依赖语义校验（结论依赖取证/commit 依赖审查/必需证据可生产）、粒度与复杂度匹配、拓扑分层并行机会标注、跨域组合补步 |
| ReWOO 证据变量拼接（后步引用前步产出） | 借（形态） | 证据链：计划期 `plan_evidence_chain` 声明每步消费/产出证据种类，执行期 `consumed_evidence_ids` 以真实 evidence_id 拼接，草稿产物显式引用上游证据 |
| Reflexion/LangGraph 运行时与模型自报置信度 | 不借 | 置信度为确定性加权（独立来源/覆盖/时效/假设/冲突，依据逐项明示），不采模型自报分数；不引入新运行时依赖 |

自研部分（无成熟项目覆盖）：商家域子问题拆解与覆盖口径、证据
种类词表与缺因→线1 路线映射、断言冲突判定（符号翻转/毛利门槛
跨越/容差）、假设验证谓词与重规划边界（步边界信号+上限防
循环）——成熟反思框架均不提供本项目证据硬门/审批语义与商家
域口径，薄自研于既有 Supervisor。测量：10 任务集（跨域组合+
模糊任务）基线 vs 优化开关对比落
`backend/evidence/agent-resilience/thinking-metrics.json`。

## 丝滑度对标借用决策（2026-12-17，Agent 丝滑度轮）

研读对象：openai/codex（Apache-2.0，Rust；协议文档与源码结构）、
OpenAI Agents SDK openai-agents-python（MIT）。研读报告：
docs/research-codex-smoothness.md、docs/research-agents-sdk-smoothness.md；
审计与方案：docs/agent-smoothness-audit.md、docs/agent-smoothness-plan.md。
两者均无可直接复制的代码（Rust 实现 / 与 Responses 数据模型耦合），
全部按模式重写，借契约与机制；对应文件头注明借鉴来源。

| 机制 | 来源 | 本项目落地 |
|---|---|---|
| Item 三段生命周期（started→delta→completed，completed 权威） | Codex app-server 协议 | plan/tool/conclusion 事件带 item_id；plan.preview/step_added 增量、plan.created 权威覆盖；conclusion.delta 分节、conclusion.emitted 收尾 |
| SQ/EQ 事件通道 + 单队列定序 | Codex protocol.rs / Agents SDK RunResultStreaming | agent_event_bus 进程内 pub/sub，emit 后即时推送，DB 真源+seq 重放 |
| 等待显式状态广播 | Codex ThreadStatus active_flags | plan.phase 里程碑 + message.status 4s 带真实 phase，状态行事件驱动 |
| 工具输出增量回显 | Codex commandExecution/outputDelta | tool.progress 2s 周期（阶段+已耗时+真实子进度） |
| 分层可见重试 | Codex StreamError{retry_attempt} | tool.retry 事件（attempt/原因/退避），工具卡原地徽标 |
| 工具失败自愈 | Agents SDK failure_error_function | 既有路线引擎（失败转路线尝试），本轮补可见性与并行尝试 |
| Guardrail 并行/逐节放行 | Agents SDK guardrails 并行模式 | Critic 逐 claim 放行 conclusion.delta（拦截节不发） |
| 帧率限流/渲染合并 | Codex TUI frame_rate_limiter | 前端 rAF 帧合并派发（一帧一次渲染） |
| 快照续跑 | Agents SDK RunState / Codex rollout 重放 | 快照先行渲染 + seq 尾补放 |
| 推理摘要流填充规划期 | Codex reasoning summary delta | Qoder 非流式无 token 流：以真实里程碑+确定性骨架预览（明示草稿）填充，不造假流 |
| 上下文压缩双阈值 | Codex compaction | 不借（本轮范围外；证据折叠已有压缩机制，留待后续） |
| Codex/SDK 运行时本体 | — | 不借：与既有 Supervisor/LangGraph 执行面及证据硬门重叠，只借机制 |

自研部分（无成熟项目覆盖）：SSE 无名帧全量接收（消除注册表漏登记
的本项目特有缺陷）、商家域规划里程碑文案与骨架预览模板、路线组
聚合呈现、证据计数状态行——薄自研于既有事件管线。

## 数据源全接通轮借用决策（2026-12-17，证据不足清零 B 线）

全量盘点 36 源逐源活体实测，健康矩阵见 docs/data-source-health-matrix.md。

| 项 | 采用 | 许可证/活跃度 | 集成方式 | 实测 |
|---|---|---|---|---|
| 汇率 | lineofflight/frankfurter（ECB 参考汇率）+ ExchangeRate-API open 备用 | 开源/免密钥无配额，2026 活跃 | 公开 API 薄客户端 connectors/fx.py，6h 缓存，带 content_hash 落库 | USD→CNY 6.7118（2026-12-16），1784ms |
| 节假日 | NateScarlet/holiday-cn | MIT，持续更新 | 公开 JSON 薄客户端 connectors/holiday_cn.py（jsDelivr+GitHub raw 双源），7d 缓存 | 2026 年 39 条，745ms |
| Crawl4AI 真装包 | unclecode/crawl4ai 0.9.6（既有借用，本轮装包落地） | Apache-2.0 | pip 依赖+Chromium；修复代理隧道（proxy_config+CRAWL4AI_PROXY_URL 链式代理 tools/crawl4ai-chain-proxy.py）、fake-IP DNS 误杀、商品卡选择器覆盖 | books.toscrape 20 条抽取（web_extracted）；sspai 抓取通；苏宁验证码墙如实拒绝 |
| SMZDM 实例修复 | RSSHub 公共实例 rsshub.ktachibana.party | AGPL-3.0 独立服务调用 | 公共实例清单增补实测可用实例置首位 | 宠物喂食器好价带价复测通 |
| Open Prices 修复 | 既有借用 | ODbL | 查价候选 5→10；探活词机制 probe_keyword=nutella | nutella 1 条带价，探活 connected |

新源候选（未接，优先级见健康矩阵）：GDELT 全球新闻 API（P1，免费
限速）、RSSHub 自托管（P1，行动卡）、omkarcloud/amazon-scraper
（P2 评估）、Filtmall（P2 观察）。红线拒绝维持：登录态/指纹伪装
类采集项目不借用。自研部分均为薄适配（请求/解析/缓存/探活），
无自研采集方法。

## GDELT 全球新闻源借用决策（2026-12-17，证据不足清零·数据面线）

| 项 | 采用 | 许可证/活跃度 | 集成方式 | 实测 |
|---|---|---|---|---|
| 全球新闻舆情 | GDELT Project DOC 2.0 API（api.gdeltproject.org） | 公开免费 API，免密钥；限速 1 次/5s/IP（超限 429）；GDELT 持续运营（15 分钟级全球新闻更新） | 公开 API HTTP 薄客户端 backend/app/sources/gdelt.py：5s 全局节流 + 30min 落库缓存（cache_layer）+ 429 退避重试一次；注册 sources/registry.py（gdelt-news，tier A）并接入 public_sources 热点刷新落证据池；每条带 source/data_time/content_hash，证据等级 api_direct | 2026-12-17 实测：共享出口 IP 先多次 429/超时（间隔 6–180s、响应 11–21s，疑出口被共享流量打满，期间状态如实 failed），节流窗口恢复后真请求 200 成功：25 条真实新闻，延迟 26450.8ms，刷新落库 25 条证据（source/data_time/content_hash/api_direct 齐全），注册表 connected |

借用决策：GDELT 为公开 API 直连（无成熟封装库需引入，httpx 薄
客户端即最薄适配）；自研仅节流/缓存/解析/探活。红线：不绕限流
（节流退避而非换 IP/多账号），不伪造 connected。候选清单中
GDELT 一项自此由「未接」转为「已接通」。

## 思考链连贯性轮借用决策（2026-12-17，后端核心线）

| 项 | 采用 | 许可证 | 集成方式 |
|---|---|---|---|
| 推理摘要流式呈现 | Codex（openai/codex）reasoning item 模式 | Apache-2.0 | 模式重写（不移植代码本体）：`reasoning.delta`（item_id 关联轮次）+ `reasoning.completed` 落权威全文，见 backend/app/agent_supervisor.py `emit_llm_stream`；非流式模型以确定性阶段摘要（`_stage_summary`）替代，不伪造推理 |
| 计划聚合更新 | Codex `turn/plan/updated` 模式 | Apache-2.0 | 模式重写：`plan.updated` 下发完整步骤状态表（step_id/title/status，含 degraded），前端计划卡单通道原地更新；`plan.revised` 补 human_summary 人话修订原因 |
| 工具结果回喂呈现 | Codex 工具结果回喂/结构化引用模式 | Apache-2.0 | 模式重写：plan.round/reflection.round 携带 based_on_evidence_ids + tool_result_refs（tool_call_id→evidence_ids），rationale 引用校验（不存在的引用剥离并记录），见 backend/app/agent_events.py `enrich_reasoning_refs` |

署名：以上三项为 Codex（Apache-2.0）设计模式的重新实现，未复制
其源码；事件命名与载荷形状为本项目自有契约（EVENT_CONTRACT_ALL）。

## Harness 对标重构轮借用决策（2026-12-18，段3 协调线）

| 项 | 采用 | 许可证/活跃度 | 集成方式 | Spike 实测 |
|---|---|---|---|---|
| 模型驱动循环运行时 | Qoder 官方 Python Agent SDK `qoder-agent-sdk`（驱动本机 qodercli 1.1.111） | 官方 SDK（PyPI 1.0.17 一带）；与既有 PAT 鉴权一致 | 直接集成：QoderSDKClient 温会话池 + include_partial_messages 流式消费；工具经 create_sdk_mcp_server 进程内 MCP 桥暴露；can_use_tool 作写审批第二道门 | token 级 text_delta 与 input_json_delta 实测可得；thinking 为加密 redacted_thinking（无 thinking_delta），思考可见性由模型 commentary 摘要承担；会话复用首字 2.08s（冷连接 21.4s）；total_credits 入预算账本 |
| CLI stream-json | qodercli `-o stream-json` | 官方 CLI | 不采用为流式通道（仅消息级事件、无 token 增量，spike 实测 6 行整包）；保留 `-o json` 旧调用作回退路径的单步 chat | 2026-12-18 spike：首行 16.9s、assistant 整包 26.5s，无增量 |
| 循环缰绳模式 | Codex run_turn（采样→派发→回喂→再采样）、update_plan 可见待办 | Apache-2.0 | 模式重写：计划降级为模型 update_plan 工具维护的待办；证据硬门/预算/Critic 改为循环缰绳与终局观察者 | 见 docs/research-harness-2026-12-18.md §1/§8 |
| 工具结果回喂 | Codex function_call_output 配对与截断管线 | Apache-2.0 | 模式重写：observation 经既有 compress_result 压缩后回喂；每调用必有输出（含失败结构化错误） | 同上 |

不借：Codex/Agents SDK/OpenHands/Aider 运行时本体（仅模式）；原始
思维链直通前端（Qoder thinking 本为加密块，呈现层只用模型产出的
推理摘要文本）。旧结论修正：此前「官方 SDK 面向 Agent 会话不适用
单步 chat，故用 CLI 脚本面」的取舍前提已变——本轮需求正是会话面
的流式与循环能力，SDK 转为首选，CLI `-o json` 降为回退。
