# deep-analysis Specification (delta)

## ADDED Requirements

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
