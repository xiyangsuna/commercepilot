# Tasks: 思考链连贯性改造

勾选只认代码+测试证据。

## 1. 后端：事件与口径

- [x] 1.1 reasoning.delta 事件（流式模型下发+completed 权威）；非流式阶段摘要细化（确定性状态内容）
- [x] 1.2 plan.updated 聚合事件（完整步骤状态表）；plan.revised 登记契约+字段保证集
- [x] 1.3 修订原因人话化 human_summary（缺什么→改什么，触发源可追溯）
- [x] 1.4 plan.round/reflection.round 结构化引用（based_on_evidence_ids+tool_result_refs，LLM 引用校验）
- [x] 1.5 统一充分性函数（反思/终局同口径）+反思三段文案契约
- [x] 1.6 借用决策落 docs/borrow-list.md（Codex 模式重写署名）

## 2. 前端：连贯呈现

- [x] 2.1 推理区双区渲染（稳定前缀锁定/尾部可变）+阶段摘要呈现
- [x] 2.2 计划卡消费 plan.updated 原地更新+修订原因呈现
- [x] 2.3 推理行证据角标（点开证据卡）
- [x] 2.4 工具卡 error_kind 联动状态（换路线/改参重试）
- [x] 2.5 事件注册表登记新事件；构建无 localhost:8000；截图交协调线

## 3. 验收

- [x] 3.1 24 任务复跑：丝滑度四项达标、断裂 ≤3、终态必达 24/24（集成验收 2026-12-18：首内容中位 0.21s、最大静默中位 4.2s、>10s 静默 0、终态 24/24、思考链断裂 0 任务（原口径 3）；证据 backend/evidence/evidence-gap/post-fix/）
- [x] 3.2 故障注入 24 项复跑全过（集成验收 2026-12-18：test_agent_full_flow_integrity + test_agent_smoothness 在 15434 全过）
- [x] 3.3 真实 PG 全量测试 0 failed；OpenSpec 严格校验（PG 15434 分片全量：1767 passed / 17 skipped；6 项非回归红灯——test_model_providers 5 项为既有 PG 自死锁（bump_config_version 双连接 CREATE TABLE 竞态，SQLite 25/25 绿、本线未触该文件），test_tool_smoke 1 项为天气上游 429 限流；OpenSpec strict 3/3 通过；集成验收已修复两类红灯：bump_config_version 单连接复用+DDL 先行 commit（test_model_providers 25/25 绿）、429/上游瞬时故障归 network 分级（test_tool_smoke 13/13 绿））
