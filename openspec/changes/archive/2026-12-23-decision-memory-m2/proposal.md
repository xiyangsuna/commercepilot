# Change: M2 决策记忆记录 — decision_records 落账 + 结果回填 + 管理后台可查可删可纠正

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §4：
决策记忆闭环是个人记忆亮点本体（记住决策→跟踪结果→验证经验→反哺）。
M1 已把召回/沉淀接到 Codex 默认路径，但决策→结果链仍断裂：
`cases/hypotheses/review_predictions` 无 run_id/artifact_id 外键，
审批通过的写决策无结构化登记，结果无法回溯到具体 run/证据，
经验无 status/置信度/有效期管理。§4.6 验收门：审批通过的写决策
100% 登记 decision_records；§4.7 M2 关卡：审批决策全登记 + 存量
回填报告。sang 2026-12-23 确认本批范围略扩于文档 M2：数据模型 +
决策落账 + 结果回填接口 + 管理后台可查可删可纠正；M3 反哺注入
不在本批，预留「status=已验证且未过期」查询接点。

## What Changes

- agent-memory（增量）：新增 `decision_records` 本体表（字段照 §4.3：
  owner/run/artifact/approval、场景（选品/上架/客服/定价/营销/其他）、
  上下文快照与证据引用 ids、假设、动作、审批记录（批准/驳回/编辑/
  auto 标注）、预期指标、观察窗口、实际结果、归因置信度、经验教训、
  有效期 valid_from/valid_until、superseded_by、status 待观察/已验证/
  已证伪/已过期）与 `decision_audit` 审计表、登记失败计数表。
- 存量回填：`cases/hypotheses/review_predictions` 补
  run_id/artifact_id/link_confidence/link_basis 列；尽力回填
  （case-run 前缀/analysis_id 命中 run/假设与预测经 case 继承/
  商品名唯一匹配决策），每条标注置信度与依据，歧义不猜，产出
  回填报告（总数/已链 run/已链 artifact/未链/歧义）。
- 决策落账：审批通过的写决策 100% 登记——挂审批桥落库点
  （ApprovalBridge.decide accept，含 auto_approval_mode 标注）与
  草稿审批执行点（agent_approvals.approve_and_execute，覆盖人工/
  auto/运营端/MCP 入口）；approval_id 唯一幂等；登记失败隔离计数，
  不阻塞主链路。登记率统计接口（已批准审批 vs 已登记决策）。
- 结果回填接口：单条回填（人工实际值或按商品从销售数据对账）+
  到期批量 sweep（观察窗口到期自动回填、有效期到期自动失效不
  删除）；数据未连接/无销售记录时诚实空状态标注不编造；与预期
  对账后 status 流转已验证/已证伪，归因置信度随样本与偏差标注。
- M3 接点：`injectable_experiences` 查询仅返回 status=已验证且
  未过期、未删除、未被取代的经验（证伪/过期零注入，测试断言）。
- 管理后台决策/记忆页：决策与商家记忆可查（出处/置信度/有效期/
  预期 vs 实际友好呈现，零裸 JSON）、可删（软删+审计）、可纠正
  （假设/教训/预期/状态纠正+审计留痕）；登记率与回填操作入口。

## Impact

- 后端：新增 `backend/app/decision_records.py`；接点最小改动
  `agent_approvals.approve_and_execute`、
  `codex_kernel/approval_bridge.decide`；管理 API 扩展
  `agent_memory_router.py`（/api/admin/decisions* + 记忆治理纠正/
  删除）；存量表加列接点 `db.save_case`（具名列 upsert 保链接列）、
  `cases.save_case_from_run`（直填 run_id）、
  `services/hypotheses.py`/`services/review.py` 建表补链接列。
- 前端：新增 `components/admin/DecisionMemoryAdmin.tsx` +
  AdminApp 路由「决策与记忆」（AI 管理组）；生产构建 grep
  dist/assets localhost:8000 为空；截图存
  docs/screenshots/v29-e3-m2/（本地，集成线统一补传）。
- 不动：eval/workflow（E3 线）、README 数字、M3 反哺注入本体、
  Mem0（M4）。不推送（集成线统一）。
- 验收：登记率/回填流转/证伪零注入接点/删除纠正审计测试；
  本线子集+相关回归（SQLite + PG 15434 独立库，不占 15433）；
  回填报告落 backend/evidence/decision-memory-m2/。
