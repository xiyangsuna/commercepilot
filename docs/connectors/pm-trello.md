# Trello 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://developer.atlassian.com/cloud/trello/rest/（2026-12-14 核实）。

## 鉴权

API Key + Token 查询参数（或 OAuth Bearer）；基址 https://api.trello.com/1

## 端点与能力

GET /members/me/boards、/boards/{id}/lists；POST /cards?idList=；评论 POST /cards/{id}/actions/comments；Webhook POST /webhooks（callbackURL 须先 HEAD 200）

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

dueComplete=true 或所在列表名命中配置 done_list_names→done；其余 todo/doing

## 同步方式与限流

- 同步方式：Webhook + 轮询（both）；托管 MCP https://mcp.trello.com/v1 登记可选
- 限流：key 300 次/10 秒、token 100 次/10 秒（官方口径）。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `api_key` | API Key | 是 | 必填 | Trello Power-Up 管理页获取 |
| `token` | Token | 是 | 必填 | 通过 authorize 流程获取用户 token |
| `default_project_id` | 默认列表 ID | 否 | 可选 | 卡片创建目标 List，在项目列表选择看板后填列表 ID |
| `done_list_names` | 完成列表名（逗号分隔） | 否 | 可选 | 卡片所在列表名命中即视为完成 |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方 REST（Atlassian 开发者站）；托管 MCP mcp.trello.com 为 OAuth 通道，登记可选；社区 py-trello 未引入（薄封装足够） | https://developer.atlassian.com/cloud/trello/rest/ | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

社区 py-trello 已评估：传输层不可注入统一 MockTransport/重试口径；采用官方 REST 薄封装

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
