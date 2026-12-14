# frontend-ux Specification

## Purpose

运营端前端体验：慢连接下首屏先出与布局接近的骨架屏而非白屏转圈；跨页
对象（工单/选品结论/物料/热点）可全局搜索直达；KPI 与类目图表可下钻到
明细；无数据时空状态给出下一步动作；375px 移动端导航/卡片/表格可用。

## ADDED Requirements

### Requirement: 页面级骨架屏

系统 SHALL 在数据加载期间展示与目标布局接近的骨架屏（KPI 卡、表格行、
图表区、列表项占位），慢连接下首屏先出骨架而非空白或转圈；加载完成或
失败后骨架 SHALL 被真实内容或错误态替换，静默刷新 SHALL NOT 闪烁骨架。

#### Scenario: Overview 首屏慢加载

- **WHEN** 今日行动数据尚未返回
- **THEN** 页面展示 KPI 四卡与行动队列形状的骨架占位，并标注加载状态供辅助技术识别

#### Scenario: 各页 loading 态统一升级

- **WHEN** 客服/选品/复盘等页面处于 loading
- **THEN** 展示对应 variant 的骨架（表格/卡片/图表占位），而非通用转圈

### Requirement: 全局搜索

系统 SHALL 提供全局搜索入口：点击触发按钮或按 Ctrl/Cmd+K 打开搜索面板；
面板 SHALL 聚合现有接口检索工单、热点、选品结论案例、分析运行、知识库
playbook 与品牌，并支持按物料 ID 精确查询上架物料；结果 SHALL 按类型
分组展示，支持键盘上下选择与回车跳转到对应页面（经 onNavigate 回调），
Esc 关闭；接口失败时 SHALL 明示该组不可用而非静默空白。

#### Scenario: 键盘打开并跳转

- **WHEN** 用户按 Ctrl+K 输入关键词并用上下键选中一条工单后回车
- **THEN** 面板关闭并导航到客服处理页

#### Scenario: 无匹配结果

- **WHEN** 关键词在所有已加载分组中均无匹配
- **THEN** 面板明示无匹配并给出可搜索范围提示

### Requirement: 图表与 KPI 下钻

Overview SHALL 提供热点类目分布图表，点击类目 SHALL 下钻展示该类目下
的热点明细列表（热度/速度/相关性），明细可继续去选品或深度分析，下钻
可清除回到全量；KPI 卡 SHALL 可点击下钻（待办筛选行动队列、待批工单
跳客服页、可行动热点跳热点日报）。

#### Scenario: 类目下钻到明细

- **WHEN** 用户点击类目分布图中的某个类目柱
- **THEN** 图表下方展示该类目的热点明细列表，并可一键清除下钻

#### Scenario: KPI 下钻

- **WHEN** 用户点击「真实待批工单」KPI 卡
- **THEN** 导航到客服处理页

### Requirement: 空状态下一步引导

主要页面的空状态 SHALL 给出下一步动作按钮（而非只有一句话）：无待办时
引导去选品/热点日报，无工单时引导查看全部工单或新建分流，无运行记录时
引导发起运行，无热点时引导打开热点日报。空状态组件 SHALL 支持标题、
说明、主动作与次动作。

#### Scenario: 无工单引导

- **WHEN** 客服页当前筛选下没有工单
- **THEN** 空状态展示说明并提供「查看全部工单」等下一步按钮

#### Scenario: 无待办引导

- **WHEN** 今日行动队列为空
- **THEN** 空状态提供去选品决策与打开热点日报的动作按钮

### Requirement: 首屏图表懒加载

首屏渲染路径（App 静态依赖与 Overview）SHALL NOT 静态 import recharts；
Overview 的图表 SHALL 拆为独立组件经 React.lazy + Suspense（图表骨架
占位）加载，KPI 与待办数据先渲染、图表随后流式加载。构建产物中
Overview chunk SHALL NOT 静态 import charts 分包（仅允许动态 import
的依赖映射引用）。

#### Scenario: 构建产物 chunk 依赖

- **WHEN** 执行生产构建并检查 dist 中 Overview chunk 的静态 import
- **THEN** 其中不存在对 charts 分包的静态 import，charts 仅被懒加载的图表 chunk 引用

#### Scenario: 二次打开 KPI 先行

- **WHEN** 用户二次打开（缓存与会话就绪）今日行动页
- **THEN** KPI 数据先于图表渲染可见，图表区以骨架占位后流式补齐

### Requirement: 移动端可用性

375px 宽度下系统 SHALL 保持可用：导航经抽屉打开，卡片纵向堆叠，宽表格
在容器内横向滚动而非撑破页面，搜索框与分段控件不溢出视口，图表容器
不产生横向溢出。

#### Scenario: 窄屏表格

- **WHEN** 视口宽度为 375px 且页面含宽数据表
- **THEN** 表格在自身容器内横向滚动，页面本身无横向滚动条

#### Scenario: 窄屏搜索入口

- **WHEN** 视口宽度为 375px
- **THEN** 全局搜索触发按钮以图标形态可用，搜索面板宽度不超过视口
