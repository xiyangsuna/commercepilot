# order-management Specification

## ADDED Requirements

### Requirement: 售后工单独立工作台（订单聚合）

系统 SHALL 提供售后聚合接口 GET /api/aftersale：按订单聚合退款中/
已退款订单与退货退款类客服工单（工单经 order_id 关联订单号或订单
ID），无订单的退货退款工单单列为工单型售后件。每个售后件 SHALL 含
阶段 stage（refund 退款 / return 退货 / negotiating 协商中）及中文
标签、订单号、渠道、买家、商品、金额、退款原因（订单原因字典标签
优先，缺失时由工单文本派生并标注来源）、关联工单数、最近动态时间、
演示数据标记。响应 SHALL 含各阶段计数 views（全部/退款/退货/协商中）
供保存视图页签使用，并支持 stage/keyword/platform 筛选。凭证 SHALL
如实返回 has_evidence 与说明：买家未上传凭证时明示「买家未上传
凭证」，MUST NOT 编造凭证。

#### Scenario: 退款中订单进售后队列
- **WHEN** 一笔订单处于退款中且无关联售后工单
- **THEN** 售后列表出现该订单售后件，阶段为退款，退款页签计数加 1

#### Scenario: 有协商工单的退款订单为协商中
- **WHEN** 退款中订单关联了待处理的退货退款工单
- **THEN** 该售后件阶段为协商中，协商中页签计数加 1

#### Scenario: 无凭证如实明示
- **WHEN** 打开一个买家未上传任何凭证的售后件详情
- **THEN** 详情明示「买家未上传凭证」，不展示伪造凭证

### Requirement: 售后详情与协商历史时间线

GET /api/aftersale/{id} SHALL 返回售后件详情：订单信息（订单号、
渠道、买家、商品、金额构成、双轴状态）、退款原因、凭证占位状态、
协商历史时间线（订单状态日志与关联工单事件混排，含买家诉求、商家
回复、审批与发送回执，带操作者与时间）与当前可执行动作。售后件不
存在 SHALL 返回 404 中文错误。

#### Scenario: 协商时间线混排
- **WHEN** 打开一个有关联工单的退款中订单售后详情
- **THEN** 时间线按时间顺序含订单进入退款中、买家诉求与工单处理事件

### Requirement: 售后裁决写订单状态与事件

POST /api/aftersale/{id}/decide SHALL 支持 decision=agree（同意
退款）、reject（拒绝退款）、transfer（转客服）。agree SHALL 经订单
状态机把订单流转到已退款（已发货退货件先经退款中），并写订单状态
日志事件（含操作者与备注）；reject SHALL 把退款中订单流转回退款前
状态（无合法回退时回已发货/已完成并在事件中说明）并写日志；
transfer SHALL 为该订单创建或关联客服工单并返回工单 ID。非法流转
（如对已退款订单再次同意）SHALL 返回 409 中文冲突说明，不改状态。
纯工单型售后件 agree SHALL 批准其工单进入待发送，reject SHALL 驳回
其工单。

#### Scenario: 同意退款落库
- **WHEN** 对退款中订单售后件调用 decide agree
- **THEN** 订单状态变为已退款，状态日志新增一条售后同意事件，
  售后件阶段更新

#### Scenario: 重复同意被拒绝
- **WHEN** 对已退款订单售后件再次调用 decide agree
- **THEN** 返回 409 冲突，订单状态不变

#### Scenario: 转客服建单
- **WHEN** 对无关联工单的售后件调用 decide transfer
- **THEN** 生成一张关联该订单的客服工单并返回其 ID
