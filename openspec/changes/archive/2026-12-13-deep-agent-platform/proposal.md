# deep-agent-platform

## Why
用户要求：像千问办公那样，Agent 平台该有的组件都要有（MCP、Skill 等），作为管理后台一等模块。后端已有技能注册表（skills_registry，4 个技能）、国内 MCP 注册表（connectors/domestic_mcp）、连接器 MCP 工具（connectors/mcp_tools，9 个）、本地工具注册表（agents/tools_registry，7 个）与工具健壮层（tools_robust，含 tool_audit 审计）、自动化工作流（automation 6 任务），但没有统一的管理面：无法在后台查看 MCP 服务器与工具清单、启停与试调用，无法管理 Skill 启停/试运行/导入，无法查看 Agent 团队名册与配置，工具目录无真实调用统计，Prompt 模板散落在代码里无版本管理，业务流水线无统一触发入口。

## What Changes
- 新增后端 `backend/app/platform_admin_router.py`，端点前缀 `/api/platform/`，六个模块：
  1. MCP 管理：服务器列表（内置工具服务/连接器工具服务/Sorftime/国内 MCP 注册表/电商 MCP 源/自定义，含连接状态）、工具清单（schema/权限域/幂等/审计标记）、启停落库、单工具试调用（内置工具真实执行，外部未连接诚实返回 needs_config）、自定义 stdio/HTTP 服务器配置落库（密钥字段只存 env 变量名并明示）。
  2. Skill 管理：注册表（现有技能+版本+入出参 schema+启停状态）、启停、样例试运行真实执行、导入前预览与审查（解析校验+风险提示）、确认导入落库、执行日志（来自 trace_events 的 skill_loaded/tool_audit/skill_run 记录）。
  3. Agent 团队：11 名 Agent 名册（Supervisor/Scout/Trend/Brand/Selector/Support/Reporter/Listing/Launch/Critic/Knowledge，角色/职责/可用工具/模型路由）、配置落库（工具白名单、模型偏好）、运行记录（来自 trace_events/runs）。
  4. 工具目录：全部工具（内置 API 工具/MCP 工具/连接器工具/国内 MCP 工具）含健康/延迟/错误率/调用次数（统计来自 trace_events tool_audit 真实记录，无记录标 0 并注明）、最近调用审计。
  5. Prompt 模板库：按场景模板/变量/版本 CRUD、变量填充预览（LLM 可用时可试运行，否则只渲染预览并明示）。
  6. 工作流：自动化任务+业务流水线（选品→物料→上架、客服闭环、热点日报，含触发方式与最近运行状态）、触发既有 run_once/start_pipeline 入口。
- 全部端点 admin-only：协调者在 auth 矩阵放行/拦截，端点内再做 admin 校验兜底（403）。
- 新增前端 `frontend/src/components/admin/AgentPlatform.tsx`：六模块页内 Tab，数据全部真实接口，错误用 friendlyError，禁止原始异常外抛。AdminApp.tsx 导航分组与 api.ts 以补丁清单交付协调者，不直接改。
- 持久化：平台自有表（platform_mcp_servers/platform_skill_state/platform_imported_skills/platform_agent_config/platform_prompts）由路由模块幂等建表，不改 db.py schema 主脚本（与 automation.push_status 同模式）。
- 验收：MCP 工具清单与后端注册表一致（证据对照）、Skill 试运行真跑出结果、工具目录含真实调用统计（先真实触发工具调用再统计）、六模块接口 pytest 覆盖（backend/tests/test_agent_platform.py）、证据落 backend/evidence/deep-agent-platform/、前端 build 通过。

## Impact
- 新增：backend/app/platform_admin_router.py、backend/tests/test_agent_platform.py、frontend/src/components/admin/AgentPlatform.tsx、backend/evidence/deep-agent-platform/。
- 协调者合并：main.py 注册 router（两行）、auth ADMIN_ONLY 增加 /api/platform/ 规则、AdminApp.tsx 新增「Agent 平台」导航分组与路由、api.ts 增加 platform 方法（补丁清单见汇报）。
- 不改：AnalysisStudio（深度分析页只读展示 Skill/工具由分析链条模块负责）、既有注册表与工具实现。
