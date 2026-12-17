# Agent 执行韧性：路线引擎设计与指标口径

> 状态（2026-12-16）：路线引擎后端已落地 `backend/app/agent_routes.py`
> （线1，含障碍任务集测试 `backend/tests/test_agent_routes.py`）；
> 管理端「执行韧性」面板与运营端路线条目已按真实事件契约接入（线5）。
> 管理端聚合接口 `/api/admin/agent-resilience/*` 由协调者集成时补齐，
> 上线前管理端面板保持诚实空状态，不展示模拟数字；指标数字在障碍
> 任务集实跑后由协调者回填 README。

## 1. 问题：单路阻断 = 任务中断

v20 丝滑度轮解决了「卡死与无声等待」，但执行链仍是单路的：某个
数据源未配置、某个工具失败或超时、某次查询返回为空时，任务要么
按证据不足提前收尾，要么把问题抛回用户。真实经营环境里阻断是常态
（联盟接口没密钥、页面结构变了、限流、缓存过期），Agent 必须像人
一样：这条路走不通，换一条继续，而不是停下来汇报失败。

本轮目标（用户指令 2026-12-16）：**Agent 真正把任务执行完成、中间
不中断；一条路线失败时自动寻找替代路线（数据源/工具/查询/策略/
模型切换），切换过程对用户可见；持续优化推理与工具调用能力（规划
质量、反思深度、工具选择准确率、参数质量、并行调用）。**

## 2. 路线引擎设计

### 2.1 路线与类型

「路线」= 达成某个步骤目标的一种执行方式。路线类型六种
（`ROUTE_KINDS`，与后端 `ROUTE_KIND_LABELS` 对齐）：

| 类型 | 含义 | 典型切换 |
|---|---|---|
| `source_switch` 换数据源 | 取数渠道 | API 直连 → 公开网页抽取（Crawl4AI）→ 刷新缓存重试 |
| `tool_switch` 换工具 | 同能力换工具 | 价格查询工具失败 → 同能力替代工具/浏览器取证 |
| `query_expand` 换查询策略 | 查询构造 | 扩大关键词、拆词/粗词重试、换时间范围 |
| `strategy_switch` 换执行策略 | 执行策略 | 深挖单品 → 先广撒候选再收敛 |
| `model_role_retry` 换模型角色重试 | 推理模型 | 规划模型失败 → 快速决策模型重试/降级（明示） |
| `evidence_repair` 证据修复 | 成本等参数缺口 | 商家记忆/成本配置自动填充（旧证据修复整合为路线类型之一） |

### 2.2 决策循环

路线引擎（`RouteExecutor`）与既有自主循环
plan→tool evidence→reflect→re-query→conclude 衔接：证据充分性
判定不通过时进入路线循环，而不是直接收尾。

1. **规划候选**：`plan_routes` 按当前缺口/失败状态生成候选路线
   （上限 14 条），已尝试过的路线签名（工具+参数）不重复入队。
2. **打分排序**：`score_route` 确定性收益/成本打分
   （预期收益 × 触发匹配 ÷ 成本因子；触发匹配看路线 trigger 与
   当前缺口/失败工具的交集），低于最低分阈值 `MIN_ROUTE_SCORE`
   （0.08）的路线不进入尝试队列，避免为凑数浪费预算。发
   `route.planned`（候选全集+评分）。
3. **阻断分类**：缺口先按 9 类 GAP 分类（数据源未连接、查询太窄、
   抽取失败/限流、缓存过期、候选无数据、成本未填、工具失败、模型
   失败、未分类），分类决定换哪种路线：查询太窄先换查询策略，
   数据源未连接换数据源，成本未填走证据修复。
4. **绕路执行**：在路线预算内（§3）逐条尝试，发 `route.switched`
   （from/to/路线类型/原因/评分），运营端执行流以人话条目呈现
   （「切换到替代路线：国内源公开抽取」），用户不被打断。每条路线
   产出经证据硬门校验（来源+时间+哈希），不过门拒绝并继续下一条。
5. **收益核验**：每条路线尝试后发 `route.attempted`（outcome：
   `repaired` 已补齐 / `evidence_added` 已补证据 / `unavailable`
   工具未配置 / `not_found` 无数据 / `evidence_rejected` 证据未过
   硬门 / `failed`），并重新做充分性判定；补齐即回主流程继续原任务。
6. **耗尽收尾**：预算内全部路线走不通时发 `route.exhausted`
   （尝试总次数+已试路线+缺失项），按证据不足出有界结论并生成带
   路线尝试记录的行动卡（仅用户侧缺项）。拒绝下结论仍是最后手段，
   且必须带已尝试清单——与 16:05 证据规则一致：先查为什么缺、
   能自动修的自动修。

### 2.3 与既有机制的关系

- **证据硬门不变**：换路线不降低证据标准；网页抽取证据仍标
  `web_extracted` 待核验，无真实证据不下结论。绕路是为了拿到真
  证据，不是绕过证据门。
- **审批门不变**：工具路由权重只影响尝试顺序；commit 工具仍须
  人工批准或会话授权，绕路不会把写动作换成未审批路径。
- **看门狗/证据修复衔接**：证据缺口诊断（evidence.gap_*）是路线
  引擎在 `source/query` 维度的一次绕路实现；路线引擎把「修复
  动作」泛化为五维路线切换并统一留痕。
- **配置快照**：路线策略变更只影响新运行；在途运行固定启动时的
  策略版本（与既有配置治理一致），管理端保存前有影响预检。

## 3. 路线策略（管理端治理）

管理端「运行治理 → 执行韧性 → 路线策略」配置，走既有配置版本
机制（版本化落库、影响预检、审计）：

| 字段 | 含义 | 契约默认（后端常量） |
|---|---|---|
| `enabled` | 启用路线引擎 | `true` |
| `max_total_attempts` | 路线总尝试预算（全局尝试上限） | 8（`DEFAULT_MAX_TOTAL_ATTEMPTS`） |
| `deadline_s` | 路线引擎总时限（秒） | 180（`DEFAULT_DEADLINE_S`） |
| `default_route_time_budget_s` | 单路线默认时间预算（秒） | 30 |
| `min_route_score` | 路线最低分阈值（低于此分不尝试） | 0.08（`MIN_ROUTE_SCORE`） |
| `max_planned_routes` | 规划候选路线上限 | 14 |
| `source_priority` | 数据源优先级（靠前优先，影响换数据源路线排序） | 注册顺序 |
| `tool_weights` | 工具路由权重（影响换工具路线排序，0=停用该工具路线） | 全部 1 |
| `exhausted_policy` | 路线耗尽收尾：`conclude_insufficient` / `ask_user` | `conclude_insufficient` |

预算是韧性的护栏：没有上限的重试是烧钱，不是韧性。超限后明示
收尾，不静默失败。

## 4. 事件契约（route.*）

后端路线引擎经运行事件流发出（`agent_events.py` 事件契约登记），
运营端 `runReducer` 消费、`toolHuman.humanRouteSwitchText` 人话化
（优先后端 `human_summary`）、管理端绕路审计聚合：

| 事件 | 时机 | 关键载荷 |
|---|---|---|
| `route.planned` | 候选路线规划完成 | `routes[]`（route_id/kind/kind_label/title/score/gain_label）、`route_count`、`max_total_attempts`、`gap_kinds`、`failed_tools`、`human_summary` |
| `route.switched` | 决定换路线 | `from_route`、`to_route`（route_id）、`route_kind`、`kind_label`、`reason`、`expected_gain`、`gain_label`、`cost{tool_calls,credits}`、`score`、`human_summary` |
| `route.attempted` | 单条路线尝试结束 | `route_id`、`route_kind`、`attempt`、`outcome`、`tool`、`evidence_ids`、`error`、`human_summary` |
| `route.exhausted` | 预算内路线用尽 | `attempts_total`、`routes_tried`、`missing_items`、`human_summary` |

`outcome` 枚举：`repaired`（已补齐证据）、`evidence_added`（已补
证据未充分）、`unavailable`（工具未配置）、`not_found`（无数据）、
`evidence_rejected`（证据未过硬门）、`unsupported_action`、
`failed`。同一 `route_id` 的 switched/attempted 更新同一条目
（运营端不重复造条目，管理端审计按 route 聚合）。旧
`evidence.repair_attempted/repaired` 事件在兼容期并行发出，证据
修复路线与旧修复动作经 `REPAIR_ACTION_ROUTE_KIND` 映射。

## 5. 管理端接口契约

| 接口 | 用途 |
|---|---|
| `GET /api/admin/agent-resilience/metrics` | 韧性指标（§6 口径，带分母计数） |
| `GET /api/admin/agent-resilience/route-policy` | 路线策略当前版本 + 生效口径 + 数据源/工具目录 |
| `PUT /api/admin/agent-resilience/route-policy` | 保存新版本（影响预检 + 审计，只影响新运行） |
| `GET /api/admin/agent-resilience/route-switches` | 绕路决策审计列表（分页，可按 run/关键词过滤） |
| `GET /api/admin/agent-resilience/route-switches/{id}` | 单次绕路详情（候选集/收益/证据引用） |

接口未上线时返回 404，前端呈现「韧性接口尚未上线」诚实空状态；
无样本时 `available=false` 或比率为 `null`，前端显示「暂无样本」
而非 0%。

## 6. 指标口径

所有比率必须带分母计数同屏呈现；样本为 0 时比率为 `null`。

| 指标 | 口径 | 分子 / 分母 |
|---|---|---|
| 绕路成功率 | 路线尝试后证据补齐（outcome=repaired）的比例 | `detour_succeeded` / `detour_attempts` |
| 工具命中率 | 首选工具即产出可用结果的比例（工具选择准确率） | `tool_first_hit` / `tool_calls` |
| 参数一次成功率 | 参数首次即通过校验并执行的比例（参数质量） | `param_first_try_ok` / `tool_calls` |
| 平均路线数 | 每运行实际走过的路线条数均值（首选计 1） | `total_routes` / `runs_measured` |
| 障碍任务集绕路成功率 | 单路阻断任务中靠替代路线完成的比例 | `obstacle.passed` / `obstacle.total` |
| 绕路缺口分布 | `route.switched` 按 `gap_kind`（9 类）聚合 | 次数与占比 |
| 路线类型分布 | `route.switched` 按 `route_kind` 聚合 | 次数与占比 |

验收方式：障碍任务集（故意阻断单条路线：停用某数据源、让某工具
失败、给空结果查询等）实跑，测绕路成功率；同时看工具命中率与
参数一次成功率是否随工具路由优化上升。指标由后端按运行事件与
工具执行记录现算（与门禁指标同源），不手工填报。

## 7. 界面与截图

- 管理端：运行治理 → 执行韧性（韧性指标 / 路线策略 / 绕路审计），
  截图 `docs/screenshots/v22-resilience/01-03`（接口上线前为诚实空状态）。
- 运营端：工作台执行流路线条目（已规划替代路线 / 已切换路线继续 /
  替代路线尝试结果 / 替代路线已用尽），截图
  `docs/screenshots/v22-resilience/04-05`（本地实例真实运行：
  选品任务 8 条路线全程留痕后有界收尾）。

## 8. 诚实边界

- 路线引擎只能换「已有」的路线：所有数据源都未配置时，绕路终点
  仍是行动卡（去配置），不是变出数据。
- 网页抽取路线受白名单/robots/限流约束，不绕登录墙与验证码；
  抽取证据等级不变。
- 模型切换只在已配置模型间进行；无模型可用时降级规则引擎并明示，
  不假装模型在工作。
- 指标是运行样本的统计，不是承诺值；样本量小时波动大，面板带
  分母呈现供判断。
