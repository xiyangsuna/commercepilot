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
