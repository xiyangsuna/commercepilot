# 2026-12-30-batch3-workshop-api-types

## Why

前端盘点与重构分析（refactor-analysis §1.1「接口层」「类型层」两行、§2 批 3 行）
共同指向同一结论：请求与类型体系本身成立（api.ts 门面 + types.ts 单一体系是
AGENTS.md 红线），问题在组织方式——

- 接口层碎片化：api.ts 之外另有 api-ra~re 五个按批次切分的分片（其中 11 个组件
  绕过门面直接 import 分片）、6 个功能内嵌 *Api.ts 散落在 components/ 各子目录
  （另有 components/taskcenter/api.ts 同类封装 1 个），以及 24 个组件文件直接
  fetch( 绕层（components/+shells/ 共 34 处 fetch(，含上述内嵌模块内 7 处）。
- 类型层单文件过大：types.ts 1,512 行 / 152 个导出 / 64 个 import 方，任何领域
  改动都要碰同一个巨型文件，与批 3 工坊五页迁移、后续巨型文件拆分互相牵制。

批 3 的目标是先把接口层与类型层收编为「门面 + 背后领域模块」的单一结构，为
生产工坊套统一模板（批 3b）清障。本提案覆盖整个批 3，3a/3b 切分见下。

## What Changes

### 批 3 全范围

1. **接口层收编**：api-ra~re 五分片、6 个内嵌 *Api.ts（及同类的
   components/taskcenter/api.ts）全部改为 api.ts 背后的领域模块
   （frontend/src/api/ 目录，按领域命名）；api.ts 保持唯一公开入口并再导出
   全部符号；组件直连 fetch 归零（口径见 spec.md）。
2. **类型层拆分**：types.ts 按领域拆为 frontend/src/types/ 下领域模块，
   types.ts 改为桶文件再导出全部符号。
3. **生产工坊套模板（批 3b）**：客服草稿先按设计稿 ④ 落统一模板，选品 /
   Listing / 热点 / 复盘逐个迁移，同页完成对应巨型文件拆分；D 项随 3b 处理。

### 3a / 3b 切分

- **批 3a（本提案先行实施部分）**：纯结构搬移——上列第 1、2 项。不改任何页面
  行为与文案，不改后端，不动运行时实例；验收以构建 + 既有专项测试 + lint
  基线 + grep 结构证据为准，运行时点测留到 3b 统一做。
- **批 3b（随后另行派发）**：上列第 3 项——工坊五页套模板、对应巨型文件拆分、
  D 项、以及 3a+3b 的运行时统一点测。

### import 方口径

- 分片与 types 的 import 方**零改动**为原则：门面/桶文件再导出全部符号后，
  原 import 路径与符号名不变即可编译。
- 例外（逐个在 tasks.md 与交付报告中列明）：原先直接 import 分片路径
  （../api-ra 等）的 11 个文件改为从门面 ../api 导入（符号名不变，仅路径
  收敛到门面）；6 个内嵌 *Api.ts 与 taskcenter/api.ts 的调用方改为从门面
  导入（符号名不变）；api-rb 与 api-ra 各有一个同名但形状不同的
  `ExportRecord` 接口，桶文件无法同名再导出两个不同形状，rb 侧改名为
  `CommerceExportRecord`，其 2 个调用方（CustomersCenter、InventoryCenter）
  同步改名。

## 不做什么

- 不动后端；不改任何页面行为、文案与视觉；不引新依赖；不碰实时通道
  （live/ 收编是批 4）；不拆巨型组件文件（随 3b 同页进行）。
