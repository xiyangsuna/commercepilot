# Telegram 接入（deep2-notify）

## 接入方式

- 官方 Bot API：`POST https://api.telegram.org/bot{token}/sendMessage`，
  HTML parse_mode（用户文本转义）。
- 成功响应 `{"ok":true,"result":{...}}`；429 带 `parameters.retry_after`
  → 运行记录标「平台限流」并自动重试。

## 审批

- inline keyboard 按钮 `callback_data=cp:{单号}:approve|reject`，
  点击触发 callback_query 回调 `/api/notify/callback/telegram`；
  setWebhook 的 secret_token 经请求头
  `X-Telegram-Bot-Api-Secret-Token` 校验。原生回调审批。

## 配置

管理后台「连接器」→ Telegram：Bot Token（@BotFather 创建）、
Chat ID（机器人先入群）、Webhook Secret（可选但推荐）。
回调注册（一次性，用 Bot Token 调官方接口）：
`setWebhook?url=https://你的域名/api/notify/callback/telegram&secret_token=你的Secret`。

## 借用决策

候选核查：aiogram（MIT，5973★）为 asyncio 异步框架，与同步连接器
平面不契合；python-telegram-bot 为 LGPL-3.0、pyTelegramBotAPI 为
GPLv2，许可证不引入。无许可证干净且同步契合的成熟封装，故按官方
Bot API 薄适配，传输复用既有 http_client 重试层。
