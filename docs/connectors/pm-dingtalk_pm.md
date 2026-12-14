# 钉钉任务 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://open.dingtalk.com/document/orgapp/todo-overview（2026-12-14 核实）。

## 鉴权

POST https://api.dingtalk.com/v1.0/oauth2/accessToken（appKey/appSecret）→ 头 x-acs-dingtalk-access-token；待办接口必须用 unionId（非 userId）

## 端点与能力

待办 API v1.0：POST/GET /v1.0/todo/users/{unionId}/tasks?operatorId={unionId}；API 创建的待办显示在 Teambition 分类、UI 不可删；钉钉项目走 Teambition 适配器

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

isDone=true → done；其余 → doing/todo

## 同步方式与限流

- 同步方式：轮询回同步（polling）
- 限流：以钉钉开放平台配额为准；429 退避重试。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `app_key` | AppKey | 否 | 必填 | 钉钉开放平台企业内部应用 AppKey |
| `app_secret` | AppSecret | 是 | 必填 |  |
| `union_id` | 操作者 unionId | 否 | 必填 | 待办 API 路径与 operatorId 均用 unionId（非 userId） |
| `default_project_id` | 默认项目标识 | 否 | 可选 | 钉钉待办无项目层级，固定填 dingtalk-todo |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方钉钉开放平台待办 API v1.0（官方 SDK 以 Java/Go 为主，Python 薄封装）；钉钉项目（Teambition 引擎）走 Teambition 适配器 | https://open.dingtalk.com/document/orgapp/todo-overview | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

无成熟官方 Python 待办 SDK 覆盖；采用官方待办 OpenAPI 薄封装。注意：待办无评论 API，评论回写降级为追加任务描述并在结果中明示

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
