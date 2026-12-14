# Change: 第二轮深度优化 M 线 — 协作/通知平台全接入

## Why

现有连接器只有钉钉/飞书/企业微信/通用 Webhook 四家且配置只能改 env 重启，
无推送规则、无失败重试队列、运行记录不可见。商家实际使用的协作平台还包括
微信、QQ 频道、Slack、Discord、Telegram、Teams、WhatsApp、Email；日报/告警/
审批需要按事件路由到不同平台/群，失败要进重试队列并在运行记录里给出中文原因。

## What Changes

- 调研：逐平台核实官方开放平台文档（基址/鉴权签名/卡片格式/回调审批能力/限流）
  与 GitHub 成熟项目（官方 SDK/MCP 服务器/连接器库），借用决策逐项落
  docs/connectors/（采用方案/仓库/许可证/评估结论，不借用的写明原因）。
- 新平台适配器（backend/app/connectors/notify_*.py）：Slack、Discord、Telegram、
  Microsoft Teams、WhatsApp Business、Email(SMTP)、微信服务号模板消息、
  企业微信应用消息、QQ 频道机器人；既有钉钉/飞书/企业微信/通用 Webhook
  做最小扩展接入统一配置层。每家实现文本+卡片发送、日报/告警推送、
  审批（平台支持回调的做按钮审批，不支持的降级签名 URL 站内审批并明示）、
  一键连接测试。
- 配置与调度层：notify_store.py（服务端配置存储：密钥加密+脱敏展示、启用开关、
  推送规则、投递运行记录、重试队列）、notify_dispatch.py（按事件路由、
  失败入队退避重试、未配置诚实记 needs_config 跳过）、notify_router.py
  （/api/notify 管理端点 + 平台回调端点，main.py 注册由协调者合并）。
- 管理后台组件 frontend/src/components/ConnectorsAdmin.tsx：逐平台配置表单、
  启用开关、测试发送、推送规则编辑、运行记录与重试（导航接入由协调者合并）。
- 验收：每家 mock 全链路测试（构造请求→签名校验→响应解析）+ 审批回调测试 +
  重试队列验证；截图 v13-connectors.png、v13-connector-test.png（8001 临时实例）。

## Impact

- Affected specs: notify-platforms（新）
- Affected code: backend/app/connectors/notify_*.py（新）、notify_router.py（新）、
  base.py/registry.py/dingtalk.py/feishu.py/wecom.py/generic_webhook.py/
  approvals.py/mock_receiver.py（最小扩展：配置注入与规则过滤，汇报中说明）、
  backend/tests/test_notify_*.py（新）、frontend/src/components/ConnectorsAdmin.tsx（新）、
  docs/connectors/ 逐平台文档、backend/requirements.txt（借用依赖登记）
- 约束：试用 8000 不重启；真实平台只在用户配置后发送，本轮以 mock 全链路为主；
  密钥只存服务端、脱敏展示、日志不落密钥；数字只写实测；不推送 GitHub。
