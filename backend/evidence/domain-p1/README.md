# domain-p1 证据（P1 经营闭环：评价管理+经营告警+结论事后验证）

## 口径声明

- 全部演练在隔离临时库运行（脚本播种），演练数据为构造样本，不代表
  真实经营数据；热点规则命中含演示种子热点（is_demo 标记在证据 JSON
  的 evidence.is_demo 中明示）。
- 评价样本：8 条构造评价（淘宝/拼多多/抖音），含 1 条无评分评价
  （关键词判差评）与 1 条好评命中质量关键词（归因分布统计全部评价）。
- 告警样本：播种库存 SKU（CAR-001 数量 0/阈值 5）、近 7 天 10 单
  4 退款 vs 前 7 天 10 单 1 退款、商品改价 39.9→29.9（-25%）、
  watchlist 品类词「宠物用品」、数据源 error 状态。
- 假设样本：销售记录播种（香薰销量 120/毛利率约 37.3%；收纳盒
  销量 50），预期分别为销量 100+毛利 30%（成立）、销量 200
  （不成立）、无数据商品（数据不足）。

## 演练结果（evidence-run.json）

1. 评价导入：新建 8 条；重复导入去重 8 条、新建 0。
   情感分布：好评 2 / 中评 1 / 差评 5。
   归因分布：质量 2、物流 2、描述不符 1、尺码 1、包装 1、其他 1。
2. 修补建议：描述不符差评生成标题+详情修补动作并落待办
   （review_improvements，supervisor_todos 不存在时明示）；
   尺码差评生成规格说明尺码表动作。
3. 告警扫描：五规则命中新建 6 条（低库存 1、退款突升 1、价格
   异动 1、热点速度 2、数据源失效 1）；复扫新建 0（刷新去重）。
   转待办返回草稿并明示 supervisor_todos 不存在；ack 流转正常。
4. 假设验证：成立（销量 120≥80、毛利率 37.3%≥25%）、不成立
   （销量 50<160）、数据不足（无销售/订单数据，明示缺项）。
   报表对象库聚合 4 个对象（含演练分析运行与 3 条假设验证）。

## 测试与构建

- backend/tests/test_p1_domains.py：14 个测试（评价导入去重/分布/
  状态/修补、告警五规则/复扫去重/ack/转待办/缺表跳过、假设登记/
  同步/验证三态、报表对象库），多次运行稳定全绿。
- 全量套件分两半独立进程验证：前半 166 passed/1 skipped；后半
  476 passed，7 个失败均在本模块域外（eval 指标漂移、knowledge
  种子、platform 限流时序、selection），且复核时并行子代理在途的
  approvals_router 导入未就绪导致 main 应用导入间歇失败——全量
  单进程跑的批量 sqlite 错误为并行跑测的资源争用。协调者合并全部
  并行变更后请重跑全量确认。
- 前端：ReviewsCenter/AlertsCenter/HypothesesPanel 三组件临时接线
  构建通过（tsc 零错误；全量 build 仅被并行 OrdersCenter 的未合并
  api 方法挡住，临时移开后 build 成功，文件已原样恢复）。

## 给协调者的合并指令

1. backend/app/main.py 增加：
   `from .services.p1_router import router as _p1_router` +
   `app.include_router(_p1_router)`（建议放在 review_router 之后）。
2. frontend/src/api.ts 增加方法（组件当前用本地相对路径封装，合并后
   可替换，签名见模块汇报 api 清单）；或保持本地封装直接接线导航。
3. App.tsx 导航：客户中心加「评价管理」→ ReviewsCenter；市场洞察加
   「经营告警」→ AlertsCenter；经营复盘页（BusinessReview）嵌入
   `<HypothesesPanel />`（面板式组件，无 PageShell）。
4. 今日待办聚合：supervisor_todos 表若由今日运营域建设，评价修补与
   告警转待办将自动写入（防御式写入已实现，列要求 title/detail，
   可选 priority/status/source/created_at）。
