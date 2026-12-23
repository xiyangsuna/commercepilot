# Tasks

- [x] 1.1 codex24 固化：backend/eval/codex24.jsonl（24 任务+期望门槛+P1c 基线）+ codex24_replay.jsonl（录制回放）+ eval_suites.json 注册表（版本/基线分数/基线提交号）；子集抽跑（id/类别/轮转 8 题）
- [x] 1.2 DeepEval 薄适配 deepeval_adapter.py：惰性导入+状态诚实标注、轨迹→LLMTestCase、确定性轨迹指标（原生 ToolCorrectness+确定性裁判桩/BaseMetric 自定义）、中文 rubric LLM 裁判（env 可换端点）+ Gold14 κ 校准门槛；requirements-deepeval.txt 独立依赖（不进产品 requirements）
- [x] 1.3 回归门禁 gate.py：确定性全跑（GATE_TOLERANCES）+ codex24 回放跑分 + DeepEval 金标子集，跌破容差判红退出码 1；故意劣化演示被拦证据落 docs/
- [x] 1.4 nightly.py 抽跑执行器（轮转 8 题/80 credits 缰绳/试用栈 API/无配置诚实退出）+ eval-gate.yml / eval-nightly.yml workflow（本地文件标注待网页补传、默认·待确认；不真跑 nightly）
- [x] 2.1 新增测试 test_eval_gate_e3.py 覆盖门禁逻辑（codex24 固化/子集/回放打分/劣化拦截/DeepEval 确定性与未安装降级/裁判校准/nightly 抽选与预算）；fixture vendored 入仓、时间断言相对化
- [x] 2.2 本线子集+相关回归（eval/gate/automation nightly 相关）真实 PG 15434 独立库、basetemp 指 workspace；不跑全量（集成线统一）
- [x] 3.1 演示证据与汇报：劣化拦截证据文件、DeepEval CI 可安装性实测记录、workflow 待补传清单、已知缺口
