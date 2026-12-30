# Tasks

## 批 0 · 提案与冻结
- [x] 本提案与 spec 经维护者确认范围（与评估协议冻结稿同批确认）——用户 2026-12-30 指示「开始去做」并追加抽屉/Lab 口径后执行
- [x] 评估协议三定义建议稿（2026-12-30-eval-protocol-freeze）标注待 sang 确认（保持建议稿状态，未冒充定稿）

## 批 1 · 地基与入口
- [x] index.css tokens 对齐设计稿第 3 节（主色/状态色/底色/分割线）
- [x] navigation.ts 分组收敛为四段式，三处文案调整，路由 key 全保留
- [x] CodexWorkbench 默认模块改为 home（深链/暂存/截图参数优先），顶栏新增「问 Agent」与 headerExtra 槽位
- [x] 「问 Agent」侧抽屉 AskAgentDrawer（只接 live/、createAskTask 创建、业务语言状态）；event-stream.ts 冻结新增引用写入纪律
- [x] CodexWorkbench 加 variant（operator/console）：运营端线程点击/运行深链/New chat/⌘N 转 Lab 或抽屉；管理端新增 lab 路由全屏渲染 console 变体
- [x] App 向工作台顶栏挂 NotificationBell（通知降为铃铛），移除导航中通知/今日待办项
- [x] WorkbenchHome 按稿 ① 重做（KPI 卡+进度条、回填提醒、今日待办、待审批预览、骨架/空态）
- [x] 验证：build + 两项专项测试 + lint 基线对比
- [x] 本地点测与截图（默认落点/审批中心/闭环中心）：Playwright 点测 36 项全 PASS（含 2 项复核），截图 b12-01~07 存 ~/workspace/commercepilot-preview/

## 批 2 · 闭环主线
- [x] 审批中心：App 页头改口径（标题/计数同源），移除「已并入工作台」提示条；ApprovalsQueue 来源分面计数与三态核对
- [x] LoopCenter 按稿 ③ 升级（进度条/pill、时间线、检查表状态色、口径折叠、空状态动作、证据/成本账本二级入口）
- [x] 首页/导航/审批三处数字同源核对：导航角标 10 = 首页待我处理 10 = 审批中心页头 10（本地演示数据实测）
- [x] 验证：build + 两项专项测试 + lint
- [x] 三态逐页核对（正常/骨架/未接通占位，含拦截 real-store 接口的失败路径）；截图齐
- [ ] 一条草稿全程点测（登记→审批→发布）未做：本地演示数据无统一待批草稿（待审批预览为空，10 项均为历史队列），全程点测待首样本或有真实草稿时补

## 收官
- [x] 两批各自独立提交点（76a1ca8 批 0 / cb5791e 批 1 / 86772b9 批 2），直推 main 后读回远端 head 与关键文件验证
- [x] 未验项如实记录：后端测试未跑（本变更零后端改动）；抽屉真实问答效果未验（本地 rules 模式执行层失败，抽屉以友好文案收口，事件流与回执已实测）；草稿全程点测见上
