# E3 评测门禁证据（2026-12-23）

设计依据：`docs/design-eval-observability-and-memory-2026-12-22.md`
§3.3/3.4/3.6/3.7。OpenSpec：`openspec/changes/archive/2026-12-23-e3-eval-gate-deepeval-codex24/`
（`openspec validate --strict` 通过后实施）。

## 借用决策落地（DeepEval）

- DeepEval 4.3.7（Apache-2.0）只补 Agent 轨迹指标：原生
  `ToolCorrectnessMetric` + 自定义 `BaseMetric`（计划遵循/工具白名单），
  适配层 `backend/app/eval/deepeval_adapter.py` 惰性导入。
- 确定性硬门禁不依赖裁判、不花 credits：裁判位置放「被调用即报错」
  的确定性裁判桩，实测 `judge_calls=0`；DeepEval 未安装时同一口径
  本地计算并诚实标注 `local-deterministic(deepeval not installed)`。
- CI 可安装性实测（Python 3.12）：venv 安装约 107s、约 202MB/84 包；
  与 `backend/requirements.txt` 联合 dry-run 解析通过。结论：CI 可行
  但单独 eval-gate job 安装 `backend/eval/requirements-deepeval.txt`，
  不进主 backend job、不进产品 requirements。
- LLM 裁判：中文 rubric、裁判经 `CP_EVAL_JUDGE_MODEL/BASE_URL/API_KEY`
  换任意 OpenAI 兼容端点（Qoder 网关/国产模型）；人工 Gold 14 条
  校准管线就绪，κ≥0.8 才可作门禁，未达标/未配置只作 advisory。
  真实裁判 κ 待 key 实测（已知缺口）。

## codex24 固化（文件化基线）

与现有架构一致选文件化（既有 golden/baseline 均为 `backend/eval/`
文件，无 DB 表先例，不新建 `eval_suites` 表）：

- `backend/eval/codex24.jsonl`：24 任务定义 + 期望门槛（verified/
  完整结论/引用证据≥3/拒绝禁止/credits≤基线×1.5）+ P1c 逐题基线。
- `backend/eval/codex24_replay.jsonl`：P1c compare-24 录制回放
  （零 credits 回归）。
- `backend/eval/eval_suites.json`：注册表（registry_version=1、
  基线提交号 d9cc901、golden 99 / gold 14 / codex24 24 基线分数）。
  codex24 基线：verified 24/24、拒绝 0、credits 238.326、
  credits/verified 9.9302、证据/引用 166/166。
- 子集抽跑：id/类别/确定性轮转（种子可复现，nightly 抽 8 题覆盖
  5 类别；seed=999 示例基线估算 70.1 credits，支撑约 80/晚预算）。

## 回归门禁与故意劣化拦截演示（E3 关卡）

门禁 `backend/app/eval/gate.py` 三段全零 credits：确定性全跑
（golden 99+Gold 14，沿用 `GATE_TOLERANCES`）+ codex24 回放 +
DeepEval 金标子集轨迹（20 例）。跌破容差判红退出码 1。

- 当前实现：绿，退出码 0。hit_rate 1.0、gold_agreement 0.9286、
  codex24 verified_rate 1.0、轨迹三指标 1.0（DeepEval 引擎，
  judge_calls=0）。证据：`docs/eval/e3-gate-green.json`。
- 故意劣化（`--degrade-demo` 内存注入：客服分类全错+草稿违规、
  热点 velocity 腰斩、选品分数-40、分析引用剥离、轨迹越权工具、
  codex24 六题降 partial+引用降至 1）：红，退出码 1，
  `release blocked`。hit_rate 1.0→0.0、citation_coverage 1.0→0.0、
  violation_rate 0→1.3131、codex24 verified_rate 1.0→0.75、
  轨迹 tool_whitelist 1.0→0.475 / plan_adherence 0.7292。
  证据：`docs/eval/e3-gate-degrade-blocked.json`。
  演示不改产品代码，candidates 候选队列快照恢复（md5 不变已核）。
- 演示暴露并修复存量 bug：violation 数超样本量时
  `runner.wilson_interval` sqrt 负数崩溃，已钳制比例到 [0,1]
  并加回归测试。

## nightly 抽跑方案（未真跑）

- `backend/app/eval/nightly.py`：轮转抽 8 题、80 credits 预算缰绳
  （超限停止创建新任务）、经试用栈 API 真跑按门槛打分；无配置
  诚实 `needs_config` 非零退出。`--dry-run` 零 credits 输出清单。
- `.github/workflows/eval-nightly.yml`：schedule 03:17 CST +
  手动触发，自托管 runner label `commercepilot-eval`，
  抽 8 题/80 credits 标注「默认·待确认」。
- `.github/workflows/eval-gate.yml`：push/PR 跑门禁 CLI
  （PG service + DeepEval 独立安装）。
- 两 workflow 均为本地文件，**待网页补传**（不走快照推送）；
  nightly 本轮未真跑（待 sang 确认预算/runner/凭据）。

## 测试

- 新增 `backend/tests/test_eval_gate_e3.py` 11 项（codex24 固化/
  子集/回放红绿、轨迹确定性、裁判校准、门禁绿/劣化红、Wilson
  回归、nightly 抽选/预算缰绳；fixture vendored 入仓、种子确定性）。
- SQLite：test_eval_gate_e3 + test_eval_gate + test_eval 共
  32 passed；test_chain_eval 8 passed；test_automation nightly
  相关 1 passed。
- 真实 PG 15434 独立库（commercepilot_test_e3，schema 隔离，
  不占试用 15433）：同子集 31 passed + 1 error（并行线停其
  15434 实例致连接中断，环境问题），自起 15434 实例复跑该
  error 用例 + E3 全量 13 passed。basetemp 指 workspace。
- 未跑全量（集成线统一跑）；README 数字未改（集成线统一）。
