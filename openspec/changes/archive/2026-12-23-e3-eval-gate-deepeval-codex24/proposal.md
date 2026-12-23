# Change: E3 评测门禁 — DeepEval 轨迹指标 + codex24 固化 + CI/nightly 回归门禁

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §3.7
E3 关卡：DeepEval 进 CI + codex24 固化 + nightly 抽跑，一次故意劣化
变更被门禁拦下（演示证据）。现状审计（§1.2）：golden 99 条 + 人工
Gold 14 条与 eval runner（含 `GATE_TOLERANCES` 发布门禁）已有可用，
但 CI 不跑 eval 门禁；24 任务审计（`backend/evidence/codex-kernel-p1c/
compare-24.md`，Codex 24/24 verified、证据不足拒绝 0、238.3 credits）
是一次性验收证据，未沉淀为可回归的 suite；Agent 轨迹指标
（Task Completion / Tool Correctness / Plan Adherence）无现成实现。

借用决策（§2.1，铁律）：DeepEval（Apache-2.0）首选集成离线门禁，
只补 Agent 轨迹指标，裁判可换（Qoder/国产 OpenAI 兼容端点）、
中文 rubric 校准；确定性项硬门禁不依赖裁判、不花 credits。
2026-12-23 实测：deepeval==4.3.7 在 Python 3.12 venv 安装约 107s、
venv 约 202MB / 84 包——CI 可行但不进主 backend job（避免拖慢
全量测试与污染产品依赖），单独 eval-gate job 安装
`backend/eval/requirements-deepeval.txt`；产品运行时零新增依赖，
适配层惰性导入，未安装时确定性门禁照常全跑并诚实标注。

## What Changes

- codex24 suite 固化（文件化基线，与现有架构一致：现有 golden/
  baseline 均为 `backend/eval/` 下 jsonl/json 文件，无 DB 表先例，
  故不新建 `eval_suites` 表）：`backend/eval/codex24.jsonl`
  （24 任务定义 + 期望质量门槛 + P1c 实测基线逐题分数）、
  `backend/eval/codex24_replay.jsonl`（录制回放结果，零 credits
  回归）、`backend/eval/eval_suites.json`（suite 注册表：版本/
  用例数/基线分数/基线提交号/来源证据）。支持按 id/类别/确定性
  轮转子集抽跑（nightly 抽 8 题口径）。
- DeepEval 薄适配 `backend/app/eval/deepeval_adapter.py`：
  规则执行器/录制回放轨迹 → DeepEval `LLMTestCase`；确定性轨迹
  指标（ToolCorrectness 用 DeepEval 原生指标 + 确定性裁判桩，
  裁判被调用即报错以证明零 credits；计划遵循/工具白名单为
  DeepEval `BaseMetric` 自定义确定性指标）；LLM 裁判指标
  （中文 rubric、裁判经 env 换 OpenAI 兼容端点）仅在配置时启用，
  且须先过人工 Gold 14 条校准（Cohen's κ≥0.8）才可作门禁，
  未达标只作 advisory 并明示。DeepEval 未安装时同一确定性口径
  本地计算并标注 `deepeval: not_installed`，不伪造已集成。
- 回归门禁 `backend/app/eval/gate.py`（CLI + 可导入函数）：
  确定性检查零 credits 全跑（golden 99 + Gold 14，沿用
  `GATE_TOLERANCES` 对比 baseline.json）+ codex24 录制回放跑分
  （verified 率/拒绝率/引用证据/credits-per-verified 对比注册表
  基线容差）+ DeepEval 金标子集轨迹跑分；任一跌破容差判红
  （退出码 1）并输出逐项 diff。本地演示一次故意劣化（内存注入
  劣化执行器：客服分类全错 + 引用剥离 + codex24 质量降级）
  被门禁拦下，证据落 `docs/`（E3 关卡演示证据）。
- CI/nightly workflow（本地文件，待网页补传，不走快照推送）：
  `.github/workflows/eval-gate.yml`（push/PR：装 backend 依赖 +
  DeepEval 独立依赖 + PG service，跑 gate CLI）；
  `.github/workflows/eval-nightly.yml`（schedule 抽 8 题约
  80 credits/晚，标注「默认·待确认」；真实模型抽跑需自托管
  runner + 试用栈凭据 secrets，未配置时诚实 needs_config 红，
  不伪造通过；本轮不真跑 nightly）。
- nightly 抽跑执行器 `backend/app/eval/nightly.py`：确定性轮转
  抽 8 题、credits 预算缰绳（默认 80，超限停止创建新任务）、
  经试用栈 API 真跑并按 codex24 门槛打分；无配置诚实退出。

## Impact

- 只动 eval 边界：`backend/app/eval/` 新增三模块、
  `backend/eval/` 新增 suite/基线/依赖文件、
  `backend/tests/test_eval_*.py` 新增门禁测试、
  `.github/workflows/` 新增两文件（待网页补传）、
  `docs/` 演示证据、openspec change。runner.py 仅在
  MODULE_MAP 补 eval 新模块映射（精准回归口径一致）。
  不碰 M2 的 decision/memory/admin 记忆页文件；不推送；
  README 数字由集成线统一更新。
- 验收门（§3.6/3.7）：golden+codex24 进 CI 确定性门禁、
  nightly 抽跑方案就绪、故意劣化被拦演示证据落盘。
- 诚实缺口：nightly 真实抽跑未执行（待 sang 确认预算与
  runner/凭据）；LLM 裁判中文校准 κ 待真实裁判 key 实测
  （校准管线与门槛已就绪，确定性门禁不依赖裁判）；
  workflow 文件待父代理网页补传后 CI 才真实生效。
