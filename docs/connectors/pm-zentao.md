# 禅道 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://www.zentao.net/book/api/2309.html（2026-12-14 核实）。

## 鉴权

POST /tokens {account,password} → 头 Token；亦可直接配置 token；基址为自托管禅道地址 + /api.php/v1

## 端点与能力

GET /projects、GET /executions?project=；任务必须挂执行：POST /executions/{id}/tasks（必填 name/assignedTo/type/estStarted/deadline）、GET /tasks/{id}；评论 PUT /tasks/{id} {comment}

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

wait→todo；doing/pause→doing；done/closed→done；cancel→cancelled

## 同步方式与限流

- 同步方式：轮询回同步（polling）
- 限流：自托管实例以服务器性能为准；适配器退避重试。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `base_url` | 禅道地址 | 否 | 必填 | 自托管禅道根地址 |
| `account` | 账号 | 否 | 必填 |  |
| `password` | 密码 | 是 | 必填 | 仅用于换取 token，服务端加密存储 |
| `token` | Token（可选） | 是 | 可选 | 直接填 token 时跳过登录 |
| `default_project_id` | 默认执行 ID | 否 | 可选 | 任务必须挂在执行（迭代）下，在项目列表选择 |
| `assigned_to` | 默认指派账号 | 否 | 可选 | 创建任务必填 assignedTo |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 禅道官方 REST API（开源版自托管）；官方 zentao-skills（easysoft）端点表借鉴，httpx 薄封装 | https://www.zentao.net/book/api/2309.html | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

禅道官方 REST API（开源版自托管）；官方 easysoft/zentao-skills 端点表已借鉴；无成熟 Python SDK，httpx 薄封装。v2 文档存在但部分实例未启用，故用 v1

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
