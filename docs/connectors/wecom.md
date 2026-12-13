# 企业微信接入

## 1. 建群机器人（你自己的企业微信群）

群聊 → 添加群机器人 → 新建机器人，复制 Webhook 地址
（`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...`）。

## 2. 配置环境变量

```bash
WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<你的key>
CONNECTOR_APPROVAL_SECRET=<自设随机串，用于审批链接签名>
```

## 3. 发送测试消息

```bash
curl -X POST http://localhost:8000/api/connectors/wecom/test
```

## 4. 审批方式

企业微信群机器人没有按钮回调：审批消息为 markdown，内含带签名
token 的「批准/驳回」链接，点击打开
`{基址}/api/connectors/approve/{token}` 完成决策（24 小时有效，
勿转发）。通知类消息（报告/日报）直接发送。

## 常见错误

| errcode | 含义 | 处理 |
|---|---|---|
| 93000 | webhook 地址无效 | 核对 key 完整性 |
| 45009 | 接口调用超过限制 | 降低发送频率（机器人 20 条/分钟） |
| 40008 | 消息类型错误 | 检查消息体（系统已按官方格式构造） |
