# 深度分析增强运行证据（deep-analysis 变更）

## 运行口径（明示）

- 引擎：规则引擎（LangGraph plan→gather→analyze→critic→synthesize），
  置信度为确定性规则计算，非 LLM 自报。
- 数据源：`tests.fakes.FakeProvider(mode="rich")` 注入（与既有测试
  同口径，24 个带价商品样本，source=fake）；本机 SHOPME_OFFLINE=1、
  无 SHOPME_API_KEY，未走真实 Shopme 网络。热点/playbook 来自本地
  种子库。证据文件中的 source=fake 即此口径，不冒充真实平台数据。
- 问题：「车载香氛现在价格战打得有多凶，降到多少钱就没利润」，
  模板 price_war，market=domestic，analysis_id=ana-d964cbfd00。
- 结果：置信度 0.92（高），证据链 7 条断言 / 6 条有引用（覆盖
  85.7%），证据 27 条（被引用 8 条，其余 19 条商品证据未被断言
  直接引用，列入 orphan 清单——价格带断言只引用前 5 条样本 ID，
  与既有 analyze_node 口径一致）。

## 文件清单

- `analysis-result.json`：完整分析结果（含 evidence_chain 与
  sensitivity_chart 新字段）。
- `evidence-chain.json`：结构化证据链（结论→断言→证据，含来源/
  工具/抓取时间/置信贡献与覆盖统计）。
- `sensitivity-chart.json`：本次分析的三变量敏感度。候选毛利率
  60.4%（售价 ¥189 / 种子成本 ¥20，成本为 demo_estimate 口径），
  三变量扫描范围内判定未翻转（flip_summary 为空，如实记录）。
- `sensitivity-flip-sample.json`：参数样本（售价 ¥100 / 成本 ¥60
  薄利润垫）演示翻转计算：售价 <¥80 进入 no_go 区、成本 >¥72
  翻转 no_go、退货率 >32% 翻转 no_go。
- `report.md` / `report.html` / `report.pdf`：三格式完整报告
  （结论/置信度构成/证据链/敏感度/Critic 质疑/下一步行动/口径）。
- `templates.json`：模板库列表（类目进入/竞品对比/价格战）。
- `run-summary.json`：运行摘要数字。

## PDF 口径

venv 无 reportlab / weasyprint / fontTools。`report.pdf` 为纯
Python 生成的纯文本排版 PDF（PDF 1.4，Type0 CID 字体
STSong-Light + UniGB-UCS2-H + ToUnicode CMap，10,069 字节）：
真实 PDF 结构（xref/trailer），文本可提取，但未嵌入字体文件，
渲染依赖阅读器内置 CJK 字体；精细排版请用 `report.html`
浏览器打印另存 PDF。口径已写入 PDF 页脚与报告末尾声明。
