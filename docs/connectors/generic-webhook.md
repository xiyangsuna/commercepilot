# 通用 Webhook 接入

兜底通道：任意可接收 JSON POST 的系统（自研服务、n8n、Zapier 类
编排、ERP/CRM 网关）均可接入。

## 配置

```bash
GENERIC_WEBHOOK_URL=https://your-system.example.com/hooks/commercepilot
GENERIC_WEBHOOK_SECRET=<自设随机串，可选>
```

## 请求格式

通知：

```json
{"kind": "analysis_report", "title": "深度分析报告", "body": "...",
 "fields": [{"label": "置信度", "value": "0.719"}],
 "link_url": "", "source": "commercepilot"}
```

审批请求额外含 `approval: {id, kind, ref_id, gate, approve_url,
reject_url}`。配置密钥时请求头附：

- `X-CommercePilot-Timestamp`: 秒级时间戳
- `X-CommercePilot-Signature`: `sha256=HMAC-SHA256(secret, "{ts}.{body}")`

## 回调决策

你的系统处理审批后 POST 到 `{基址}/api/connectors/callback/generic_webhook`：

```json
{"approval_id": "APR-xxxxxxxxxx", "decision": "approve", "approver": "ops"}
```

配置密钥时须带同样的签名头（对原始请求体签名），系统验签后落状态；
也可直接打开 approval 段中的 approve_url/reject_url 完成决策。
