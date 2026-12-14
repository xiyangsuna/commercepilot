# 可观测性（v0.3）：Langfuse 上报 + 本地 Trace 回放 + 运行指标

> Langfuse 已升级为全链路主通道（trace 树/generation/scores/Dataset/
> 审批/离线补传），见 [langfuse-integration.md](langfuse-integration.md)。
> 本页保留 v0.3 双路 trace 与五指标口径说明。

实现：`backend/app/observability.py`、`backend/app/services/metrics.py`。
规格：`openspec/changes/add-v03-observability-eval-finetuning/specs/observability-eval/spec.md`。

## 双路 Trace（同 schema）

| 模式 | 条件 | 行为 |
|---|---|---|
| 本地回放（默认） | 未配置 Langfuse key | 只写 SQLite `trace_events`，零依赖：不 import langfuse SDK，缺包不影响运行 |
| Langfuse 上报 | `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY`（`LANGFUSE_HOST` 可选，默认 `https://cloud.langfuse.com`） | 本地双写 + SDK 上报 observation（节点/工具/模型 generation）与 scores；上报失败写 `langfuse_error` 本地事件，不打断业务运行 |

SDK 版本锁定 `langfuse==3.15.0`（`backend/requirements.txt`，审查后锁定；
v3 API：`start_observation` / `create_score` / `flush`）。

本地 schema 与 Langfuse 同构：`trace_events` 含
`executor / model / duration_ms / tokens_in / tokens_out / cost_usd /
cost_note / node`，v0.3 新增 `trace_id / parent_id / observation_type`
关联列；评估分数落 `trace_scores`，评估历史落 `eval_runs`。
新列/新表由 `observability.ensure_observability_schema()` 独立创建
（不改 `db.py`），首次使用时惰性执行，协调者也可在启动处显式调用。

## API（observability.py）

- `start_trace(run_id, name, metadata=None, executor="rule", model="rule-engine") -> TraceContext`
- `record_event(ctx_or_run_id, event_type, agent, payload, node=..., duration_ms=..., tokens_in/out=..., cost_usd=...)`
- `end_trace(ctx, status="completed", output=None)`
- `record_score(trace_id, name, value, comment=None, run_id=None)`（本地落库 + Langfuse scores API）
- `replay(run_id)` → 全部事件 + 分数（本地回放；`GET /api/analysis/{id}/trace` 亦可）
- `langfuse_enabled()` / `get_langfuse_client()`（惰性构造，测试可 `set_client_for_tests` 注入）

双执行器都产 trace；Rule 模式强制 `cost_usd=0`、`cost_note="rule_zero"`。

## 运行指标五项（services/metrics.py）

`compute_run_metrics(run_kind, run_id)`（run_kind: analysis/team/generic）：

| 指标 | 口径 |
|---|---|
| 成功率 | 运行状态 completed→1.0；否则 1 − 错误事件/总事件 |
| 幻觉率近似 | 无引用断言占比（speculated 或 evidence_ids 为空）；近似口径，非人工幻觉标注，明细含 labeled/unlabeled 分解见评估报告 |
| 延迟 P50/P95 | trace 事件 `duration_ms` 最近秩百分位 |
| 单次成本 | `cost_usd` 求和（Rule 模式 0，`cost_notes` 含 `rule_zero`） |
| 结构化校验失败率 | 结构化尝试事件中校验失败占比 |

## Langfuse 自托管（可选）

```bash
docker compose -f docker-compose.langfuse.yml up -d   # 项目根
# 打开 http://localhost:3000 建项目取 key 后：
export LANGFUSE_PUBLIC_KEY=pk-lf-...
export LANGFUSE_SECRET_KEY=sk-lf-...
export LANGFUSE_HOST=http://localhost:3000
```

compose 含 web/worker/Postgres/ClickHouse/Redis/MinIO（Langfuse v3 官方
拓扑）；示例密钥为本地开发占位，生产须替换。无 key 时不影响任何功能。

## 验证

- `backend/tests/test_observability.py`：无 key 本地回放、Rule 成本归零、
  假 Langfuse 客户端上报断言、上报故障不打断运行、指标五项实算。
- 评估分数同步：`runner.run_eval` 每次运行把 hit_rate/violation_rate/
  gold_agreement 经 `record_score` 写入 trace（见 `docs/eval/eval-report.md`）。
