# Notion 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://developers.notion.com/reference（2026-12-14 核实）。

## 鉴权

Bearer Integration Token + 头 Notion-Version: 2022-06-28；基址 https://api.notion.com/v1

## 端点与能力

项目=数据库：POST /search；任务=页面：POST /databases/{id}/query、POST /pages（标题/状态属性名可配，默认 Name/Status）；评论 POST /comments

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

状态属性 Done/Completed→done；In progress→doing；其余 todo（属性名可配）

## 同步方式与限流

- 同步方式：Webhook + 轮询（both）：回调解析已实现（`handle_callback`，页面属性变更事件→回查状态），轮询兜底为主力；托管 MCP https://mcp.notion.com/mcp（OAuth）登记可选，不作服务端主通道
- 限流：官方限流约 3 次/秒/集成；429 退避重试。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `token` | Integration Token | 是 | 必填 | Notion 开发者后台创建内部集成后把数据库共享给该集成 |
| `title_prop` | 标题属性名 | 否 | 可选 | 任务数据库的标题属性，默认 Name |
| `status_prop` | 状态属性名 | 否 | 可选 | status/select 类型属性，默认 Status |
| `default_project_id` | 默认数据库 ID | 否 | 可选 | 在下方项目列表选择后自动填入 |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方 REST（@notionhq/client 为 JS 官方 SDK；Python 用 httpx 薄封装同一 REST）；托管 MCP mcp.notion.com 为 OAuth 交互通道，登记可选 | https://developers.notion.com/reference | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

候选 ramnes/notion-sdk-py（PyPI notion-client，MIT，httpx 底座）已评估：2025-09-03 data-source 模型变更期 API 面漂移，且统一重试/脱敏/注入式 MockTransport 需自有传输层，故不作运行时依赖；采用官方 REST 薄封装并在文档注明新版模型

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
