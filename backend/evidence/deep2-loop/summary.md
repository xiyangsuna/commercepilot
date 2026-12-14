# deep2-loop 证据摘要

- loop_ab_eval.py：A/B 评测运行器（黄金集双臂 + 端到端子集 + --bridge 桥接子集）。
- loop_ab_results.json：黄金集 35 例双臂逐例结果 + 汇总指标 + 端到端 4 场景。
  - 固定链：命中率 1.000、拦截率 1.000、误杀率 0、ECE 校准 0.1371、中位延迟 2.17ms。
  - 循环：命中率 1.000、拦截率 1.000、误杀率 0、ECE 校准 0.1371、中位延迟 63.72ms。
  - 循环指标：平均步数 3.71、预算内完成率 0.857、Critic 拦截率 0.400、
    增量曲线 R1 +21.86 / R2 +0.11 / R3 +1.74 / R4 +0。
  - 端到端：四场景判定两臂一致；工具调用循环 7–8 vs 固定链 10。
- loop_bridge_result.json：桥接 LLM 真跑 1 例（llm 模式、2 轮 8 工具、go、
  206.1s、成本计量 ¥0，桥接不回报 token）。
- 报告：docs/eval/loop-ab-report.md；架构决策：docs/architecture-loop-decision.md。
- 测试：backend/tests/test_loop_engine.py / test_loop_router.py / test_loop_ab.py。
