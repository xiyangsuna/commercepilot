# Change: 国内平台连接器层（钉钉/飞书/企业微信 + 国内 MCP）

## Why

v0.3 的 FDE 交付件只有 ERP/CRM webhook 示例，国内企业协作的真实落点
（钉钉/飞书/企业微信群通知与审批）尚未打通。Boss JD 189 样本中系统集成
39、FDE 类系统集成 23/38、MCP 48——「把 AI 做进真实系统并交付」是四类
岗位共同落点。用户要求项目可接入钉钉、飞书等国内平台与国内常见
连接器/MCP：分析报告推送到群、客服与开店审批在卡片上完成、热点日报
定时推送，且全部受既有工具健壮性层（超时/重试/幂等/权限/审计）管辖。

## What Changes

- 连接器抽象：统一接口 notify/approve/query，平台差异收敛在适配器；
  配置门控（env 填 webhook/密钥才启用，未配置明示 needs_config）。
- 首批适配器：钉钉（自定义机器人 webhook+加签、行动卡片、出站回调
  解析）、飞书（自定义机器人 webhook+签名、交互卡片、卡片回调+验签+
  加密回调解密）、企业微信（群机器人 markdown/图文）、通用 Webhook
  （JSON POST+HMAC 签名头）。
- 审批全链路：审批请求生成带批准/驳回的卡片；平台回调或签名 URL
  按钮回后端变更审批状态，落到既有工单/开店流水线审批语义（重复
  决策冲突、状态机一致）。发送类动作受审批门管辖；通知类可配置直发。
- MCP 化：连接器工具（send_dingtalk_card、send_feishu_card、
  send_wecom_message、send_webhook_message、request_approval、
  query_connector_status、query_weather 等）按工具注册表规范定义，
  经 tools_robust 包装器执行。
- 国内 MCP/连接器清单：高德地图 MCP、快递100 MCP、和风天气为
  needs_key（注明申请方式）；Open-Meteo 天气免密钥真实接通并实测。
- 证据：本地 mock 接收端走通「报告→卡片→回调→状态变更」全链路并
  留日志；签名算法以独立测试向量验证；契约测试进 CI。
- 文档：docs/connectors/ 总览与每平台接入步骤（真实租户需用户自己的
  群机器人 webhook，不代注册）。

## Impact

- Affected specs: 新增 domestic-connectors。
- Affected code: 新增 backend/app/connectors/（适配器/注册表/审批服务/
  MCP 工具/mock/路由）、backend/tests 连接器测试、docs/connectors/。
  main.py 路由挂载与自动化挂接由协调者合并（本模块不改 main.py）。
- 安全：webhook 密钥只走 env；回调验签（飞书 Verification Token 与
  加密解密、钉钉出站 token、URL 审批 HMAC token）；不出现真实密钥。
