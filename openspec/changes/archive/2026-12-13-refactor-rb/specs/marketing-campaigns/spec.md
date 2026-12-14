# marketing-campaigns Specification

## ADDED Requirements

### Requirement: 我的活动队列与效果回收列
系统 SHALL 使 `GET /api/marketing/campaigns` 支持 `q` 搜索、`status`/`platform`/`campaign_type` 筛选、`page`/`page_size` 分页与 `sort`（start/created），并返回各状态计数（进行中/待开始/已结束/已取消）供状态页签使用；每行 SHALL 带效果回收摘要（活动期订单数、销售额、让利成本、毛利影响），无订单时效果字段为 null 并标注无订单数据，不得编造。

#### Scenario: 状态计数与效果列
- **WHEN** 存在进行中活动且其窗口内有订单
- **THEN** 响应状态计数与筛选一致，该行效果摘要订单数与销售额为真实聚合值

### Requirement: 活动效果回看聚合
系统 SHALL 提供 `GET /api/marketing/campaigns/{id}/effect-review`，基于真实订单表按活动日期窗口（平台列存在时按活动平台）聚合订单数、销售额、件数、客单价与目标达成率；让利成本依据关联方案快照规则逐单估算并标注口径，无方案明示不可估算；毛利依据商家成本配置逐单计算，缺成本商品列入缺口清单；无订单返回 has_order_data=false 与中文说明。活动详情 SHALL 内嵌同一结果。

#### Scenario: 有订单时聚合真实效果
- **WHEN** 活动窗口内有 3 笔同平台订单、关联满减方案且成本齐全
- **THEN** 订单数 3、销售额为三单合计、让利为按方案逐单估算、毛利为销售额减商品成本，各标注口径

#### Scenario: 无订单明示无数据
- **WHEN** 活动窗口内无订单
- **THEN** has_order_data=false，聚合为 null，说明指明活动期间无订单记录

#### Scenario: 缺成本时毛利缺口明示
- **WHEN** 活动期订单商品无成本配置
- **THEN** 毛利标为不可得或部分可得，缺口清单列商品名并给出补成本动作

### Requirement: 优惠类型优先创建与定价移出
前端优惠创建 SHALL 以类型优先向导呈现四类入口（商品折扣/订单满减/买赠/免邮），选类型后填资格、优惠上限与排期，测算沿用 `POST /api/marketing/promo/calc`；营销中心 MUST NOT 保留定价引擎页签，改为「价格管理已移至商品中心」跳转占位；行业大促日历 SHALL 降为末位页签参考，不得占据活动队列首屏。

#### Scenario: 类型优先向导测算
- **WHEN** 商家选择「订单满减」并填写门槛与减额后测算
- **THEN** 调用 promo/calc 返回方案毛利测算，可保存为方案并挂活动
