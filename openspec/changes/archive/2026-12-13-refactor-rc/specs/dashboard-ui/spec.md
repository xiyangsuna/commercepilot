# dashboard-ui Specification Delta

## ADDED Requirements

### Requirement: 首页经营指标条

今日运营驾驶舱 SHALL 显示经营指标条：今日销售额、今日订单数、
客单价（均来自订单导入/接口数据，带较昨日上期对比）与转化
口径（无流量数据时诚实标注「暂无流量数据」及口径说明，MUST
NOT 编造转化率）。无任何订单数据时 SHALL 显示「暂无订单数据」
与「去导入」动作入口。每张指标卡 SHALL 标注口径、统计窗口与
数据截至时间。

#### Scenario: 有订单数据时显示真实数字

- **WHEN** 订单库有今日与昨日订单
- **THEN** 指标条显示今日销售额/订单数/客单价真实数字与
  较昨日涨跌

#### Scenario: 无订单数据空状态

- **WHEN** 订单库为空
- **THEN** 指标条显示「暂无订单数据 · 去导入」，点击跳订单页

### Requirement: 待办队列直达过滤队列与角标口径

待办队列每条 SHALL 标注来源 Agent，并可点进对应过滤队列
（跳转时 URL 带筛选参数，如待发货→订单页待发货视图、待批
工单→客服页）。驾驶舱「今日待办」KPI SHALL 与导航角标同口径
（待批准工单数+待审批运行数，同一数据源 overview bootstrap）。

#### Scenario: 待发货直达订单队列

- **WHEN** 用户点击待办队列中的「订单待发货」事项
- **THEN** 跳转订单页且 URL 带 status=pending_ship 筛选参数

#### Scenario: KPI 与角标一致

- **WHEN** 导航角标显示 N
- **THEN** 驾驶舱今日待办 KPI 显示同一数值 N 并标注同口径

### Requirement: 首页 Alerts 未处理流

驾驶舱 SHALL 显示经营告警未处理流（来自 /api/alerts 的 open
告警：等级/域/标题/时间），可标已读（ack）或已处理（close）；
无未处理告警时 SHALL 显示真实空状态与「执行扫描」入口。

#### Scenario: 标记告警已处理

- **WHEN** 用户点击某条未处理告警的「已处理」
- **THEN** 调用告警关闭接口，该告警从未处理流移除

### Requirement: 建议卡商家化与黑话清场

自动化提案卡 SHALL 使用商家语言（标题/原因/建议动作可懂），
证据以徽标呈现（来源/评估结果/新鲜度/状态），并提供「忽略」
按钮带反馈原因选择。运营端 MUST NOT 出现种子工单、
SHOPME_API_KEY、issue_type、POL 编号等内部黑话：种子工单
改称「示例工单（演示数据）」并提供清理动作，密钥名改称
「商品数据源密钥」等商家表述。

#### Scenario: 提案卡证据徽标

- **WHEN** 驾驶舱显示待审批提案
- **THEN** 卡片显示商家语言标题与来源/评估/新鲜度徽标，
  无内部黑话

#### Scenario: 示例工单清理

- **WHEN** 存在待核实的示例工单
- **THEN** 待办显示「示例工单（演示数据）」并提供一键清理动作

### Requirement: 指标卡口径标注组件

MetricCard SHALL 支持可选 caliber（口径）/source（来源）/
asOf（数据截至时间）属性并以小字渲染；noData 时 SHALL 显示
「暂无数据」与导入/处理动作，MUST NOT 以 0 装饰。驾驶舱
SHALL 提供快捷入口区（导入订单/新建商品/跑选品/客服处理等
真实动作）。

#### Scenario: 指标卡口径小字

- **WHEN** 指标卡传入 caliber/source/asOf
- **THEN** 卡片下方显示「口径：… · 来源：… · 截至 …」小字
