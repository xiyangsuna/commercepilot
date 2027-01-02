# 2027-01-02-v3-design-implementation · 前端 v3 设计落地提案

> 依据：开发计划 `~/workspace/commercepilot-design/dev-plan-v3.md`（分批与验收口径的真源）；设计真源 `~/workspace/commercepilot-design/prototype-v3/`（六页交互原型 + audit-v3.md 复检裁决）；方法论只用 Anthropic 官方 frontend-design skill（全文存 `~/workspace/commercepilot-design/frontend-design-SKILL.md`），ui-ux-pro-max 与 design-taste 自本轮起退出，不再引用。
> 基线：远端 main `730c016`（banxian 换肤版，已上线 Railway）；本地克隆已于批 0 对齐至该提交（见 tasks.md 批 0 执行记录）。

## 动机

1. **banxian 方向已被用户否决**：2026-12-31 全站换肤上线后，用户当日明确评价前端设计不行并下令完全重构（原话大意：设计太差、推倒重来、先出原型审核）。banxian 版目前仍在线上运行，仅作过渡，不再扩展（该口径已于 2027-01-02 经连接同步给协作方：基线仍 730c016、先不按 banxian 风格扩展新页面）。
2. **新方向已经用户逐页审过**：v2 原型（混用三家方法）被用户要求收窄为只用 frontend-design 一个 skill 后，六页按该 skill 逐页复检（audit-v3.md）并重做为 v3 交互原型（待决策台 IA、印章朱红单强调、暖纸底、宋体草稿「待盖章文件」、落印为唯一动效高潮），2027-01-02 用户全套通过并拍板排开发计划。
3. **本提案只做落地**：把已批准的原型落进现有代码，不重新讨论方向；与原型冲突处以 audit-v3.md 的裁决为准。

## 做什么

按开发计划分 8 批施工（细节见 tasks.md 与 dev-plan-v3.md）：

1. **批 0 · 前置对齐与提案**：本地克隆对齐远端 main `730c016`（脏工作区逐项甄别，`backend/eval/candidates.jsonl` 按仓库规矩不碰）；立本提案；原型截图归档为对照基线（本目录 `baseline/`）。
2. **批 1 · 地基**：`frontend/src/index.css` tokens 换变量值不推翻语义类名（纸 #F7F7F4→--background、朱红 #BC3527→--primary、新增 --ink-3/--seal-deep 与 font-doc 宋体族、删品牌紫与 bx/gradient 定义、砍逐条错峰入场、加 pagein/swapin/stampin 动效基建）；双壳层（运营 AppShell + 管理 AdminApp）纸面化；新建 `frontend/src/components/v3/` 九个共享组件（SentenceHeader / DecisionItem / DocDraft / SealStamp / FactRail / FilterTabs / HonestEmpty / PlanRow / Timeline）。
3. **批 2 · 工作台首页**：`components/WorkbenchHome.tsx` 呈现重写，数据 hooks 不动。
4. **批 3 · Lab 落点**：`components/lab/LabWorkbench.tsx` + lab/components 呈现文件 + `components/agent/` 被 Lab 引用的呈现件换皮；live/ 事件通道语义不动。
5. **批 4 · 审批中心**：`components/ApprovalsQueue.tsx`（及共用的 ActionApprovalCard 呈现）。
6. **批 5 · 闭环中心**：`components/LoopCenter.tsx` + `LoopRoundsView.tsx`。
7. **批 6 · 管理端概览 + 登录**：`components/admin/AdminPages.tsx`/`AdminPagesParts.tsx` 概览段、`components/SourcesPanel.tsx` 台账、`components/LoginPage.tsx` + `RegisterPage.tsx`。
8. **批 7 · 收尾（7a/7b/7c）**：运营端其余 24 个页面/路由面、管理端其余 34 条路由套用同一语言；全仓 bx-/gradient/旧紫 hex 清零；全站逐页点测总验收与动效证据归档；showcase 同步。

**bx-\* 处置口径**：明确废弃。批 1 删定义，58 个文件 104 处引用随各批逐页清零，批 7c grep 验收归零。

**Lab 账号块口径（计划默认）**：与首页统一放全局侧栏页脚（引擎状态分行 + 店主行），Lab 会话栏底部不重复放；如用户在批 3 开工前改口，只影响批 3 一处。

## 不做什么（非目标）

- **不动后端与数据口径**：不改任何 API、数据模型、数据语义；沿用 `frontend/src/api.ts` / `types.ts` 单一请求与类型体系，不另建。
- **两个已登记缺口本轮不补**：① 团队类审批的 batch-decide 接口无 `edited_content` 字段——团队类条目本轮不开放改稿编辑（只给批准/驳回，改稿走「驳回 + 原因，请 Agent 重出」路径），页面上如实区分；② D+14 判定无专用写入接口——判定区先只读呈现（有 outcome 数据则显示、无则诚实空位），不做假按钮。两者待后端补接口后另行接入。
- **批 7（内核收敛）未实施项不捎带**：D15 五链图化主体、执行器插件契约与注册表、D2 读方迁移与 loop_runs 停写、D5 成本账写入收敛与 v_run_cost 改造、D14 其余四链仿真集与上线硬门，全部维持 parked。
- **护栏 enforce 不转正**（保持 audit），PG 真实库回归不在本轮。
- **不引新依赖**：不加字体包、动画库、状态库、路由库；动效全部 CSS 实现。
- **不动 live/ 实时通道语义**、Run/SSE 续传与去重逻辑；不处理 8790 本地实例管理员口令不一致的既有遗留；不碰 `backend/eval/candidates.jsonl`。

## 影响面

纯前端呈现与交互呈现层（index.css + shells + components，含新建 components/v3/）；零 API/类型/后端变更。部署事实：Railway 跟随 main 推送自动部署，每批推送即上线——每批须过推送前门（全门禁 + 逐页点测 + 原型对照 + 动效证据）才推，推后读回验证；回滚用 git revert 该批提交组。
