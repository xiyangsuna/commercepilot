# frontend-design-refactor Specification

## ADDED Requirements

### Requirement: 四段式导航与路由等价性
运营端导航 SHALL 收敛为四段：「处理与闭环」（工作台首页、审批中心、闭环中心）、
「生产工坊」、「日常运营」、「系统」；路由定义 SHALL 仍以
frontend/src/shells/navigation.ts 为唯一真源。全部既有 RouteKey SHALL 保持
可达（深链、旧 hash、模块内跳转不变），仅分组归属与三处文案调整
（待我处理→审批中心、真实闭环→闭环中心、在售商品→商品库）。

#### Scenario: 旧深链不失效
- **WHEN** 用户以 #selection、#support、#team 等既有 hash 打开运营端
- **THEN** 对应模块页照常打开，所在分组在新导航中高亮

#### Scenario: 通知与今日待办退出一级导航
- **WHEN** 用户查看导航分组
- **THEN** 通知中心与今日待办不出现在一级导航；通知经顶栏铃铛可达，
  今日待办内容在工作台首页呈现；两页路由仍可深链打开

### Requirement: 默认落点为工作台首页
无深链、无暂存模块、无截图定格参数时，运营端登录后首帧 SHALL 打开工作台
首页模块；运行深链、线程深链与 cwask 参数 SHALL 仍直达对话视图。

#### Scenario: 普通登录落点
- **WHEN** 用户登录后打开运营端根地址（无 hash 深链）
- **THEN** 首屏为工作台首页（待我处理、样本进度、回填提醒、今日待办），
  不是对话页

#### Scenario: 运行深链落点
- **WHEN** 用户打开 #/agent/runs/{run_id}
- **THEN** 仍直达对应运行的对话视图，不被默认落点改写

### Requirement: 对话为顶栏「问 Agent」侧抽屉（无独立视图）
Codex 对话在运营端 SHALL 只以顶栏「问 Agent」唤起的右侧抽屉形态出现，
SHALL NOT 保留独立整页视图作为同级入口（二选一已定版：只做抽屉）。
抽屉 SHALL 只做随问随答与页面上下文内起草，状态 SHALL 只用业务语言
呈现（已收到/处理中/待补充/已生成草稿/已完成/失败），SHALL NOT 渲染
事件流、trace、工具调用等运行内核细节；模块内「让 Agent 处理本页」
SHALL 改为带模板打开抽屉。完整 Run 控制台 SHALL 移入管理端作管理员
Lab（AdminApp lab 路由）；运营端线程列表点击与运行深链 SHALL 转去 Lab。

#### Scenario: 模块页呼出抽屉
- **WHEN** 用户在任一模块页点击顶栏「问 Agent」
- **THEN** 右侧抽屉滑出，模块页保持原状不切换；关闭抽屉后回到原页面
  原位置；抽屉内提问带当前页面上下文

#### Scenario: 运营端打开运行深链
- **WHEN** 用户在运营端打开 #/agent/runs/{run_id} 或在审批中心点
  「进入运行现场」
- **THEN** 跳转管理端运行控制台 Lab 并定位到该运行（runId 经
  sessionStorage 暂存传递），运营端不打开整页对话

### Requirement: 抽屉实时通道单一化（event-stream 冻结）
「问 Agent」抽屉的实时通道 SHALL 只用 live/ 一条（useRunSubscription /
subscribeRun → /api/agent/runs/{id}/events），创建提问 SHALL 走 api.ts
的 createAskTask。codex-workbench/event-stream.ts SHALL 自本批起冻结
新增引用：任何新代码 SHALL NOT import 它；存量引用只许在 CodexWorkbench
console 变体（管理端 Lab）内保留，取舍留批 4。

#### Scenario: 评审检查抽屉通道
- **WHEN** 评审 AskAgentDrawer 与其依赖
- **THEN** 依赖中只有 live/ 与 api.ts，无 event-stream.ts、无
  codex-workbench/ 下任何模块的 import

### Requirement: 设计 tokens 单一来源
全站颜色 SHALL 只取自设计 tokens（index.css CSS 变量）：主色 #2563EB、
成功 #059669、警告 #D97706、危险 #DC2626、正文 #0F172A、次级 #64748B、
页面底 #F7F8FA、分割线 #E5E8EE。状态色 SHALL 只出现在状态语境（角标、
pill、进度条、检查结果）；计数角标 SHALL 按语义着色（待处理=危险红、
临期=警告橙、普通计数=灰）。数字 SHALL 使用 tabular-nums。

#### Scenario: 状态词不占数据位
- **WHEN** 某指标暂无数据（如回填率样本不足）
- **THEN** 数据位显示占位符，状态词只出现在 pill 中，不以大字号充当数值

### Requirement: 工作台首页结构与三态
工作台首页 SHALL 包含：四张 KPI 卡（待我处理、售后待处理、真实样本进度
带进度条、回填率）、D+7/D+14 回填提醒、今日待办清单、待审批预览。
待我处理与售后计数 SHALL 与导航角标同源；样本类数据 SHALL 来自既有
api.realStoreDashboard()。加载 SHALL 有与布局同形的骨架（延迟出现防闪烁）；
接口未接通 SHALL 明示占位与原因，不展示模拟数字；待处理清零 SHALL 给
下一步动作，不留死空白。

#### Scenario: 接口未接通
- **WHEN** realStoreDashboard 因权限/离线不可用
- **THEN** 样本与回填区显示明示占位（管理端数据未接通），页面其余部分可用

#### Scenario: 观察窗未开始
- **WHEN** protocol 无 T0
- **THEN** 回填提醒显示引导文案与去闭环中心的动作，不显示到期倒计时

### Requirement: 审批中心一级页
审批中心 SHALL 为一级页面，结构为：页头（待审批总数与审批模式说明）、
等待补充区、待批准动作区（逐项审批卡，批量仅限同类同风险）、历史待批准区。
数据 SHALL 走既有接口（getWorkspace / getRun / decideApproval /
api.teamApprovals），不改后端语义；任一数据源失败 SHALL 以友好文案降级
并保留其余区域可用，不抛原始错误。

#### Scenario: 统一审批服务失败时降级
- **WHEN** getWorkspace 失败
- **THEN** 页面显示友好错误提示，历史待批准区仍可处理，不白屏

#### Scenario: 队列清空
- **WHEN** 待批准与等待补充均为空
- **THEN** 显示明确空状态与去向（闭环中心/工作台首页）

### Requirement: 闭环中心图形化与只读
闭环中心 SHALL 在既有数据口径（realStoreDashboard / realStoreTasks）上
呈现：KPI 进度条与状态 pill、T0→D+7→D+14 时间线、退出检查表
（达标/未达标/样本不足三态色，缺失值与真实值可区分）、登记口径折叠、
样本任务列表与空状态动作。本页 SHALL 只读，写操作仍在管理端；
证据账本/成本账本 SHALL 以二级入口指向管理端对应视图。

#### Scenario: 样本为空
- **WHEN** 尚无登记样本
- **THEN** 时间线显示未开始、检查表为样本不足态、空状态提供
  「去管理后台登记样本」动作按钮

### Requirement: 新代码 hooks 纪律
本变更新增与迁移的页面 SHALL 把数据拉取收进 useCallback+useEffect 既有
模式或领域 hooks 并统一处理加载/错误/空态；SHALL NOT 新增裸 fetch 调用，
SHALL NOT 引入 react-query、全局状态库或路由库（分别留待批 6 与既定
裁定）。

#### Scenario: 评审检查
- **WHEN** 评审本变更 diff
- **THEN** 新增页面代码中无直接 fetch( 调用，拉取均经 api.ts 既有封装
