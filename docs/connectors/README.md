# 国内平台连接器层（钉钉 / 飞书 / 企业微信 / 通用 Webhook）

CommercePilot 的分析结论与审批动作可直达国内企业协作平台：深度分析
报告推送到群、客服草稿与开店动作在卡片上批准/驳回、热点日报定时
推送。连接器同时以 MCP 工具形式注册，受工具健壮性层（超时/退避
重试/幂等/权限域/审计）管辖。

## 架构

```
backend/app/connectors/
  base.py            统一接口 notify/approve/query + 状态语义
  dingtalk.py        钉钉（加签、行动卡片、出站回调）
  feishu.py          飞书（签名、交互卡片、回调验签+AES 解密）
  wecom.py           企业微信（markdown/图文，签名 URL 审批）
  generic_webhook.py 通用 Webhook（HMAC 签名头）
  registry.py        env 门控注册表与健康状态
  approvals.py       审批服务（建单→发卡→决策→落工单/流水线状态）
  service.py         场景：报告推送 / 审批请求 / 热点日报 / 回调处理
  mcp_tools.py       MCP 工具定义（9 个工具，见 mcp-tools.md）
  domestic_mcp.py    国内 MCP 清单（高德/快递100/和风/Open-Meteo）
  weather.py         Open-Meteo 天气（免密钥真实接通）
  mock_receiver.py   本地 mock 接收端（全链路演示）
  router.py          /api/connectors 路由
```

## 状态语义（诚实标注）

| 状态 | 含义 |
|---|---|
| `needs_config` | env 未填 webhook/密钥，未连接，发送返回明确未连接结果 |
| `configured` | env 已填，尚未实测连通 |
| `connected` | 最近一次发送成功（结果标注 target=mock 或 tenant） |
| `error` | 最近一次发送失败并记录平台 errcode 与原因 |
| `needs_key` | 国内 MCP 条目需申请密钥（注明申请方式） |
| `configured_unverified` | 已填 key 但未实测 |

`GET /api/connectors/status` 返回全部连接器、国内 MCP 清单与待审批单。

## 场景与发送语义

- **分析报告推送**：深度分析完成 → 报告卡片（结论/置信度/证据条数）。
- **审批卡片**：客服工单待审批、开店流水线审批门 → 发卡到已配置平台；
  飞书按钮回调、钉钉/企微签名 URL、出站文本指令均可决策，落既有
  状态机（已批准不可重复/不可驳回，重复决策返回 conflict）。
- **热点日报**：自动化热点扫描完成 → 日报卡片。
- 通知类默认直发（`CONNECTORS_NOTIFY_DIRECT=1`），设为 `0` 时改走
  审批；发送类动作（客服草稿外发）一律受审批门管辖。

## 安全

- 密钥只从环境变量读取，不进代码、文档与日志；`.env.example` 只列变量名。
- 回调验签：飞书 Verification Token + Encrypt Key AES-CBC 解密；
  钉钉出站 token（`DINGTALK_OUTGOING_TOKEN`）；通用 webhook HMAC 头；
  URL 审批 token 为 HMAC-SHA256 签名并带过期（默认 24h），常数时间比较。
- 审批单与 ERP 幂等表同为进程内存储（演示级）；生产部署应落库
  （approval_id 唯一键）并给回调端点加网关限流。
- 审计：连接器工具经健壮层执行写 tool_audit；审批决策写
  connector_approval trace 事件。

## 环境变量速览

| 变量 | 说明 |
|---|---|
| `DINGTALK_WEBHOOK_URL` / `DINGTALK_SECRET` / `DINGTALK_OUTGOING_TOKEN` | 钉钉机器人与加签/出站校验 |
| `FEISHU_WEBHOOK_URL` / `FEISHU_SECRET` / `FEISHU_VERIFICATION_TOKEN` / `FEISHU_ENCRYPT_KEY` | 飞书机器人与回调校验 |
| `WECOM_WEBHOOK_URL` | 企业微信群机器人 |
| `GENERIC_WEBHOOK_URL` / `GENERIC_WEBHOOK_SECRET` | 通用 webhook |
| `CONNECTOR_APPROVAL_SECRET` | URL 审批 token 签名密钥（钉钉/企微审批必需） |
| `CONNECTORS_NOTIFY_DIRECT` | 通知直发开关（默认 1） |
| `AMAP_MAPS_API_KEY` / `KUAIDI100_API_KEY` / `QWEATHER_API_KEY` | 国内 MCP 密钥（见 mcp-tools.md） |

## 接入文档

- [钉钉接入](dingtalk.md) · [飞书接入](feishu.md) ·
  [企业微信接入](wecom.md) · [通用 Webhook](generic-webhook.md)
- [MCP 工具与国内 MCP 清单](mcp-tools.md)
- [Mock 全链路证据](evidence-mock-chain.md)

真实租户接入需你自己的钉钉/飞书/企业微信群机器人 webhook——系统
不代注册账号；无真实租户时可用本地 mock 接收端完整演示全链路。
