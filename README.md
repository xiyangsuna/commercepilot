# CommercePilot — 多 Agent 电商运营团队

一句话交代目标，7 个 Agent 协作产出带证据的热点、品牌、选品与客服结论。

> **受益人**：月订单几百到几千单的中小电商与跨境卖家（选品省调研时间、
> 客服省人力、热点不错过）；以及评估多 Agent 编排、数据工程与审批审计
> 的面试官。
>
> **演示数据声明**：内置品类/品牌/工单数据全部为演示数据，API 与 UI 均
> 带 `is_demo=true` 标记与水印；真实结论只来自 A 层公开源真请求、B 层
> 授权导入与已配置的 MCP 数据源。详见 [docs/data-sources.md](docs/data-sources.md)。

## 架构：LangGraph 外层 + OpenAI Agents SDK 内层

```mermaid
flowchart TB
    U[用户目标] --> S[Supervisor 总控]
    subgraph LG[LangGraph 外层：控制流 / checkpoint / interrupt 审批]
        S -->|条件边| SC[Scout 数据抓取]
        SC --> TR[Trend 热点分析]
        TR --> BR[Brand 品牌分析]
        BR --> SE[Selector 选品分析]
        SE -->|低分| NG[No-Go 分支]
        SE -->|go 候选| AP{{interrupt 审批门}}
        SU[Support 客服] --> AP
        AP -->|批准| RE[Reporter 报告]
        NG --> RE
    end
    subgraph SDK[OpenAI Agents SDK 内层：单 Agent 工具循环]
        SC -.-> R1[Runner 工具循环]
        SU -.-> H[Triage → 专员 handoff（节点内）]
        SE -.-> G[Guardrails 内容护栏]
    end
    subgraph TOOLS[共享工具注册表 tools_registry.py]
        T1[本地工具] --- T2[MCP 数据源（默认关）]
    end
    R1 --> TOOLS
    H --> TOOLS
    subgraph DATA[数据层]
        A[A 层公开源真请求] --- B[B 层授权导入] --- C[C 层手动导入] --- D[演示数据 is_demo]
    end
    SC --> DATA
```

两道不同的门：SDK **guardrails** 是内容安全门（超政策承诺、编造订单
信息 → tripwire → 降级规则草稿）；LangGraph **interrupt** 是人工决策门
（发不发、下不下单由人拍板）。确定性逻辑（利润测算、五维评分、热点
速度、品牌 SOV）永远是纯 Python 节点，LLM 不碰数字。

### Agent 团队

| Agent | 职责 |
|---|---|
| Supervisor | 拆解目标、按意图路由、汇总、审批门 |
| Scout | 按数据源适配层抓取/导入，产出标准化证据 |
| Trend | 跨源聚类、热度速度（vs 7 日基线）、佐证评分、证据链 |
| Brand | 声量份额 SOV、情感分布、竞品矩阵、品牌-热点关联 |
| Selector | 跨境/国内双市场五维评分、利润测算、Go/No-Go |
| Support | 五类工单分流、政策引用、回复草稿、审批后发送、SLA |
| Reporter | 每日简报与运行报告（Markdown），结论带证据引用 |

### 无密钥降级

`AgentExecutor` 接口两个实现：`RuleExecutor`（默认，确定性规则，
无 key 完整跑通全部 API 与测试）与 `OpenAISDKExecutor`（有
`OPENAI_API_KEY` 时启用；DeepSeek 走 OpenAI-compatible
ModelProvider，beta）。无 key 时 SDK tracing 显式禁用，不拖垮运行。

## 快速启动

后端（Python 3.12）：

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

前端（Node 20+）：

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

前端启动时探测后端：连上用真实 API，未连上自动进入演示模式
（内置演示数据集 + 水印），静态构建可部署 GitHub Pages。

可选 BYOK：`OPENAI_API_KEY=...`（启用 SDK Executor）或
`DEEPSEEK_API_KEY=...`（OpenAI-compatible，beta）。

## API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 引擎模式 |
| GET | `/api/dashboard/summary` | KPI、趋势序列、热点 Top |
| GET | `/api/hotspots` | 热点列表（市场过滤、分页） |
| GET | `/api/brands` / `/api/brands/{name}` | 品牌 SOV / 详情与竞品矩阵 |
| POST | `/api/selection/analyze` | 五维选品评分 + Go/No-Go |
| POST | `/api/selection/profit` | 利润测算（毛利率/回本单量） |
| GET | `/api/support/tickets` | 工单列表 + SLA |
| POST | `/api/support/triage` | 工单分流 + 草稿 |
| POST | `/api/support/tickets/{id}/approve` | 审批工单 |
| GET | `/api/sources` | 数据源覆盖矩阵 |
| POST | `/api/sources/refresh` | A 层公开源真请求刷新 |
| POST | `/api/sources/import` | JSON 导入（校验） |
| POST | `/api/team/run` | 运行 Agent 团队 |
| POST | `/api/team/runs/{id}/resume` | 审批后恢复运行 |
| GET | `/api/team/runs/{id}` | 运行回放 |
| GET | `/api/reports/daily` | 每日简报 Markdown |

## 测试

```bash
python -m pytest backend/tests -q   # 后端
cd frontend && npm run build        # 前端类型检查 + 构建
```

## 文档

- [数据源覆盖矩阵与验证证据](docs/data-sources.md)
- [面试讲述稿：选型融合、审批语义、评分模型](docs/interview.md)
- [3 分钟演示脚本](docs/demo-script.md)
- OpenSpec 规格：`openspec/specs/`（8 份规格，规格先行开发）

## 路线图

- 客服接真实渠道（企业微信 / Shopify 邮件，审批状态机已留好）
- MCP 数据源实配（cn-ecommerce-search / Sorftime 真实比价）
- 价格监控定时任务与热点异动提醒
- 选品下单建议与 1688 货源链接打通

## English Summary

CommercePilot is a multi-agent e-commerce operations team: a Supervisor
routes one-line goals to six specialist agents (Scout, Trend, Brand,
Selector, Support, Reporter) that produce evidence-backed hotspot, brand,
product-selection, and customer-service conclusions. LangGraph owns outer
control flow (typed state, SQLite checkpoints, `interrupt()` human
approval); the OpenAI Agents SDK runs inner tool loops with in-node
handoffs and guardrails. A deterministic RuleExecutor runs the full system
with no API key; an SDK executor activates with BYOK. Data sources are
tiered (public fetch / user-authorized import adapters / MCP / manual
import) with honest status labels, and all bundled demo data is flagged
`is_demo=true`. Backend: FastAPI + Pydantic v2 + SQLite. Frontend: Vite +
React + TypeScript + Tailwind + Recharts + Framer Motion.

## License

MIT
