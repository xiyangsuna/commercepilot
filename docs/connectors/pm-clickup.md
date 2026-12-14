# ClickUp 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://developer.clickup.com/docs（2026-12-14 核实）。

## 鉴权

个人 token 头 Authorization: pk_…（非 Bearer）；基址 https://api.clickup.com/api/v2

## 端点与能力

层级 Workspace→Space→Folder→List→Task；POST /list/{id}/task、GET /task/{id}；评论 POST /task/{id}/comment

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

status.type=closed→done；其余按状态类型→doing/todo

## 同步方式与限流

- 同步方式：Webhook + 轮询（both）：事件 taskStatusUpdated 等，载荷以 task_id 为主需回查；托管 MCP https://mcp.clickup.com/mcp（仅 OAuth）登记可选
- 限流：约 100 次/分钟/token。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `token` | Personal Token | 是 | 必填 | ClickUp 设置→Apps→API Token |
| `team_id` | Workspace(Team) ID | 否 | 可选 | 留空则自动取第一个 workspace |
| `default_project_id` | 默认 List ID | 否 | 可选 | 在项目列表选择后自动填入 |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方 REST v2；官方 MCP mcp.clickup.com 仅 OAuth 交互通道，登记可选；无成熟官方 Python SDK，httpx 薄封装 | https://developer.clickup.com/docs | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

无成熟官方 Python SDK；采用官方 REST v2 薄封装

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
