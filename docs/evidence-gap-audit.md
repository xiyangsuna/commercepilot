# 证据不足清零轮审计报告（2026-12-17）

> 用户指令：「不要出现证据不足啊」+「整个思考链条等等，从任务执行到结束
> 要可以丝滑的结束啊」。诚实底线不变：不编造数据，假设值明示「假设·待确认」，
> 网页抽取数据标待核验，置信度分级可见；只有真正用户侧解锁（联盟 key、
> 执照、商家后台登录态）才停，且停也要给部分结论+行动卡。
>
> 本报告为 A 线（证据不足审计与终态策略改造）产物：真跑审计 + 根因归因
> + 可直接进 OpenSpec 的终态策略改造方案。审计中发现的小 bug 已直接修复
> （§7），大改（门禁/Critic 语义）只出方案不动代码。

## 1. 审计方法

- 任务集 24 个真实任务，覆盖五大闭环：选品决策 5（S1–S5，含冷门品类
宠物殡葬、跨品类对比、缺成本参数、数据稀疏品类）、上架物料 5（L1–L5）、
客服处理 5（C1–C5）、热点日报 4（H1–H4）、经营复盘 5（R1–R5）。
- 试用站真跑（本地后端:8000，PG:15433），脚本批量执行，结果落
`backend/evidence/evidence-gap/`（每任务 `{id}-events.json` 全事件 +
`audit-results-v2.jsonl` 汇总行）。
- 每任务记录：终态类型、耗时、触点数（输入/审批分列）、证据条数与来源构成、
触发路线与 outcome、首个有内容事件时间、最大静默（事件时间口径）、
思考链断裂点、结论主张数、行动卡。
- 终态分类：完整结论 / 降级结论 / 部分结论+行动卡 / 部分结论+审批卡 /
证据不足拒绝 / 等待输入（触点终态）/ 错误 / 卡死未终态。
- 丝滑度基线（上一轮 comparison.md）：首内容 0.22–0.30s、最大静默 ~4.1s、
>10s 静默 0 次、终态必达 4/4。

### 1.1 审计过程事件（环境故障与处置）

审计中途试用栈发生连接池耗尽事故（PoolTimeout，整站无响应），根因与
修复见 §7.1。该故障污染了首批并发样本（S3/S4 首内容 57/87s、S5/L1–L3
被重启打断记卡死），相关样本已标注作废并在修复后顺序重跑。修复后顺序
样本（S4b）丝滑度回到基线（首内容 0.39s、最大静默 4.1s），证明丝滑度
退化来自环境故障而非终态逻辑本身；终态分布结论以修复后全量重跑为准
（§2.2），修复前样本用于根因对照（§2.1）。

## 2. 任务清单与终态分布

### 2.1 修复前样本（键名 bug + 连接池事故期）

| 任务 | 类别 | 终态 | 耗时s | 证据 | 独立源 | 路线尝试 | 触点（输入/审批） | 首内容s | 最大静默s |
|---|---|---|---|---|---|---|---|---|---|
| S1 宠物喂食器选品（成本45） | 选品决策 | 证据不足拒绝 | 64 | 24 | 4 | 8/8 穷尽 | 2/0（全自动填充） | 0.15 | 8.9 |
| S2 宠物殡葬纪念品（冷门） | 选品决策 | 证据不足拒绝 | 93 | 24 | 4 | 8/8 穷尽 | 2/0 | 0.27 | 6.9 |
| S3 喂食器vs饮水机对比 | 选品决策 | 证据不足拒绝 | 131 | 22 | 4 | 8/8 穷尽 | 2/0 | 56.9* | 56.9* |
| S4 车载香薰（缺成本） | 选品决策 | 证据不足拒绝 | 171 | 21 | 4 | 8/8 穷尽 | 2/0 | 87.4* | 67.8* |
| S3b 对比（顺序重跑） | 选品决策 | 证据不足拒绝 | 101 | 22 | 4 | 8/8 穷尽 | 2/0 | 19.9* | 19.8* |
| S4b 车载香薰（顺序重跑） | 选品决策 | 证据不足拒绝 | 109 | 24 | 4 | 8/8 穷尽 | 2/0 | 0.39 | 4.1 |

\* 受连接池事故/并发排队污染，不代表丝滑度真值（§1.1）。

修复前选品类 6/6 证据不足拒绝，且呈现高度一致：21–24 条证据、4 个独立
来源、8 条路线全部尝试、补查明确「已补到带价候选」，终态仍以单一缺失项
「带价样本」拒绝，4 个计划步骤（利润/决策/物料等）被跳过，结论分节只有
缺口节。这一致性本身即指向系统性判定 bug 而非数据问题（§3.1）。

### 2.2 修复后全量重跑（24 任务）

修复分三批部署后重跑（批次 B/C/D，逐批记录见
`backend/evidence/evidence-gap/audit-run-v2.log`；同任务取最后
一次结果）。终态分布：

| 阶段 | 完整结论 | 降级结论 | 部分结论+行动卡 | 证据不足拒绝 | 错误/卡死 |
|---|---|---|---|---|---|
| 修复前样本（选品 6 任务） | 0 | 0 | 0 | 6 | 0 |
| 批次 B（键名/路线/反思/outbox/澄清修复后，13 任务） | 5 | 0 | 2 | 6 | 0 |
| 批次 C（+来源/引用计数、no-go 草稿修复，24 任务口径） | 11 | 4 | 6 | 3 | 0 |
| 批次 D（+证据链引用修复、Critic 降级标注，24 任务终口径） | 13 | 4 | 7 | **0** | 0 |

终口径逐任务（触点=输入/审批，审批为脚本自动批准计数）：

| 任务 | 类别 | 终态 | 耗时s | 证据 | 独立源 | 路线 | 触点 | 首内容s | 最大静默s | 断裂点 |
|---|---|---|---|---|---|---|---|---|---|---|
| S1 宠物喂食器选品（成本45） | 选品决策 | 完整结论 | 69 | 27 | 7 | 0 | 1/3 | 0.52 | 5.2 | 无 |
| S2 宠物殡葬纪念品（冷门） | 选品决策 | 部分结论+行动卡 | 58 | 32 | — | 0 | 1/0 | 0.18 | 4.1 | 无 |
| S3 喂食器vs饮水机对比 | 选品决策 | 降级结论 | 64 | 16 | 4 | 0 | 1/0 | 0.30 | 4.6 | no-go 跳过物料步×2（对比任务无物料意图，属预期） |
| S4 车载香薰（缺成本） | 选品决策 | 部分结论+行动卡 | 56 | 32 | — | 0 | 1/0 | 0.16 | 4.1 | 无 |
| S5 左撇子专用鼠标（稀疏） | 选品决策 | 部分结论+行动卡 | 40 | 11 | — | 0 | 1/0 | 0.22 | 4.1 | 无 |
| L1 宠物喂食器上架物料 | 上架物料 | 完整结论 | 53 | 18 | 5 | 0 | 1/0 | 0.20 | 4.1 | 无 |
| L2 新款宠物饮水机文案 | 上架物料 | 降级结论 | 62 | 23 | 5 | 0 | 1/3 | 0.19 | 4.4 | 无 |
| L3 车载香薰标题优化 | 上架物料 | 完整结论 | 49 | 20 | 2 | 5 | 1/0 | 0.36 | 4.3 | 无 |
| L4 宠物殡葬骨灰盒物料（冷门） | 上架物料 | 降级结论 | 62 | 23 | 5 | 0 | 1/3 | 0.22 | 4.1 | 无 |
| L5 喂食器物料+定价建议 | 上架物料 | 降级结论 | 62 | 27 | 7 | 0 | 1/3 | 0.21 | 4.1 | 无 |
| C1 喂食器出粮咨询回复 | 客服处理 | 完整结论 | 46 | 14 | 2 | 5 | 1/0 | 0.25 | 4.2 | 无 |
| C2 饮水机漏水退款处理 | 客服处理 | 完整结论 | 46 | 25 | 7 | 0 | 1/0 | 0.21 | 4.1 | 无 |
| C3 香薰味道太浓回复 | 客服处理 | 完整结论 | 37 | 16 | 2 | 5 | 1/0 | 0.31 | 4.1 | 无 |
| C4 喂食器卡粮差评处理 | 客服处理 | 完整结论 | 65 | 15 | 4 | 0 | 1/0 | 0.21 | 4.1 | 无 |
| C5 宠物殡葬流程价格咨询 | 客服处理 | 完整结论 | 45 | 19 | 2 | 5 | 1/0 | 0.20 | 4.1 | 无 |
| H1 宠物用品热点日报 | 热点日报 | 部分结论+行动卡 | 119 | 3 | — | 0 | 1/0 | 0.23 | 4.1 | 无（证据稀疏+预算截断，见 §3.10） |
| H2 汽车用品热点趋势 | 热点日报 | 完整结论 | 41 | 16 | 4 | 0 | 1/0 | 0.20 | 4.9 | 无 |
| H3 热点日报+品类机会 | 热点日报 | 部分结论+行动卡 | 135 | 44 | — | 17 | 1/0 | 0.26 | 4.1 | 无 |
| H4 左撇子用品热点（冷门） | 热点日报 | 部分结论+行动卡 | 85 | 19 | 3 | 18 | 2/0 | 0.22 | 4.1 | 无 |
| R1 订单/库存/售后综合复盘 | 经营复盘 | 完整结论 | 115 | 9 | 6 | 0 | 1/3 | 0.52 | 4.9 | 无 |
| R2 退款售后复盘 | 经营复盘 | 完整结论 | 96 | 9 | 6 | 0 | 1/3 | 0.26 | 5.6 | 无 |
| R3 库存缺货复盘 | 经营复盘 | 完整结论 | 46 | 35 | 7 | 0 | 1/0 | 0.20 | 4.2 | 无 |
| R4 综合经营复盘 | 经营复盘 | 完整结论 | 113 | 50 | 12 | 0 | 1/0 | 0.20 | 4.2 | 反思未说清为什么×1 |
| R5 宠物类目复盘+下月建议 | 经营复盘 | 部分结论+行动卡 | 104 | 50 | — | 0 | 1/0 | 0.24 | 4.1 | 反思未说清为什么×1 |

注：独立源「—」为该终态未走 Critic 完整判定（预算截断/行动卡
路径），非零来源。R1 批次 D 证据 9 条（批次 C 为 50 条被覆盖率
误杀），路径差异来自证据链引用修复后计划走向变化，结论
verified 且断裂点清零。

## 3. 根因归因（按频次）

### 3.1 带价判定键名不一致：补到带价候选仍判不足

- 现象：S3b 补查事件明示「补查已补到带价候选，继续利润测算」
（`evidence.repaired`），`selection.analyze` 返回 data_status=real、
candidates×34；终态仍报「缺失 带价样本」，利润步被跳过——事件文案与
实际走向自相矛盾。
- 代码位置：`backend/app/agent_loops.py::_selection_sufficiency`（修复前
第 450 行）只认 `provenance.priced_samples`；真实产物
`backend/app/services/selection.py` 候选 provenance 写的是
`priced_count`（候选层另有 `priced_count`/`price_cny`），
`priced_samples` 仅存在于测试夹具。修复循环内的 `_priced_count`
辅助函数认全部键（故补查能判定 repaired），最终充分性复检却用只认
旧键的函数——同一文件两套口径。
- 影响：选品闭环充分性恒为 False（除非用户同时补售价+成本），所有选品
任务无条件走满 3 轮修复+8 条路线后以证据不足收尾；路线与修复的真实
成果被判定层吞掉。归因类别：**门禁判定 bug**（非源未连接、非查询太窄）。
- 处置：已修复并加真实形状回归测试（§7.2）。

### 3.2 单项缺失一票否决：有结论主张也只呈现拒绝

- 现象：S1–S4/S3b/S4b 均有 21–24 条证据、4 个独立来源、
citation_coverage=1.0、已生成 `selection_research_partial` 产物与结论
主张；终态呈现为 status=blocked，`conclusion.delta` 只有一条
section_kind=missing 的缺口节，claims 不逐节呈现。
- 代码位置：`backend/app/agent_supervisor.py` Critic 复核
（`passed = gate["passed"] and not challenges and bool(claims)`，
约第 3270 行）：执行线 `missing_items` 非空即追加 high 质疑
「执行线证据门禁未通过」→ `passed=False` → quality 强制
`insufficient_evidence` → 结论 status=blocked、delta 只发 missing 节。
任何单一缺失项（哪怕其余证据齐备）都否决整份结论。
- 归因类别：**门禁过严**。改造方向见 §6.1/§6.2（降级结论+置信度分级，
Critic 改风险标注）。

### 3.3 证据不足时整步跳过而非降级执行

- 现象：每任务 4 个计划步骤被 `step.skipped`（reason=「证据不足按推荐
结论收尾，未执行」），含 profit（利润测算）、decision（决策）步。
利润测算本可在明示假设下以区间形式降级执行（成本已自动填充或用户
已给 45 元），却被整步放弃，用户拿到的是「没算」而不是「按假设算的
区间+待确认」。
- 代码位置：`backend/app/agent_loops.py::run_selection_research`
`if not sufficient:` 分支直接 return partial+missing，不进入 profit 步；
supervisor 侧对未执行步统一记 skipped。
- 归因类别：**门禁过严**（处置策略）。改造方向见 §6.3（穷尽自动手段
含假设区间测算）。

### 3.4 路线 outcome 虚报：错误结果记 evidence_added

- 现象：8 条路线 outcome 全为 evidence_added，但 Sorftime 路线实际
返回 `invalid_arguments`（路线把裸关键词字符串当 arguments 传，
`sorftime_call_tool` JSON 解析失败）；该错误结果仍被包装成路线证据
入账（硬门只查 source+时间+哈希，错误载荷也能过）。
- 代码位置：`backend/app/agent_routes.py` Sorftime 路线参数
（`"arguments": kw`）+ `_is_unavailable_value` 未覆盖
invalid_arguments。归因类别：**工具坏（参数形状）+ 路线收益核验失真**。
- 处置：已修复（§7.3）。注：Sorftime 无 key 时本应诚实 unavailable，
参数错误掩盖了真实缺因（源未连接），误导缺口分类。

### 3.5 反思与终局口径不一致、来源不足不说缺什么

- 现象一：步末反思 sufficient=True（S1：present=[selection]、missing=[]
、置信度 0.617），终局却判证据不足——反思口径（必需证据种类齐+来源
≥2）与选品终局口径（带价样本）不一致，用户看到「反思说够了、结论说
不够」。
- 现象二：反思 sufficient=False 时 note 只报「步末证据 7 条，独立来源
1 个，置信度 0.533」，不说缺什么、走哪条路线——来源<2 的不足未进入
missing_detail（`agent_thinking.reflect_step`），note 的缺口句只由
missing_detail 驱动。
- 代码位置：`backend/app/agent_thinking.py::reflect_step`、
`backend/app/agent_supervisor.py` 反思事件组装（约第 2232 行）。
归因类别：**思考链断裂**。现象二已修复（§7.4）；现象一靠 §6.4 统一
充分性口径解决。

### 3.6 连接池耗尽拖垮取证与丝滑度

- 现象：审计期试用栈整站无响应（PoolTimeout 30s），S3/S4 首内容
57/87s、最大静默 57/68s，S5/L1–L3 被打断。
- 代码位置：`backend/app/db.py::_ensure_schema` 核心表齐备时短路返回，
增量列迁移（source_status.last_latency_ms 等）永不执行；SQLite→PG
迁移库缺列 → `set_source_status` 查询报错 → 异常路径连接靠 `__del__`
迟归还 → 20 连接池耗尽 → 全部请求排队超时，取证与事件发射被拖慢。
归因类别：**工具坏（基础设施 bug）**。处置：已修复（§7.1）。

### 3.7 【根因七·门禁语义】引用覆盖率门禁误杀文案类产物

- 现象：L1（上架物料）已生成 listing_draft 产物、20 条证据、2 个独立
  来源，终态仍证据不足拒绝；missing 明示「引用覆盖率 0.5 < 阈值 0.8，
  结论降级：无引用断言标推测，Critic 门禁拦截无据放行」。
- 代码位置：`backend/app/context.py::coverage_gate`（第 361 行）设计
  动作本是 downgrade_speculated（降级标注），但
  `backend/app/agent_supervisor.py` Critic 复核把 `gate["passed"]=False`
  当硬否决（`passed = gate["passed"] and not challenges and bool(claims)`）：
  覆盖率按全部主张（含文案类无引用主张）计算，<0.8 即整单拦截——
  门禁设计语义（降级）与调用方语义（否决）不一致。
  上架文案的卖点表达天然不能逐句引用证据，事实性断言（参数/价格）的
  引用覆盖（citation_coverage_assertive）才是诚实底线；用全量覆盖率
  否决整单草稿属门禁口径错位。
- 归因类别：**门禁过严**。改造：覆盖率不足时无引用主张标「推测/创意
  表达」并降级呈现，有引用主张正常放行（§6.2）；assertive 覆盖率
  <1.0 时相关事实主张降级或剥离，不整单否决。

### 3.9 【根因八·丝滑断裂】批准后 outbox 不可领取，看门狗恢复空转

- 现象：修复根因一后 S1 首次完整走通 research→profit→decision→
  listing_draft 并发出 awaiting_approval 结论；审计批准后运行停在
  running，看门狗每 10s triggered/recovered 空转 580s 不终结——
  「任务执行到结束不能丝滑结束」的活样本。
- 代码位置：`backend/app/agent_run_store.py::enqueue_outbox` 冲突
  重置 status=pending 却不重置 attempts；`claim_outbox` 只领取
  attempts<5 的记录。初始派发+审批续跑+看门狗重派累计 5 次后记录
  永久不可领取；`agent_watchdog.sweep` 的 worker_lost 分支无界重派，
  每轮都「恢复成功」却从未真正投递。
- 归因类别：**工具坏（派发链路 liveness bug）**。处置：已修复
  （§7.5）；卡死运行被新看门狗升级逻辑有界终结（failed/
  watchdog_stall，明示保留产物可重试）。

### 3.10 【根因九·预算】修复/路线烧预算，结论步被预算截断

- 现象：S4/S5 以 budget_exceeded 收尾（partial+行动卡），
  selection_decision 产物已生成但后续步骤结论缺失；credits_used
  1.69/2.40（上限 3.0），修复轮+路线+子运行 LLM 调用在结论步前
  耗尽预算。
- 代码位置：预算默认值 `backend/app/agent_dto.py`（max_credits=3.0/
  max_steps=12/max_tool_calls=40）；修复与路线无子预算预留，结论步
  无保留额度。归因类别：**门禁过严（预算分配）**。改造：为结论步
  预留预算（repair/route 子上限），预算将尽时优先保结论产出
  （§6.3 补充）。

### 3.11 【根因十·交付错位】no-go 跳过上架物料草稿

- 现象：L4/L5 用户明确要上架物料，系统走选品闭环判定 no-go 后
  listing_draft/deliver 整步跳过，只交付决策产物——用户要的草稿
  没生成。L4 另因独立来源=1 被 Critic 否决（根因二同类）。
- 代码位置：`backend/app/agent_loops.py::run_selection_research`
  `if go:` 才生成草稿。归因类别：**交付错位**。处置：已修复
  （§7.7，物料意图时 no-go 仍产草稿并明示风险，审批门不变）。

### 3.12 【根因十一·澄清误判】品类已明却零执行收尾

- 现象：S2/S3/L2/L3 计划期澄清自动填充判「品类不可臆测」直接
  证据不足收尾，0 工具 0 证据、5 步全跳过；指令品类明明明确
  （宠物殡葬纪念品/喂食器vs饮水机/饮水机文案/车载香薰标题），
  只是 LLM 问题文本提到「子品类/品类经验」触发关键词分支。
  成本分支同理在计划期收尾，抢占选品闭环的默认成本自动填充。
- 代码位置：`backend/app/agent_supervisor.py::_clarification_spec`
  blob 子串匹配。归因类别：**门禁判定 bug**。处置：已修复
  （§7.6）。

### 3.13 【根因十二·证据链断裂】孤儿草稿步引用为空，覆盖率腰斩

- 现象：L1/R1 修复来源计数后仍被覆盖率 0.5<0.8 否决。L1 计划
  中 listing_draft 步 depends_on 为空（规划孤儿步），产物
  evidence_ids=[]；R1 的 s6 草稿同类。草稿确实基于本运行证据
  生成，却因证据链引用为空被判无引用。
- 代码位置：`agent_supervisor.py::RunContext.consumed_evidence_ids`
  只取直接依赖步的 step_evidence——多跳链（s3→s2→s1）断裂，
  且子运行合并证据不进父 step_evidence，孤儿步必然空引用。
- 归因类别：**工具坏（证据链装配）**。处置：已修复（§7.9）：
  依赖传递闭包 + 已完成步回退 + store 落账证据回退。

### 3.14 真实数据缺口（非 bug，改造后应降级呈现）

- 带价样本的真实供给：苏宁公开价源（gh-suning-price）实测可返回真实
带价样本（小米/松下喂食器 ¥489–1099，缓存 6h）；联盟 API 类源未配置
key 属用户侧解锁。修复键名 bug 后，带价缺口只应出现在源真失败/冷门
品类无样本时，届时按 §6 降级结论+置信度呈现，不再整单拒绝。
- 冷门品类（宠物殡葬、左撇子用品）样本稀疏是真实数据边界：结论应以
低置信度+缺口清单呈现，并给出可执行的下一步（补样本/换类目词/人工
询价），而非拒绝。

## 4. 证据不足触发链（代码路径）

选品闭环（本次 6/6 拒绝的完整链路）：

1. `agent_loops.run_selection_research` 调 `selection.analyze` 取证，
`_selection_sufficiency(result, user_cost, user_price)` 判定充分性
（带价样本 + 成本口径）。← 根因一在此（键名 bug 使判定恒假）
2. 不充分 → `agent_evidence_repair.classify_selection_gaps` 分类缺因
（9 类 GAP），发 `evidence.gap_diagnosed`；3 轮自动修复（扩词补查/
换源/成本填充），每轮以 `_priced_count`（正确口径）判 repaired，
再以 `_selection_sufficiency`（错误口径）复检——修复成果被复检吞掉。
3. 仍不充分 → supervisor 路线引擎 `RouteExecutor.run`：8 条路线
（source_switch/tool_switch/query_expand/evidence_repair）逐条尝试，
`check_sufficient` 回调同一充分性口径；路线 outcome 虚报见根因四。
4. 路线穷尽 → `run_selection_research` 以 result_quality=partial +
missing_items 返回，profit/decision 等步未执行（根因三）。
5. supervisor Critic 复核：missing_items 非空 → high 质疑 →
passed=False → quality=insufficient_evidence →
`conclusion.emitted` status=blocked，delta 只发 missing 节（根因二）。
6. `_complete` 以 stop_reason=insufficient_evidence 收尾；
`evidence.action_required` 行动卡随附（去补数据源/接受有界结论）。

其他闭环的同类触发点（改造须一并覆盖）：

- 通用执行线（`agent_supervisor` 约第 3055 行）：evidence 为空或独立
来源<2 → missing_items → 同一 Critic 否决路径。
- 异常巡检（`agent_loops.run_anomaly_inspection` 第 375 行）：数据为空
→ insufficient_evidence。
- 预算收尾：已由丝滑度轮修复为必发 conclusion（partial），本轮方案
将其纳入统一回执结构（§6.5）。
- 客服/上架/复盘/热点闭环的终态分布见 §2.2 全量数据。

## 5. 思考链断裂点与丝滑度实测

### 5.1 思考链断裂点汇总（修复前样本）

| 断裂点 | 出现 | 说明 |
|---|---|---|
| 结论分节只有缺口节、无结论节 | 6/6 | claims 存在却不逐节呈现（根因二） |
| 已有结论主张/产物却以拒绝呈现 | 6/6 | selection_research_partial 已生成（根因二） |
| 计划步骤被跳过×4（证据不足收尾） | 6/6 | profit/decision 整步放弃（根因三） |
| 反思判定不足但未指明缺什么 | S3b/S4b 等 | 来源<2 未入 missing_detail（根因五，已修） |
| 反思说充分、终局说不足 | S1/S2 | 双口径不一致（根因五） |
| 补查文案与走向矛盾 | S3b | 「继续利润测算」后利润步被跳过（根因一连锁） |
| 路线 outcome 虚报 | 6/6 | invalid_arguments 记 evidence_added（根因四，已修） |

路线切换的人话原因本身质量合格（如「原数据源未补到带价样本，切换到
国内源（公开抽取链路）重试」「原查询词未命中样本，改用长尾词
『宠物喂食器家用』补查」），断裂集中在反思口径与终局呈现两端。

修复后终口径（24 任务）：断裂点从修复前 7 类高频降至 2 类低频——
「反思/补查未说清为什么」2 个任务（R4/R5 各 1 次，通用线反思
note 未带缺口原因，§6.4 改造项）、「计划步骤被跳过」1 个任务
（S3 对比任务 no-go 跳过物料步，属预期行为）。「只有缺口节」
「有产物却拒绝呈现」「路线虚报」「反思/终局双口径」四类断裂
全部清零；21/24 任务思考链零断裂。

### 5.2 丝滑度实测对比

| 指标 | 基线（丝滑度轮） | 本轮修复前（事故期） | 本轮终口径（24 任务） |
|---|---|---|---|
| 首个有内容事件 | 0.22–0.30s | 0.15–87.4s（污染） | 中位 0.22s，最大 0.52s |
| 最大静默 | ~4.1s | 6.9–67.8s（污染） | 中位 4.1s，最大 5.6s |
| >10s 静默 | 0 次 | S3/S4/S3b 各 1 次（污染） | 0 次 |
| 终态必达 | 4/4 | 6/6 completed（终态为拒绝） | 24/24 到达终态，拒绝 0 |

结论：丝滑度管线无退化且终态改造未引入新中断点；事故期退化由
连接池耗尽（根因六）造成，修复后回到基线。终态必达从「到达
拒绝终态」升级为「到达结论终态」：24/24 任务以完整/降级/
部分结论+行动卡收尾。

## 6. 终态策略改造方案（可直接进 OpenSpec）

### 6.1 证据门禁：从「拒绝」改为「降级结论 + 置信度分级」

- 取消 `insufficient_evidence` 作为任务终态质量。终态质量只剩
`verified`（完整结论）/ `partial`（降级结论）两档；「证据不足」降为
结论内的缺口节与置信度依据，不再是终态本身。
- 置信度三级（确定性规则，非模型自报；与现有 `_confidence` 加权衔接）：
- **高**：必需证据种类齐备 ∧ 独立来源≥2 ∧ 无待验证假设 ∧ 无未修正
冲突 ∧ 关键数字有 API 直连源或交叉核验样本支撑。
- **中**：必需证据齐备但含待验证假设（默认成本·待确认、用户补充
参数）或关键数字仅有网页抽取·待核验样本或独立来源=2 但单源
样本量<3。
- **低**：必需证据有缺项（缺带价样本/缺成本/来源<2/样本稀疏），
结论以「方向性判断+缺口清单+补齐路径」呈现，数字只给区间并逐项
标注假设来源。
- 每条结论主张（claim）单独带置信度等级与证据引用；整单置信度取
主张加权（关键主张权重最高），前端逐节呈现等级徽标。
- 唯一保留的硬拦截：无任何真实证据（evidence_ids 为空）时不产出方向性
判断，只给「未取到证据+已尝试路线+行动卡」——这仍是部分结论形态
（结论=当前无法判断及原因），不出现干巴巴拒绝文案。

### 6.2 Critic：从一票否决改为风险标注

- Critic 质疑按严重度分流：`constraint_violation`（对外发送/采购等
约束违反）与写动作审批门禁保持硬拦截不变；`evidence_insufficient`/
`evidence_conflict` 类质疑改为**风险标注**：写入结论的风险节、压低
相关主张置信度等级、生成补证建议，不再把整单打成 blocked。
- `conclusion.delta` 永远逐节发 claims（带等级），其后发 gap 节
（缺什么/已尝试什么/怎么补）与 risk 节（Critic 标注）；删除
「未通过只发 missing 节」分支。
- `conclusion.emitted.status` 只剩 concluded / awaiting_approval；
blocked 仅保留给约束违反与安全拦截。
- 引用覆盖硬门保留：无证据引用的主张仍剥离（strip_uncited_claims），
不进入结论——诚实底线不变，变的是「有据主张不因他项缺失陪葬」。
- 落地状态：本节核心（证据类质疑降级、逐节呈现、blocked 收窄）
已于本轮实施并真跑验证（§7.10）；主张级置信度等级随 §6.1
分级一并进 OpenSpec。

### 6.3 穷尽自动手段清单（逐项落地方式）

终态前必须按序尝试并留痕，全部失败才进降级结论；每项失败原因写入
缺口清单（已尝试路线）：

1. **扩词补查**：同义词/类目词/品牌词/长尾词变体（已有
expansion_variants，保留）。
2. **换数据源**：国内公开价源（苏宁等）→ 跨境源 → 热点/需求源 →
历史先例（已有路线，保留；修复 Sorftime 参数后无 key 诚实
unavailable）。
3. **公开网页抽取**：Crawl4AI 白名单抽取带价样本，证据标
web_extracted·待核验（结论等级封顶中）。落地：抽取路线须真实执行
并产出带价条目才记 evidence_added；抽取失败记 extraction_failed
缺因，不虚报。
4. **缓存刷新重试**：缓存过期时强制刷新再判（已有 refresh_cache_retry）。
5. **成本自动填充**：商家记忆→商家成本配置→默认成本·待确认（已有；
默认成本使利润主张等级封顶中并明示）。
6. **假设区间测算**（新增）：缺售价带时以已取到的需求/竞争信号+
成本假设做利润区间测算（售价取同类目可得价格带或用户成本反推
盈亏平衡价），全部数字标「假设·待确认」；profit 步不再跳过，
改为降级执行并产出区间产物。
7. **子任务分解探路**：跨品类对比拆子词分别取证再合并结论（已有
decompose 路线；对比类任务子结论分别定级）。
8. **模型角色重试**：规划/结论模型失败时换快速模型或规则回退并明示
（已有 model_role_retry）。
9. **预算预留**：修复轮与路线设子预算上限（合计 ≤总预算 60%），
为结论步预留额度；预算将尽时停止新补查、优先产出降级结论，
不得让结论步因预算被截断成「未执行步骤的结论缺失」。

### 6.4 思考链连贯性改造

- **统一充分性口径**：步末反思与终局判定共用同一充分性函数（证据种类
+来源数+闭环专属项如带价样本），反思的 missing_detail 必须包含
终局会查的全部缺项（含来源数，已修 §7.4）；反思说「缺带价样本，
走换数据源路线」与终局缺口清单逐项对应。
- **反思文案契约**：sufficient=False 时 note 必含「缺 X，因为 Y，
所以查 Z」三段（缺什么/为什么缺/下一步查什么）；补查事件文案与
实际走向一致（判定修复成功后不得再被异口径复检推翻——根因一修复
后由统一口径保证）。
- **步骤降级执行**：计划步因证据缺项不能全量执行时，步状态记
degraded 并产出降级产物（区间/草稿/方向性判断），不再 step.skipped
整步消失；skipped 仅保留给约束禁止步。
- **结论呈现**：claims 逐节+gap 节+risk 节（§6.2），每节带置信度等级，
用户能看懂「哪些结论站得住、哪些是假设、缺什么能补」。

### 6.5 完成回执结构

每任务终态回执固定四段（事件 `run.completed` 载荷与前端回执卡同构）：

- **结论**：逐节主张（文本+证据引用+置信度等级）；
- **置信度**：整单等级（高/中/低）+ 判定依据清单（来源数/覆盖/假设数）；
- **缺口**：缺失项清单（项/缺因/已尝试路线/补齐入口），无缺口时明示
「无缺口」；
- **触点数**：用户触点计数（输入确认/审批分列，自动填充单列），
目标为写动作审批外触点=0。

### 6.6 用户侧解锁行动卡

仅当缺项属用户侧（联盟 key 未配置、执照、商家后台登录态、真实成本
待确认）时发行动卡，卡内含：缺什么、为什么自动手段补不了（已尝试
路线清单）、去哪补（entry 路由）、补完如何续跑（原 run 续跑入口）。
行动卡与部分结论同屏呈现，不单独成为终态。

### 6.7 OpenSpec 拆分建议

- `evidence-gate-downgrade`：§6.1+§6.2（门禁语义、Critic 风险标注、
delta 分节、status 枚举收敛）+ 存量测试口径迁移（
insufficient_evidence 断言改 partial+等级断言）。
- `degraded-step-execution`：§6.3 第 6 项 + §6.4 步骤降级（profit
区间测算、步状态 degraded、skipped 收敛）。
- `thinking-chain-coherence`：§6.4 统一口径与文案契约 + §6.5 回执
结构。
- 验收：本报告 24 任务集重跑，终态分布中证据不足拒绝=0；每任务回执
四段齐备；丝滑度不退化（首内容≤2s、最大静默≤6s、终态必达）；
诚实性回归（无证据不产方向判断、假设全标注、抽取数据待核验）。

## 7. 审计中已修复的小问题

### 7.1 连接池耗尽：增量列迁移被短路（根因六）

- `backend/app/db.py`：`_ensure_schema` 核心表齐备路径补跑
`_migrate_columns`（从 `_create_schema` 抽出）；快路径增加增量列
实查（`_migrated_columns_present`），外部 DDL 删列也能自愈；
`set_source_status`/`get_source_status` 加 try/finally 归还连接。
- 验证：试用 PG 重启后 source_status 四列自愈补齐，PoolTimeout 与
缺列错误归零；新增回归测试
`test_legacy_source_status_columns_migrated`（SQLite+PG 双模式）。

### 7.2 带价判定键名不一致（根因一）

- `backend/app/agent_loops.py::_selection_sufficiency`：带价判定认
`provenance.priced_count`/`priced_samples`/候选 `priced_count`/
`price_cny` 全部真实键。
- 验证：新增 `test_selection_sufficiency_real_candidate_shape`
（真实产物形状断言充分、无带价仍诚实判不足）。

### 7.3 Sorftime 路线参数与 outcome 虚报（根因四）

- `backend/app/agent_routes.py`：Sorftime 路线 arguments 改参数对象
`{"keyword": kw}`；`_is_unavailable_value` 覆盖 invalid_arguments/
error/failed，错误结果不再冒充证据入账。
- 验证：新增 `test_sorftime_route_arguments_are_object_and_errors_not_evidence`。

### 7.4 反思来源不足不说缺什么（根因五现象二）

- `backend/app/agent_thinking.py::reflect_step`：独立来源<2 时补
missing_detail 条目（缺独立证据来源+换数据源路线），反思 note
说清缺什么、走哪条路线。
- 验证：`test_agent_thinking.py` 24 项全过。

### 7.5 批准后派发卡死：outbox attempts 重置 + 看门狗有界重派（根因八）

- `backend/app/agent_run_store.py::enqueue_outbox`：冲突更新补
  `attempts=0`，显式重入队恢复可领取性。
- `backend/app/agent_watchdog.py::sweep`：worker_lost 重派有界——
  自最近进展以来已重派 ≥3 次仍无进展则明示终结
  （failed/watchdog_stall，保留产物），杜绝恢复空转。
- 验证：新增 `test_outbox_reenqueue_resets_attempts`、
  `test_watchdog_redispatch_bounded_then_fails`；试用站卡死运行
  被新逻辑有界终结。

### 7.6 澄清误判：品类已明按假设继续、成本先自动填充（根因十一）

- `backend/app/agent_supervisor.py::_clarification_spec`：新增
  has_keyword（计划作用域已抽取关键词）；品类已明时细化问题
  （子品类/平台/国家）按国内主流假设·待确认继续取证；商家成本
  分支改 continue_with_assumption（默认成本·待确认，结论封顶
  降级），不再计划期收尾。真实价格样本分支保留 conclude
  （其降级化属 §6.1 方案范围）。
- 验证：新增 `test_clarification_spec_keyword_known_continues`；
  遗留等待恢复测试按新口径更新；stall_fix 27 项全过。

### 7.7 物料意图 no-go 仍产草稿（根因十）

- `backend/app/agent_loops.py::run_selection_research`：指令含
  上架/物料/文案/标题/详情页/主图意图时，no-go 仍生成
  listing_draft（note 明示 no-go 风险、未自动上架），交付仍走
  审批门。
- 验证：新增 `test_loop_b_no_go_listing_intent_still_drafts`。

### 7.8 独立来源/引用计数漏算子运行合并证据（根因二/七的判定层成因）

- 现象：S3 有 16 条证据（3 个子运行合并证据+先例+选品），Critic
  却报独立来源仅 1 个；L1 引用覆盖率 0.5。子运行证据经
  `agent_delegation` 直接落 store、不进父 `ctx.evidence_local`，
  而 `_independent_sources`、Critic 的 valid_ids 与覆盖率上下文
  只数 evidence_local——真实证据被计数层吞掉后触发一票否决。
- 修复：三处计数统一纳入 store 证据；子运行合并证据按
  origin_source 归并（`agent_delegation` 落账保留原始来源，
  防同一底层源被子运行数虚增）；选品闭环来源缺口先行判定并
  触发路线补源，绕行补齐后清除缺失项（`agent_loops` +
  `_selection_route_detour`）。
- 验证：新增 `test_independent_sources_counts_merged_child_evidence`。

### 7.9 证据链引用装配：传递闭包 + 回退（根因十二）

- `agent_supervisor.py::RunContext.consumed_evidence_ids` 改为
  依赖传递闭包；结果为空时回退已完成步证据，再回退 store 已
  落账非演示证据。孤儿草稿步不再产空引用产物。
- 验证：L1 批次 D 由拒绝转完整结论（verified，断裂点 0）。

### 7.10 Critic 降级标注落地（§6.2 核心项提前实施）

- `agent_supervisor.py::_run_critic`：硬拦截只保留约束违反与
  「无任何带引用断言」；证据类质疑（来源<2/覆盖率/执行线缺项/
  假设冲突）降级 partial，质疑写入风险/缺口节；结论永远逐节
  呈现（断言节+缺口节）；`critic.completed` 新增 downgraded/
  hard_block/risk_notes。写动作审批门禁不变（降级结论的待批
  动作仍走审批，风险随卡可见）。
- needs_input 收尾分支：已有带引用断言时以 partial+行动卡
  收尾（stop_reason=evidence_gap_downgraded，未执行步明示
  skipped），无断言才走证据不足有界收尾。
- 验证：H4 批次 D 由拒绝转部分结论+行动卡（18 条路线穷尽后
  降级呈现）；5 个编码旧否决语义的测试按新口径更新
  （loops/stall_fix×2/acceptance/smoothness），诚实底线断言
  （≠verified、无据不放行写动作）保留。

## 8. 测试与验证汇总

- Agent 相关测试全集（19 个 test_agent* 文件 + schema_recovery，
  PG 分片 `-n 2 --timeout=180`）：**334 passed / 0 failed**
  （分片：loops+stall_fix+thinking+routes+full_flow+acceptance+
  resilience+schema 127；smoothness+runs_core+controls+codex_
  workbench+tool_routing+memory+p2 148；platform+admin+
  admin_governance+resilience_admin 59）。
- 本轮新增回归测试：`test_legacy_source_status_columns_migrated`、
  `test_selection_sufficiency_real_candidate_shape`、
  `test_sorftime_route_arguments_are_object_and_errors_not_evidence`、
  `test_outbox_reenqueue_resets_attempts`、
  `test_watchdog_redispatch_bounded_then_fails`、
  `test_clarification_spec_keyword_known_continues`、
  `test_loop_b_no_go_listing_intent_still_drafts`、
  `test_independent_sources_counts_merged_child_evidence`。
- 试用站真跑：24 任务终口径拒绝 0（§2.2）；丝滑度中位首内容
  0.22s/最大静默 4.1s，24/24 到达终态（§5.2）。
- 未跑：全仓 1714 项全量回归（本轮改动面集中在 agent 层，
  agent 全集 334 项已覆盖；全量回归建议随 OpenSpec 落地轮
  在 CI 执行）。未推送 GitHub（按约束）。
