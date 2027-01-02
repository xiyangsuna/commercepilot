# v3 设计落地任务（按 dev-plan-v3.md 分批；每批独立过门、独立推送、独立可回滚）

> 通用门禁（每批相同）：`npm run build`（tsc -b + vite build）零错误、oxlint 0 errors、前端两组 node 测试（tests/login-errors.test.mjs、tests/artifact-presenter.test.mjs）通过、本地 8790 逐页点测通过、与 baseline/ 原型截图并排对照、动效证据备齐，才走连接器推送；推后读回远端 head 并把该批 head 记入文末执行记录。

## 批 0 · 前置对齐与提案

- [x] 0.1 本地克隆逐项盘点：相对 HEAD(1c8d494) 共 133 项（132 个已修改跟踪文件 + 1 个未跟踪目录），0 暂存。
- [x] 0.2 逐项甄别结论：132 个已修改文件与未跟踪的 banxian 提案目录（3 文件）经逐字核验与远端 730c016 完全一致（换肤 5 笔提交已推送内容的本地副本，无仅存本地的在途工作，分类 b 可安全以远端为准）；`backend/eval/candidates.jsonl` 为分类 c 特殊项（见 0.3）。
- [x] 0.3 `backend/eval/candidates.jsonl` 只记录不碰：本地 56 行 vs 远端 54 行，多出 2 行为 2026-12-31 本地评测运行追加的 analysis_failure 候选（cand-analysis-ana-91a2e6fe35、cand-analysis-ana-a5d8c13e7b）；对齐全程未修改、未暂存、未提交，对齐前后 sha256 不变（5e6b6043…）；只读副本已保全至 `~/workspace/commercepilot-design/batch0-preserved/`（含 MANIFEST.md 与 132 文件清单）。
- [x] 0.4 对齐到远端 main 730c016：除 candidates.jsonl 外全量以 origin/main 为准更新索引与工作区，HEAD 移至 730c016；实证 `git status` 仅剩 ` M backend/eval/candidates.jsonl`（未暂存保留项）。
- [x] 0.5 立本提案（proposal.md / spec.md / tasks.md）。
- [x] 0.6 原型基线归档：prototype-v3 六页截图 12 张复制进本目录 `baseline/`。
- [x] 0.7 基线构建跑通一遍：`frontend` 执行 `npm run build`（node v24.22.1 / npm 10.9.4，node_modules 已在位）于 730c016 干净基线构建成功（✓ built in 3.93s，tsc + vite 全过）；dist/ 为 gitignore 产物，不入工作区状态。

## 批 1 · 地基：tokens + 双壳 + 共享组件（与批 2 连推，窗口压到同一天）

- [x] 1.1 `frontend/src/index.css`：tokens 全量换值（纸/墨/发丝线/朱红映射现有语义变量，新增 --ink-3、--seal-deep、--font-doc）；删 bx-* 6 个 @utility、gradient-primary/gradient-text、`.page-shell > *` 错峰入场规则与 bx-fade-up；删品牌紫变量（引用随各批清零后确认无悬空）；加 pagein/swapin/stampin 关键帧与 --ease-out；--text-kicker 档位删除。
- [x] 1.2 `frontend/src/shells/AppShell.tsx` + `shells/navigation.ts`：侧栏纸面化（纸面同色 + 发丝线右界，当前项白抬面）、角标改纯文字计数、引擎状态分行排布、账号块落全局侧栏页脚。
- [x] 1.3 `frontend/src/App.tsx` 侧栏页脚引擎/账号区与 `frontend/src/AdminApp.tsx` 管理端壳（标牌、治理/系统两组导航、返回运营端入口）对齐 v3。
- [x] 1.4 新建 `frontend/src/components/v3/` 九个共享组件：SentenceHeader、DecisionItem、DocDraft、SealStamp、FactRail、FilterTabs、HonestEmpty、PlanRow、Timeline。
- [x] 1.5 `components/ui/button.tsx` 等基础件口径微调（按钮 :active scale 0.97 等走新动效基建）。
- [ ] 1.6 验收：通用门禁 + 壳层逐项点测（全路由可达、角标计数与改造前同源一致、顶栏搜索/问 Agent/铃铛可用）+ 壳层入场与按钮按压录屏 1 段。
  - 执行注记（批 1）：品牌紫变量（--brand-from/to/soft）已随渐变工具类一并删除，全仓 grep `gradient-primary|gradient-text|var(--brand` 为 0——为此对存量引用做了机械等价替换（gradient-primary→bg-primary/bg-foreground、gradient-text→text-primary，涉及 LoginPage/RegisterPage/WorkbenchHome/AgentEntry/AskAgentDrawer/TeamCenter/ThreadSidebar/shared/tabs 共 9 文件的一行级 class 替换，各页正式改造仍按批 2/3/6 进行）。navigation.ts 无需改动（角标数据同源不变，呈现改在 AppShell）。App.tsx 本身无侧栏页脚代码（页脚在 AppShell 内），故 1.3 的运营端部分落在 AppShell；引擎/模型分行排布的另一处在 Lab 壳（codex-workbench 自有边栏），按批 3 处理。门禁实测：build 零错误、oxlint 0 errors（192 warnings 与基线一致）、两组 node 测试 exit 0；本地 8790 截图检查点（登录页/工作台落点/管理端 403 页）无版式崩坏，存 ~/workspace/commercepilot-design/batch1-check/；录屏 1 段未做（截图已覆盖检查点口径），随批 2 动效证据一并补。

## 批 2 · 工作台首页

- [ ] 2.1 `components/WorkbenchHome.tsx` 呈现重写：句子标题、待决策队列（DecisionItem + DocDraft + SealStamp）、筛选页签（全部/客服草稿/售后单/选品结论）、右列 FactRail（样本进度句子先行、回填提醒、今日待办、未直连说明）、清空诚实空态；数据 hooks（['real-store','dashboard']、['agent','workspace']）不动。
- [ ] 2.2 验收：通用门禁 + 原型首屏对照 + 动效证据（批准→落印→计数联动 GIF 1 段，改稿/驳回合并录屏 1 段）。

## 批 3 · Lab 落点（本轮最大批，只动呈现、不动 hooks 与事件逻辑）

- [ ] 3.1 `components/lab/LabWorkbench.tsx` + `components/lab/components/` 呈现文件（ThreadList、PlanPanel→PlanRow 呈现、ApprovalCard、ToolCard、ReasoningBlock、Composer 相关）换 v3 语言。
- [ ] 3.2 `components/agent/` 被 Lab 实际引用的呈现件（ThreadSidebar、PlanView、ActionApprovalCard 等）同步换皮；live/ 事件通道语义不动。
- [ ] 3.3 要点逐项：买家消息左对齐成行 + 发言者标签（去右对齐气泡）；verified 改墨色文字 + 对勾（去浅绿底）；计划卡去外框光晕改 PlanRow（朱红左边线行式）；会话栏待确认徽标改纯文字计数；账号块按 proposal 默认口径（全局侧栏页脚，批 1 已落，Lab 不重复放）。
- [ ] 3.4 验收：通用门禁 + live/replay 双模式点测（计划批准/驳回全流、会话切换、composer 发送、问 Agent 抽屉真答复）+ 计划批准落印 GIF 1 段。

## 批 4 · 审批中心

- [ ] 4.1 `components/ApprovalsQueue.tsx`：分组长队列（客服草稿/售后方案/选品结论/Listing 文案）、风险在草稿内点标（违禁词朱红浅底 + 下划线 + 改法）、批量条仅无风险客服草稿可勾选（批量条写明条数与排除原因）、处理后沉入历史流、清空诚实空态、标题计数改墨色；共用的 `components/agent/ActionApprovalCard.tsx` 呈现同步。
- [ ] 4.2 团队类条目按缺口 1 口径呈现：不开放改稿编辑，只给批准/驳回并注明改稿路径。
- [ ] 4.3 验收：通用门禁 + 逐项点测（单条批准/改稿/驳回、批量、筛选、撤销、清空空态）+ 批量批准落印与条目沉入历史流 GIF 1 段。

## 批 5 · 闭环中心

- [ ] 5.1 `components/LoopCenter.tsx` + `LoopRoundsView.tsx`：结论句标题、五节点 Timeline（入场只画线一次）、样本进度句子 + 5px 细线、结论账本四列空位、D+7 补录表单接 `realStoreBackfill`。
- [ ] 5.2 D+14 判定区按缺口 2 口径只读呈现（有 outcome 数据则显示、无则诚实空位，不做假按钮）；示意/演示与真实严格分开标注，演示操作不改变真实计数。
- [ ] 5.3 验收：通用门禁 + 点测（节点点开说明、补录空提交拦截、提交后状态变化与撤销）+ 时间线画线入场录屏 1 段。

## 批 6 · 管理端概览 + 登录

- [ ] 6.1 `components/admin/AdminPages.tsx` + `AdminPagesParts.tsx` 概览段：标题整句墨色下结论、待处理事项按影响成行、成本账本接 `credits_median`/`credits_p90` 真实字段（占位数字作废，无数据显「—」与说明）。
- [ ] 6.2 `components/SourcesPanel.tsx` 数据源台账：正常点名成句、降级按原因四组折叠，口径与后端注册表（17/37）对齐。
- [ ] 6.3 `components/LoginPage.tsx` + `RegisterPage.tsx`：编辑式左右分栏、标题整句同色、「准」字印章物件、登录成功落印反馈（呈现层，auth 流程与 loginErrors 不动）。
- [ ] 6.4 验收：通用门禁 + 点测（分组折叠、刷新、待处理动作跳转高亮、连接器内联配置校验、登录空字段校验与成功流转）+ 登录落印录屏 1 段。

## 批 7 · 收尾

- [ ] 7a 运营端其余 24 个页面/路由面套用 v3 语言（工坊组 8、日常运营组 7、系统组 3、深链面 6）；宽表页（订单/库存）只改壳与层级、不动列与数据呈现密度。
- [ ] 7b 管理端其余 34 条路由套用 v3 语言（governance/、taskcenter/、gap/ 只做语言套用，不动功能结构）。
- [ ] 7c 全仓 grep 清零（bx- / gradient-primary / gradient-text / 旧紫 hex 均为 0）；全站逐页点测总表（运营 26 路由面 + 管理 36 路由 + 登录/注册）；动效总清单 + 每类至少 1 段录屏/GIF 存档；showcase 同步新构建并在线验证；8790 切最终代码重启。

## 执行记录

- 批 0（2027-01-02）：基线对齐完成，HEAD = 730c016，工作区仅余 candidates.jsonl 未暂存修改（保留项）；提案与 baseline/ 归档就绪（本地，未推送）；基线 `npm run build` 成功（3.93s）。
