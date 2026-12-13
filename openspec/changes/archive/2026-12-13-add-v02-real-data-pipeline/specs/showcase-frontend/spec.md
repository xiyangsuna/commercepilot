# showcase-frontend Specification

## Purpose

前端是观察 Agent 分析工作的窗口：以分析现场为核心呈现推理轨迹与
证据链；GitHub 展示页以 Agent 分析架构开篇。

## ADDED Requirements

### Requirement: 分析现场为核心页
前端 SHALL 提供分析现场页：问题输入、调查计划卡、推理轨迹时间线
（节点点亮+事件流）、专家结论卡、Critic 质疑与回应、报告区
（置信度、证据链可展开外链、反方证据、敏感度图、下一步清单）。
静态演示模式 SHALL 内置完整分析轨迹样本并标注演示。

#### Scenario: 演示模式打开分析现场
- **WHEN** 无后端时打开 Pages 演示站分析现场
- **THEN** 呈现标注演示的完整轨迹样本

### Requirement: 代码分割
前端 SHALL 以 React.lazy 按页签分包，图表库独立 chunk；构建主包
SHALL 明显小于 v0.1 的 909kB 并在交付中报告前后体积。

#### Scenario: 构建体积
- **WHEN** 运行 npm run build
- **THEN** 主入口 chunk 小于 400kB

### Requirement: Provenance 徽章
真实/演示/回退演示数据 SHALL 以统一徽章区分（真实绿/演示灰/
回退橙），选品与分析证据均带来源与抓取时间展示。

#### Scenario: 真实商品徽章
- **WHEN** 选品返回 Shopme 真实商品
- **THEN** 条目显示真实徽章与平台来源

### Requirement: GitHub 展示页
README SHALL 含 CI/Pages/License 徽章、演示站链接置顶、分析架构
开篇、分析现场主视觉截图、功能巡览截图、真实数据与 provenance
章节。仓库 About SHALL 填 Website=Pages URL 与相关 Topics。

#### Scenario: README 首屏
- **WHEN** 打开仓库 README
- **THEN** 首屏可见演示站链接与分析架构图
