# Change: E4 失败归因闭环 — 归因落表 + 聚合面板 + 回流 golden 候选

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §3.7
E4 关卡：失败归因落表+聚合+回流候选；验收：一周真实失败样本归因分布
+至少 5 条回流 golden。现状（§1.2）：离线五分类
（model_error/prompt_issue/retrieval_supply/tool_failure/judge_mistake）
只服务 eval runner 的金标失败，线上 Codex 失败/低分运行无统一分类
落表、无聚合、不回流评测集。E1 已把 trace span 树+scores 落本地
（观测覆盖 100%），E3 已把 golden/codex24 门禁入 CI——归因是把
「线上错在哪」接回「改完还对不对」的最后一环。

借用决策（§2.1，铁律）：不新引重框架；命名延续 Langfuse/OTel
GenAI 口径（span 阶段名、score 名复用 E1）；离线五分类的信号优先级
思想复用，分类轴改为任务链路环节（意图/拆解/工具/证据/结论+未知），
与前端可见链路（意图识别→拆解→工具→证据→结论）一一对应，
budget_tripped/approval_rejected/evidence_gap 按 §3.3 作标签叠加。
规则优先、模型可选：无模型 key 时规则归因照常落表并诚实标注
model_status=not_configured，MUST NOT mock 模型结论。

## What Changes

- 新模块 `backend/app/observability_attribution.py`：纯规则归因引擎
  （输入 run+事件真源+证据账本+scores+成本账本+审批，输出环节
  分类/标签/置信度/信号证据引用/根因说明）+ 落表
  `run_failure_attribution`（run_id 外键引用 runs、分类、标签、
  置信度、证据引用 JSON、标注方式 auto_rule/auto_model/manual、
  是否已回流候选、源事件 seq 水位幂等刷新）+ 聚合查询
  （分布/覆盖率/列表/单条详情含回放时间线入口）+ 回流候选生成
  （`attribution_golden_candidates` 表 + 导出
  `backend/eval/attribution_candidates.jsonl`，标注来源 run，
  指纹去重，pending_review 待人工审核入 golden）。
- 归因触发：E1 观测消费成功后同链路自动归因（失败隔离计数，
  不阻塞观测与任务主链路）；管理 API 手动追赶 backfill 存量；
  verified 且无低分信号的运行不归因（诚实分母：失败/低分运行）。
- 管理 API（admin-only，新 router
  `backend/app/observability_attribution_router.py`，main.py 最小
  注册增量）：`GET /api/observability/attribution`（分布+列表）、
  `GET /api/observability/attribution/{run_id}`（详情+回放入口）、
  `POST /api/observability/attribution/backfill`（存量追赶）、
  `POST /api/observability/attribution/candidates`（一键/批量生成
  回流候选）、`GET /api/observability/attribution/candidates`。
- 前端 admin 观测归因视图（新组件
  `frontend/src/components/admin/AttributionPanel.tsx`，挂 LLM 配置
  页观测面板下，AdminPages 最小增量）：归因分布条、列表、单条
  详情（信号/证据引用/回放时间线）、生成回流候选按钮；友好呈现
  零裸 JSON；**默认白色背景**（bg-white/bg-card，用户 2026-12-23
  定版，深色仅可选主题不得为默认；全局主题默认已核查为白底，
  本组件不依赖深色）。
- 真实存量证据：试用库只读统计归因分布（规则引擎内存计算，
  不写试用库，标注口径与时间窗）+ 用真实失败/低分样本产出
  ≥5 条回流候选落文件（不足则诚实标注实际条数与缺口）；
  证据 `backend/evidence/e4-attribution/`。
- 截图验收：`docs/screenshots/v30-e4-m3/e4-*.png`（白底默认态）。

## Impact

- 文件边界：只动 `backend/app/observability*`（含 codex_kernel/
  observability_adapter.py 归因挂钩数行）、归因新模块与 router、
  `backend/eval/attribution_candidates.jsonl`、admin 观测面板前端
  组件与 api.ts 类型、对应测试与本 OpenSpec change。不动
  decision_records 注入、merchant memory 召回、owner 迁移、
  trial.env。共享文件增量：main.py 路由注册 2 行、AdminPages
  挂载数行，汇报列明供集成线合并（M3 并行）。
- 不推送、不改数字文档（集成线统一）；真跑 credits 目标 0
  （存量只读统计+规则归因零模型调用）。
- 诚实缺口：模型归因需 key 才启用（管线与状态标注就绪）；
  试用库归因落表由集成线部署后 backfill 触发（本线只读统计
  不写试用库）；候选入 golden 须人工审核（pending_review）。
