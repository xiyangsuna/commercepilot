# Tasks

- [x] 1.1 analysis_graph.py 纯函数：build_evidence_chain（结论→断言→证据、置信贡献口径、孤儿证据）、build_sensitivity_chart（三变量扫描、翻转点/翻转区、稳健度、无候选 null）
- [x] 1.2 模板库：ANALYSIS_TEMPLATES 三模板（类目进入/竞品对比/价格战：骨架+默认问题+证据清单）、apply_template、run_analysis template_id 合并计划
- [x] 1.3 报告导出：build_report_markdown / build_report_html / build_report_pdf（纯 Python PDF，内置 CJK 字体引用，口径明示）；synthesize 注入 evidence_chain 与 sensitivity_chart
- [x] 1.4 新增 analysis_deep_router.py：templates 列表/详情/apply、deep/start、evidence-chain、sensitivity-chart、export 三格式；旧记录现场重算、404 形状对齐
- [x] 1.5 前端 AnalysisStudio：模板选择一键填充+骨架预览、证据链 SVG 连线图（点击高亮）、敏感度多变量 Recharts 图（翻转区着色）、导出按钮（组件内 fetch 封装，端点未合并时本地回退明示）
- [x] 1.6 测试 test_analysis_deep.py：纯函数、路由、带模板集成、PDF 校验；全量测试全绿
- [x] 1.7 真实运行证据：规则引擎跑一次深度分析，证据链/敏感度/三格式报告落 backend/evidence/deep-analysis/ 并写口径 README
- [x] 1.8 openspec validate --strict 通过后 archive -y
