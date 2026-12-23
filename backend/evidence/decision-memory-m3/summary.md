# M3 决策反哺注入实施证据（2026-12-23）

范围（设计文档 §4 M3 + 上批遗留 owner 键统一）：已验证经验反哺
注入 + 经验验证/失效补齐 + owner 三口径统一 + 管理后台注入记录/
状态/owner 迁移视图。OpenSpec
`openspec/changes/decision-memory-m3-feedback-injection/`
（validate --strict 通过，tasks 全勾）。

## 落地内容

- 反哺注入：`decision_records.recall_experiences_for_injection`
  仅召回 status=已验证、未过期、未删除、未被 superseded 的经验
  （证伪/过期/待观察零注入），场景匹配+关键词重叠+归因置信度+
  新近度排序，默认 5 条、硬上限 8 条；auto 审批经验降权 0.35
  并标注「auto 批准（降权）」、经人工纠正降权 0.2 并标注；
  场景与关键词皆不相关时诚实无注入。注入段
  `format_experience_segment` 明示「历史决策参考（非证据）」，
  每条带实际结果/状态/置信度/有效期/出处（decision/run/
  approval/日期）。接线两路：Codex `memory_adapter.build_run_prompt`
  与旧路径 `agent_memory.attach_recall_to_run`（plan.scope 增
  decision_citations/decision_segment）；注入落
  `decision_injections` 记录 + decision_audit `injected` 审计，
  memory.recalled 事件载荷增 decision_citations/decision_count；
  注入失败隔离降级不阻断任务。auto 不沉淀偏好沿用 M1。
- 经验验证/失效：回填判定后自动生成经验教训（预期 vs 实际+
  判定依据，人工教训不覆盖）；sweep 复用 M2 automation
  `decision_sweep` 定时（默认 6h，未改 automation），结果补
  `injectable_now`；无真实店铺数据回填标注数据未连接保持
  待观察，不编造。
- owner 键统一：新增 `backend/app/owner_keys.py`，canonical=
  users.id 文本；username 映射、"operator"/空归默认商家
  （owner 角色优先）、未知文本保留原值防串户并列未映射。
  记忆/决策读写 canonical 化、读侧双读 variants
  （canonical+username+"operator"）兼容存量。迁移
  `migrate_owner_keys` dry-run/执行/按 batch 回滚：文本 owner
  改写 merchant_memories/memory_audit/decision_records/
  decision_audit，merchant_cost_configs/playbooks/cases 补
  owner_id 列且存量归默认商家，逐行快照
  owner_key_migration_backup，双读计数校验，幂等。
  入口：管理 API（POST /api/admin/decisions/owner-migration、
  /rollback、GET /batches）+ CLI
  `scripts/migrate_owner_keys_m3.py`（含回滚说明）。
  merchant_config upsert 改具名列插入兼容 owner_id 新列，
  新建配置归默认商家、更新保留原归属。
- 管理后台「决策与记忆」页：决策状态分布条、注入记录页签
  （run/目标/被注入决策出处/置信度/有效期/降权标注）、owner
  键统一页签（预览/执行/报告，零裸 JSON）。默认白色背景：
  全局 --background 210 40% 98%（实测 body rgb(248,250,252)）、
  card 纯白，新组件 bg-white；深色仅 Codex 工作台可选主题且
  默认浅色（localStorage 无值回退 light）。

## 全闭环实证（本地隔离栈真实代码路径，credits=0）

`run_loop.py` + `loop-evidence.json`：真实审批路径
approve_and_execute 登记（run_07a78e74bfe1 /
approval_a4bbe78518794006 → dec_7ac8caf0698d4742，owner 已
canonical 为 users.id=1，预期销量 100/毛利率 0.3）→ 回填先
数据未连接诚实空状态（no_data，保持待观察）→ 人工录入实际
（销量 126、毛利率 0.34）判定已验证、置信度 0.85、自动教训
→ 新 run run_m3_loop_next 的 build_run_prompt 注入 1 条历史
决策参考（prompt 摘录在证据 JSON）+ 注入记录落账 → owner
迁移 dry-run/执行（batch ownermig_7992ae58b52c，改写 3 行：
记忆文本 owner 1 + playbooks/cases 补列回填 2，双读校验
pass）/回滚恢复 3 行/回滚后双读可达/再迁移收尾 → sweep
injectable_now=1。

诚实口径：本地隔离 SQLite 栈 + 确定性路径，未跑真实模型任务
（credits=0），种子为验收场景数据、实际结果为人工录入。
试用栈真实审批闭环未做：试用栈当前为 M3 前代码且
decision_records 存量 0，本线不重启试用栈、不持有商家登录
凭据；集成线部署 M3 后以商家账号走一条真实审批→（窗口到期
或人工回填）→验证→新任务注入即可补证，管理页注入记录页签
即验收面。

## 测试

- `tests/test_decision_memory_m3.py` 9 条：仅已验证未过期注入
  +出处完整、auto/纠正降权标注、条数上限+无关零注入、注入
  记录+管理 API、回填教训生成+数据未连接不编造、owner 映射
  不猜测合并、迁移双读/回滚/幂等/防串户、迁移 API 权限、
  全闭环登记→回填→验证→再注入。
  - SQLite：9 passed。
  - PG 15434 独立库 cp_m3_test（未占试用 15433）：与 M2 合跑
    22 passed；跑后该 15434 实例已由其属主关停，独立库随之
    不可达（未做 drop 确认）。
- 相关回归 SQLite：test_decision_records_m2 + test_agent_memory
  + test_merchant_config + codex_kernel/test_memory_adapter
  42 passed / 1 skipped。
- 前端构建绿（tsc+vite），grep dist/assets localhost:8000 为空。
- 真跑 credits：0。

## 截图（本地验收种子数据，白底默认态）

- `docs/screenshots/v30-e4-m3/m3-01-decision-memory.png`
  （登记率 100%、状态分布、已验证决策卡）
- `docs/screenshots/v30-e4-m3/m3-02-injections.png`
  （注入记录：run/目标/已验证经验出处/置信度/有效期）
- `docs/screenshots/v30-e4-m3/m3-03-owner-migration.png`
  （owner 键统一面板+迁移预览报告）

## 已知缺口（诚实标注）

- 试用栈真实闭环待集成线部署后补证（见上）；真实店铺数据未
  连接时回填只能人工录入或保持待观察，自动对账待店铺数据接入。
- runs/agent_threads 的 owner_id 仍为 username 口径（共享面，
  本批未动 agent_runs_router）：记忆/决策域经 owner_keys 解析
  桥接 canonical，runs 本体统一待集成线评估影响面后另行迁移。
- 相关性排序为确定性关键词+场景口径，未用向量召回决策经验
  （Mem0/语义层为 M4）；注入收益量化（同题有/无记忆对照）
  待评测线记忆 suite。
- 未知文本 owner（无对应用户行）迁移保留原值列未映射，需人工
  核对归属后处理，系统不猜测合并。
