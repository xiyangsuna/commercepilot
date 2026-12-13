# Design: 国内平台连接器层

## 架构

```
backend/app/connectors/
  base.py          抽象：Connector / NotifyMessage / ApprovalRequest /
                   ApprovalDecision / QueryResult / 状态语义
  http_client.py   共享 POST（注入式 httpx client，5xx 退避、4xx 不重试）
  dingtalk.py      钉钉适配器（加签、行动卡片、回调解析）
  feishu.py        飞书适配器（签名、交互卡片、回调验签+解密）
  wecom.py         企业微信适配器（markdown/图文，URL 按钮审批）
  generic_webhook.py 通用 webhook（HMAC 签名头）
  registry.py      env 门控注册表 + 健康状态枚举
  approvals.py     审批服务（建单→发卡→回调决策→handler 落状态）
  service.py       场景函数（报告推送/审批请求/日报）+ 回调处理
  mcp_tools.py     MCP 工具定义（ToolSpec + inputSchema）经健壮层执行
  domestic_mcp.py  国内 MCP 清单（高德/快递100/和风/Open-Meteo）
  weather.py       Open-Meteo 免密钥天气（真实接通）
  mock_receiver.py 本地 mock 接收端（平台形状响应 + 接收记录）
  demo.py          全链路演示：报告→卡片→mock→回调→状态变更
  router.py        /api/connectors 路由（协调者挂载到 main.py）
```

## 状态语义（诚实标注）

- `needs_config`：env 未填 webhook/密钥，未连接，不假装可用。
- `configured`：env 已填（尚未实测连通）。
- `connected`：最近一次发送/探活成功（mock 或真实租户均可，但须标注
  目标为 mock 还是真实租户）。
- `error`：最近一次发送失败并记录原因。
- 国内 MCP 清单条目：`connected`（免密钥实测通过）/ `needs_key`
  （需申请密钥）/ `configured_unverified`（已填 key 未实测）。

## 审批模型

- ApprovalRequest：id、kind（support_ticket / pipeline_gate / custom）、
  ref_id、title、summary、detail、status（pending/approved/rejected/
  expired）、created_at、decided_by、decided_at、via、platform。
- 决策通道：
  1. 飞书交互卡片按钮 → card.action.trigger 回调（验 Verification
     Token；encrypt 模式 AES-CBC 解密）。
  2. 钉钉行动卡片按钮 → 签名 URL（HMAC token，含过期）；钉钉出站
     机器人文本回调「批准 <id>」亦可决策。
  3. 企业微信无按钮回调 → markdown 内签名 URL 按钮。
  4. 通用 webhook → 回调 POST JSON {approval_id, decision} + 签名头。
- 决策落状态：handler 注册表 kind→callable。内置 handler：
  support_ticket → db 工单状态翻转（与 /api/support/tickets/{id}/
  approve 同语义：已批准不可重复、已批准不可驳回）；
  pipeline_gate → agents.pipeline_graph.approve_pipeline。
- 重复决策返回 conflict，不静默覆盖。

## 安全

- 密钥只读 env：DINGTALK_WEBHOOK_URL/DINGTALK_SECRET、
  FEISHU_WEBHOOK_URL/FEISHU_SECRET/FEISHU_VERIFICATION_TOKEN/
  FEISHU_ENCRYPT_KEY、WECOM_WEBHOOK_URL、GENERIC_WEBHOOK_URL/
  GENERIC_WEBHOOK_SECRET、CONNECTOR_APPROVAL_SECRET（URL token 签名）。
- URL 审批 token：`{approval_id}.{action}.{exp}.{hmac}`，HMAC-SHA256，
  常数时间比较；无 CONNECTOR_APPROVAL_SECRET 时 URL 审批禁用并明示。
- 审计：连接器工具经 tools_robust 执行，tool_audit 事件全程留痕；
  审批决策写 trace 事件（connector_approval）。

## 与既有层关系

- 发送类动作（客服草稿外发）受审批门管辖，与客服审批语义一致；
  通知类（分析报告、热点日报）CONNECTORS_NOTIFY_DIRECT=1 时直发，
  设为 0 时同样走审批。
- 自动化挂接点：automation.hotspot_scan 完成后调用
  service.push_hotspot_daily（协调者合并一行调用）。
- MCP 工具注册：mcp_tools.build_connector_tool_specs() 返回 ToolSpec
  列表，协调者在 agents/tools_registry.build_robust_specs 中并入；
  inputSchema 描述供 MCP 客户端消费（MCP_TOOL_DESCRIPTORS）。
