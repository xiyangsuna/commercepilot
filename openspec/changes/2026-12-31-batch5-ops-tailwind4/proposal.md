# 2026-12-31-batch5-ops-tailwind4（定稿）

> **状态：定稿（2026-12-31，批 4 落地后复核）。** 复核基线：远端 main head `9a16c8a`（连接器 list_commits 读回一致）。定稿裁定：①tailwindcss-animate 按草案推荐②退场，动画自维护进 @theme，不引新依赖（协调层已裁定）；②接法保留 @tailwindcss/postcss，vite 配置零改动；③ui/button 7 variant 本批不删，登记为待维护者裁定项；④浏览器下限 Safari 16.4+/Chrome 111+/Firefox 128+ 在交付说明明示。复核修正：O2 售后与评价管理实际经 shared DataTable → ui/table + enterprise-table-wrap 已同源（草案只 grep 目标文件本身漏检），O2 改为对表验证；O7 的 LEGACY_TABS 呈现层已收敛为「兼容旧入口（已迁移）」+ 逐项 MigrationPanel，本批补归位清单注释。重跑计数（批 4 后主干，264 个 ts/tsx）：outline-none 47、shadow-sm 12、裸 shadow 7、shadow-xs 17、rounded-sm 3、裸 rounded 53、dark: 10 处/4 文件、animate-in/out 13 处/5 文件（AssistantChat 拆分后落 AssistantChatParts.tsx）、animate-accordion 0、ring-offset 5 文件、裸 border 约 420、blur 1、drop-shadow 0、裸 ring 0、bg-white 37。lab/styles.css 的 --cw-* 变量自成命名空间，与 @theme 的 --color-* 不重名，迁移不触碰。基线门禁实测：build 通过（删除批 4 遗留 2 文件后）、test:login-errors 3/3、test:artifact-presenter 4/4、oxlint 0 errors / 228 warnings（基线以 228 为准）。
> 审计基线：仓库 HEAD `9825822`（批 3b）；**工作树已含批 4 未提交改动**（42 文件，`codex-workbench/` 已删、`components/lab/` 已新增、AssistantChat/AnalysisStudio/admin 三件已拆 Parts）。凡结论落在批 4 改动文件上，一律标「待批 4 落地复核」。Tailwind 相关文件（`package.json`/`tailwind.config.js`/`postcss.config.js`/`src/index.css`/`vite.config.ts`）经 `git diff` 核对与 HEAD 无差异，本节结论不受批 4 影响。
> 依据：`refactor-analysis.md` §1.1 样式行 + §2 批 5 行；`design-proposal.html` 第 2/3 节与第 6 节批 4（设计稿口径）行；`ecom-agent-products-research.md` 可借鉴清单 #9、#14（标注批 5）；仓库 `AGENTS.md` openspec 口径。浏览器下限 Safari 16.4+/Chrome 111+/Firefox 128+ 已由用户批准，不再确认。

## Why

批 5 做两件互相独立的事：①运营/系统页面按批 1 表格规范与 tokens 收尾；②Tailwind 3.4→v4、tokens 平移 `@theme`。两者必须分开提交、分开验收（refactor-analysis 明示 v4 迁移「必须独立成批、独立验收，不许与功能批次混跑」）。

---

## 一、Tailwind 现状审计（逐项文件证据）

| 项 | 现状 | 证据（一行） |
|---|---|---|
| 版本 | tailwindcss `^3.4.19`（devDependency），lock 实锁 3.4.19；`tailwindcss-animate ^1.0.7`（dependency，实锁 1.0.7）；autoprefixer `^10.7.1`、postcss `^8.5.35` | `frontend/package.json` dependencies/devDependencies；`frontend/package-lock.json` node_modules/tailwindcss@3.4.19 |
| 配置文件 | JS 配置，`darkMode:['class']`，content 只含 `./index.html` + `./src/**/*.{ts,tsx}`（admin.html 未列，靠 src 扫描覆盖）；theme.extend 含 colors（全走 `hsl(var(--…))`）、borderRadius（`var(--radius)` 派生）、fontFamily.sans、keyframes/animation（accordion-down/up、fade-in）、boxShadow xs/sm/md 自定义值；插件以 `require('tailwindcss-animate')` 混入 ESM 配置 | `frontend/tailwind.config.js`（93 行）末行 `plugins: [require('tailwindcss-animate')]` |
| PostCSS | `tailwindcss:{}` + `autoprefixer:{}` 两插件，无其他 | `frontend/postcss.config.js`（全文 6 行） |
| CSS 入口 | `@tailwind base/components/utilities` 三指令在唯一全局入口；四个入口文件都 import 它（main/admin-main/office-shot/pm-shot-main）；另有 Lab 局部样式 `components/lab/styles.css`（自带 `--cw-*` 变量，不走 Tailwind）【待批 4 落地复核：lab/ 为批 4 新增】 | `frontend/src/index.css:1-3`；`src/main.tsx:4`、`src/admin-main.tsx:4`、`src/office-shot.tsx:3`、`src/pm-shot-main.tsx:4` import './index.css' |
| tokens 落法（批 1） | CSS 变量形态：`:root` 内 HSL 通道变量（--background/--primary 221 83% 53% 即 #2563EB/--success/--warning/--destructive/--border/--ring/--radius/--sidebar-* 等），注释明写「Tailwind v4 时平移 @theme」；无 `.dark` 变量块（设计稿定版浅色、明确不做深色） | `frontend/src/index.css:5-45` 及文件头注释 |
| @apply | 全仓仅 4 处，全在 index.css：`* @apply border-border`、`body @apply bg-background text-foreground antialiased`、`.page-shell @apply … animate-fade-in`、`.enterprise-table-wrap @apply … shadow-xs` | `frontend/src/index.css:48,58,97,124` |
| @layer | base + components 两层；components 含 .page-shell/.tnum/.enterprise-table-wrap/.truncate-2/.markdown-report 等手写类，其余为原生 CSS keyframes（live-* 动效层） | `frontend/src/index.css:5,95` 起，257 行 |
| 自定义插件 | 仅 tailwindcss-animate 一个；其类名实际用量：`animate-in/out/fade-*/zoom-*/slide-in-from-*` 共 14 处、5 文件（ui/select、ui/sheet、agent/AssistantChat【待批 4 复核】、agent/ConclusionView、agent/PlanView）；config 里的 accordion keyframes 全仓无 `animate-accordion-*` 使用（0 处） | grep `animate-in\|animate-out` = 5 文件；grep `animate-accordion` = 0 |
| 构建链 | Vite 8 + @vitejs/plugin-react，**无 Tailwind Vite 插件**，Tailwind 全靠 PostCSS；双入口 index/admin（rollupOptions.input），另有 `vite.pm.config.ts` 第二份配置（port 5187）同样无 Tailwind 插件 | `frontend/vite.config.ts` plugins 只有 react()；`frontend/vite.pm.config.ts` 同 |

### v3 专属 / v4 已变更语法清单（工作树实测计数，批 4 落地后须重跑）

| 类别 | v4 变化 | 本仓命中 |
|---|---|---|
| `shadow-sm`→`shadow-xs`、`shadow`→`shadow-sm` | 默认尺度下移一档，不改名则静默变大一档 | shadow-sm 12、裸 shadow 12（另 shadow-xs 17 为 config 自定义值、shadow-md 8/lg 6/xl 3/none 4） |
| `rounded-sm`→`rounded-xs`、`rounded`→`rounded-sm` | 同上 | rounded-sm 3、裸 rounded 56（rounded-lg 236/md 212/full 116/xl 24/2xl 4） |
| `outline-none`→`outline-hidden` | v4 的 outline-none 语义变为真无轮廓，焦点可见性风险 | **47 处**，集中 ui/ 基础组件（button/input/select/sheet/switch/textarea/checkbox/badge/tabs） |
| 裸 `ring`→`ring-3`、ring 默认色 | v4 裸 ring = 1px 且默认 currentColor（v3 为 3px 蓝） | 本仓以 ring-1（9）/ring-2（41）为主，裸 ring 未单独检出须复核；`ring-offset-*`/`ring-offset-background` 6 文件命中（ui/badge/select/sheet/switch/tabs），v4 改名 `ring-offset` 语义保留但须逐个验 |
| 裸 `border` 默认色 | v3 默认 gray-200 → v4 currentColor（变黑） | 裸 border 约 420 处；**本仓有缓解**：index.css `* @apply border-border` 全局兜底 + 多数处叠 border 颜色类；升级工具会加兼容 base 规则，仍须逐页验边框色 |
| 已删除的 `*-opacity-*`、`bg-gradient-to-*` | 删除/改名 bg-linear-* | **0 处**（bg-opacity/text-opacity/bg-gradient-to 均为 0）——本仓干净 |
| `flex-shrink-*/flex-grow-*` | 改名 shrink-*/grow-* | flex-shrink 0 处；已在用现代写法 shrink-0 |
| blur/drop-shadow/backdrop-blur 尺度 | 同 shadow 下移一档 | 未定位到成规模使用（grep 未见集中命中，定稿前补一轮全量扫描） |
| `dark:` 变体 | v4 默认改 prefers-color-scheme，class 策略须 `@custom-variant dark` | dark: 仅 10 处（agent/ 5 文件 + governance/Personalization 主题标签）；config 为 class 策略，迁移必须补 custom-variant，否则这 10 处行为漂移 |
| container 配置 | v4 移除 center/padding/screens 配置，须 `@utility container` | config 有 container 配置，但 src 内 **无 container 类使用**（0 处）——可直接弃置，低风险 |
| space-y/divide-y | 仍可用，但 v4 内部选择器机制变更，间距异常须抽查 | space-y 大量使用（运营页普遍），列入逐页回归抽查项，不做预先改名 |

## 二、v4 迁移影响面与方案

官方路径（Tailwind v4 upgrade guide，2026-12-31 经 search 核对）：`npx @tailwindcss/upgrade`（需 Node 20+）自动更新依赖、把 config 搬进 CSS、改名工具类、加旧边框色兼容规则；浏览器门槛 Safari 16.4+/Chrome 111+/Firefox 128+（已批准）。

**升级工具会动的文件（预估，定稿时以工具 diff 为准）**：`frontend/package.json` + `package-lock.json`（tailwindcss→^4、新增 @tailwindcss/postcss 或 @tailwindcss/vite、移除 autoprefixer）、`frontend/postcss.config.js`、`frontend/tailwind.config.js`（删除或清空）、`frontend/src/index.css`（@tailwind→`@import "tailwindcss"`、theme→@theme、@apply 语义复核）、全仓 .tsx 模板（shadow/rounded/outline 等改名）。

**接法取舍（结合本仓构建链）——推荐保留 PostCSS 接法**：
- 选 `@tailwindcss/postcss`：vite.config.ts 与 vite.pm.config.ts **零改动**，双入口与 Rolldown codeSplitting 分包不受扰动；改动面只在 postcss.config.js + index.css；v4 已内含 vendor prefix 处理，autoprefixer 可移除（须以构建产物抽查为准）。
- 不选 `@tailwindcss/vite`（本批）：性能更好，但要同时改两份 vite 配置、与 Rolldown 分包组叠加验证，且与现有 PostCSS 链并存/切换的回归面更大；留作批 5 之后的独立优化项，不在本批扩范围。

**迁移步骤序（独立提交点，与运营收尾不混批）**：
1. 迁移前基线：全站逐页截图存档（清单见 tasks.md）+ 本审计 grep 计数重跑留档。
2. 单独工作区/提交点跑 `npx @tailwindcss/upgrade`，人工审 diff（重点：index.css 的 @theme 转换、@apply 4 处、兼容边框规则）。
3. 手工补项：tokens 正式落 `@theme`（--color-*/--radius-*/--shadow-*/--font-sans/--animate-fade-in + accordion keyframes 取舍）、`@custom-variant dark`、tailwindcss-animate 替代（见下）、`.page-shell/.enterprise-table-wrap` 等 @layer components 类复核。
4. tailwindcss-animate 替代裁定：14 处 animate-in/out 类名——候选 ①社区 v4 兼容版 tw-animate-css；②用 @theme --animate-* + keyframes 自维护这组入场类。**草案推荐 ②**（用量只有 14 处、自维护可控、不引新维护风险依赖）；定稿前须维护者确认。
5. 门禁：`npm run build`（tsc 零错误）+ test:login-errors + test:artifact-presenter + oxlint；逐页截图与基线对照、差异逐条登记（spec.md 场景）。

**风险与回滚**：
- 回滚点 = 迁移前最后一个 3.4.19 提交（批 5 内 v4 为独立提交）。失败退回：`git revert` 该提交（或整批未推送时弃置该提交）→ 按回滚后的 package-lock `npm ci` 恢复 3.4.19 + tailwindcss-animate 1.0.7 + autoprefixer → build 复验。无后端/数据/接口牵连，回滚纯前端。
- 主要风险：①静默视觉漂移（shadow/rounded 未改名不报错只变大、裸 border 变黑、outline-none 焦点消失）——靠逐页截图对照兜底，不靠 build；②@apply 在 v4 中对自定义 theme 工具类的引用行为变化——4 处须逐个验，必要时改原生 CSS 或 `@reference`；③Lab 局部 styles.css 的 `--cw-*` 与 @theme 变量重名/层叠【待批 4 复核】；④Safari 16.4 以下设备直接不可用（已批准，仍须在交付说明明示）。

## 三、运营系统页面收尾清单

口径：refactor-analysis 批 5 行（日常运营四页套表格规范 + 台账页「平台直连状态位」两态；证据/成本账本归位闭环中心二级；TeamCenter 残余、营销入口归位系统组；管理端全面套 tokens）+ design-proposal 第 2 节归位表、第 3 节 tokens、第 6 节一致性巡检口径。分「呈现收尾」（本批做）与「功能缺口」（只登记）。

### 呈现收尾（本批范围）

| # | 页面/模块 | 现状（文件证据） | 缺什么 | 设计稿对应 |
|---|---|---|---|---|
| O1 | 订单 OrdersCenter | 已用 ui/table（1162 行，Table import 在 :23），四页中完成度最高 | 与批 1 表格规范逐项对表（行高 36px/表头 12px 灰字/数值右对齐+tabular/状态 pill）未做过；状态色硬编码抽查 | 稿第 3 节表格规范；refactor 批 5 行 |
| O2 | 售后工单 AftersaleCenter | 445 行，**未用 ui/table、无 enterprise-table-wrap**（grep 0） | 整页套表格规范（或卡片列规范）+ 三态（正常/加载/空）对表 | 同上 |
| O3 | 库存台账 InventoryCenter | 已用 ui/table + tabular-nums（890 行，:21 import，:371-374 数值列） | 规范逐项对表；负库存等状态色收敛到 tokens（现见 text-red-600 直写） | 同上 |
| O4 | 发货记录（无独立文件） | 路由 shipments = `InventoryCenter initialTab="shipments"`（App.tsx:430-432） | 与库存同页双 tab 的规范一致性 + 深链/切换点测；不是缺页 | 同上 |
| O5 | 台账页平台直连状态位（两态） | **未定位到**四页内统一的「直连/未直连」两态状态位组件；近似物：SourcesPanel 的 health 映射（needs_key/not_configured 等多态，SourcesPanel.tsx:25,67）、ConnectorStatusCard 配置计数 | 按市面对比输入 5 / research #14 口径，在四页页头落两态状态位（呈现层；直连本身属功能缺口 F1） | design 第 2 节归位表 + research #14 |
| O6 | 证据/成本账本归位 | 现为 LoopCenter 页头两按钮跳管理端：证据→openAdmin('decision-memory')、成本→openAdmin('overview')（LoopCenter.tsx:104-105），**不是闭环中心二级页** | 改为闭环中心二级视图（或明确二级页签），运营端内闭环，不再跨端跳管理后台 | refactor 批 5 行；design 第 2 节「证据与复盘挂闭环中心二级」 |
| O7 | TeamCenter 残余 | 1767 行；导航已在系统组（navigation.ts「团队与知识」）；内含 PRIMARY_TABS（knowledge/office）+ LEGACY_TABS 8 项（overview/tasks/approvals/pipelines/graph/replay/analysis/runs，TeamCenter.tsx:66-79） | 残余 legacy tab 的归位/收敛清单未定；巨型文件本身不在批 5 拆分范围（批 4 已拆清单不含它）【与批 4 无交集，可先定稿】 | refactor 批 5 行「TeamCenter 残余归位系统组」 |
| O8 | 营销入口 | 已在生产工坊组（navigation.ts:148「活动策划」），MarketingCenter 848 行已部分用 ui/table | 设计稿「营销并入生产工坊」已由批 1 落地，**批 5 残余只是规范对表**，不是再搬家；逐项对表 + 硬色收敛 | design 第 2 节归位表 |
| O9 | 管理端套 tokens | admin/ 14 文件 + AdminApp；硬编码色值大量存在：全仓 50 文件含 palette 色类（bg-amber-50 32、text-amber-700 21、bg-blue-50 18 等），hex 直写多处（#175cd3/#667085/#eaecf0 等，含图表色）；ui/table 的 TableHead 亦直写 bg-slate-50/text-slate-600（ui/table.tsx）【admin Parts 文件待批 4 复核】 | 管理端逐页 tokens 对表：状态色只进状态语境、表头/分割线/数字走 tokens；图表色板单列豁免清单（recharts 需 hex 时登记理由） | refactor 批 5 行「管理端全面套 tokens」；design 第 3 节 |
| O10 | 全站一致性巡检 | ui/button 有 7 个 variant（default/destructive/outline/secondary/ghost/link/success，ui/button.tsx:10-18），设计口径为 4 种；bg-white 直写 36 处；.tnum 类与 tabular-nums 类并存 | 巡检三项：按钮种类 ≤4 的口径裁定（7 variant 与稿面 4 种的差额须维护者裁定，不在本草案擅自删 variant）、状态色语境、数字全 tabular-nums | refactor 批 5 验收门；design 第 3 节组件规范 |

同组顺带巡检（不扩范围）：客户档案 CustomersCenter（562 行，已用 ui/table）、评价管理 ReviewsCenter（350 行，未用 ui/table，grep 0）、经营告警 alerts——同属日常运营组，巡检时一并对表，改动限呈现层。

### 功能缺口（只登记，不在本批扩范围）

| # | 缺口 | 证据/出处 |
|---|---|---|
| F1 | 平台数据直连未落地（连接器停 needs_key，台账靠人工导入）——O5 状态位的「真直连」态依赖它 | refactor §4-3；research「它们有、咱们缺」平台直连条 |
| F2 | automation 定时任务的「自然语言建工作流 + guardrails + 每步 audit trail」升级口径 | research 可借鉴 #9（原文标注「批 5 运营系统收尾可对齐」——本草案只登记为对齐参考，是否纳入须定稿时维护者确认，不默认进范围） |
| F3 | 客服跟单自动发送通道、流程内审批暂停（interrupt 式） | research 缺口清单；属客服链/产品线，非批 5 |

## 四、未定位到 / 待复核汇总

- 未定位到：四页统一的平台直连两态状态位组件（O5）；blur/drop-shadow 成规模使用点（定稿前补扫）；裸 `ring`（无数字后缀）的独立命中数（定稿前补扫）。
- 待批 4 落地复核：lab/styles.css 与 @theme 的关系、AssistantChat 内 animate-in 用量、admin Parts 文件的 tokens 现状、全仓文件数与上述全部 grep 计数（批 4 工作树为 260 个 ts/tsx，定稿以批 4 合入后主干重跑为准）。
