# Change: 管理后台 Agent 平台三段式 + 管理面四件（P2-24 校正）

## Why

对照真实产品调研（3.4/3.5 能力管理面共识、第七节差距、第八节
P2-24）：CommercePilot 管理后台 Agent 平台六模块齐全，但缺真实
平台的管理面形态——列表无统一筛选、详情散落、工具目录无试调用、
Agent 无版本历史与单 Agent 试运行、MCP 只有服务器级启停、无
用量页、无配置状态中心。按「列表-详情-试运行」三段式重构并补
管理面四件（Agent 版本历史、MCP 工具级启停、用量页、配置状态
中心），试运行与正式运行同策略明示。

## What Changes

- 后端 `platform_admin_router.py` 新增（全部 admin-only）：
  - 详情端点：GET mcp/servers/{id}、skills/{name}、agents/{id}、
    tools/{tool_id}、prompts/{id}、workflows/{id}。
  - 试运行：POST agents/{id}/try（权限域内只读工具真跑、固定
    配置版本、与正式运行同一权限/审计路径）、POST
    tools/{tool_id}/try（复用 MCP 试调用链）。
  - Agent 版本：platform_agent_versions 表，保存配置建新版本
    （版本号/时间/变更摘要/操作者），GET agents/{id}/versions；
    试运行固定并记录运行版本。
  - MCP 工具级启停：platform_mcp_tool_state 表，POST
    mcp/servers/{id}/tools/{tool}/toggle；新添加服务器工具默认
    disabled 逐项开，内置服务器默认启用并明示；授权（密钥/
    端点已配）与启用分离呈现，停用可执行工具试调用拒绝。
  - Prompt 版本历史：platform_prompt_history 快照表。
  - GET /usage：token/费用/调用量按 Agent 与工具归集
    （llm_usage 台账 + tool_audit），含状态/模型/最后使用时间。
  - GET /config-status：未配置项集中暴露（LLM/数据源密钥/渠道
    webhook/MCP 端点）+ 各自影响说明 + 配置入口跳转目标。
  - 六列表统一 q/status 筛选参数；工具统计 metrics_basis 口径。
- 前端 `AgentPlatform.tsx` 六模块统一三段式（统一搜索+状态
  筛选工具栏、详情抽屉、抽屉内试运行面板、同策略标注），
  Agent 抽屉含分组白名单勾选表+版本历史，MCP 抽屉含工具级
  开关与授权/启用双徽标；新增「用量」「配置状态」两个页签。
- 新增 `frontend/src/api-rd.ts`、`backend/tests/test_refactor_rd.py`；
  证据入 `backend/evidence/refactor-rd/`。

## Impact

- Affected specs: agent-platform（新增三段式与管理面要求）
- Affected code: backend/app/platform_admin_router.py、
  frontend/src/components/admin/AgentPlatform.tsx、
  frontend/src/api-rd.ts（新）、backend/tests/test_refactor_rd.py
  （新）。不改 main.py/api.ts/App.tsx/AdminApp.tsx/types.ts；
  既有端点保持兼容（仅新增可选参数/字段与新表）。
- 安全边界：试运行只执行权限域内只读工具并全程审计；配置
  中心只暴露 env 变量名不暴露密钥值；停用工具不执行。
