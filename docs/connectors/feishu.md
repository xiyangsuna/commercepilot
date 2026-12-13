# 飞书接入

## 1. 建群机器人（你自己的飞书群）

1. 飞书群 → 设置 → 群机器人 → 添加自定义机器人。
2. 复制 Webhook 地址（`https://open.feishu.cn/open-apis/bot/v2/hook/...`）。
3. 安全设置开启「签名校验」并复制密钥（可选但推荐）。

## 2. 配置环境变量

```bash
FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/<你的token>
FEISHU_SECRET=<签名校验密钥>
```

发送签名：`sign=Base64(HMAC-SHA256(key="timestamp\nsecret", msg=""))`，
由系统自动生成。

## 3. 卡片审批回调（按钮决策需要）

飞书交互卡片的按钮回调走「应用」通道：

1. 飞书开放平台创建自建应用，开启机器人能力并把应用机器人拉进群
   （或用应用事件订阅接收 card.action.trigger）。
2. 事件订阅请求网址填 `{公网基址}/api/connectors/callback/feishu`。
3. 复制 Verification Token（与 Encrypt Key，如开启加密）填入：

```bash
FEISHU_VERIFICATION_TOKEN=<Verification Token>
FEISHU_ENCRYPT_KEY=<Encrypt Key，开启加密时填>
```

系统处理：`url_verification` 挑战自动回 challenge；卡片回调验
Verification Token，加密模式以 AES-256-CBC 解密（key=SHA256(Encrypt
Key)）；按钮 value 携带 approval_id 与 action，决策落工单/流水线状态。

## 4. 发送测试消息

```bash
curl -X POST http://localhost:8000/api/connectors/feishu/test
```

群里收到测试卡片即发送链路正确；审批按钮需完成第 3 步回调配置后
才可点击决策（未配置回调时按钮无响应，属平台侧未接通，状态中明示）。
