# automation Specification

## ADDED Requirements

### Requirement: 定时热点扫描与日报
后端调度器 SHALL 按可配周期（每日/每 6 小时）自动跑热点分析生成日报
进报告中心；开关 env 控制，运行日志落库。

#### Scenario: 定时扫描产出日报
- **WHEN** 调度周期到达
- **THEN** 生成日报且 automation_logs 有成功记录

### Requirement: 评估自动化与漂移告警
系统 SHALL 定时全量评估产出趋势（指标历史落库、前端可看），漂移超
阈值告警；CI 推送自动跑评估回归（pytest 门禁）。

#### Scenario: 趋势可见
- **WHEN** 夜间评估完成
- **THEN** 指标历史新增一条，前端曲线更新

### Requirement: 数据与进化自动化
失败案例与人工修正 SHALL 自动入评估集/微调集（去重打标质量门）；
数据源健康自动巡检降级明示；进化提案由失败模式挖掘生成、自动评估、
人工批准后合并。

#### Scenario: 进化提案双门禁
- **WHEN** 生成改进提案
- **THEN** 提案带自动评估结果，人工批准后才合并

### Requirement: 自动化可见性
每项自动化 SHALL 有开关、运行日志、失败在前端与日志可见，不静默
失败；每项至少一轮真实运行日志作证据。

#### Scenario: 失败可见
- **WHEN** 自动化任务失败
- **THEN** 日志与前端均显示失败原因
