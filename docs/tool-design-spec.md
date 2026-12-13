# 工具设计规范（《深入理解 AI Agent》第 4 章对齐）

书中原则：工具按 **ACI（Agent-Computer Interface）** 设计——围绕
Agent 要完成的任务封装，而非逐个包装 API 端点；工具分五类（感知/
执行/协作/用户沟通/事件触发）；描述与参数保真决定模型用得对不对；
工具过多时靠层次化组织与主动发现治理。本文是 CommercePilot 工具层
的规范与现状，注册表在 `backend/app/agents/tools_registry.py`。

## 1. 五类工具分类（本项目映射）

| 类别 | 定义 | 本项目工具 | 位置 |
|---|---|---|---|
| 感知 | 获取外部信息 | search_hotspots、get_brand；数据源 fetch（6 公开源真请求、Shopme 直连、Sorftime MCP） | `tools_registry.py`、`sources/` |
| 执行 | 产生计算/状态变更 | calc_profit、analyze_selection（确定性计算）；工单创建、流水线推进（写动作，经审批门） | `services/selection.py`、`services/support.py` |
| 协作 | Agent 间委派/交接 | 专家 handoff（客服 triage→specialist 路径）、Critic 质疑回路 | `services/support.py`、`agents/critic.py` |
| 用户沟通 | 向用户呈现/请求输入 | 报告生成、前端轨迹呈现、审批门 interrupt | `services/reports.py`、`agents/graph.py` |
| 事件触发 | 外部事件驱动 Agent | ERP webhook 入站（订单/库存事件→工单）、v0.3 定时扫描/巡检 | `integrations/erp_webhook.py`、`automation`（v0.3） |

## 2. ACI 任务导向封装

- 一个工具 = 一个任务意图：`analyze_selection(keyword, market)`
  直接返回五维评分与 Go/No-Go，而不是让模型自己拼"查需求→查竞争→
  算利润"三次调用。粒度标准：模型一次调用即可完成一步决策所需的
  全部数值。
- 工具内部可组合多个服务调用（如选品工具内含利润测算），组合逻辑
  写在确定性代码里，不写在提示词里。
- 一份定义双消费：同一注册表条目既供 RuleExecutor 直接调用，也经
  `build_sdk_tools()` 包装为 SDK function tool，杜绝两套工具定义漂移。

## 3. 描述质量标准

每个工具注册条目必须满足（评审清单）：

1. **用途一句说清**：动词+对象+产出，如"利润测算：单件利润/毛利率/
   回本单量"。禁止"处理数据"式空描述。
2. **参数带约束**：类型与范围由函数签名/Pydantic 表达（如 market
   枚举 cross_border/domestic/both、金额 ≥0），非法参数在工具边界
   拒绝并返回可读错误，不让模型猜。
3. **失败反馈可行动**：错误返回包含原因与降级状态（如数据源
   needs_key/failed 明示、回退演示数据标 `is_demo`），模型据此调整
   而非重试同一错误。
4. **数值保真**：工具返回的数值是唯一事实源；执行器回写时
   `data`/`evidence` 以确定性结果为准，模型文本不得改数（
   `runtime.py` 强制回写 + 护栏断言校验 `validate_claims`）。
5. **副作用明示**：写工具（建工单、推进流水线）在描述中标明副作用
   与审批要求；不可逆动作不注册为可自动执行的工具。

现状：5 个本地工具描述为一句话级（满足 1、4、5）；参数示例与失败
反馈格式的系统化补齐随 v0.3 工具健壮块推进，见映射文档第 4 章。

## 4. 工具过多治理：层次化与按需加载

当前规模（5 本地工具 + 3 MCP 源）尚无上下文压力，治理分两步：

- **已落地**：MCP 工具源注册表默认关、env 启用（`MCP_TOOL_SOURCES`
  的 `enabled_by_default: False`），未启用的源不进模型上下文；
  数据源按 A 公开 / B 授权适配器 / MCP / C 手动导入分层注册
  （`sources/registry.py`）。
- **v0.3 目标**：工具目录渐进披露——元数据（名+一句话用途）常驻，
  完整 schema 按专家角色按需加载；Skill 注册表（工具集+提示+迷你
  评估的版本化包）成为"按需加载"的主载体，Agent 加载 Skill 时
  trace 记录 Skill 名与版本（见 skill-registry spec）。

主动工具发现（模型原生 tool search）在工具数超过约 20 时再引入；
引入前以"角色工具子集"替代：每个专家只见其职责内工具。

## 5. 健壮性要求（v0.3 工具健壮层口径）

每工具须声明并实现（spec：`tool-robustness`）：

| 要求 | 口径 |
|---|---|
| 超时 | 每工具声明超时上限，超时走重试→降级路径，不无限等待 |
| 退避重试 | 可重试错误指数退避；契约错误（4xx 类）不重试 |
| 幂等 | 写工具带幂等键；重复调用不产生重复副作用（ERP 入站已按 event_id 去重示范） |
| 权限域 | 按 Agent 声明可调用工具集；越域调用拒绝并写审计事件 |
| 审计 | 每次调用写审计日志并入 trace（工具名/参数摘要/耗时/结果状态） |
| 降级明示 | 降级（缓存/演示数据）必须在响应与 trace 中明示原因，禁止静默降级 |
| 故障注入验证 | 以注入超时/故障的测试证明"超时→重试→降级"全路径（pytest 进 CI） |

数据源层已有先例可循：Shopme 客户端的缓存/退避/401 熔断、公开源
TTL 分层与失败回退（`sources/shopme.py`、`sources/registry.py`）；
工具层统一治理后，审计并入 Langfuse trace（env 门控，本地同 schema）。

## 6. 多模态感知（取舍记录）

当前仅文本/结构化数据感知。商品图卖点提取按书中"工具化多模态分析"
路线评估（图片→工具→结构化卖点文本），有模型 key 时启用；原生
多模态直入上下文与"提取为文本"两路线暂不采用，理由：结构化卖点
可进证据池被引用与校验，符合本项目证据链口径。

## 7. 新增工具流程

1. 在注册表登记：名称、分类（§1）、描述（§3 清单）、参数约束、
   副作用与审批要求、超时/重试/幂等声明（§5）。
2. 写确定性实现（services 层）+ 单元测试；写工具补幂等与权限域测试。
3. 若供 SDK 执行器使用，确认 `build_sdk_tools()` 包装后描述完整。
4. 更新 `docs/agent-book-mapping.md` 第 4 章证据列。
