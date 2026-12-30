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

- [ ] 客服草稿按设计稿 ④ 落统一模板
- [ ] 选品 / Listing / 热点 / 复盘逐个迁移，同页完成对应巨型文件拆分
- [ ] D 项随本批处理
- [ ] 3a+3b 运行时统一点测（8790 实例）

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
