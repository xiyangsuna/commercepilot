# workbench-loop-entries Specification

## ADDED Requirements

### Requirement: 工作台导航组与导航等价性
前端 SHALL 在导航首位提供「工作台」组，含工作台首页、待我处理、真实闭环三项；
其余既有导航项的 key、label、icon、badge 与顺序 SHALL 与变更前逐项一致。

#### Scenario: 既有导航项不变
- **WHEN** 用户打开运营端导航
- **THEN** 原 21 个导航项的键、文案、图标、角标与顺序不变，仅首位新增工作台组 3 项

#### Scenario: 类型 import 方零改动
- **WHEN** 其他模块自 App 导入 RouteKey 等类型
- **THEN** 导入路径与类型语义不变（App 以再导出转发 shells/navigation 的定义）

### Requirement: 工作台首页指标口径
工作台首页 SHALL 展示待我处理数、售后待处理数、真实样本进度与 D+7/D+14 回填提醒；
计数 SHALL 与导航角标同源，样本与回填指标 SHALL 来自既有接口
api.realStoreDashboard()，前端不得编造或推导业务数值（到期天数由到期日与当前
时间换算除外）。

#### Scenario: 接口接通时展示真实进度
- **WHEN** realStoreDashboard 返回 draft_tasks、thresholds 与 protocol 数据
- **THEN** 首页展示样本进度（已登记/门槛）、回填率与 D+7/D+14 到期状态

#### Scenario: 接口未接通时明示空状态
- **WHEN** realStoreDashboard 因权限或离线不可用
- **THEN** 样本卡显示暂无数据、回填卡明示管理端数据未接通，不展示任何模拟数字

#### Scenario: 观察窗未开始
- **WHEN** protocol 中无 T0（尚无首个实际使用样本）
- **THEN** 回填卡显示引导文案，不显示到期倒计时

### Requirement: 真实闭环一级页只读
真实闭环页 SHALL 作为一级导航入口提供运营端只读视图，数据 SHALL 走既有
api.realStoreDashboard / realStoreTasks；登记、审批、使用、回填等写操作
SHALL 仍在管理端完成，本页不得新增写路径。

#### Scenario: 只读查看闭环状态
- **WHEN** 用户进入真实闭环页且接口接通
- **THEN** 页面展示草稿任务状态与协议指标，且不存在任何写操作入口

#### Scenario: 未接通时明示原因
- **WHEN** 闭环接口不可用
- **THEN** 页面显示未接通空状态，说明数据来源与接通条件，不展示模拟数据
