# Change: 驾驶舱真实感重构（经营指标条 + 驻场显形规则 + 口径标注）

## Why

对照成熟电商后台与 Agent 原生产品的真实产品调研（2026-12-13）
第八节校正：首页应是任务队列+生意数字（每个数字可点进对应过滤
队列），Agent 显形要克制——驻场横幅仅当该域有待批准事项或
运行中任务时出现，无事不显示，不留「接口尚未就绪」占位；域与
Agent 映射须校正（交易中心=Order Agent、库存履约=Inventory
Agent、营销中心=Campaign Agent、商品中心=Selector，Scout/
PriceWatch 为其下属动作）；建议卡须商家语言+证据徽标+忽略反馈；
指标卡标注口径+窗口+数据截至时间；首页要有经营指标条（销售额/
订单数/客单价/转化口径+上期对比）、Alerts 未读流，KPI 与导航
角标同口径；团队状态条加进行中任务实时行。内部黑话（种子工单、
SHOPME_API_KEY、issue_type、POL 编号）不得出现在运营端。

## What Changes

- 后端 team.py（resident/overview 相关）：
  - DOMAIN_AGENTS 校正：orders=Order、inventory=Inventory、
    marketing=Campaign、products=Selector（Scout/PriceWatch 列为
    下属动作 sub_actions）、customers=Support、
    insight=Trend/Brand、analysis=Reporter、today=Supervisor；
    非名册 Agent（Order/Inventory/Campaign）以域数据合成驻场条目。
  - resident 新增：outputs（kind/title/at/ref 真实产出物）、
    pending.action/source_agent（可操作标识）、running（运行中
    任务：Agent/当前工具或阶段/已耗时）、visible（有待批准或
    运行中才为 true）、primary_action、doing_text、域别名解析；
    保留旧字段向后兼容。
  - overview 新增 running 列表与 summary.running_count。
  - 提案忽略记录：ignore_proposal 记录忽略原因并置提案 rejected
    （team_router 新增 POST /api/team/proposals/{pid}/ignore）。
- 前端 api-rc.ts：resident/告警/订单指标拉取、pending 决策分发、
  主动作执行、提案忽略、商家语言净化（黑话替换），错误统一
  friendlyError。
- ResidentAgentCard 改驻场横幅规则：仅 visible（待批准>0 或
  运行中>0）时显形（计数+待批准一键批准/驳回+处理直达+最近
  产出+巡检主动作），无事不渲染；删除「接口尚未就绪」占位。
- Overview 驾驶舱：经营指标条（今日销售额/订单数/客单价真实
  数字+较昨日对比，转化无流量数据时诚实标注；无订单数据时
  「暂无订单数据·去导入」）；KPI 与导航角标同口径（待批工单+
  待审批运行）；待办队列标注来源 Agent 且每条可点进对应过滤
  队列（URL 带筛选参数，如待发货→订单页）；Alerts 未处理流
  （可标已读/已处理，复用 /api/alerts）；自动化提案卡商家化
  （商家语言+证据徽标+忽略带原因）；「种子工单」改「示例工单
  （演示数据）」并给清理动作；快捷入口（导入订单/新建商品/
  跑选品/客服处理）；MetricCard 增加 caliber/source/asOf 与
  noData 空状态，指标卡标注口径+窗口+数据截至时间。
- TeamStatusBar：修正字段映射（on_duty/today_completed_runs/
  pending_total）并加进行中任务实时行（谁在调什么工具、已耗时）。

## Impact

- Affected specs: team-center-ui, dashboard-ui
- Affected code: backend/app/services/team.py、
  backend/app/team_router.py（新增忽略端点）、
  frontend/src/components/Overview.tsx、ResidentAgentCard.tsx、
  TeamStatusBar.tsx、shared.tsx 的 MetricCard、新增
  frontend/src/api-rc.ts、backend/tests/test_refactor_rc.py
- 不改 main.py、api.ts、App.tsx、types.ts 与其他域页面组件；
  resident/overview 字段只增不删。
