# Slack 接入（deep2-notify）

## 接入方式

- 官方 Incoming Webhook：`https://hooks.slack.com/services/T.../B.../xxx`
  （URL 本身即凭据，加密存储、脱敏展示）。
- 发送：slack_sdk `WebhookClient`（官方 SDK，MIT）+ Block Kit
  （Header/Section/Actions）；成功响应 HTTP 200 纯文本 `ok`。
- 限流：约 1 条/秒（可短时突发）；SDK 官方重试处理器处理连接错误与限流。

## 审批

- 配置 Signing Secret 后：按钮带 `value={审批单号}:approve|reject`，
  点击经 App 的 Interactivity Request URL 回调本站
  `/api/notify/callback/slack`，以 `SignatureVerifier` 做 v0
  HMAC-SHA256 校验（5 分钟窗口）。
- 未配置 Signing Secret：降级 URL 按钮（签名 URL 站内审批），明示为链接模式。

## 配置

管理后台「连接器」→ Slack：填 Webhook 地址（必填）、Signing Secret（可选）。
创建路径：api.slack.com/apps 建 App → Incoming Webhooks 启用 →
Add New Webhook to Workspace 选频道；Interactivity & Shortcuts
填回调地址。

## 借用决策

采用 slack_sdk 3.51.0（MIT，4022★，活跃）：发送/Block Kit/验签/重试
全用官方 SDK，本项目只做消息映射与结果归一。社区 slack-mcp-server
（1928★）为 Agent 工具面，非通知通道，未作通知集成。
