# Langfuse 全链路观测集成

> 官方 SDK 集成（借用铁律：`langfuse==3.15.0`，不自研上报协议）。
> Langfuse 为观测**主通道**；本地 SQLite trace 降级为**离线兜底**
> （Langfuse 不可用时落本地、恢复后可回放补传）。未配置 Langfuse 时
> 行为与集成前一致：本地 trace + 回放，不报错、不阻塞。

## 架构

```
自主循环 / 深度分析 ──► TraceContext（backend/app/observability.py）
  ├─ root span（loop-{task_kind}）
  │    ├─ round-N span（计划/工具/反思/证据增量）
  │    │    ├─ tool:{name} span（工具调用，as_type=tool）
  │    │    └─ llm:{model} generation（模型/token/成本/延迟）
  │    └─ critic_gate span（as_type=guardrail）
  │         ├─ score critic_pass（1/0）
  │         └─ score conclusion_confidence
  ├─ 人工审批 span（guardrail）+ score human_approval
  │    （客服工单批准/驳回、流水线审批门、团队运行审批）
  └─ 评测 eval_run trace
       ├─ suite:{suite} span（as_type=evaluator）+ suite 级 scores
       └─ 聚合 scores：hit_rate / violation_rate / gold_agreement /
          citation_coverage / calibration_error /
          hallucination_rate_approx / spearman

黄金集 backend/eval/*.jsonl ──► Langfuse Dataset commercepilot-{suite}
（item id = suite:case_id，input/expected_output 与黄金集同源，幂等同步）
```

双写原则：本地 `trace_events` 始终落库（回放与五指标的权威源），
Langfuse 同步上报同一事件流。成本口径：`llm_usage` 事件是成本/延迟
台账（五指标来源）；generation 本地事件只作明细（tokens/cost 列为 0，
真实用量在 payload 与 Langfuse generation 的 usage_details /
cost_details），避免双计。

## 配置项

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `LANGFUSE_PUBLIC_KEY` | 是（启用时） | 项目 Public Key（`pk-lf-...`） |
| `LANGFUSE_SECRET_KEY` | 是（启用时） | 项目 Secret Key（`sk-lf-...`，只放后端 env，不进仓库） |
| `LANGFUSE_HOST` | 否 | 默认 `https://cloud.langfuse.com`；自托管填 `http://localhost:3000` |
| `LANGFUSE_PROJECT_ID` | 否 | 填了前端生成 trace 深链 `{host}/project/{id}/traces/{trace_id}` |

管理接口（admin-only）：

- `GET /api/observability/status`：配置状态/host/跳转链接/客户端错误
  （不回显密钥；`client_ready=false` 时 `client_error` 给出原因）。
- `POST /api/observability/backfill/{run_id}`：离线兜底补传——把
  Langfuse 不可用期间记录的本地轨迹回放到 Langfuse（按本地
  parent_id 重建嵌套，含 scores）；已补传过默认跳过，`?force=true` 重传。
- `POST /api/observability/datasets/sync`：手动同步黄金集 Dataset
  （评测运行时也会自动同步）。

前端：管理后台「LLM 配置状态 → 观测与 Judge」卡显示 Langfuse 状态与
「打开 Langfuse 观测台」跳转入口；未配置时显示配置指引。本地回放
（运行记录/轨迹回放）保留不变——选择理由：Langfuse 提供跨运行聚合
（成本/延迟/分数趋势、Dataset 实验），本地回放保证断网/未配置时
轨迹仍可查且与五指标同源，两者互补而非替代。

## 试用步骤

### 路径 A：云端免费版（推荐先试）

1. 注册 https://cloud.langfuse.com（免费 Hobby 档），创建 Organization
   与 Project。
2. 在 Project → Settings → API Keys 创建 key 对，记下 Public/Secret
   与 Project ID（URL 中 `/project/{id}`）。
3. 后端 env 设置（试用栈写 `trial.env`，不进仓库）：
   `LANGFUSE_PUBLIC_KEY=pk-lf-...`、`LANGFUSE_SECRET_KEY=sk-lf-...`、
   `LANGFUSE_HOST=https://cloud.langfuse.com`、
   `LANGFUSE_PROJECT_ID=<project-id>`，重启后端。
4. 跑一次深度分析（运营端 Agent 团队中心或 `POST /api/loop/analysis/start`）
   与一次评测（管理后台评估中心或 `POST /api/eval/run`），在 Langfuse
   Traces 页确认 trace 树与 scores，Datasets 页确认
   `commercepilot-*` 数据集。

### 路径 B：自托管（docker compose）

仓库已备官方形态 compose（web/worker/Postgres/ClickHouse/Redis/MinIO）：

```bash
docker compose -f docker-compose.langfuse.yml up -d
# UI: http://localhost:3000（admin@commercepilot.local / commercepilot-local）
```

compose 已用 `LANGFUSE_INIT_*` 无头初始化预置项目与 API key
（本地试用默认值，生产必改），后端配：

```
LANGFUSE_PUBLIC_KEY=pk-lf-commercepilot-local
LANGFUSE_SECRET_KEY=sk-lf-commercepilot-local
LANGFUSE_HOST=http://localhost:3000
LANGFUSE_PROJECT_ID=commercepilot-local
```

## 本地兜底关系

- 未配置 key：零依赖路径，不 import langfuse，只写本地 trace；
  前端回放与五指标照常。
- 配置了但 Langfuse 不可用（服务宕机/网络断）：本地照常落库，失败点
  写 `langfuse_error` 事件；`trace_start` 记录 `langfuse_client`
  标志。恢复后调 backfill 接口补传（或评测/运行自然产生新 trace）。
- SDK 初始化失败（例如环境代理变量异常）不会拖垮后端：
  `GET /api/observability/status` 的 `client_error` 暴露原因，
  业务按本地兜底继续。

## 云端切换

自托管与云端只差 `LANGFUSE_HOST` 与 key 对：把 host 改为
`https://cloud.langfuse.com` 并换云端项目 key 即可，代码零改动。
历史本地轨迹可用 backfill 逐运行补传到新项目（trace_id 确定性派生，
重复补传默认跳过）。

## 验证记录（2026-12-14）

本机无 Docker（`docker: command not found`，亦无 podman），自托管
服务端未能在本机拉起；改用**官方 SDK 真实载荷核查**：本地摄入 stub
接收 SDK 发出的 OTLP traces / ingestion scores / Dataset REST 载荷
（与云端摄入载荷一致），独立后端（8011 端口 + 独立 DB，未动试用栈）
真实运行验证：

- 深度分析循环（规则模式）：trace 树 root → round-1..8 → tool spans
  → critic_gate(guardrail)，Critic 拦截时 `critic_pass=0` 并附质疑原因。
- LLM 循环（mock 传输）：`llm:mock` generation 嵌套于 round-1，
  usage_details input=210/output=45、cost_details 带成本。
- 评测（support/selection/analysis）：hit_rate=0.98、
  gold_agreement=0.9286、citation_coverage=1.0、
  calibration_error=0.066、spearman=1.0 等 7 项聚合 scores +
  suite 级 scores 全部到达；Dataset 同步 5 集 99 items（另一次手动
  同步累计 149 次调用，幂等同 id）。
- 客服审批：`approval:support_ticket` guardrail span +
  `human_approval=1.0`。
- 离线补传：SDK 初始化失败期间记录的运行 backfill 成功
  （29 observations + 1 score，errors=0），二次补传正确跳过。
- 期间发现并修复真实部署坑：环境 `NO_PROXY` 含 IPv6 条目使 httpx
  构造抛 InvalidURL 导致 SDK 初始化静默失败——已在客户端构造时
  显式处理代理并净化 NO_PROXY，`client_error` 可观测。

证据：[screenshots/langfuse-trace.png](screenshots/langfuse-trace.png)、
[screenshots/langfuse-scores.png](screenshots/langfuse-scores.png)、
[screenshots/langfuse-admin.png](screenshots/langfuse-admin.png)、
`backend/evidence/langfuse/verification.json`（stub 摄入汇总）。
真实 Langfuse UI 验收待用户云端 key 或有 Docker 的主机按上文步骤完成。

## 相关代码

- `backend/app/observability.py`：TraceContext/SpanHandle/
  GenerationHandle、scores、Dataset 同步、backfill、审批记录。
- `backend/app/agents/loop_engine.py`：轮次/工具/Critic span 接线。
- `backend/app/agents/llm_client.py`：每次 LLM 调用 generation。
- `backend/app/eval/runner.py`：评测 scores + Dataset 同步。
- `backend/tests/test_langfuse_integration.py`：mock client 集成测试
  （CI 无 Langfuse 全绿）。
