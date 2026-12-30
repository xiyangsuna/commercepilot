# Tasks

## 批 3a · 接口层 + 类型层收编（纯结构搬移）

- [x] api 分片收编：api-ra~re 改为 api/ 领域模块，api.ts 门面再导出，src 根无 api-r*.ts
- [x] 六处内嵌 *Api.ts 收编进 api/ 领域模块并删除原文件；taskcenter/api.ts 同口径处理
- [x] 组件直连 fetch 归零：components/+shells/ 裸 fetch( 计数 34 → 0（排除口径见 spec.md 场景 3）
- [x] types.ts 拆分为 types/ 领域模块 + 桶文件，64 个 import 方零改动
- [x] 验证：npm run build（tsc 零错误）、test:login-errors 3/3、test:artifact-presenter 4/4、oxlint 0 errors / warnings ≤ 227
- [x] grep 证据留档：src 根 api-r*.ts = 0；components 下 *Api.ts = 0；components+shells 裸 fetch( = 0
- [x] 例外 import 改动逐个列明（分片直连 11 文件、内嵌 Api 调用方、ExportRecord 改名 2 文件）

## 批 3b · 工坊模板 + D 项（另行派发）

- [x] 客服草稿按设计稿 ④ 落统一模板（WorkshopShell 统一模板：页头契约条 + 五段链路条 + 节点表对账区，五页共用）
- [x] 选品 / Listing / 热点 / 复盘逐个迁移，同页完成对应巨型文件拆分（SelectionLab 1,454→1,182 行：纯函数/常量/类型抽 selectionLabModel.ts、子组件抽 SelectionLabParts.tsx；ListingMaterials 976→776 行：质检子组件与类型抽 ListingMaterialsParts.tsx、纯数据常量抽 listingMaterialsModel.ts；SupportDesk 756 / HotspotBrand 268 / BusinessReview 559 行非巨型文件，只套模板不拆分）
- [x] D 项随本批处理（D1 五链节点表成文并与工坊页一一对应：frontend/src/components/workshop/chains.ts 即节点表呈现口径；D10 触发源登记 enforcement：agent_dto.TRIGGER_SOURCES 五值登记表 + POST /api/agent/tasks 与 /api/agent/threads 入口未登记/表外 400 拦截 + trigger_source 落 config_snapshot 并经 Run 快照回读，前端 createAgentTask 默认 page 登记、createAskTask 登记 ask_agent、threads 通道登记 page；D12 热点链交接：热点页点选热点经 App.goSelectionFromHotspot 以 trigger_source=loop_internal 交接建选品 Run 后再进选品页，日报页内不直生选品草稿；D13 客服链 interrupt 演进位：backend/app/agents/support_interrupt.py 契约模块 + services/support.generate_draft 每份草稿随带 approval_contract——双形态并存、暂停态复用 waiting_approval、恢复凭 run_id+approvals、auto_send 写死 False（U4 未定，不开放自动发送））
- [x] 3a+3b 运行时统一点测（8790 实例）

## 批 3b 验证实测（2026-12-30）

- 前端：npm run build 通过（tsc 零错误）；test:login-errors 3/3；test:artifact-presenter 4/4；oxlint 0 errors / 227 warnings（= 基线；拆分初期 Parts 文件混放组件与常量曾涨至 248，按纯数据/纯函数拆 .ts 模块、.tsx 只留组件后回到基线）。
- 后端（CP_ENV_FILE=/tmp/empty.env）：新增 tests/test_batch3b_workshop_kernel.py 6/6（D10 登记表/入口拦截/落盘回读 + D13 契约形状/草稿随带契约）；受 D10 契约影响的既有测试文件（test_agent_runs_core / test_agent_codex_workbench / test_agent_full_flow_integrity / test_agent_smoothness / test_evidence_gate_downgrade / test_agent_acceptance）建 Run 调用补 trigger_source 登记后全过（合计 113+15 passed）；test_support*.py 40/40。
- 附带修复（3a 遗留）：test_evidence_gate_downgrade 的事件契约前端注册表断言仍直读 types.ts 桶文件，3a 拆分后注册表实体已在 types/ 领域模块——改为合并桶文件与 types/*.ts 文本查证，断言口径不变，该测试转绿。
- 运行时点测（8790 实例重启后，Playwright 真点 17 项全过，截图存 ~/workspace/commercepilot-preview/b3b-*.png）：五工坊页统一模板（生产工坊页头 + 五段链路条 + 节点表）逐页可见且数据真实加载、无白屏无 pageerror；3a 回归抽验——导航四段、工作台首页、审批中心、闭环中心、「问 Agent」抽屉打开均正常。
- LLM 真跑（不以规则模式交差）：实例 llm/status 实测 enabled=true / provider=qoder / model=Auto（重启时须带 QODER_CLI_PATH 指向本机 qodercli，否则 find_qoder_cli 落空、qoder 条目不成立——此为环境口径非代码问题）；客服草稿 generate_draft 实测 draft_source=qoder（真实模型生成、护栏未触发）；问 Agent 通道（/api/codex/runs，engine=model_loop，trigger_source=ask_agent）建 Run 后约 100 秒 completed，结论 verdict=verified。
- D10/D12 HTTP 实测：POST /api/agent/tasks 缺 trigger_source → 400 trigger_source_required；带 trigger_source=loop_internal 建 Run 成功（202），Run 快照回读 trigger_source=loop_internal；ask_agent 登记同法回读一致。注：以默认 codex 引擎建的 Run 在本机因 cp-codex-spike 的 codex 二进制缺失以 execution_error 终结——既有环境缺口、与本批无关，model_loop 路径不受影响。
- 收官：3b 独立提交点直推 main（见同步记录），推后读回远端 head 与关键文件验证；展示页由 pages.yml 随 main 推送（frontend/** 变更）自动部署，线上读回另行记录于交付报告。

## 收官

- [ ] 3a 独立提交点直推 main，推后读回远端 head 与关键文件验证
- [ ] 未验项如实记录（运行时点测留 3b）

## 3a 验证实测（2026-12-30）

- npm run build 通过（tsc 零错误）；test:login-errors 3/3；test:artifact-presenter 4/4；oxlint 0 errors / 227 warnings（= 基线）。
- grep 证据：src 根 api-r*.ts = 0；components 下 *Api.ts = 0；components+shells 裸 fetch( = 34 → 0（排除口径：api.ts 与 api/ 实现层、live/、auth.ts 会话层）。
- 符号完整性：types 原 152 导出在 types/ 模块中全数保留（另新增 shared helper 导出 8 个）；api 体系原 334 导出全数保留（新增门面函数与 CommerceExportRecord 等 71 个）。
- 例外 import 改动：分片直连 11 文件改走门面；内嵌 Api 调用方 46 文件改走门面；ExportRecord 改名 2 文件（CustomersCenter、InventoryCenter）；downloadCsv 同名冲突——api-ra 侧改名 downloadExportCsv（orders/products 内部调用），治理侧 downloadCsv 不变。
- 附带架构裁定落地：createAskTask 引擎 codex → model_loop（frontend/src/api.ts:1488，用户 2026-12-30 紧急插入指示）。
- 未验：运行时点测留 3b 统一做（8790 实例本批未动）。
