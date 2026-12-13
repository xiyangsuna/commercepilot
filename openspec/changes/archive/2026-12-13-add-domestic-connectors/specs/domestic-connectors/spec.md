# domestic-connectors Specification

## Purpose

国内平台连接器层：钉钉/飞书/企业微信/通用 Webhook 统一接入，分析报告
推送、卡片审批、热点日报打通，并以 MCP 工具形式受工具健壮性层管辖；
国内常见 MCP（高德/快递100/天气）注册表化，免密钥者真实接通、需密钥
者明示 needs_key。

## ADDED Requirements

### Requirement: 连接器抽象与配置门控

系统 SHALL 提供统一连接器接口（notify/approve/query），平台差异收敛在
适配器内；连接器 SHALL 由 env 配置门控，未配置时状态为 needs_config
且发送返回明确未连接结果，不假装已接入；注册表 SHALL 可枚举每个连接
器的状态与配置缺失项。

#### Scenario: 未配置连接器发送
- **WHEN** 未填 DINGTALK_WEBHOOK_URL 时调用钉钉发送
- **THEN** 返回 not_configured 结果并明示缺失 env，不发任何请求

#### Scenario: 注册表枚举状态
- **WHEN** 查询连接器状态
- **THEN** 返回每个连接器的 id/平台/状态/缺失配置清单

### Requirement: 钉钉适配器

系统 SHALL 支持钉钉自定义机器人 webhook 发送（text/markdown/行动
卡片），配置加签密钥时按官方算法生成 timestamp+sign 参数；SHALL 解析
出站机器人回调文本中的批准/驳回指令；平台 errcode 非 0 SHALL 映射为
失败结果并记录原因。

#### Scenario: 钉钉加签发送
- **WHEN** 配置 DINGTALK_SECRET 后发送行动卡片
- **THEN** 请求 URL 含 timestamp 与 sign（HMAC-SHA256 后 Base64
  再 URL 编码），卡片含批准/驳回按钮

#### Scenario: 钉钉回调指令
- **WHEN** 收到出站回调文本「批准 APR-xxx」
- **THEN** 解析为 approve 决策并落到对应审批单

### Requirement: 飞书适配器

系统 SHALL 支持飞书自定义机器人 webhook 发送（text/交互卡片），配置
签名密钥时按官方算法在请求体附 timestamp+sign；SHALL 处理卡片回调
（url_verification 挑战、card.action.trigger 决策），校验 Verification
Token，encrypt 模式 SHALL 以 Encrypt Key 做 AES-CBC 解密后处理。

#### Scenario: 飞书卡片审批回调
- **WHEN** 用户在飞书卡片点击「批准」
- **THEN** 回调解析出 approval_id 与 approve 决策，审批单状态变更

#### Scenario: 飞书回调验签失败
- **WHEN** 回调 token 与配置不符
- **THEN** 拒绝处理并返回 401，不变更任何状态

### Requirement: 企业微信与通用 Webhook 适配器

系统 SHALL 支持企业微信群机器人 markdown/图文消息与通用 Webhook
JSON POST；通用 Webhook 配置密钥时 SHALL 附 HMAC 签名头；企业微信
errcode 非 0 SHALL 映射为失败。

#### Scenario: 企业微信审批链接
- **WHEN** 向企业微信发送审批请求
- **THEN** markdown 内含带签名 token 的批准/驳回链接

### Requirement: 审批全链路

系统 SHALL 支持创建审批请求并向已配置平台发卡片；决策（平台回调或
签名 URL）SHALL 落到既有状态机（客服工单 pending_approval→approved/
rejected、开店流水线审批门）；重复决策 SHALL 返回 conflict；URL token
SHALL 验签并校验过期，篡改 token 拒绝。

#### Scenario: 客服草稿卡片审批
- **WHEN** 客服工单待审批时发起连接器审批且审批人在卡片批准
- **THEN** 工单状态变为 approved 并记录审批人与通道

#### Scenario: 重复决策
- **WHEN** 对已决策审批单再次批准
- **THEN** 返回 conflict，状态不变

### Requirement: 场景推送

深度分析完成 SHALL 可推送报告卡片到已配置平台；热点日报 SHALL 可
推送到已配置平台；通知类推送在 CONNECTORS_NOTIFY_DIRECT=0 时 SHALL
改走审批。推送失败 SHALL 记录原因并在状态中可见，不静默失败。

#### Scenario: 分析报告推送
- **WHEN** 深度分析产出结论且钉钉已配置
- **THEN** 报告卡片（结论/置信度/证据链接）发送到钉钉群

### Requirement: MCP 工具化与健壮性管辖

连接器能力 SHALL 以 MCP 工具形式注册（send_dingtalk_card、
send_feishu_card、send_wecom_message、send_webhook_message、
request_approval、query_connector_status、query_weather），每工具声明
入参 schema、权限域与幂等（写工具）；执行 SHALL 经工具健壮性层
（超时/退避重试/幂等去重/权限校验/审计）。

#### Scenario: 权限域外调用发送工具
- **WHEN** 无发送权限的 Agent 调用 send_feishu_card
- **THEN** 调用被拒并写审计事件

#### Scenario: 幂等去重
- **WHEN** 同一幂等键重复发送同一卡片
- **THEN** 第二次返回去重结果，不重复发送

### Requirement: 国内 MCP 清单与真实验证

系统 SHALL 维护国内 MCP/连接器注册表（高德地图 MCP、快递100 MCP、
和风天气、Open-Meteo 天气），每项标注状态（connected/needs_key/
configured_unverified）、env 名与申请方式；免密钥项 SHALL 真实接通并
有实测记录，需密钥项 SHALL NOT 声称已接通。

#### Scenario: 天气查询真实接通
- **WHEN** 查询杭州天气
- **THEN** 返回 Open-Meteo 真实数据（温度/天气状况中文标签）

#### Scenario: 高德未配密钥
- **WHEN** 未填 AMAP_MAPS_API_KEY 查询高德 POI
- **THEN** 返回 needs_key 并给出申请方式，不伪造结果

### Requirement: Mock 全链路证据与契约测试

系统 SHALL 提供本地 mock 接收端，真实走通「报告→卡片→mock 接收→
审批回调→状态变更」并留日志证据；适配器契约测试（payload 结构/签名
向量/回调解析/未配置状态）与审批全链路测试 SHALL 进 CI，全量后端
测试保持全绿。

#### Scenario: Mock 全链路
- **WHEN** 运行全链路演示
- **THEN** mock 收到卡片、回调批准后工单状态变更，日志逐步可查
