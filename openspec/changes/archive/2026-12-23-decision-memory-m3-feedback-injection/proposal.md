# Change: M3 决策反哺注入 — 已验证经验注入 + 经验验证/失效 + owner 键统一

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §4：
决策记忆闭环「记住决策→跟踪结果→验证经验→反哺下一次」。M1 已通
召回注入/沉淀，M2 已交付 decision_records 落账+结果回填接口+后台
决策记忆页+sweep 定时（默认 6h），但反哺注入本体未做：已验证经验
不进任务上下文，闭环差最后一公里。§4.6 验收门：注入经验 100% 带
出处+置信度、证伪经验零注入；§4.7 M3 关卡：一条真实决策走完
登记→回填→验证→再注入全闭环截图。另有上批遗留 owner 键三口径
（users.id 整数/username 文本/"operator" 缺省）未统一，记忆/决策
按文本 owner 存取有串户与漏召回风险（§4.3/§4.8：迁移脚本+双读
校验+回滚快照）。

## What Changes

- agent-memory（增量）M3 反哺注入：任务开始（Codex memory_adapter
  与旧路径 attach_recall_to_run）召回相关 decision_records 组装
  「历史决策参考（非证据）」段注入上下文，每条带实际结果、状态、
  置信度、有效期与出处（run/artifact/approval/决策时间），明示
  非证据、不进证据硬门；相关性按场景匹配+关键词重叠+置信度+
  新近度排序，注入条数上限（默认 5、硬上限 8）。注入事件并入
  memory.recalled 载荷并落 decision_injections 注入记录 +
  decision_audit injected 审计，出处可追溯。
- 防污染五重防线落注入侧（§4.6/§4.8）：仅 status=已验证且未过期、
  未删除、未被 superseded 的经验可注入；已证伪/已过期/待观察
  零注入（测试断言）；auto 审批产生的经验降权并标注「auto 批准」
  （auto 不沉淀偏好沿用 M1）；经人工纠正的经验降权并标注；注入
  失败隔离降级不阻断任务并诚实标注。
- 经验验证/失效补齐：结果回填判定后自动生成经验教训（预期 vs
  实际+判定依据，人工教训不覆盖）；sweep 复用 M2 automation
  decision_sweep 定时（默认 6h），回填后状态流转已验证/已证伪/
  已过期；无真实店铺数据时回填标注「数据未连接」诚实空状态，
  不编造结果；sweep 结果补当前可注入经验数。
- owner 键统一（记忆/决策域）：新增 owner_keys 解析层，canonical
  口径为 users.id（文本形式）；username 文本映射到 users.id，
  "operator"/空映射到默认商家（role=owner 优先，其次超管/admin/
  最小 id），无用户表/无对应用户时诚实保留原值不猜测合并（防
  串户）。记忆/决策读写全部经 canonical 化，读侧双读 variants
  （canonical+username+"operator"）兼容迁移前存量。迁移函数
  migrate_owner_keys（dry-run/执行/按 batch 回滚）：文本 owner
  改写 merchant_memories/memory_audit/decision_records/
  decision_audit，merchant_cost_configs/playbooks/cases 补
  owner_id 列（存量归默认商家），改写前逐行快照备份表，回滚按
  batch 恢复原值；迁移报告含双读校验（迁移前后每 canonical
  计数一致）与未映射清单。CLI 脚本 + 管理端接口双入口。
- 管理后台记忆页补注入记录/状态视图：新增「注入记录」页签
  （注入时间/run/决策条数/目标摘录/被注入决策出处）、状态分布
  概览与 owner 迁移面板（dry-run 预览/执行/报告友好呈现，零裸
  JSON）；页面默认白色背景（全局 --background 近白、card 纯白，
  新组件 bg-white 白底默认，深色仅工作台可选主题且默认浅色）。

## Impact

- 后端：新增 `backend/app/owner_keys.py`、
  `scripts/migrate_owner_keys_m3.py`；改 `decision_records.py`
  （注入召回/注入记录/教训生成/owner canonical+双读）、
  `agent_memory.py`（owner canonical+双读、旧路径决策注入）、
  `codex_kernel/memory_adapter.py`（决策段注入+事件）、
  `agent_memory_router.py`（owner canonical、注入记录/owner 迁移
  管理接口）、`services/merchant_config.py`（具名列 upsert 兼容
  owner_id 新列）。共享文件最小增量：无路由注册表改动（同
  router 内新增端点）、automation sweep 不改（复用 M2 挂载）。
- 前端：`components/admin/DecisionMemoryAdmin.tsx` 增页签/面板；
  生产构建 grep dist/assets localhost:8000 为空；截图
  docs/screenshots/v30-e4-m3/m3-*.png（白底默认态）。
- 不动：observability 归因模块、eval 门禁、trial.env、Mem0（M4）、
  README 数字文档。不推送（集成线统一）。
- 验收：注入防污染（证伪/过期零注入、auto/纠正降权标注、条数
  上限、出处完整）、owner 迁移（映射/双读/回滚/防串户/幂等）、
  回填验证流转测试；本线子集+相关回归（SQLite + PG 15434 独立
  库，不占试用 15433）；全闭环实证证据落
  backend/evidence/decision-memory-m3/（真实代码路径；试用栈
  真实审批闭环卡点诚实标注）。
