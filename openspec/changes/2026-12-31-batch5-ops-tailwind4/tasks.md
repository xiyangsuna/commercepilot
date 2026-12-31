# Tasks（定稿 · 2026-12-31）

> 迁移与收尾分开列、分开提交、分开验收。顺序建议：先运营收尾（v3 下做完并验收），后 Tailwind v4 迁移（独立提交点）；或反之，但两条线不许同提交混批。

## A. 定稿前复核（批 4 落地后、开工前）

- [x] 在批 4 合入后的主干重跑 proposal 全部 grep 计数（shadow/rounded/outline-none/dark:/animate-in/硬色文件数），更新审计表
- [x] 复核 lab/styles.css（--cw-*）与 @theme 变量关系、AssistantChat 拆分后的 animate-in 落点、admin Parts 的硬色现状
- [x] 补扫：blur/drop-shadow/backdrop-blur 命中、裸 ring 命中
- [x] 维护者裁定两项：①tailwindcss-animate 替代走自维护 @theme animate（草案推荐）还是 tw-animate-css；②ui/button 7 variant 与设计口径 4 种的差额处理
- [x] 确认迁移接法：@tailwindcss/postcss（草案推荐，vite 配置零改动）

## B. Tailwind v4 迁移（独立提交点）

- [x] 基线存档：逐页截图（清单见 D 节）存 preview 目录 + 记录 build 产物大小
- [x] 单独提交点运行 `npx @tailwindcss/upgrade`（Node 20+），人工审全部 diff，不许裸合
- [x] tokens 落 @theme：index.css 的 :root HSL 变量平移为 --color-*/--radius-*/--shadow-*/--font-sans/--animate-*；主色 #2563EB 等定版值逐项核对不变
- [x] 补 `@custom-variant dark`（保 class 策略，覆盖现 10 处 dark:）
- [x] 处理 @apply 4 处（index.css:48,58,97,124）：逐处验证 v4 行为，不成立的改原生 CSS
- [x] tailwindcss-animate 退场：14 处 animate-in/out 等类按裁定方案替换，Radix 浮层（select/sheet）动效逐个点测
- [x] 移除 autoprefixer 与 postcss 旧插件配置，换 @tailwindcss/postcss；删除/清空 tailwind.config.js（container 配置弃置，src 无使用）
- [x] 机检：grep `shadow-sm`/`rounded-sm` 残留只许出现在已登记的「有意用 v4 新尺度」处；`outline-none` 焦点处已改 outline-hidden；裸 border 边框色逐页目检无变黑
- [x] 门禁：`npm run build` tsc 零错误；test:login-errors、test:artifact-presenter 全过；oxlint 0 errors、warnings 不涨
- [x] 逐页截图与基线对照，差异逐条登记入交付报告（差异≠缺陷的逐条说明理由）

验收口径：build/双专项测试全绿 + D 节逐页点测全过 + 截图差异清单清零或逐条登记。失败回滚见 proposal「风险与回滚」（revert 独立提交 + 按旧 lock `npm ci`）。

## C. 运营收尾（与 B 分开提交）

- [x] O1 订单 / O3 库存 / O4 发货（InventoryCenter 双 tab）：按批 1 表格规范逐项对表（行高/表头/数值右对齐+tabular/状态 pill/三态）
- [x] O2 售后工单：套 ui/table 或卡片列规范 + 三态对表
- [x] O5 四页页头落平台直连两态状态位（呈现层；文案明示未直连=人工导入口径，不冒充直连）
- [x] O6 证据/成本账本：LoopCenter 改二级视图归位，旧 openAdmin 跳转保留重定向或明确下线口径
- [x] O7 TeamCenter 残余：LEGACY_TABS 8 项逐项给出归位/保留/下线清单，经确认后执行呈现层调整
- [x] O8 营销 MarketingCenter：规范对表（入口已在生产工坊，不再搬家）
- [x] O9 管理端 tokens 对表：admin 逐页状态色/表头/分割线/数字走 tokens；图表 hex 色板豁免清单成文
- [x] O10 全站一致性巡检：按钮种类按裁定口径、状态色只在状态语境、数字全 tabular-nums（.tnum 与 tabular-nums 并存收敛口径写明）
- [x] 同组顺带：CustomersCenter/ReviewsCenter/alerts 呈现对表
- [x] 门禁同 B（build + 双专项 + oxlint），且页面异常只许友好文案+空状态+重试（仓库既定口径）

## D. 逐页点测清单（B、C 共用，迁移/收尾各跑一轮）

运营端：工作台首页 / 审批中心 / 闭环中心（含证据·成本二级）/ 选品 / 上架物料 / 客服草稿 / 热点日报 / 经营复盘 / 活动策划 / 商品库 / 数据导入 / 订单 / 售后工单 / 库存台账 / 发货记录 / 客户档案 / 评价管理 / 经营告警 / 团队与知识 / 导出中心 / 操作日志 / 登录·注册页 / 问 Agent 抽屉 / Lab【待批 4 复核】
管理端（AdminApp）：总览 / AgentPlatform / AdminPages 各页 / AgentGovernance / 决策记忆（证据账本落点）/ 知识管理 / 策略 / 归因 / 韧性 / 工具健康 / 自更新 / 真实闭环管理
每页查：正常/加载/空三态、表格边框色与行高、状态 pill 颜色语义、数字 tabular、焦点环可见（Tab 键走一遍表单页）、浮层动效（select/sheet/dialog）、375px 窄屏不横溢。

## E. 定稿执行记录（2026-12-31）

### 截图差异登记（B 节验收）
- 基线对（b5-base-*，v3+收尾前）与迁移后（b5-v4-* / b5-v4b-*，存 ~/workspace/commercepilot-preview/）逐页对照：orders / loop-center / home / aftersale / inventory / team 及 v4b 16 页 + 管理端总览，布局、边框色、状态 pill、数字 tabular 无未登记差异。
- 计算样式实测：裸 border 元素边框色 rgb(230,233,239)（tokens 分割线色，升级工具兼容 base 层 + 本仓 border-border 兜底生效，未变黑）；裸 `shadow` 按钮阴影为 v3 默认值 rgba(0,0,0,0.1) 0 1px 3px / 0 1px 2px -1px（@utility shadow 显式兜底，因 v4 裸 shadow 走 --shadow-sm 槽而本仓该槽为自定义值）；shadow/rounded 尺度由升级工具把 v3 自定义值写入 @theme 对应槽位（--shadow-xs/sm/md、--radius-*），类名语义不变。
- 升级工具误改已修正：工具把 CVA variant 字面量 'outline' 误作 CSS 工具类改名为 'outline-solid'（45 处，含 OfficePack 的 run('outline') 动作键），已全部改回 'outline' 并复验 build 通过；此为工具已知误伤模式，后续批次注意。
- 动效：tailwindcss-animate 退场，13 处 animate-in/out 按原插件 CSS 变量语义自维护（@utility animate-in/out + fade/zoom/slide 修饰类 + cp-enter/cp-exit 关键帧）；实测 Select 浮层 animation-name=cp-enter、opacity 终态 1。裸 `fade-in` 类（agent 视图 5 处）在 v3 插件下本无定义（插件只有 fade-in-<数>），保持无定义、行为等价。
- ring-offset-* 5 文件：v4 仍生成（产物 CSS 实测含 ring-offset 规则），焦点环偏移行为保留。

### O9 图表 hex 豁免清单
- recharts 图表色板（OverviewCharts 等）与 .recharts-cartesian-axis-tick 的 #667085 等 SVG 填充色：recharts 需以属性/内联方式接收 hex/rgb，不走 Tailwind 类，豁免 tokens 收口，理由：图表库 API 约束；仅限图表内部，不扩散到布局/文字色。
- live-* 动效层 rgba 阴影（index.css 动态层）同理豁免（动效专用，非静态主题色）。

### O10 裁定登记
- ui/button 7 variant 与设计口径 4 种的差额：本批不删 variant（视觉等价优先），登记为待维护者裁定项。
- .tnum 与 tabular-nums 并存：.tnum 为批 1 语义类（手写组件/表格数值），tabular-nums 为工具类，两者效果同源（font-variant-numeric: tabular-nums），收敛口径=新增代码优先 tabular-nums、存量 .tnum 不强制改名。

### Safari 下限明示（spec 场景 4）
- 本批起前端基于 Tailwind v4，要求 Safari 16.4+ / Chrome 111+ / Firefox 128+；低版本浏览器不受支持（构建产物使用 @property 等现代 CSS）。交付报告明示；登录页未加版本检测提示（登记为后续项，不在本批扩范围）。
