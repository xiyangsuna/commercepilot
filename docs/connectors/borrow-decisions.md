# 连接器借用决策表（deep2-notify，2026-12-14 核实）

原则（用户定版铁律）：GitHub/官方开放平台有现成实现就直接集成，
自研只写薄适配层；每项自研须注明候选核查结论。核实渠道：GitHub
官方 MCP（search_repositories，star/最近更新）、PyPI 包元数据
（许可证/版本）、各平台官方文档。

## 采用清单（已集成）

| 平台 | 采用项目 | 仓库 | 许可证 | star/活跃（2026-12-14） | 集成方式 |
|---|---|---|---|---|---|
| Slack | slack_sdk 3.51.0（Slack 官方 SDK） | https://github.com/slackapi/python-slack-sdk | MIT | 4022★，2026-12-13 更新 | WebhookClient 发送（含官方重试处理器）+ Block Kit 模型 + SignatureVerifier 验签；薄适配做消息映射 |
| WhatsApp Business | pywa 4.7.0 | https://github.com/david-lev/pywa | MIT | 605★，2026-12-11 更新 | Cloud API 发送（文本/模板/交互按钮），httpx session 注入；回调验签按 Meta 官方文档薄实现 |
| Discord | discord-webhook 1.4.1 + cryptography 51.0.1 | https://github.com/lovvskillz/python-discord-webhook | MIT / Apache-2.0+BSD | 537★，2026-12-11 更新 | 发送/embeds 走 discord-webhook；Ed25519 验签借 cryptography；审批组件载荷按官方文档薄构建（库未覆盖 components） |
| 微信服务号 | wechatpy 1.8.18 | https://github.com/wechatpy/wechatpy | MIT | 4313★，2026-12-11 更新 | 模板发送 + access_token 缓存/重试；token 地址写死官方域名，重写 fetch_access_token 走配置基址 |
| 企业微信应用消息 | wechatpy 1.8.18 | 同上 | MIT | 同上 | enterprise 客户端 token/通用发送 + WeChatCrypto 回调验签解密；任务卡片载荷按官方文档薄构建 |
| Email | Python 标准库 smtplib + email | https://docs.python.org/3/library/smtplib.html | PSF | 官方标准库 | SMTP 发送与 MIME 全用标准库 |
| 配置加密 | cryptography Fernet | https://github.com/pyca/cryptography | Apache-2.0/BSD | 官方维护 | 连接器密钥加密落库（与模型配置线同口径） |
| 飞书（工具面登记） | lark-openapi-mcp（飞书官方） | https://github.com/larksuite/lark-openapi-mcp | MIT | 890★，2026-12-11 更新 | 登记为 Agent 工具面可选（MCP 注册表），通知推送仍走官方机器人 Webhook |

## 自研薄适配项（候选核查结论：无成熟项目覆盖）

| 平台/部件 | 查过的候选 | 不适用原因 | 本项目做法 |
|---|---|---|---|
| Telegram | aiogram 3.34.0（MIT，5973★）；python-telegram-bot 22.8（LGPL-3.0）；pyTelegramBotAPI 4.38.0（GPLv2） | aiogram 为 asyncio/aiohttp 异步框架，与同步连接器平面+可注入 httpx 传输契约不契合；另两家许可证不引入 | 按官方 Bot API 薄适配（sendMessage+inline keyboard+secret_token 验签），传输复用既有 http_client |
| Microsoft Teams | pymsteams 0.2.5（Apache-2.0，436★）；botbuilder（MIT） | pymsteams 仅旧连接器 MessageCard，通道已于 2026-05 退役；botbuilder 需 Azure Bot 注册+长连接，通知场景过重 | 官方 Workflows Webhook + Adaptive Card 薄适配，审批链接模式 |
| QQ 机器人 | qq-botpy 1.2.1（腾讯官方，MIT 分类，922★） | WebSocket 网关+aiohttp 异步框架，HTTP 层无同步入口，与同步平面+Webhook 回调模型不契合 | 官方 OpenAPI 薄适配（QQBot token 缓存），Ed25519 借 cryptography |
| 全局通知传输 | apprise 2.4.0（BSD-2-Clause，18064★，2026-12-13 更新） | 单向通知库：不支持审批卡片回调、平台原生卡片控制与平台错误码归一；本项目审批/运行记录需求超出其模型，引入仍需逐平台原生载荷构建 | 不作核心传输；逐平台官方 SDK/API 适配（结论记录于此） |
| 重试队列 | arq（已是项目依赖，Redis 队列）；tenacity 9.2.1（Apache-2.0） | arq 依赖 Redis 服务，单商家本地部署不保证可用；tenacity 为进程内重试，不覆盖持久化退避队列 | SQLite 投递账本+退避队列（notify_store），驱动函数可挂既有自动化调度 |
| 钉钉/飞书/企微/通用 Webhook | im-mcp（109★）、mcp-dingding-bot（12★）、钉钉 MCP 广场 | MCP 面向 Agent 工具调用，非通知推送通道；通知走官方机器人 Webhook 为平台推荐路径 | 既有官方 Webhook 实现平面封装；MCP 工具面登记可选 |

## 依赖登记（backend/requirements.txt）

cryptography==51.0.1、wechatpy==1.8.18、slack_sdk==3.51.0、
pywa==4.7.0、discord-webhook==1.4.1。借用代码均为包依赖引入，
未复制第三方源码进仓库；许可证声明见各包元数据与本表。
