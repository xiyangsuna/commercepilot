# Change: 步骤降级执行与穷尽自动手段

## Why

审计根因三/九（docs/evidence-gap-audit.md §3.3/§3.10）：证据不足时
计划步整步跳过（profit/decision 直接放弃），利润测算本可在明示假
设下以区间降级执行，用户拿到的却是「没算」；修复/路线烧预算，结
论步被预算截断成「未执行步骤的结论缺失」。审计 §6.3 给出穷尽自动
手段 9 项清单，其中假设区间测算与预算预留为新增项，其余为既有手
段的逐项落地核验。本包把「步骤降级执行不整步跳过」落为规格，并把
数据面配套（GDELT 新源、Crawl4AI 链式代理 systemd 化）纳入穷尽手
段的真实供给：抽取路线须真实执行才记 evidence_added，代理服务纳
入守望自愈保证抽取路线常活。

## What Changes

- degraded-execution（新能力）：计划步因证据缺项不能全量执行时步
  状态记 degraded 并产出降级产物（区间/草稿/方向性判断），不再
  step.skipped 整步消失；skipped 仅保留给约束禁止步。
- 假设区间利润测算：缺售价带时以已取到的需求/竞争信号+成本假设做
  利润区间测算（售价取同类目可得价格带或用户成本反推盈亏平衡
  价），全部数字标「假设·待确认」，profit 步降级执行产出区间产物。
- 预算预留：修复轮与路线设子预算上限（合计 ≤总预算 60%），为结
  论步预留额度；预算将尽时停止新补查、优先产出降级结论，结论步
  不得因预算被截断。
- 穷尽自动手段 9 项逐项落地并留痕：扩词补查/换数据源/公开网页抽
  取/缓存刷新重试/成本自动填充/假设区间测算/子任务分解探路/模型
  角色重试/预算预留；每项失败原因写入缺口清单（已尝试路线），全
  部失败才进降级结论；抽取路线真实执行并产出带价条目才记
  evidence_added，抽取失败记 extraction_failed 不虚报。
- GDELT 全球新闻 API 新源接入：免费无 key，5s 节流+缓存，真实请
  求验证，落库带 source/data_time/content_hash，注册进数据源矩阵
  （connected 须有实测证据）。
- Crawl4AI 链式代理 systemd 化：tools/crawl4ai-chain-proxy.py 做
  成 systemd 服务（unit 副本入 hidden_files），试用守望 cron 自愈
  清单纳入该服务，VM 替换后自动恢复。

## Impact

- Affected specs: degraded-execution（新）；evidence-repair（穷尽
  手段口径对齐）；gh-datasources / data-ingestion（GDELT 新源）。
- Affected code: backend/app/agent_loops.py（profit 降级/步状态）、
  agent_supervisor.py（步状态聚合/预算预留）、agent_routes.py（路
  线子预算）、agent_evidence_repair.py（手段留痕）、sources/ 注册
  表与 connectors（GDELT）、tools/crawl4ai-chain-proxy.py 与守望
  cron 任务文件。
