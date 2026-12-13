# customer-service Specification

## Purpose

客服模块：工单五类分流、政策知识库引用、回复草稿、人工审批后发送、
SLA 统计。MVP 的「发送」= 标记已批准并记录，不接真实渠道。

## ADDED Requirements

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
工单 SHALL 经 `POST /api/support/tickets/{id}/approve` 批准后状态才转
`approved`（MVP 语义的已发送）；未批准工单 MUST NOT 出现在已发送统计中；
批准记录含操作者与时间。

#### Scenario: 批准工单
- **WHEN** 对 pending 工单调用 approve
- **THEN** 状态转 approved 且记录批准时间

### Requirement: 工单列表与 SLA
`GET /api/support/tickets` SHALL 返回工单列表（类别、状态、优先级、
创建时间、响应时长），并提供 SLA 统计（平均首次响应、超时数）。

#### Scenario: SLA 统计存在
- **WHEN** 请求工单列表
- **THEN** 响应含 sla 汇总字段
