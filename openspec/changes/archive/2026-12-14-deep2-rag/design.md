# Design: deep2-rag

## Context

基线（上一轮 deep-rag-eval，`docs/eval/rag-ab-report.md` 实测）：
14 条黄金集、30 条种子 playbook 隔离 DB；TF-IDF 与 embedding
Recall@5 同为 1.0、MRR 同为 0.9643；引用精度主口径 TF-IDF
0.2095 vs embedding 0.2（固定分母口径同为 0.2，差值为返回条数
口径效应）；embedding 未过达标门，默认保留 TF-IDF
（`DEFAULT_VECTOR_KIND="tfidf"`）。语义改写探针 8 条：TF-IDF
hit@5 0.625 / MRR 0.3688，embedding 0.875 / 0.6805。

证据卡英文泄漏点（grep 实测）：`AnalysisStudio.tsx` 证据卡区
直显 `ev.kind`、`ev.tool`、`ev.platform`、key_numbers 原始键
（`priced_count` 等）及 `JSON.stringify(ev.detail)` 原始 JSON；
key_numbers 键全集出自 `agents/analysis_chain.py` 的 `_ev` 调用
（median/p25/p75/min/max、total_score、verdict、margin_rate、
unit_profit、priced_count、price_cny、sales、shop、status、
blank_bands、sparse_bands、top3_share、concentration_basis、
distinct_shops、voc_status、velocity、heat、corroboration_score、
watchlist_matched、top_brand、top_sov、brand_count、scene、steps、
price_war_level、low_price_density、return_rate_est、seasonality、
cost_cny、cost_basis）。

## Decisions

1. **黄金集扩充口径**：保留原 14 条（gr-01..14，标注 subset=legacy
   供同口径对比），新增 gr-15 起 20+ 条，总数 ≥34。新增分布：
   选品、定价、客服政策、热点运营、物料 Listing、开店六域均有
   覆盖；查询类型含直述、同义改写（避开文档原词）、口语难查询
   （多意图/长句）、多期望用例（2 条期望 ≥5 条，引用精度上限
   随之解除）。期望以 seed id（pb-001..030）标注，沿用
   `_resolve_expected` 解析。探针集 8 条保持独立补充口径，不并入
   黄金集（避免达标门事后改口径），但扩充集内另设改写类用例。
2. **多 k 评测口径**：`rag_deep2.py` 复用 `multi_route_search`
   （limit=10）一次检索算 Recall@1/3/5、MRR（top10 首命中倒数秩）、
   引用精确率（top5 命中期望占比，分母=实际返回数，与上一轮主
   口径一致，另报固定分母对照）、token 成本（top5 上下文
   `estimate_tokens`，口径明示）。两路（tfidf/embedding）同集
   同参；隔离临时 DB + 种子 playbook 保证可复现（沿用 rag_ab
   的 setup_isolated_kb）。报告含与上一轮对比表（legacy 子集
   同口径 + 全集新口径双列）。
3. **证据标签单一事实源与接线边界**：后端注册表置于
   `knowledge.py`：`EVIDENCE_KEY_LABELS`（key_numbers 键→中文）、
   `EVIDENCE_KIND_LABELS`、`EVIDENCE_TOOL_LABELS`、
   `EVIDENCE_DETAIL_LABELS`（含嵌套键）、`EVIDENCE_VALUE_LABELS`
   （verdict/status/level 等枚举值→中文），及
   `label_evidence(ev)` 返回带 `kind_label`/`tool_label`/
   `key_number_labels`/`detail_labeled` 的副本。`analysis_chain.py`
   在 B 线文件边界外，本线不改；前端证据卡优先读 payload 标签
   字段，缺席时用与后端注册表逐项对齐的前端映射渲染，协调者
   合并时在 `_ev` 加一行 `**knowledge.label_evidence(...)` 即切
   到后端单一事实源（汇报中明示）。detail 展开层改为中文标签
   描述列表（嵌套对象递归标签化、数组逐项），不再直显 JSON；
   未知键兜底显示「其他指标」类中文占位而非英文原键（数据不丢：
   值仍展示，键名归入兜底标签并在测试中以注册表覆盖率守卫）。
4. **检索改进候选与定版规则**：逐项单变量 A/B（全集 + legacy
   子集双口径），Recall@5 或引用精度任一主指标下降即回退：
   (a) 同义词表扩充：热点（热搜/爆款/趋势词）、物料（主图/详情/
   素材/卖点图）、客服政策（退换货规则/运费险/七天无理由）、
   选品（爆款/蓝海词）等域词；
   (b) embedding 单独召回余弦下限 `EMBEDDING_MIN_COS` 由 0.03
   上调候选（0.1/0.2），抑制弱相关补满返回条数对引用精度的
   口径拖累；
   (c) 标题短语加权：查询 2-gram 在标题连续命中时重排加分。
   每项记录前后数字，有效保留、无效回退并写明。
5. **达标门复测**：扩充集上重跑达标门（embedding Recall@5 ≥
   TF-IDF 且引用精度不降）；结论与 `DEFAULT_VECTOR_KIND` 定版
   写入报告。默认切换仅当达标门在扩充集通过时执行，且同步更新
   knowledge.py 定版注释（注明新集口径与日期）。

## Risks

- 扩充集期望标注主观性：每条期望须能在 playbook 标题/步骤中找到
  依据，难查询期望以「最相关一条」为准，多期望仅用于确有两条
  直接相关时；报告逐用例列期望与命中，供复核。
- embedding 模型冷加载约 20s：评测预热单列，不计入延迟均值
  （沿用上一轮口径）。
- 前端映射与后端注册表漂移：后端测试以正则扫描 analysis_chain
  的 key_numbers 键全集断言注册表覆盖；前端映射与注册表逐项
  对齐并在汇报中给出 grep 清零证据。
