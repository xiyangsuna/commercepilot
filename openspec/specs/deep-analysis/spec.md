# deep-analysis Specification

## Purpose

深度分析是 CommercePilot 的核心能力：用户提分析问题，Agent 团队按
调查计划取证、多专家分析、Critic 质疑、迭代补查，产出带置信度与
证据链的结论。推理轨迹全程落库可审计。

## Requirements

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

### Requirement: 证据链结构化输出与可视化
分析结果 SHALL 含 `evidence_chain`：结论节点、断言节点（kind/agent/
text/speculated/support_level）与其引用的证据条目（id/kind/title/
source/platform/url/fetched_at/is_demo/tool/confidence_contribution）、
引用边列表与覆盖统计（有引用断言占比、未被引用证据清单、来源计数）。
置信贡献 MUST 为确定性口径（被引用证据权重真实 1.0、演示 0.25，
贡献为权重占比），未被引用证据贡献为 0。前端 SHALL 以连线图渲染
结论→断言→证据关系，点击断言高亮其证据；无有效引用的断言 MUST
以推测样式明示。

#### Scenario: 断言可追溯到证据
- **WHEN** 分析完成且断言引用了真实商品证据
- **THEN** evidence_chain 中该断言的 evidence 含来源、取证工具与
  置信贡献，且 edges 含对应 cites 边

#### Scenario: 孤儿证据明示
- **WHEN** 某条证据未被任何断言引用
- **THEN** 其 id 出现在 summary.orphan_evidence_ids 且贡献为 0

### Requirement: 敏感度图表与结论翻转区
含利润结论的分析 SHALL 输出 `sensitivity_chart`：售价、拿货成本、
退货率三变量区间扫描，逐点含单件利润、毛利率、利润口径判定
（go/watch/no_go，代理规则明示）与稳健度（公式随数据输出）。
每变量 SHALL 给出判定翻转点与 no_go 翻转区。无候选时 MUST 返回
null，不得编造曲线。前端 SHALL 以折线图展示三变量曲线并着色
翻转区、标注翻转点。

#### Scenario: 退货率翻转点
- **WHEN** 退货率扫描中利润由正转负
- **THEN** return_rate 变量的 flip_points 含该区间且 flip_zone
  覆盖利润为负的退货率范围

#### Scenario: 无候选不编造
- **WHEN** 分析无选品候选
- **THEN** sensitivity_chart 为 null，前端明示无敏感度数据

### Requirement: 报告一键导出
系统 SHALL 提供报告导出：Markdown 完整报告（结论、置信度构成、
证据链、敏感度、Critic 质疑、下一步行动与数据口径）、HTML 打印版、
PDF。PDF 在无 reportlab/weasyprint 时 SHALL 为纯文本排版生成的
真实 PDF（内置 CJK 字体引用、文本可提取），并 MUST 明示未嵌入
字体与纯文本排版口径，不得以其他格式冒充 PDF。分析不存在时
导出 MUST 返回 404。

#### Scenario: 导出 Markdown 报告
- **WHEN** 请求已完成分析的 export?format=md
- **THEN** 返回 text/markdown，含结论、证据链、敏感度与 Critic
  质疑五部分

#### Scenario: 导出 PDF 口径明示
- **WHEN** 请求 export?format=pdf
- **THEN** 返回 application/pdf 且文件头为 %PDF，报告内含纯文本
  排版口径声明

### Requirement: 分析模板库
系统 SHALL 提供类目进入、竞品对比、价格战三模板，每模板含调查
计划骨架、默认问题集与证据清单。用户 SHALL 能选模板并以关键词
一键填充问题、预览骨架与清单；带模板启动分析时，调查计划 MUST
合并模板子问题与证据清单并记录 template_id。模板不存在时 MUST
返回 404。

#### Scenario: 模板一键填充
- **WHEN** 选择价格战模板并输入关键词「车载香氛」
- **THEN** 问题被填充为含该关键词的价格战默认问题，且骨架与证据
  清单可见

#### Scenario: 带模板启动合并计划
- **WHEN** 以 category_entry 模板启动分析
- **THEN** 返回的 plan 含 template_id、模板子问题与
  evidence_checklist
