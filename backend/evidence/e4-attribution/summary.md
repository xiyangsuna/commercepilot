# E4 失败归因闭环证据（2026-12-23）

## 真实存量归因分布（试用库只读统计）

- 口径：试用 PG（15433）只读事务（`default_transaction_read_only=on`）
  仅 SELECT，零写入、零 credits；分母=终态 codex 运行 96 个
  （2026-12-21~12-22，与 E1 覆盖率同口径）；归因=纯规则引擎内存
  计算（与线上落表同一 `attribute_signals`），模型未开启。
- 已归因失败/低分 80 个（verified 干净运行不归因）；近 7 天窗口
  同为 80 个（存量 codex 运行全在近 7 天内）。
- 分布：结论 51（63.8%）/ 工具 16（20.0%）/ 证据 10（12.5%）/
  拆解 3（3.8%）/ 意图 0 / 未知 0。
- 标签：审批超时 51 / 证据缺口 28 / 审批驳回 11 / 委托不可用 8 /
  预算熔断 2。结论环节占大头主因是草稿审批超时未决（非取证失败），
  归因 basis 已明示，避免误读为结论质量问题。
- 明细：`trial-attribution-report.json`（含 80 条样本逐条分类/依据）；
  复现脚本 `trial_attribution_report.py`。

## 回流 golden 候选

- 真实存量样本产出 8 条候选（≥5 关卡达成），环节覆盖拆解/工具/
  证据/结论，标注来源 run、期望行为，状态 pending_review。
- 落文件 `backend/eval/attribution_candidates.jsonl`（指纹去重）；
  线上生成时同步落 `attribution_golden_candidates` 表。
- 入正式 golden 须人工审核，不自动入集。

## 截图（白底默认态）

- `docs/screenshots/v30-e4-m3/e4-01-attribution-panel.png`：归因分布
  +列表（本地库回放 80 条真实存量归因样本，分布与只读统计一致；
  本地种子仅含已归因样本，故面板终态总数显示 80，真实分母 96 以
  本报告为准）。
- `docs/screenshots/v30-e4-m3/e4-02-attribution-detail.png`：单条
  详情（信号/证据引用/26 span 回放时间线/scores，trace 行从试用库
  只读导出同一 run 的 E1 数据）。
- 复现脚本 `seed_and_shot.py`；body 背景实测 rgb(248,250,252)
  （`--background: 210 40% 98%` 近白默认），组件显式 bg-white。

## 诚实缺口

- 试用库归因落表未执行（本线只读不写试用库）：集成线部署后经
  面板打开自动 backfill 或 POST /api/observability/attribution/backfill
  触发，幂等。
- 模型归因未开启（CP_ATTRIBUTION_MODEL 默认关）：无 key 时规则
  归因 + model_status 明示，不 mock。
- 意图环节存量 0 条：codex 路径无澄清超时样本，规则已覆盖
  （clarification_timeout），待真实样本验证。
