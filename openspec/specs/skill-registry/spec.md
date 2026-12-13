# skill-registry Specification

## Purpose

Skill 注册表：把工具集、提示要点与迷你评估用例打包为版本化能力包，Agent 按场景动态加载并在轨迹中记录所用 Skill 版本；首批四个电商 Skill（选品评分、竞品拆解、客服退货、热点解读）各自带评估用例并在评估运行中验证。

## Requirements

### Requirement: Skill 注册表与动态加载
Skill SHALL 为版本化能力包（manifest：工具集+提示+迷你评估用例），
注册表 API 可列表/查看，Agent 按需加载并在 trace 记录所用 Skill 版本。
首批 ≥3 个电商 Skill（选品评分/竞品拆解/客服退货/热点解读），每个
自带评估用例并在评估运行中被验证。

#### Scenario: 加载 Skill 完成分析
- **WHEN** 分析加载选品评分 Skill
- **THEN** trace 记录 skill 名与版本，其迷你评估在评估报告中出现
