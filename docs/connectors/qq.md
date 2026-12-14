# QQ 频道/群机器人接入（deep2-notify）

## 可行性评估（2026-12-14 核实）

- 路径：QQ 机器人开放平台（bot.qq.com）创建机器人应用，拿
  AppID/AppSecret；频道机器人需频道主添加（公域需上线审核），
  群聊机器人需群主添加；未上线机器人仅沙箱环境可用。
- 鉴权：`POST https://bots.qq.com/app/getAppAccessToken`
  `{appId, clientSecret}` → access_token（7200s，本项目缓存并提前
  60s 刷新）；请求头 `Authorization: QQBot {token}`。
- 发送：群 `POST /v2/groups/{group_openid}/messages`（msg_type=2
  markdown + keyboard）；频道 `POST /channels/{channel_id}/messages`。
  group_openid 为机器人隔离 ID（非群号），由入群事件回调捕获。
- 限制：主动消息频次受限（平台风控），日报类低频推送适合；
  高频告警建议配合其他平台。

## 审批

- keyboard 按钮 action.type=1 为回调按钮，点击经 Webhook
  `INTERACTION_CREATE` 事件回传 button_data；回调 Ed25519 验签
  （密钥由 AppSecret 循环补齐 32 字节作 seed 派生，cryptography
  实现）；op=13 地址校验自动签名应答。原生按钮回调审批。
- 回调地址填本站 `/api/notify/callback/qq`（HTTPS，端口
  443/80/8080/8443）。

## 借用决策

qq-botpy（腾讯官方，MIT 分类，922★）为 WebSocket 网关 + aiohttp
异步框架，HTTP 层无同步入口，与同步连接器平面 + Webhook 回调
模型不契合；按官方 OpenAPI 文档薄适配。
