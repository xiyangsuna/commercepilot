# 企业微信任务 项目平台对接（PM 连接器）

> CommercePilot 第二轮 deep2-pm（O 线）。统一接口见 [项目平台总览](pm-overview.md)。
> 官方文档：https://developer.work.weixin.qq.com/document/path/90664（2026-12-14 核实）。

## 鉴权

gettoken（corpid/corpsecret，7200s 有效）→ access_token 查询参数

## 端点与能力

已核实自建应用无通用待办 CRUD，以日程承载：POST /oa/schedule/add|get|get_by_calendar|update；评论回写降级为 /message/send 应用消息

- 连接测试：`connect_test`（鉴权探活，失败给中文原因与恢复动作）。
- 项目/任务读取：`list_projects` / `list_tasks`（默认项目在管理后台选择）。
- 一键建任务：`create_task`（站内行动队列选品待办/客服跟进/复盘行动项幂等创建，`UNIQUE(platform, action_id)` 防重复）。
- 评论回写：`add_comment` / `send_message`（Agent 产出摘要贴回任务；平台无评论 API 时降级方式见下文并明示）。
- 状态回同步：`sync_status` + `handle_callback`（见同步方式）。

## 状态映射（站内：todo/doing/done/cancelled）

日程无完成态：ended/scheduled → doing，站内人工确认完成（诚实标注，不伪造 done）

## 同步方式与限流

- 同步方式：轮询回同步（polling）
- 限流：以企业微信开放平台配额为准；token 过期自动重取。统一传输层对 429/5xx/传输错误退避重试（最多 3 次），4xx 不重试并分类为中文原因（密钥无效或权限不足/资源不存在/限流/平台服务端错误/网络不通），同步记录可见尝试次数。

## 配置（管理后台「项目平台」）

| 字段 | 名称 | 脱敏 | 必填 | 说明 |
|---|---|---|---|---|
| `corp_id` | CorpID | 否 | 必填 | 企业微信管理后台企业信息 |
| `corp_secret` | 应用 Secret | 是 | 必填 | 自建应用 Secret，需日程/消息权限 |
| `agent_id` | AgentId | 否 | 必填 | 自建应用 AgentId |
| `default_project_id` | 默认日历 ID | 否 | 可选 | 日程所属日历，留空用 default |
| `assignee_userid` | 默认执行人 userid | 否 | 可选 | 日程参与人 userid |

- 密钥仅存服务端（Fernet 加密落库，密钥来自环境变量 `PM_TOKEN_ENCRYPTION_KEY` 或数据库同目录 600 权限密钥文件），页面只显示尾 4 位脱敏值，日志不落 token。
- 未配置时状态为 `needs_config` 并列出待补项，不发请求、不假装已接入。
- 同步开关：总同步 / Webhook 回调 / 轮询回同步；冲突策略默认「外部为准」并留痕，可改「站内为准」（回写外部，平台不支持状态回写时留痕说明）。

## 借用决策

| 采用方案 | 仓库/来源 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| 官方企业微信服务端 API；已核实：自建应用无通用待办 CRUD，以日程（oa/schedule）+应用消息承载任务并明示限制 | https://developer.work.weixin.qq.com/document/path/90664 | 平台官方条款 | 官方 OpenAPI 为运行时通道，httpx 薄封装同一端点 | 采用 |

无官方待办 API 可借；采用官方日程+应用消息 OpenAPI 薄封装，限制在文档与 UI 明示

统一底座（配置中心/同步引擎/冲突与重试/状态映射）为自研：候选核查结论见总览「借用清单」——无成熟可嵌入项目覆盖 CommercePilot 行动队列双向同步语义。

## 验证

- mock 全链路测试：`backend/tests/test_pm_connectors.py`（鉴权→建任务→状态回同步→评论、幂等、冲突、重试、脱敏）。
- 证据：`backend/evidence/deep2-pm/`。
- 真实租户写入仅在用户于管理后台填入真实凭证后发生；本轮未对真实平台写入。
