# WhatsApp Business 接入（deep2-notify）

## 接入方式与门槛（2026-12-14 核实）

- 官方 Cloud API：`POST https://graph.facebook.com/v{ver}/{phone_number_id}/messages`，
  Bearer Access Token。发送走 pywa（MIT）客户端。
- 门槛：Meta 开发者应用 + WhatsApp Business Account；号码须注册到
  Cloud API（不能同时在普通 WhatsApp App 使用，除共存方案）；
  企业验证后发送限额由 250 人/24h 升至 2000 起。
- 计费：2025-07 起按已送达模板消息逐条计费（类别
  marketing/utility/authentication × 收件人国家）；24 小时客服窗口
  外只能发已审核模板（审核通常数小时内）；服务消息有每月免费额度。
- 本系统定位：商家自有号码给自己/团队推送日报告警与审批，
  模板选 utility 类（如订单/经营通知）成本最低。

## 审批

- 24 小时窗口内：交互回复按钮（pywa send_message buttons），点击经
  Webhook `button_reply` 回调 `/api/notify/callback/whatsapp`，
  `X-Hub-Signature-256` 以 App Secret 验签。
- 窗口外：配置模板名后日报/告警走模板发送；审批按钮需窗口内，
  卡片文案明示。

## 配置

管理后台「连接器」→ WhatsApp Business：Phone Number ID、Access
Token（系统用户永久令牌）、接收号码、模板名/语言（可选）、
App Secret 与 Verify Token（回调）。Meta 后台 Webhook 回调地址填
本站 `/api/notify/callback/whatsapp`，Verify Token 与此处一致。

## 借用决策

pywa 4.7.0（MIT，605★，httpx 客户端可注入 session 便于 mock
全链路）负责发送；回调验签与 challenge 按 Meta 官方文档薄实现。
