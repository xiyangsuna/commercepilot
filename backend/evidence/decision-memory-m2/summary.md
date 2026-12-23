# M2 决策记忆记录实施证据（2026-12-23）

范围（用户确认口径，略扩于设计文档 M2）：decision_records 数据模型 +
决策落账 + 结果回填接口 + 管理后台可查可删可纠正；M3 反哺注入不在
本批，预留 status=已验证且未过期查询接点（injectable_experiences）。

## 落地内容

- `backend/app/decision_records.py`：decision_records（§4.3 全字段：
  owner/run/artifact/approval、场景、上下文快照+证据引用、假设、动作、
  审批记录含 auto 标注、预期指标、观察窗口、实际结果、归因置信度、
  经验教训、valid_from/valid_until、superseded_by、status 待观察/
  已验证/已证伪/已过期）+ decision_audit + 登记失败计数表。
- 落账两点：ApprovalBridge.decide accept（elicitation，含 auto）+
  agent_approvals.approve_and_execute（草稿审批，人工/auto/运营端/MCP
  全入口）；approval_id 唯一幂等；失败隔离计数不阻塞主链路。
  附带修复：auto_approval_mode 此前被执行权限校验挡下
  （not_requested），现按商家预授权放行并审计留痕。
- 结果回填：单条（人工实际值/按商品销售对账）+ 到期 sweep（观察
  窗口回填+有效期失效不删除）；数据未连接/无销售记录诚实空状态；
  对账口径沿用 hypotheses（销量≥预期 80%、毛利率≥预期-5pp 等）。
- 存量回填：cases/hypotheses/review_predictions 补
  run_id/artifact_id/link_confidence/link_basis；尽力回填+置信度
  （case-run 前缀 1.0/analysis_id 命中 0.95/经 case 继承 ×0.9/
  商品名唯一匹配 0.6/单 artifact 0.7，歧义不猜）+ 回填报告接口。
  db.save_case 改具名列 upsert 保链接列；新沉淀直填 run_id。
- 管理后台「决策与记忆」页（AI 管理组）：登记率/失败/已验证/待观察
  指标、决策卡（出处/置信度/有效期/预期 vs 实际对账，零裸 JSON）、
  回填/纠正/删除、商家记忆纠正/删除、审计留痕 tab、到期回填与
  存量回填按钮。API 全部 admin-only（operator 403 实测）。

## 测试（本线子集+相关回归，未跑全量）

- `tests/test_decision_records_m2.py` 13 条：登记出处、登记率 100%
  （含 auto 标注）、桥 accept 登记/decline 不登记/重放不双登记、
  登记失败隔离计数、销售回填已验证、证伪+零注入、数据未连接诚实
  空状态、sweep 到期+过期失效不删除、纠正/删除审计、存量回填
  置信度、管理 API CRUD+审计、operator 403、记忆纠正删除审计。
  - SQLite：与 test_agent_memory+test_cases 合跑 24 passed。
  - PG 15434 独立实例（自建临时 cluster，未占 15433 试用栈）：
    13 passed。
- 相关回归：test_p1_domains+test_review_deep 28 passed；
  test_agent_controls 审批子集 4 passed。
- 前端构建绿，grep dist/assets localhost:8000 为空。
- 真跑 credits：0（未跑真实模型任务；落账/回填均为确定性路径）。

## 回填报告

- 夹具口径报告：`backfill-report-fixture.json`（本地验收种子库：
  4 行存量，3 行已链 run，链接率 75%，1 行无线索保持未链）。
- 试用栈真实存量未在本线触碰：集成线部署后在管理后台点「存量
  链接回填」或 POST /api/admin/decisions/backfill-legacy 即产出
  真实报告（幂等，可重复跑）。

## 截图（本地验收种子数据，非真实经营数据）

- `docs/screenshots/v29-e3-m2/01-admin-decision-memory.png`
  （登记率 100%、已验证/待观察 auto/已证伪三态、预期 vs 实际对账）
- `docs/screenshots/v29-e3-m2/02-admin-merchant-memories.png`

## 已知缺口（诚实标注）

- M3 反哺注入未做（本批范围外）：injectable_experiences 接点已备，
  证伪/过期零注入有测试断言；prompt 注入本体待 M3。
- 到期 sweep 无定时触发挂载：接口/函数已备（管理页按钮可手动跑），
  定时任务挂载归集成线/自动化线，避免与 E3 线文件冲突。
- 预期指标靠草稿/动作结构化字段提取；草稿未给预期时回填无法判定
  验证/证伪（页面与记录均明示），不编造预期。
- 观察窗口/有效期为按场景默认（默认·待确认），商家可在后台纠正
  observe_until/valid_until。
- 登记率总口径含 M2 上线前存量批准（未登记），页面明示说明；
  新批准口径应为 100%。
- owner 键统一（§4.3 配套）未在本批做：沿用 run.owner_id 口径，
  与 M1 记忆 owner 一致；统一迁移另行排期。
