# Teambition 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://open.teambition.com/docs（2026-12-14 核实）。

## 鉴权

应用令牌：POST /app/token（appId/appSecret）→ Bearer；请求头 X-Tenant-Id、X-Tenant-Type: organization、X-Operator-Id

## 端点与能力

项目 POST /v3/project/search；任务 POST /v3/task/create、POST /v3/task/search、GET /v3/task/{id}；评论 POST /v3/task/{id}/comment；基址 https://open.teambition.com/api

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

任务 stage/完成态 → done；进行中 stage → doing；其余 todo（见适配器 map_status）

## 同步方式与限流

- 同步方式：Webhook + 轮询（both）：回调解析已实现（`handle_callback`，任务事件载荷→站内状态机），轮询兜底；钉钉项目（Teambition 引擎）亦走本适配器
- 限流：以官方开放平台配额为准；适配器对 429 退避重试并给出中文限流原因。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `app_id` | App ID | 否 | 必填 | Teambition 开放平台创建企业内部应用获取 |
| `app_secret` | App Secret | 是 | 必填 |  |
| `tenant_id` | 企业 ID（X-Tenant-Id） | 否 | 必填 |  |
| `operator_id` | 操作者用户 ID（X-Operator-Id） | 否 | 必填 |  |
| `default_project_id` | 默认项目 ID | 否 | 可选 | 在项目列表选择后自动填入 |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方 OpenAPI v3（官方 Go SDK 存在，Python 无官方 SDK，httpx 薄封装）；应用令牌+租户/操作者头按官方文档 | https://open.teambition.com/docs | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

官方有 Go SDK，Python 无官方 SDK；采用官方 OpenAPI + httpx 薄封装

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
