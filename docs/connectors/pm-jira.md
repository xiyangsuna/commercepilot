# Jira 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://developer.atlassian.com/cloud/jira/platform/rest/v3/（2026-12-14 核实）。

## 鉴权

Basic email:API token；基址 {site}/rest/api/3

## 端点与能力

GET /project/search、/search?jql=；POST /issue（描述/评论用 ADF）；评论 POST /issue/{id}/comment

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

Done/Closed→done；In Progress→doing；其余 todo

## 同步方式与限流

- 同步方式：Webhook + 轮询（both）；官方 Rovo MCP https://mcp.atlassian.com/v2/mcp（仅 Cloud、OAuth 2.1 或管理员启用 API token）登记可选
- 限流：以 Atlassian Cloud 配额为准；429 退避重试。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `base_url` | 站点地址 | 否 | 必填 | Jira Cloud 站点或自托管地址 |
| `email` | 账号邮箱 | 否 | 必填 | Atlassian 账号邮箱（Basic 鉴权用户名） |
| `token` | API Token | 是 | 必填 | Atlassian 账号安全页创建 API token |
| `default_project_id` | 默认项目 Key | 否 | 可选 | 在项目列表选择后自动填入 |
| `issue_type` | Issue 类型 | 否 | 可选 | 默认 Task |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方 REST v3（社区 atlassian-python-api Apache-2.0 / jira BSD 均薄封装同一 REST，未引入）；官方 Rovo MCP 仅 Cloud+OAuth2.1，登记可选 | https://developer.atlassian.com/cloud/jira/platform/rest/v3/ | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

候选 atlassian-api/atlassian-python-api（Apache-2.0）已评估：requests 底座不可注入 MockTransport、传递依赖多、维护健康度偏低；jira 库（BSD）同理；采用官方 REST v3 薄封装

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
