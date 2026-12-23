# observability-eval Specification Delta (E3)

## ADDED Requirements

### Requirement: codex24 suite 固化与文件化基线注册表

系统 SHALL 把 24 任务审计固化为 codex24 suite：任务定义、期望质量
门槛（终态/质量/最少引用证据/拒绝禁止/credits 上限）与 P1c 实测
基线逐题分数版本化落 `backend/eval/` 文件（与既有 golden/baseline
文件化口径一致，不新建 DB 表）；suite 注册表 SHALL 记录版本、用例
数、基线分数、基线提交号与来源证据。suite SHALL 支持按任务 id、
类别与确定性轮转子集抽跑（nightly 抽 8 题口径可复现）。

#### Scenario: 子集抽跑可复现

- **WHEN** 以同一轮转种子抽取 nightly 子集两次
- **THEN** 两次得到相同的 8 个任务 id，且覆盖多个任务类别

#### Scenario: 基线可追溯

- **WHEN** 查看 eval_suites 注册表
- **THEN** codex24 基线分数（verified 24/24、拒绝 0、credits
  总账）与基线提交号、来源证据路径可见

### Requirement: DeepEval Agent 轨迹指标（确定性硬门禁不依赖裁判）

系统 SHALL 以 DeepEval（Apache-2.0）薄适配补 Agent 轨迹指标：
规则执行器/录制回放轨迹转 DeepEval test case，确定性轨迹指标
（工具正确性、计划遵循、工具白名单）SHALL 零 credits 运行，
MUST NOT 调用 LLM 裁判（裁判桩被调用即报错以证明）；LLM 裁判
指标 SHALL 使用中文 rubric、裁判端点经 env 可换，且 SHALL 先经
人工 Gold 集校准（Cohen's κ≥0.8）才可作门禁，未达标或未配置时
只作 advisory 并明示。DeepEval 未安装时系统 SHALL 以同一确定性
口径本地计算并诚实标注未安装，MUST NOT 伪造已集成；DeepEval
依赖 SHALL 独立于产品 requirements，仅 eval CI job 安装。

#### Scenario: 确定性轨迹指标零裁判

- **WHEN** DeepEval 已安装且运行金标子集轨迹指标
- **THEN** 工具正确性/计划遵循/白名单分数产出，裁判调用计数为 0

#### Scenario: 裁判未校准不作门禁

- **WHEN** LLM 裁判未配置或 Gold 校准 κ<0.8
- **THEN** 报告明示裁判 advisory/未配置，门禁判定只依赖确定性项

### Requirement: 回归门禁跌破基线容差判红

系统 SHALL 提供回归门禁：确定性检查零 credits 全跑（golden +
人工 Gold，沿用 GATE_TOLERANCES 对比基线）、codex24 录制回放
跑分对比注册表基线容差、DeepEval 金标子集轨迹跑分；任一指标
跌破容差 SHALL 判红（非零退出码）并输出逐项 diff 明细。
故意劣化变更 SHALL 被门禁拦下并留演示证据。

#### Scenario: 故意劣化被拦

- **WHEN** 注入劣化执行器（分类全错/引用剥离/质量降级）运行门禁
- **THEN** 门禁判红，diff 明细指出跌破容差的指标

#### Scenario: 当前实现门禁绿

- **WHEN** 以当前实现与录制回放运行门禁
- **THEN** 全部确定性指标在基线容差内，门禁判绿

### Requirement: nightly 真实抽跑方案（预算缰绳与诚实配置状态）

系统 SHALL 提供 nightly 抽跑：确定性轮转抽 8 题（约 80 credits/
晚，默认·待确认）、credits 预算缰绳超限停止创建新任务、经试用栈
API 真跑并按 codex24 门槛打分；未配置 runner/凭据时 SHALL 诚实
报告 needs_config 并非零退出，MUST NOT 伪造通过。nightly
workflow 文件 SHALL 标注默认·待确认与待网页补传。

#### Scenario: 无配置诚实退出

- **WHEN** 未配置试用栈地址/凭据运行 nightly 抽跑
- **THEN** 输出 needs_config 明细并以非零码退出，不产生假分数
