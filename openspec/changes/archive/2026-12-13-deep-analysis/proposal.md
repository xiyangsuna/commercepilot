# Proposal: deep-analysis 深度分析增强（证据链可视化/敏感度图表/报告导出/模板库）

## Why

深度分析已能产出结论、断言、证据、Critic 质疑与置信度，但呈现与复用
仍有四处断点（深度优化方案 §8）：

- 证据链只有表格：断言与证据的引用关系不可见，用户无法一眼看出
  「哪条结论靠哪几条证据撑、哪条是推测、哪条证据没人引用」。
- 敏感度只有售价一条曲线：成本与退货率扰动下结论何时翻转
  （「退货率超 X% 就别做」）没有数据与图。
- 报告不可带走：结论只能在页面看，无法导出完整报告给合伙人/存档。
- 每次分析从零写问题：类目进入、竞品对比、价格战三类高频经营问题
  没有调查计划骨架与证据清单可复用。

## What Changes

- 证据链结构化输出：分析结果新增 `evidence_chain`（结论节点 →
  断言节点 → 证据条目，含来源/工具/抓取时间/置信贡献；边列表与
  覆盖统计），前端以 SVG 连线图渲染（断言左列、证据右列，点击
  断言高亮其证据），不引入新重型库。
- 敏感度图表数据：新增 `sensitivity_chart`，对售价、拿货成本、
  退货率三变量做区间扫描，逐点给出单件利润、毛利率、结论判定
  （go/watch/no_go 代理规则明示）与稳健度；给出每变量的翻转点
  与翻转区。前端 Recharts 多变量切换折线图，翻转区以参考区着色。
- 报告导出：`GET /api/analysis/deep/{aid}/export?format=md|html|pdf`
  导出完整报告（结论/置信度构成/证据链/敏感度/Critic 质疑/下一步
  行动/数据口径）。Markdown 为完整文本版；HTML 为可打印版；
  PDF 为纯 Python 生成的纯文本排版 PDF（内置 CJK 字体引用
  STSong-Light，未嵌入字体文件，口径在报告与 UI 明示；venv 无
  reportlab/weasyprint，不假装富排版 PDF）。
- 分析模板库：类目进入（category_entry）、竞品对比
  （competitor_compare）、价格战（price_war）三模板，各含调查计划
  骨架（子问题+证据类型+标准）、默认问题集（`{keyword}` 占位）、
  证据清单（kind/说明/标准/取证工具）。前端模板选择一键填充问题
  并预览骨架与清单；带模板启动时计划合并模板子问题与证据清单。
- 新增路由模块 `backend/app/agents/analysis_deep_router.py`
  （`/api/analysis/deep/*`），由协调者在 main.py 合并 include；
  前端调用在 AnalysisStudio 组件内 fetch 封装，不改 api.ts。

## Impact

- Affected specs: deep-analysis（新增证据链结构化、敏感度图表、
  报告导出、模板库四项需求）。
- Affected code: `backend/app/agents/analysis_graph.py`（新增纯函数
  与 synthesize 注入、run_analysis 模板参数）、新增
  `backend/app/agents/analysis_deep_router.py`、
  `frontend/src/components/AnalysisStudio.tsx`（模板选择、证据链
  连线图、敏感度多变量图、导出按钮）。
- API 兼容：`POST /api/analysis/start` 响应保留既有字段，新增
  `evidence_chain`、`sensitivity_chart`、`template_id`；旧分析记录
  缺新字段时 deep 端点按存储结果现场重算，不报错。
- main.py 需新增一行 include_router（协调者合并，见模块汇报）。
