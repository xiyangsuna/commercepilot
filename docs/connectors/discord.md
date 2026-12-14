# Discord 接入（deep2-notify）

## 接入方式

- 官方 Webhook：`https://discord.com/api/webhooks/{id}/{token}`，
  频道设置 → 整合 → Webhooks 创建。
- 通知发送：discord-webhook（MIT）构建 embeds；库默认 `wait=true`，
  Discord 返回 200 + 消息 JSON（含消息 id）。
- 审批卡：embeds + components 按钮（官方载荷薄构建）。

## 审批

- 配置应用 Public Key 后：按钮带 `custom_id=cp:{单号}:approve|reject`，
  点击经 App 的 Interactions Endpoint URL 回调
  `/api/notify/callback/discord`；Ed25519 验签（头
  X-Signature-Ed25519 / X-Signature-Timestamp，消息为
  timestamp+原始体，cryptography 实现）；PING（type=1）回 `{"type":1}`。
- 未配置 Public Key：降级 Link Button（style=5）打开签名 URL 站内审批。

## 配置

管理后台「连接器」→ Discord：Webhook 地址（必填）、应用 Public Key
（可选，Developer Portal → 应用 → General Information；同时在该页
设置 Interactions Endpoint URL 为本站回调地址）。

## 借用决策

discord-webhook 1.4.1（MIT，537★）负责发送/embeds；discord.py
（MIT，16234★）为 Gateway 长连接框架，与 HTTP webhook 模型不契合，
未采用；components/交互回调库未覆盖，按官方文档薄实现。
