# order-management Specification

## ADDED Requirements

### Requirement: 订单状态队列与双轴状态

系统 SHALL 支持待付款状态 pending_pay（导入文案「待付款/等待买家
付款/未付款」映射至此），流转 SHALL 为待付款→待发货/已取消，其余
既有流转不变。订单响应 SHALL 含双轴状态：付款轴 payment_status
（待付款/已付款/退款中/已退款/已关闭）与履约轴 fulfillment_status
（未开始/待发货/已发货/已签收/售后中/已取消），由订单状态确定性
派生。订单列表 SHALL 返回保存视图计数 views（全部/待付款/待发货/
已发货/退款中/待评价/异常/已归档），计数基于未归档全集（归档视图
除外）；待评价口径 SHALL 明示为已完成订单；异常视图 SHALL 为规则
巡检命中的订单集合。订单 SHALL 支持归档标记（批量归档/取消归档），
归档订单默认不进其他视图。待发货订单 SHALL 返回发货时限
（下单后 48 小时）与剩余时长/超时标记。

#### Scenario: 双轴状态派生
- **WHEN** 查询一个已发货订单
- **THEN** 付款轴为已付款、履约轴为已发货，两轴分开返回

#### Scenario: 视图计数自动进出
- **WHEN** 一个待发货订单发货后查询列表视图计数
- **THEN** 待发货计数减 1、已发货计数加 1

#### Scenario: 发货超时标记
- **WHEN** 待发货订单下单已超过 48 小时
- **THEN** 响应标记超时且剩余时长为负

### Requirement: 订单批量发货与批量归档

系统 SHALL 支持 POST /api/orders/batch-ship 批量发货：请求含
order_ids 数组、物流公司 carrier（可空）、统一单号 tracking_no
（可空）与逐单单号映射 tracking_map（可空）。系统 SHALL 逐单校验：
订单不存在、状态非待发货、物流公司为空时该单计入失败并给出中文
原因，其余单继续处理（部分失败不回滚成功单）。成功单 SHALL 写入
发货记录、状态流转为已发货并写状态日志；单号缺失时 SHALL 记录为
空并明示「单号待补」，不得编造单号。响应 SHALL 含 total、
success_count、failed_count 与逐单 results。order_ids 为空 SHALL
返回校验错误；重复 id SHALL 去重只处理一次。系统 SHALL 支持
POST /api/orders/batch-archive 批量归档/取消归档并返回逐单结果。

#### Scenario: 批量发货部分失败
- **WHEN** 批量发货清单含 1 个已发货订单与 1 个不存在的订单 id
- **THEN** 待发货单成功、其余两单失败且各带中文原因，成功单不回滚

#### Scenario: 单号缺失不编造
- **WHEN** 批量发货只提供物流公司未提供任何单号
- **THEN** 成功单发货记录单号为空且结果明示单号待补

### Requirement: 订单详情富化与内部备注

GET /api/orders/{id} SHALL 返回商品行 items、金额构成
amount_breakdown（商品金额/运费/优惠/实付，缺失项为 null 并在
missing 明示，不得推算编造）、物流 logistics、售后记录
after_sales（按订单号关联客服工单+退款原因）、操作日志
operation_log（真实事件混排含操作者与时间）、买家地址、风险
提示与标签。订单 SHALL 支持可空商品金额/运费/优惠字段（导入
别名识别、手工可填）。退款原因打标 SHALL 写日志。

#### Scenario: 售后工单关联
- **WHEN** 订单异常已转售后工单后查询详情
- **THEN** after_sales 含该工单 id、分类与状态

### Requirement: 订单内部备注

系统 SHALL 支持内部备注：POST /api/orders/{id}/notes 添加备注
（操作者+文本+时间落 order_notes 表），备注 SHALL 出现在操作
日志时间线中并与买家可见内容严格分离（仅商家内部）。

#### Scenario: 金额构成缺项明示
- **WHEN** 查询仅有实付金额的订单详情
- **THEN** amount_breakdown 实付有值、运费与优惠为 null 且 missing 明示

#### Scenario: 内部备注进时间线
- **WHEN** 为订单添加内部备注后查询详情
- **THEN** operation_log 含该备注事件（操作者与时间）且标注内部可见

### Requirement: 订单列表分页搜索排序与导出

GET /api/orders SHALL 支持 page/page_size 分页、q 搜索（兼容
keyword）、view 保存视图筛选、status 状态筛选、sort 排序
（下单时间/金额升降），响应含 total、page、page_size、
total_pages、views 计数与筛选后全集 summary；不传分页参数时
保持既有全量兼容。系统 SHALL 支持订单导出：POST /api/orders/export
按当前筛选同步生成 CSV 并落导出历史记录（文件名/行数/筛选口径/
生成时间），GET /api/orders/export/history 返回历史列表，
GET /api/orders/export/{id}/download 下载 CSV；导出内容 SHALL
含订单号/渠道/商品/数量/商品金额/实付/双轴状态/下单时间等列，
缺失值为空不编造。

#### Scenario: 分页与搜索排序
- **WHEN** 导入 5 单后以 q 匹配商品名、page=1、page_size=2、金额降序查询
- **THEN** 仅返回命中订单的前 2 条且 total 为命中总数、金额从高到低

#### Scenario: 导出生成与下载
- **WHEN** 按待发货视图导出订单
- **THEN** 生成 CSV 行数等于待发货订单数且历史列表含该记录、可下载

### Requirement: 订单页真实商家工作流（运营端）

订单页 SHALL 骨架瘦身：页头为标题+总量计数+主操作+溢出菜单，
无说明段落/蓝条/KPI 卡墙；首屏为保存视图页签（带计数）+工具栏
（搜索/筛选/排序/列选择器持久化）+表格，筛选同步 URL。表格含
勾选列、双轴徽章、发货倒计时（超时标红）、单号复制、商品金额
与实付分列。勾选后浮现批量栏（批量发货/导出/归档/打印拣货单）。
异常巡检降为异常视图+顶部异常横幅（有异常才显示）。空状态三态：
无数据给导入/补录、无结果给清筛选、无权限给原因横幅。错误经
friendlyError 展示，运营端不得出现内部黑话。

#### Scenario: 无结果清筛选
- **WHEN** 筛选条件下无匹配订单
- **THEN** 显示无结果空状态并提供一键清筛选

### Requirement: 订单详情双列与时间线（运营端）

订单详情 SHALL 为双列抽屉：主列行项目/支付构成/履约物流/售后
卡，侧栏买家/地址/风险/标签；含时间线（事件+内部备注混排，可
添加内部备注）与条件警示卡（进行中售后置顶）。打印拣货单 SHALL
只含勾选订单拣货信息并走浏览器打印视图。

#### Scenario: 异常横幅显形
- **WHEN** 巡检发现超时未发货订单
- **THEN** 订单页顶部显示异常横幅且异常视图计数大于 0

#### Scenario: 批量打印拣货单
- **WHEN** 勾选 2 单点击打印拣货单
- **THEN** 打印视图只含这 2 单的订单号/商品/数量/收货省市
