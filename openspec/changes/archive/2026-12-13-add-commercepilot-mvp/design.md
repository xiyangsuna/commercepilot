# Design: CommercePilot MVP

## Context

用户 sang 的 Agent/FDE 求职旗舰项目。约束：OpenSpec 先行；演示数据明示；
不绕过任何平台访问控制（不做验证码破解/假账号/绕登录墙）；无密钥时系统
必须可用且不编造 LLM 输出；推送 GitHub 公开仓 xiyangsuna/commercepilot。

## Goals / Non-Goals

- Goals: 7 Agent 团队可运行可回放；双市场选品带利润测算；热点/品牌分析
  带证据链；客服分流+审批；动态前端；数据源三层覆盖矩阵真实标注状态。
- Non-Goals: 不接真实客服渠道发送；不内置第三方爬虫代码；不做账号体系
  与支付；不做定时调度（列入路线图）。

## Decisions

### D1 框架选型对比与融合（用户 2026-12-13 拍板：双层融合）

**LangGraph = 外层编排**（谁管控制流）：Supervisor StateGraph（typed
state）、条件边（选品低分走 No-Go 分支）、SQLite checkpointer（每步落盘、
崩溃续跑）、`interrupt()` 人工审批（客服批准发送、选品下单建议确认）、
重试与回放。跨模块流转永远由图边决定，任何节点不得绕过图跳转。

**OpenAI Agents SDK = 内层执行**（谁管单 Agent 的工具循环）：每个专家
节点内部用 `Agent + Runner.run` 跑工具调用，Pydantic `output_type`
结构化输出写回图状态。SDK handoffs 只允许在节点内部（客服节点内
Triage→查单/退货/投诉专员）；其他节点可用 agents-as-tools 调子专家，
但不得把控制权交出图外。

**两道不同的门**：SDK guardrails 是内容安全门（客服草稿超政策退款承诺、
敏感词、编造订单信息 → tripwire → 节点降级为规则草稿并标记；选品无证据
结论拦截）；LangGraph interrupt 是人工决策门（内容合格后由人决定发不发、
下不下单）。前者防「说错话」，后者管「谁拍板」，不可互相替代。

**共享工具层**：MCP 数据源与本地 function tools 只在
`agents/tools_registry.py` 注册一份，SDK 侧原生消费，LangGraph 节点调
同一注册表，禁止两套工具定义。

**AgentExecutor 接口与无密钥降级**：`agents/runtime.py` 定义统一执行
接口，两个实现——`RuleExecutor`（默认，确定性规则，无 key 完整跑通全部
API 与测试）与 `OpenAISDKExecutor`（有 `OPENAI_API_KEY` 时启用；DeepSeek
走 OpenAI-compatible ModelProvider，标注 beta）。SDK tracing 无 key 时
禁用（`OPENAI_AGENTS_DISABLE_TRACING=1` 或本地 processor），不得拖垮
运行；有 key 时 trace_id 与 LangGraph run_id/thread_id 关联落库。

**确定性逻辑不进 LLM 循环**：利润测算、五维评分、热点速度、品牌 SOV
保持纯 Python 节点，LLM 只做工具循环与文本生成。

选型对比：CrewAI 角色式上手快，但状态持久化/checkpoint 与审批中断语义
弱于 LangGraph，且无 SDK 级 guardrails/handoff 细粒度控制，故不选；
纯 LangGraph 则需自研工具循环与护栏，SDK 内层补齐这块。详见
docs/interview.md。

### D2 确定性优先：规则引擎默认，BYOK 可选
热点速度、SOV、选品五维评分、利润测算、客服分流全部用可解释的规则/
统计公式实现，无密钥即可跑通全链路且结果可复现。配置
`DEEPSEEK_API_KEY` 或 `OLLAMA_BASE_URL` 后，Reporter 摘要与客服草稿可走
LLM 润色；未配置时 API 返回 `engine_mode: "rules"`，UI 明示。

### D3 数据层三层 + MCP
- A 层公开源：B站热门公开接口、Hacker News Algolia API、36氪 RSS 等，
  真请求验证成功才在矩阵标「已接入」。
- B 层授权适配器：MediaCrawler / Spider_XHS / MarketSpider 只做导出文件
  导入兼容与接口预留，默认关。
- MCP 源：cn-ecommerce-search / Sorftime / ZooData 实现适配器骨架与健康
  检查（配置环境变量后探测），默认关，未配置 UI 明示。
- C 层手动导入：JSON/CSV 导入含字段校验与模板。
- 演示种子数据独立文件，全部条目 `is_demo=true`。

### D4 存储：SQLite（stdlib sqlite3）
零重依赖，单文件落盘：runs、tickets、imports、evidence。演示种子数据
内存加载不入库，导入数据入库后 `is_demo=false`。

### D5 前端静态演示双模式
前端启动时探测后端 /api/health：连上用真实 API；连不上用内置演示数据集
并显示「演示模式（后端未连接）」水印。GitHub Pages 部署静态演示。

### D6 审批门
客服「发送」与选品「下单建议」为高风险动作：状态机
`draft → pending_approval → approved/rejected`，批准需显式 API 调用并记录
操作者与时间；MVP 批准后仅标记状态，不触达真实渠道。

## Risks

- 公开源接口变动/限流：适配器隔离 + 健康检查 + 矩阵如实标注失败。
- LangGraph 版本 API 变化：锁定版本范围，编排层薄封装，API 对外不变。
- 前端包体积：Recharts 按需引入，构建验证。
