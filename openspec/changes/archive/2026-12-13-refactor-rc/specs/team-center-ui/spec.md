# team-center-ui Specification Delta

## ADDED Requirements

### Requirement: 驻场横幅显形规则

业务域驻场横幅 SHALL 仅当该域存在待批准事项或运行中任务时
显形，显示计数与一键处理入口（待批准可直接批准/驳回或直达
对应处理页）；无待批准且无运行中任务时 SHALL 不渲染横幅。
横幅 MUST NOT 显示「接口尚未就绪」类占位文案；接口失败时
SHALL 静默不渲染并将错误记入控制台。横幅 SHALL 显示该域
驻场 Agent 的真实名称与职责、最近产出（真实条目）与一键执行
主动作（如巡检生成今日编排）。

#### Scenario: 有待批准时显形

- **WHEN** 某域有待批准事项且用户打开该域页面
- **THEN** 横幅出现，显示待批准计数与每条事项的批准/驳回按钮

#### Scenario: 无事时不显示

- **WHEN** 某域无待批准事项且无运行中任务
- **THEN** 页面不渲染驻场横幅，不占位

### Requirement: 域-Agent 映射校正

驻场映射 SHALL 为：交易中心=Order Agent、库存履约=Inventory
Agent、营销中心=Campaign Agent、商品中心=Selector（Scout 与
PriceWatch 为其下属动作）、客户中心=Support、市场洞察=Trend/
Brand、数据分析=Reporter、今日运营=Supervisor。resident 接口
SHALL 返回该映射下的 Agent 条目（含职责文案），下属动作以
sub_actions 列出。

#### Scenario: 订单域驻场为 Order Agent

- **WHEN** 请求 GET /api/team/resident/orders
- **THEN** agents 首项为 Order Agent，职责为订单处置相关文案

### Requirement: resident 可操作字段与运行中任务

resident SHALL 新增 outputs（每项 kind/title/at/ref{kind,id,
route}）、pending 每项的 action（kind/id/actionable，审批门含
gate）与 source_agent、running（每项 agent/task/current_tool/
started_at/elapsed_seconds/ref）、visible（pending_count>0 或
running 非空时为 true）、primary_action、doing_text，并保留
agents/doing/recent_outputs/pending 等旧字段。域别名
（selection/listing/support/hotspots/review 等）SHALL 解析到
canonical 域并返回 requested_domain。overview SHALL 新增
running 列表与 summary.running_count，团队状态条据此显示
进行中任务实时行（谁在调什么工具、已耗时）。

#### Scenario: 运行中任务显形

- **WHEN** 某域有运行中的分析链或团队运行
- **THEN** resident.running 含该任务的 Agent、当前阶段与
  已耗时秒数，visible=true

#### Scenario: 状态条进行中行

- **WHEN** overview.running 非空
- **THEN** 团队状态条显示「进行中：{Agent} {当前工具} · 已耗时
  {时长}」实时行

### Requirement: 提案忽略记录

运营端忽略自动化提案时 SHALL 可选择反馈原因（如不适合我的
店铺/时机不对/证据不足/其他），后端 SHALL 记录忽略原因并将
提案置为 rejected，重复忽略已决策提案 SHALL 返回冲突错误。

#### Scenario: 带原因忽略提案

- **WHEN** 用户选择「证据不足」忽略某待审批提案
- **THEN** 提案状态变为 rejected，忽略记录含该原因与操作者
