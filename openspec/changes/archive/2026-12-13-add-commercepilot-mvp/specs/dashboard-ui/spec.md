# dashboard-ui Specification

## Purpose

动态可视化前端：Agent Team 节点图运行动画、KPI 与图表过渡、选品利润
实时测算、客服审批台、数据源矩阵；深色高级感、响应式、演示水印。

## ADDED Requirements

### Requirement: Agent Team 可视化与回放
前端 SHALL 以 SVG 节点图呈现 7 个 Agent；运行团队时节点按后端步骤
顺序点亮、连线流动动画、每节点显示动作与耗时；上次运行 SHALL 可回放
且步骤与后端记录一致。

#### Scenario: 运行动画与后端一致
- **WHEN** 用户输入目标并运行
- **THEN** 节点点亮顺序等于后端运行记录的步骤顺序

### Requirement: 双模式与演示水印
前端 SHALL 探测后端健康：连通时用真实 API 并显示连接状态灯；未连通时
使用内置演示数据集并显示「演示模式」水印；演示数据在任何模式下 SHALL
有可见标记。

#### Scenario: 后端未启动
- **WHEN** 页面加载且 /api/health 不可达
- **THEN** 显示演示模式水印且页面数据可浏览

### Requirement: 仪表盘动态图表
总览 SHALL 含 KPI 数字滚动、热点排行动态条、趋势折线、品牌 SOV 环图、
选品评分雷达图；市场切换（跨境/国内/双市场）SHALL 驱动数据刷新。

#### Scenario: 切换市场
- **WHEN** 用户切换到国内市场
- **THEN** 热点与品牌数据按国内市场重新渲染

### Requirement: 选品实验室实时测算
利润计算器 SHALL 以滑杆调整售价/货源价/费率等参数并实时重算毛利率与
回本单量（前端公式与后端一致，亏损时明确提示）。

#### Scenario: 拖动滑杆
- **WHEN** 用户下调售价至亏损区
- **THEN** 毛利率变负并显示亏损提示

### Requirement: 客服台与数据源页
客服台 SHALL 提供工单列表、分流试跑与审批按钮；数据源页 SHALL 呈现
覆盖矩阵、健康状态与 JSON 导入入口；空状态与错误状态 SHALL 有明确文案。

#### Scenario: 审批工单
- **WHEN** 用户点击批准按钮
- **THEN** 工单状态更新为已批准并从待批列表移除
