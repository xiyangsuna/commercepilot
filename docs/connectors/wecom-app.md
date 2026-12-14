# 企业微信应用消息接入（deep2-notify）

## 接入方式

- 官方应用 API：`gettoken`（CorpID+应用 Secret）→
  `POST /cgi-bin/message/send`（markdown/textcard/taskcard）。
- token 管理、通用发送、回调验签解密走 wechatpy（MIT，
  enterprise 客户端 + WeChatCrypto/WXBizMsgCrypt）；任务卡片载荷
  按官方文档薄构建（wechatpy 未封装 taskcard 专用方法，走其通用
  send）。wechatpy 写死 token 地址为官方域名，本项目子类重写
  fetch_access_token 走配置基址（支持私有部署/mock）。

## 审批（与群机器人的关键区别）

- 配置回调 Token + EncodingAESKey 后：任务卡片按钮（批准/驳回）
  点击经应用回调 URL 回传 `taskcard_click` 事件（加密 XML，
  msg_signature 验签 + AES 解密），原生按钮回调审批。
- 未配置回调：降级 markdown 签名 URL 链接审批。

## 配置

管理后台「连接器」→ 企业微信应用消息：CorpID、应用 Secret、
AgentId、接收成员 UserID 或部门 ID；回调 Token/AESKey 与管理
后台自建应用「接收消息」服务器配置一致，回调地址填本站
`/api/notify/callback/wecom_app`（GET echostr 校验自动应答）。
