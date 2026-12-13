# customer-service Specification

## Purpose

客服模块：工单五类分流、政策知识库引用、回复草稿、人工审批后发送、
SLA 统计。MVP 的「发送」= 标记已批准并记录，不接真实渠道。

## Requirements

### Requirement: 工单分流五类
`POST /api/support/triage {text, order_hint?}` SHALL 把工单分到
查单（order_status）、退货（return）、改地址（address_change）、
投诉（complaint）、售前咨询（pre_sale）五类之一，返回类别、置信依据
（命中关键词/规则）、政策引用与回复草稿。

#### Scenario: 查单工单
- **WHEN** 文本含「包裹到哪了」
- **THEN** 类别为 order_status 且草稿含物流查询话术

#### Scenario: 投诉工单升级
- **WHEN** 文本含强烈负面词与投诉意图
- **THEN** 类别为 complaint 且优先级为 high

### Requirement: 政策引用
回复草稿 SHALL 引用政策知识库条目（退货时限、改地址条件、物流时效等），
引用以政策 ID 标注；无匹配政策时草稿 SHALL 明示「无匹配政策，转人工」。

#### Scenario: 退货引用政策
- **WHEN** 分流退货类工单
- **THEN** 草稿引用退货政策 ID

### Requirement: 审批后发送
工单 SHALL 经批准后进入 `pending_send`（待发送）状态而非直接视为已
发送；批准记录含操作者与时间，可附最终回复文本覆盖草稿；未批准工单
MUST NOT 进入待发送或已发送统计；重复批准/对已发送工单批准 SHALL
返回冲突。

#### Scenario: 批准工单
- **WHEN** 对 pending 工单调用 approve
- **THEN** 状态转 pending_send 且记录批准时间

#### Scenario: 批准工单进入待发送
- **WHEN** 对 pending_approval 工单调用 approve
- **THEN** 状态转 pending_send 且记录批准人与批准时间

#### Scenario: 重复批准冲突
- **WHEN** 对 pending_send 工单再次调用 approve
- **THEN** 返回冲突错误且状态不变

### Requirement: 工单列表与 SLA
`GET /api/support/tickets` SHALL 返回工单列表（类别、状态、优先级、
创建时间、真实响应时长），并提供按真实时间戳计算的 SLA 统计（平均
首次响应、超时数、平均解决时长）；种子演示工单（is_demo）SHALL 不
计入真实统计，单独口径呈现。

#### Scenario: SLA 统计存在
- **WHEN** 请求工单列表
- **THEN** 响应含 sla 汇总字段

#### Scenario: SLA 按真实时间计算
- **WHEN** 工单在创建后 30 分钟确认发送
- **THEN** SLA 平均首响按 30 分钟计入，超时数按阈值判定

#### Scenario: 演示工单不污染真实统计
- **WHEN** 列表含 is_demo 种子工单
- **THEN** 真实 SLA 仅统计非演示工单，演示口径单独给出

### Requirement: 发送闭环与渠道适配器
系统 SHALL 提供 ChannelAdapter 抽象（send(ticket) -> result）；默认
实现为复制工作流：待发送工单 SHALL 可获取一键复制回复文本，商家在
平台后台发送后 SHALL 可回填确认（记录 sent_at、发送人、渠道），工单
转 sent 并写入 first_response_at；已发送工单 SHALL 可标记 resolved
并写入 resolved_at；每次状态流转 SHALL 追加 status_history。

#### Scenario: 复制发送全链路
- **WHEN** 待发送工单获取复制文本并回填发送确认
- **THEN** 工单转 sent，sent_at/发送人/first_response_at 均落库

#### Scenario: 未批准不可发送
- **WHEN** 对 pending_approval 工单请求复制文本或确认发送
- **THEN** 返回冲突错误，不产生发送记录

### Requirement: 批量导入工单
系统 SHALL 支持批量粘贴导入买家消息（多行文本或 CSV，订单号可选），
逐条分类生成草稿进入待审批队列，并返回导入报告（成功条数、失败行
及原因）；单条失败 MUST NOT 阻断整批导入。

#### Scenario: 多行文本导入
- **WHEN** 粘贴 3 行买家消息导入
- **THEN** 生成 3 张 pending_approval 工单并返回各自类别

#### Scenario: CSV 含坏行
- **WHEN** CSV 中一行缺失消息内容
- **THEN** 该行计入失败报告并给出原因，其余行正常导入

### Requirement: 草稿生成与护栏
回复草稿 SHALL 优先由可用 LLM 执行器生成并经内容护栏校验（超政策
承诺/敏感词/编造订单号触发降级）；LLM 不可用或输出不合规时 SHALL
降级模板草稿并标注草稿来源（draft_source），不阻塞工单创建。

#### Scenario: LLM 草稿被护栏拦截
- **WHEN** LLM 草稿含超政策承诺
- **THEN** 草稿降级为模板文本且 guardrail_tripped 为真

#### Scenario: 无 LLM 时模板兜底
- **WHEN** 未配置任何 LLM 执行器创建工单
- **THEN** 草稿为模板文本且 draft_source 标注 template
