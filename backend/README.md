
# CommercePilot Backend

启动（在 backend/ 目录下）：

```bash
../.venv/bin/uvicorn app.main:app --port 8000
# 或
../.venv/bin/python run.py
```

测试：`../.venv/bin/python -m pytest tests -q`

架构：LangGraph 外层编排（StateGraph + SqliteSaver + interrupt 审批）+ OpenAI Agents SDK 内层执行（Agent/Runner 工具循环、节点内 handoffs、guardrails）。无 OPENAI_API_KEY 时 RuleExecutor 确定性运行，engine_mode=rules。
