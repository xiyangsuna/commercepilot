# Microsoft Teams 接入（deep2-notify）

## 接入方式（2026-12-14 核实）

- Office 365 Connectors（含连接器式 Incoming Webhook）已于
  **2026 年 5 月退役**，旧 webhook 地址不再可用。
- 现行路径：Teams 的 Workflows 应用（Power Automate），用模板
  「Send webhook alerts to a channel」或触发器
  「When a Teams webhook request is received」生成 webhook URL。
- 发送：POST `{"type":"message","attachments":[{"contentType":
  "application/vnd.microsoft.card.adaptive","content":{...}}]}`；
  成功 200/202；消息上限 28KB（超限本地拦截并中文提示）。

## 审批

Workflows webhook 的 Adaptive Card 仅支持 Action.OpenUrl 等非提交
动作（Action.Submit 需 Bot 框架），故审批为**链接模式**：卡片按钮
打开签名 URL 站内审批，卡片内明示。

## 配置

管理后台「连接器」→ Microsoft Teams：填 Workflows webhook 地址。

## 借用决策

pymsteams（Apache-2.0）仅构建旧连接器 MessageCard，通道已退役；
botbuilder 需 Azure Bot 注册与长连接，通知场景过重。无成熟项目
覆盖 Workflows 链接审批，按官方文档薄适配。
