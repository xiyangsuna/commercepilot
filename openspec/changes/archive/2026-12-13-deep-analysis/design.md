# Design: deep-analysis 深度分析增强

## 数据结构

### evidence_chain（build_evidence_chain 纯函数）

输入：claims、evidence、conclusion、confidence。
输出：

- `conclusion`: {text, confidence_score, confidence_level}
- `claims[]`: {id（claim-1…）, kind, agent, text, speculated,
  support_level（supported/partial/speculated）, evidence_ids,
  evidence[]: {id, kind, title, source, platform, url, fetched_at,
  is_demo, tool, confidence_contribution}}
- `edges[]`: {from（claim id）, to（evidence id）, relation: "cites"}
- `summary`: {claim_count, cited_claim_count, coverage（有引用断言占比）,
  evidence_count, cited_evidence_count, orphan_evidence_ids（未被引用）,
  source_counts}

置信贡献口径（确定性、明示）：被引用证据权重 真实=1.0、演示=0.25，
`confidence_contribution = 该证据权重 / 全部被引用证据权重和`，
四舍五入 4 位；未被引用证据贡献为 0 并列入 orphan。工具映射按
evidence.kind：product/price→domestic_price.search、
hotspot→hotspots.match、demand→bilibili_demand.search、
playbook→knowledge.search、其他→unknown（明示，不编造工具名）。

### sensitivity_chart（build_sensitivity_chart 纯函数）

输入：candidate（price_cny/cost_cny）、risk（退货率估计）、confidence。
三变量扫描（复用 selection.calc_profit，参数口径与既有 sensitivity
一致：运费=售价 6%、平台费 8%、广告 10%、退货损失率 0.5、固定
10000）：

- price: 售价 ×0.7–1.4（步长 0.05，共 15 点）
- cost: 成本 ×0.8–1.3（步长 0.05，共 11 点）
- return_rate: 0–0.40（步长 0.02，共 21 点）

逐点：{x, unit_profit, margin_rate, verdict, robustness}。
verdict 代理规则（明示为利润口径代理，非完整选品判定）：
unit_profit>0 且 margin_rate≥0.15 → go；unit_profit>0 → watch；
否则 no_go。robustness（稳健度，0–1）：基础置信度 ×
(0.5 + 0.5×min(1, max(margin_rate,0)/0.30))，即利润垫越厚结论
越稳健；公式随数据一并输出（`robustness_note`），不冒充置信度本身。
每变量给出 `flip_points`（verdict 变化的相邻点区间）与
`flip_zone`（no_go 区间）；无候选时返回 null（与既有 sensitivity
口径一致，不编造曲线）。

### 模板库（ANALYSIS_TEMPLATES 常量）

三模板：category_entry 类目进入、competitor_compare 竞品对比、
price_war 价格战。每模板：{id, name, description, analysis_type,
default_questions[]（含 {keyword} 占位）, plan_skeleton[]（子问题/
evidence_types/sources/evidence_standard）, evidence_checklist[]
（kind/description/standard/tool）}。
`apply_template(template_id, keyword, market)` 返回填充后的
question（取首个默认问题替换占位）、plan_skeleton 实例化与
evidence_checklist。`run_analysis(..., template_id=None)`：plan_node
在 svc.build_plan 后合并模板：plan.template_id、模板子问题前置
（id 前缀 tpl-）、plan.evidence_checklist；无模板时行为与旧版一致。

### 报告导出

- `build_report_markdown(result)`: 标题/元信息（ID/时间/市场/轮次/
  数据状态）、结论、置信度构成表、专家断言与证据引用、证据链表
  （含置信贡献）、敏感度（基准/盈亏平衡/三变量翻转点表）、Critic
  质疑（未决优先）、下一步行动、局限与数据口径声明。
- `build_report_html(result)`: 同内容 HTML，内嵌打印 CSS
  （@media print、表格边框、A4 边距），浏览器打印可另存 PDF。
- `build_report_pdf(result) -> bytes`: 纯 Python 最小 PDF 写入器
  （PDF 1.4、Type0 CID 字体 STSong-Light + UniGB-UCS2-H、
  UTF-16BE 文本 + ToUnicode CMap、自动分页与行宽折行）。
  venv 无 reportlab/weasyprint/fontTools，故不嵌入字体文件；
  报告页脚与导出响应头明示「纯文本排版 PDF（内置 CJK 字体引用）」。
  文本可提取（ToUnicode），结构含 xref 与 trailer，单测校验
  文件头、页数与文本可解码。

## 端点（analysis_deep_router.py，协调者 include）

- GET  /api/analysis/deep/templates
- GET  /api/analysis/deep/templates/{template_id}（404 明示）
- POST /api/analysis/deep/templates/{template_id}/apply {keyword, market}
- POST /api/analysis/deep/start {question, market, template_id?}
- GET  /api/analysis/deep/{aid}/evidence-chain
- GET  /api/analysis/deep/{aid}/sensitivity-chart
- GET  /api/analysis/deep/{aid}/export?format=md|html|pdf

旧记录兼容：evidence-chain / sensitivity-chart / export 在存储结果
缺新字段时现场重算（build_* 纯函数），重算口径与新运行一致。
分析不存在 → 404 {error:{code:not_found}}，与 main.py err 形状一致。
路径段数与既有 /api/analysis/{aid} 不冲突（deep 多一段），include
顺序不敏感，仍建议协调者将 deep router 注册在 analysis 路由之前。

## 前端（AnalysisStudio.tsx，组件内 fetch 封装）

- deepFetch 封装：BASE 同 api.ts 口径（VITE_API_BASE 或
  localhost:8000）、credentials include；端点未合并（404/网络失败）
  时证据链与敏感度回退为按 result 本地派生，导出 Markdown 回退为
  客户端生成，UI 明示回退口径，不假装服务端导出。
- 模板区：模板卡片选择 + 关键词输入 → apply 填充问题与骨架预览
  （子问题+证据清单）；启动时若选了模板走 deep/start。
- 证据链连线图：SVG 三列布局（结论→断言→证据），断言与证据节点
  以贝塞尔曲线连接；点击断言高亮其证据与连线；推测断言以虚线框
  +「推测」徽章明示；下方保留原证据表格。
- 敏感度图：变量切换（售价/成本/退货率），Recharts 双线
  （单件利润、毛利率%）+ ReferenceArea 标 no_go 翻转区 +
  ReferenceLine 标翻转点与盈亏平衡；图下给出翻转结论句
  （如「退货率 > 24% 时利润转负」）。
- 导出按钮：Markdown / HTML 打印版 / PDF，fetch blob 下载；
  PDF 按钮旁注纯文本排版口径。

## 测试与证据

- backend/tests/test_analysis_deep.py：纯函数（链构建/贡献口径/
  孤儿证据、敏感度翻转点/无候选 null、模板 apply、Markdown 含
  五部分、PDF 头与文本可提取）、路由（模板列表/apply/404、导出
  三格式 content-type、旧记录重算）、集成（带模板 run_analysis
  产出 evidence_chain 与 sensitivity_chart）。
- 证据：规则引擎真实运行一次（FakeProvider rich 注入，与既有
  测试同口径并明示），产物落 backend/evidence/deep-analysis/：
  evidence-chain.json、sensitivity-chart.json、report.md、
  report.html、report.pdf、templates.json、README.md（口径说明）。
