# deep-analysis Specification

## Purpose

深度分析是 CommercePilot 的核心能力：用户提分析问题，Agent 团队按
调查计划取证、多专家分析、Critic 质疑、迭代补查，产出带置信度与
证据链的结论。推理轨迹全程落库可审计。

## ADDED Requirements

### Requirement: 调查计划先行
深度分析启动时 Supervisor SHALL 先产出调查计划：子问题列表、每子
问题所需证据类型与来源、证据标准（如样本量下限）、停止条件。计划
SHALL 落库并在轨迹中作为首个事件呈现，取证 MUST 按计划执行。

#### Scenario: 启动深度分析
- **WHEN** 用户提交「宠物智能喂食器现在入场晚不晚」
- **THEN** 返回的分析包含调查计划，且轨迹首事件为 plan

### Requirement: 证据链与引用护栏
每条证据 SHALL 带 id、kind、source、platform、url、fetched_at、
is_demo。分析结论的每条断言 SHALL 引用证据 id；护栏 SHALL 校验引用
存在性，无有效引用的断言 MUST 被拦截或降级标注为推测。

#### Scenario: 无证据断言被拦截
- **WHEN** 专家输出一条未引用任何证据 id 的市场断言
- **THEN** 该断言被标记为推测且不计入置信度证据量

### Requirement: Critic 质疑与迭代补查
Critic Agent SHALL 对专家结论产出结构化质疑（证据不足/口径不一致/
幸存者偏差/价格带误读等，含严重度与建议补证）。证据不足时
Supervisor SHALL 触发补查轮次，迭代上限 2 轮并在轨迹明示；未决质疑
SHALL 进入报告的反方证据/局限部分。

#### Scenario: 样本不足触发补查
- **WHEN** 选品分析仅有 6 个真实商品样本且计划标准为 ≥20
- **THEN** Critic 提出证据不足质疑，系统执行一轮补查并记录轮次

### Requirement: 置信度规则计算
置信度 SHALL 由确定性规则计算（证据量、来源多样性、真实数据占比、
样本达标率、未决质疑数加权），MUST NOT 由 LLM 自报。报告 SHALL
给出置信度分值、分档与构成明细。

#### Scenario: 演示数据拉低置信度
- **WHEN** 分析证据中演示数据占比过半
- **THEN** 置信度分档不高于「中」且明细注明演示占比

### Requirement: 敏感度分析
涉及利润的分析 SHALL 对售价、广告费率、退货率做区间扫描（纯
Python），输出盈亏平衡点与敏感区间数据供前端绘图。

#### Scenario: 利润敏感度
- **WHEN** 分析包含选品利润结论
- **THEN** 报告含三变量敏感度数据与盈亏平衡售价

### Requirement: 竞品拆解与风险分析
Selector 分析 SHALL 基于真实商品集计算价格带分布、头部集中度、
卖点词频；评价数据可得时做 VOC 痛点聚类，不可得时 SHALL 标注
unavailable。风险分析 SHALL 覆盖价格战信号、季节性、合规与退货
风险（估计值标注为估计）。

#### Scenario: 评价不可得时明示
- **WHEN** Shopme 详情未返回评价内容
- **THEN** VOC 字段为 unavailable，报告注明评价痛点缺失

### Requirement: 推理轨迹可审计
分析全程事件（plan/tool_call/judgment/critic_challenge/response/
decision）SHALL 落库，`GET /api/analysis/{id}/trace` 可按序读取；
前端分析现场 SHALL 呈现轨迹时间线。

#### Scenario: 读取轨迹
- **WHEN** 分析完成后请求 trace
- **THEN** 事件按时间有序且含 Critic 质疑与回应事件
