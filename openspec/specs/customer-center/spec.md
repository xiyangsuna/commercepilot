# customer-center Specification

## Purpose

客户中心：只读聚合订单买家与客服工单联系人形成客户档案，提供分页搜索排序与分群（复购/高价值/风险）筛选、详情时间线（订单/咨询/工单/内部备注混排）、自定义标签与内部备注、风险标注依据、未关联咨询队列与导出历史；未标识联系人不聚合为客户，无数据真实空状态。

## Requirements

### Requirement: Read-only customer aggregation
The system SHALL aggregate customers read-only from orders (buyer nickname) and support tickets (ticket contact), exposing purchase count, purchase amount, last order time, consultation count, last consultation time and linked ticket count, without fabricating data.

#### Scenario: Ticket-only aggregation without orders table
- **WHEN** the orders table does not exist but tickets exist
- **THEN** customers are aggregated from tickets only and the response marks the orders source as not ready

### Requirement: Customer detail
The system SHALL expose GET /api/customers/{key} returning the customer's order list and ticket list, returning 404 for an unknown key.

#### Scenario: Unknown customer
- **WHEN** a detail request uses a key with no orders and no tickets
- **THEN** the system returns 404 with a Chinese message

### Requirement: Honest empty state
The system SHALL return a real empty state when both orders and tickets are absent, with source-readiness flags instead of placeholder customers.

#### Scenario: Both sources empty
- **WHEN** there are no orders and no tickets
- **THEN** the customers response has an empty items list and total 0

### Requirement: Customer risk flags with basis
The system SHALL annotate aggregated customers with rule-based risk flags (high consultation without purchase, repeated refunds, complaint tickets), each flag showing its evidence basis such as counts and ticket or order references.

#### Scenario: Repeated refunds flagged with basis
- **WHEN** a customer has two or more refund-related tickets or refunded orders
- **THEN** the customer carries a repeated-refund flag whose basis states the ticket and order counts

### Requirement: 客户列表分页搜索排序与分群筛选
系统 SHALL 使 `GET /api/customers` 支持 `page`（默认 1）、`page_size`（默认 20，上限 100）、`q` 关键词搜索、`sort` 排序（recent/amount/orders/consults）、`risk` 风险筛选与 `segment` 分群筛选（repeat 复购 / high_value 高价值 / risk 风险 / tagged 已打标签），响应 SHALL 含 `items`、`total`、`page`、`page_size`、`total_pages`、各分群计数与数据源就绪标记；未标识联系人 MUST NOT 出现在客户列表中。

#### Scenario: 分页与排序口径一致
- **WHEN** 存在 25 位已识别客户，以 page=2、page_size=10、sort=amount 请求
- **THEN** 返回第 11–20 位按购买金额降序客户，total=25，total_pages=3

#### Scenario: 未标识联系人不聚合为客户
- **WHEN** 存在无联系人且无法经订单关联的工单
- **THEN** 客户列表不含「未标识联系人」条目，该工单出现在未关联咨询队列

### Requirement: 未关联咨询队列
系统 SHALL 提供 `GET /api/customers/unlinked-consultations` 返回无法关联到已识别客户的工单队列（工单摘要、时间、关联订单号），带总数与分页，并说明关联规则（工单联系人或经订单号关联买家）。

#### Scenario: 未关联工单单列
- **WHEN** 一张工单无联系人字段且订单号无法匹配订单买家
- **THEN** 未关联咨询队列包含该工单，客户列表不含对应伪客户

### Requirement: 客户详情档案统计时间线与标签备注
系统 SHALL 使 `GET /api/customers/{id}` 返回：基本档案、购买统计（次数/金额/客单价/最近购买/退款单数）、订单史、咨询史、混合时间线（订单/咨询/工单/内部备注按时间混排，每条标注类型与时间）、系统分群（复购=购买≥2 次、高价值=累计金额≥¥1000、风险=风险等级中/高，规则随响应明示）、自定义标签、内部备注与风险标注依据；不存在返回 404。系统 SHALL 提供标签增删与内部备注新增接口，备注仅商家内部可见并进入时间线。

#### Scenario: 详情时间线混排
- **WHEN** 客户有 1 笔订单、1 张工单与 1 条内部备注
- **THEN** 时间线含三类事件按时间倒序，备注事件标注为内部备注

#### Scenario: 自定义标签与分群
- **WHEN** 给购买 2 次的客户添加标签「批发意向」
- **THEN** 详情显示系统分群含复购、自定义标签含该标签，segment=repeat 筛选命中该客户

### Requirement: 客户导出与导出历史
系统 SHALL 提供客户 CSV 导出（按当前筛选）与导出历史：导出生成记录（时间、筛选口径、行数、文件名），历史可查，文件可下载；无客户时导出返回空表头并明示 0 行。

#### Scenario: 导出生成历史记录
- **WHEN** 商家导出客户列表
- **THEN** 响应含导出记录 id 与行数，历史列表首条为本次导出，下载内容为 CSV
