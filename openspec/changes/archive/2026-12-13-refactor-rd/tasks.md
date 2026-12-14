# Tasks: refactor-rd

## 1. 后端：详情与试运行
- [x] 1.1 详情端点六个（MCP/Skill/Agent/工具/Prompt/工作流）+ 六列表 q/status 筛选 + metrics_basis
- [x] 1.2 单 Agent 试运行 POST agents/{id}/try（只读工具真跑、同策略审计、固定版本）+ 工具试调用 POST tools/{id}/try

## 2. 后端：管理面四件
- [x] 2.1 Agent 版本表 platform_agent_versions：保存建新版本+变更摘要，GET versions，运行固定版本记录
- [x] 2.2 MCP 工具级启停 platform_mcp_tool_state：新服务器默认关、逐项开、授权与启用分离、停用拒绝执行
- [x] 2.3 用量 GET /usage（Agent/工具归集、状态/模型/最后使用）；配置状态 GET /config-status（未配置项+影响+入口）
- [x] 2.4 Prompt 版本历史快照表 platform_prompt_history

## 3. 前端三段式
- [x] 3.1 frontend/src/api-rd.ts API 客户端与类型
- [x] 3.2 AgentPlatform.tsx：六模块列表筛选+详情抽屉+试运行面板；Agent 白名单勾选表+版本历史；MCP 工具级开关双徽标；用量与配置状态页签

## 4. 验证与收尾
- [x] 4.1 backend/tests/test_refactor_rd.py 独立临时 DB pytest 全绿；npx tsc --noEmit 通过
- [x] 4.2 证据 backend/evidence/refactor-rd/；OpenSpec validate --strict 后 archive -y
