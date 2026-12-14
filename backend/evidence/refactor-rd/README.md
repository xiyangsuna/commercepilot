# refactor-rd 证据：Agent 平台三段式 + 管理面四件

生成方式：独立临时 DB + TestClient 真实请求（脚本逻辑与
tests/test_refactor_rd.py 同源），试运行均真实执行（tools_robust
健壮层 + tool_audit 留痕），无演示数据冒充。

| 文件 | 内容 |
|---|---|
| 01-agent-config-save-v1.json | 保存 Scout 白名单建新版本 v1（含变更摘要） |
| 02-agent-try.json | 单 Agent 试运行真实结果（固定版本 v1、同策略标注、run_id） |
| 03-agent-detail.json | Agent 详情（白名单工具详情/可试运行工具/版本/运行） |
| 04-tool-try.json | 工具目录试调用真实结果 |
| 05-tool-detail.json | 工具详情（统计口径+最近调用审计） |
| 06-mcp-custom-detail-default-off.json | 新添加自定义服务器工具默认停用、未授权（两态分离） |
| 07-disabled-tool-try-refused.json | 停用内置工具试调用被 409 拒绝 |
| 08-skill-try.json | Skill 评估用例试运行真实结果 |
| 09-usage.json | 用量归集（llm_usage 真实落账后按 Agent/模型/工具聚合） |
| 10-config-status.json | 配置状态中心（未配置项+影响+入口） |
| 11-workflow-detail.json | 工作流详情（链路+触发后真实运行历史） |
| 12-prompt-detail-history.json | Prompt 详情与版本历史 |

测试结果：
- backend/tests/test_refactor_rd.py：14 passed
- backend/tests/test_agent_platform.py（既有回归）：20 passed
- 前端 npx tsc --noEmit：通过（0 错误）
