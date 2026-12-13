# 钉钉接入

## 1. 建群机器人（你自己的钉钉群）

1. 钉钉群 → 群设置 → 机器人 → 添加机器人 → 自定义机器人。
2. 安全设置选「加签」，复制生成的密钥（SEC 开头）。
3. 复制 Webhook 地址（`https://oapi.dingtalk.com/robot/send?access_token=...`）。

## 2. 配置环境变量

```bash
DINGTALK_WEBHOOK_URL=https://oapi.dingtalk.com/robot/send?access_token=<你的token>
DINGTALK_SECRET=SEC<你的加签密钥>
CONNECTOR_APPROVAL_SECRET=<自设随机串，用于审批链接签名>
```

回调基址需公网可达（审批按钮链接指向
`{基址}/api/connectors/approve/{token}`）；本地联调可用内网穿透。

## 3. 发送测试消息

```bash
curl -X POST http://localhost:8000/api/connectors/dingtalk/test
```

群里收到「CommercePilot 连接器测试」即配置正确。签名算法：
`timestamp`（毫秒）+ `sign=URL编码(Base64(HMAC-SHA256(secret, "timestamp\nsecret")))`，
由系统自动生成。

## 4. 审批两种方式

- **行动卡片按钮**：审批卡片含「批准/驳回」按钮，点击打开签名 URL
  完成决策（链接 24 小时有效，勿转发）。
- **出站文本指令**（可选）：另建「出站机器人」把回调地址指向
  `{基址}/api/connectors/callback/dingtalk`，在群里 @机器人 发
  `批准 APR-xxxxxxxxxx` / `驳回 APR-xxxxxxxxxx` 即可决策；
  配置 `DINGTALK_OUTGOING_TOKEN` 后系统校验请求头 token。

## 常见错误

| errcode | 含义 | 处理 |
|---|---|---|
| 310000 | 签名不匹配/时间戳过期 | 核对加签密钥与服务器时间 |
| 40035 | 参数错误 | 检查 webhook 地址完整性 |
| 43004 | 机器人已被移除 | 群内重新添加机器人 |
