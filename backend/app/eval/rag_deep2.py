"""RAG 第二轮评测（deep2-rag）：扩充黄金集多 k 实测 + 达标门复测 + 改进 A/B。

黄金集：backend/eval/golden_retrieval_deep2.jsonl（43 条：legacy 14 +
deep2 新增 29，覆盖选品/定价/客服政策/热点运营/物料/开店，含改写、
难查询、多期望）。原 golden_retrieval.jsonl 不动（既有测试断言其
14 条口径），deep2 集为超集，legacy 子集供与上一轮同口径对比。

指标（每查询一次检索 limit=10）：Recall@1/3/5、MRR（top10 首命中
倒数秩）、引用精确率@5（主口径分母=实际返回数，另报固定分母 5
对照）、token 成本（top5 上下文 estimate_tokens 估算，非真实计费）、
延迟。两路（tfidf/embedding）同集同参；隔离临时 DB + 种子 playbook。

上一轮基线（docs/eval/rag-ab-report.md，14 条）：TF-IDF 与 embedding
Recall@5 同 1.0、MRR 同 0.9643；引用精度主口径 0.2095 vs 0.2；
embedding 未过达标门，默认 TF-IDF。

运行：python -m app.eval.rag_deep2（backend/ 下）
  --experiments  额外跑改进候选单变量 A/B（同义词扩充 / EMBEDDING_MIN_COS / 标题短语加权）
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ..services import knowledge
from .rag_ab import setup_isolated_kb

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_DIR = BACKEND_DIR.parent
DEEP2_GOLDEN = BACKEND_DIR / "eval" / "golden_retrieval_deep2.jsonl"
REPORT_PATH = REPO_DIR / "docs" / "eval" / "rag-deep2-report.md"
EVIDENCE_PATH = BACKEND_DIR / "evidence" / "deep2-rag" / "rag_deep2.json"

PREV_BASELINE = {
    "source": "docs/eval/rag-ab-report.md（2026-12-13，14 条黄金集）",
    "tfidf": {"recall_at_5": 1.0, "mrr": 0.9643, "citation_precision": 0.2095,
              "citation_precision_fixed": 0.2, "top1_hit_rate": 0.9286},
    "embedding": {"recall_at_5": 1.0, "mrr": 0.9643, "citation_precision": 0.2,
                  "citation_precision_fixed": 0.2, "top1_hit_rate": 0.9286},
    "gate": "embedding 未达标（引用精度 0.2 < 0.2095），默认保留 TF-IDF",
    "probe": {"tfidf_hit5": 0.625, "embedding_hit5": 0.875},
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def load_cases(path=None):
    p = Path(path) if path else DEEP2_GOLDEN
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _case_metrics(got_ids, expected, got_top5_texts):
    hit5 = len(set(got_ids[:5]) & expected)
    tok, method = knowledge.estimate_tokens("".join(got_top5_texts))
    return {
        "recall_at_1": knowledge.recall_at_k(got_ids, expected, 1),
        "recall_at_3": knowledge.recall_at_k(got_ids, expected, 3),
        "recall_at_5": knowledge.recall_at_k(got_ids, expected, 5),
        "rr": knowledge.reciprocal_rank(got_ids, expected),
        "precision5": knowledge.citation_precision(got_ids, expected, 5),
        "precision5_fixed": round(hit5 / 5, 4),
        "hit5": 1 if hit5 else 0,
        "top1": 1 if got_ids and got_ids[0] in expected else 0,
        "returned": len(got_ids[:5]),
        "context_tokens_top5": tok,
        "token_method": method,
    }


def _agg(rows):
    n = len(rows) or 1
    keys = ["recall_at_1", "recall_at_3", "recall_at_5", "rr", "precision5",
            "precision5_fixed", "hit5", "top1", "context_tokens_top5"]
    out = {k: round(sum(r[k] for r in rows) / n, 4) for k in keys}
    out["mrr"] = out.pop("rr")
    out["hit_rate5"] = out.pop("hit5")
    out["top1_hit_rate"] = out.pop("top1")
    out["citation_precision"] = out.pop("precision5")
    out["citation_precision_fixed"] = out.pop("precision5_fixed")
    out["avg_context_tokens"] = round(out.pop("context_tokens_top5"), 1)
    out["cases"] = len(rows)
    out["avg_returned"] = round(sum(r["returned"] for r in rows) / n, 2)
    return out


def run_kind(vector_kind, cases, playbooks):
    rows = []
    warmup_ms = None
    if cases and vector_kind == "embedding":
        t0 = time.perf_counter()
        knowledge.multi_route_search(q=cases[0]["query"], limit=5, vector_kind=vector_kind)
        warmup_ms = round((time.perf_counter() - t0) * 1000, 1)
    lat = []
    for case in cases:
        expected = knowledge._resolve_expected(case["expected_ids"], playbooks)
        t0 = time.perf_counter()
        got = knowledge.multi_route_search(q=case["query"], limit=10, vector_kind=vector_kind)
        lat.append(round((time.perf_counter() - t0) * 1000, 2))
        got_ids = [p["id"] for p in got]
        m = _case_metrics(got_ids, expected,
                          [knowledge._context_text(p) for p in got[:5]])
        rows.append({"id": case["id"], "query": case["query"],
                     "subset": case.get("subset"), "category": case.get("category"),
                     "qtype": case.get("qtype"),
                     "expected_ids": sorted(expected),
                     "expected_seed": case["expected_ids"],
                     "top5": got_ids[:5], "top10": got_ids[:10],
                     "actual_kind": got[0].get("_vector_kind") if got else None,
                     **m})
    def group(field):
        out = {}
        for r in rows:
            out.setdefault(r[field], []).append(r)
        return {k: _agg(v) for k, v in sorted(out.items())}
    return {
        "vector_kind": vector_kind,
        "actual_kind": rows[0]["actual_kind"] if rows else None,
        "all": _agg(rows),
        "legacy": _agg([r for r in rows if r["subset"] == "legacy"]),
        "deep2_new": _agg([r for r in rows if r["subset"] == "deep2"]),
        "by_category": group("category"),
        "by_qtype": group("qtype"),
        "latency": {"avg_ms": round(sum(lat) / (len(lat) or 1), 2),
                    "max_ms": max(lat) if lat else 0.0, "warmup_ms": warmup_ms},
        "token_method": rows[0]["token_method"] if rows else None,
        "rows": rows,
    }


def run_deep2(cases=None, playbooks=None):
    from .. import db
    cases = cases if cases is not None else load_cases()
    playbooks = playbooks if playbooks is not None else db.list_playbooks(limit=500)
    t = run_kind("tfidf", cases, playbooks)
    e = run_kind("embedding", cases, playbooks)
    degraded = e["actual_kind"] != "embedding"
    gate_recall = e["all"]["recall_at_5"] >= t["all"]["recall_at_5"]
    gate_prec = e["all"]["citation_precision"] >= t["all"]["citation_precision"]
    gate_pass = bool(gate_recall and gate_prec and not degraded)
    if degraded:
        conclusion = "embedding 不可用（降级 TF-IDF 明示），达标门不成立，默认保留 TF-IDF。"
    elif gate_pass:
        conclusion = ("embedding 在扩充集达标（Recall@5 不低于 TF-IDF 且引用精度不降），"
                      "默认向量路切为 embedding。")
    else:
        fails = []
        if not gate_recall:
            fails.append(f"Recall@5 {e['all']['recall_at_5']} < TF-IDF {t['all']['recall_at_5']}")
        if not gate_prec:
            fails.append(f"引用精度 {e['all']['citation_precision']} < TF-IDF {t['all']['citation_precision']}")
        conclusion = "embedding 在扩充集未达标（" + "；".join(fails) + "），默认保留 TF-IDF。"
    return {
        "generated_at": _now(), "cases": len(cases),
        "golden": str(DEEP2_GOLDEN.relative_to(REPO_DIR)),
        "prev_baseline": PREV_BASELINE,
        "tfidf": t, "embedding": e,
        "gate": {"recall_not_lower": gate_recall, "precision_not_lower": gate_prec,
                 "embedding_degraded": degraded, "pass": gate_pass,
                 "default_vector_kind": "embedding" if gate_pass else "tfidf"},
        "conclusion": conclusion,
        "method": "每查询一次检索 limit=10；Recall@1/3/5 与 MRR 同次产出；"
                  "引用精确率@5 主口径分母=实际返回数（与上一轮一致），固定分母 5 为对照；"
                  "token 成本=top5 上下文（标题+步骤）estimate_tokens 估算，非真实计费；"
                  "隔离临时 DB+种子 playbook；embedding 预热单列不计入延迟均值",
    }


# ---- 改进候选 A/B（单变量，数字定去留）----
SYNONYM_ADDITIONS = {
    "热搜": ["热点", "趋势"], "爆款": ["热点", "趋势品", "选品"],
    "主图": ["素材", "图片", "Listing"], "详情页": ["描述", "文案", "页面"],
    "素材": ["主图", "描述", "图片"], "图片": ["主图", "素材"],
    "赔付": ["赔偿", "退款", "人工"], "赔偿": ["赔付", "退款"],
    "运费险": ["退货", "运费"], "七天无理由": ["退货", "退换"],
    "差评": ["负向", "评论", "评价"], "吐槽": ["评论", "痛点", "抱怨"],
    "抱怨": ["痛点", "评论"], "提醒": ["报警", "监控"],
    "通知": ["报警", "提醒"], "降价": ["降幅", "价格", "竞品"],
    "真人": ["人工", "客服"], "机器人": ["智能客服", "Agent"],
    "划算": ["利润", "成本"], "运费": ["物流", "成本"],
    "保证金": ["入驻", "执照", "类目"], "材料": ["执照", "身份证"],
    "流量": ["SEO", "社媒", "广告"], "规格": ["参数", "筛选"],
    "筛选": ["规格", "对比"], "审核": ["人工审", "检查"],
    "批量": ["工业化", "流程"], "验证": ["PoC", "测试"],
}


def _summary(res):
    t, e = res["tfidf"]["all"], res["embedding"]["all"]
    return {"tfidf": {k: t[k] for k in ("recall_at_1", "recall_at_3", "recall_at_5",
                                        "mrr", "citation_precision", "avg_context_tokens")},
            "embedding": {k: e[k] for k in ("recall_at_1", "recall_at_3", "recall_at_5",
                                            "mrr", "citation_precision", "avg_context_tokens")},
            "gate_pass": res["gate"]["pass"]}


def run_experiments(cases=None, playbooks=None):
    """逐项单变量 A/B：基线 → 同义词扩充 → EMBEDDING_MIN_COS → 标题短语加权
    → 扩展词权重 → 相对分数截断。

    每项在「当前已保留配置」上叠加测试；任一路任一指标（R@1/3/5、MRR、
    引用精度）下降即回退。已定版落入 knowledge.py 的改进（标题加权、
    相对截断）先中和再测候选，避免双重叠加；结束恢复产品配置。
    """
    from .. import db
    cases = cases if cases is not None else load_cases()
    playbooks = playbooks if playbooks is not None else db.list_playbooks(limit=500)
    records = []
    # 中和已落地的产品改进，使基线 = 改进前代码
    _saved_boost = knowledge.TITLE_PHRASE_BOOST
    _orig_search = knowledge.multi_route_search
    _orig_kw = knowledge._keyword_score
    knowledge.TITLE_PHRASE_BOOST = 0.0

    def _no_cutoff_search(*args, **kwargs):
        kwargs.setdefault("score_cutoff_ratio", 0)
        return _orig_search(*args, **kwargs)

    knowledge.multi_route_search = _no_cutoff_search
    try:
        return _run_experiments_inner(cases, playbooks, records)
    finally:
        knowledge.TITLE_PHRASE_BOOST = _saved_boost
        knowledge.multi_route_search = _orig_search
        knowledge._keyword_score = _orig_kw


def _run_experiments_inner(cases, playbooks, records):
    base = run_deep2(cases, playbooks)
    records.append({"experiment": "baseline（改进前）", "kept": True,
                    "summary": _summary(base)})
    cur = base

    METRICS = ("recall_at_1", "recall_at_3", "recall_at_5", "mrr", "citation_precision")

    def judge(name, res, apply_fn, revert_fn, extra_guard=None):
        """定版规则：任一路任一指标（R@1/3/5、MRR、引用精度）下降即回退；
        无下降且至少一指标提升才保留。extra_guard 返回 (ok, 说明)。"""
        nonlocal cur
        b, a = _summary(cur), _summary(res)
        declines = [(kind, m, b[kind][m], a[kind][m])
                    for kind in ("tfidf", "embedding") for m in METRICS
                    if a[kind][m] < b[kind][m]]
        gains = [(kind, m, b[kind][m], a[kind][m])
                 for kind in ("tfidf", "embedding") for m in METRICS
                 if a[kind][m] > b[kind][m]]
        guard_ok, guard_note = (True, "") if extra_guard is None else extra_guard()
        kept = bool(not declines and gains and guard_ok)
        if kept:
            verdict = "保留：全指标无下降且有提升" + (f"；{guard_note}" if guard_note else "")
        elif declines:
            verdict = "回退：指标下降 " + "；".join(
                f"{k}.{m} {x}→{y}" for k, m, x, y in declines)
        elif not guard_ok:
            verdict = f"回退：护栏未过（{guard_note}）"
        else:
            verdict = "回退：无指标提升"
        records.append({"experiment": name, "kept": kept, "verdict": verdict,
                        "before": b, "after": a})
        if kept:
            cur = res
        else:
            revert_fn()
        return kept

    # (a) 同义词扩充
    saved_syn = {k: list(v) for k, v in knowledge.SYNONYMS.items()}

    def _revert_syn():
        knowledge.SYNONYMS.clear()
        knowledge.SYNONYMS.update({k: list(v) for k, v in saved_syn.items()})

    for k, v in SYNONYM_ADDITIONS.items():
        knowledge.SYNONYMS.setdefault(k, [])
        for s in v:
            if s not in knowledge.SYNONYMS[k]:
                knowledge.SYNONYMS[k].append(s)
    judge("同义词表扩充（热点/物料/客服政策/开店域词）", run_deep2(cases, playbooks),
          None, _revert_syn)

    # (b) EMBEDDING_MIN_COS 调优（护栏：语义改写探针 embedding hit@5 不得下降）
    from .rag_ab import PROBE_QUERIES

    def _probe_em():
        hits, rrs = [], []
        for case in PROBE_QUERIES:
            expected = knowledge._resolve_expected(case["expected_ids"], playbooks)
            got = knowledge.multi_route_search(q=case["query"], limit=10,
                                               vector_kind="embedding")
            ids = [p["id"] for p in got]
            hits.append(1 if set(ids[:5]) & expected else 0)
            rrs.append(knowledge.reciprocal_rank(ids, expected))
        n = len(hits) or 1
        return {"hit5": round(sum(hits) / n, 4), "mrr": round(sum(rrs) / n, 4)}

    probe_base = _probe_em()
    records.append({"experiment": f"探针基线（EMBEDDING_MIN_COS={knowledge.EMBEDDING_MIN_COS}）",
                    "kept": True, "probe_embedding": probe_base})
    saved_cos = knowledge.EMBEDDING_MIN_COS
    for cand in (0.1, 0.2, 0.35, 0.45):
        knowledge.EMBEDDING_MIN_COS = cand
        probe_now = _probe_em()

        def _guard(probe_now=probe_now):
            ok = probe_now["hit5"] >= probe_base["hit5"] and probe_now["mrr"] >= probe_base["mrr"]
            return ok, (f"探针 hit@5 {probe_base['hit5']}→{probe_now['hit5']}、"
                        f"MRR {probe_base['mrr']}→{probe_now['mrr']}")

        kept = judge(f"EMBEDDING_MIN_COS {saved_cos}→{cand}", run_deep2(cases, playbooks),
                     None, lambda: setattr(knowledge, "EMBEDDING_MIN_COS", saved_cos),
                     extra_guard=_guard)
        records[-1]["probe_embedding"] = probe_now
        if kept:
            saved_cos = cand
            probe_base = probe_now
    knowledge.EMBEDDING_MIN_COS = saved_cos

    # (c) 标题短语加权：查询 2-gram 在标题连续命中加分（经 _rerank_score 包装）
    orig_rerank = knowledge._rerank_score

    def boosted(p, kw_score, scene, market, scene_hint=""):
        return orig_rerank(p, kw_score, scene, market, scene_hint)

    # 标题加权需查询上下文，_rerank_score 无查询入参；改为包装 _keyword_score：
    orig_kw = knowledge._keyword_score

    def kw_boosted(p, terms, base_terms):
        score, routes = orig_kw(p, terms, base_terms)
        title = p.get("title", "")
        grams = [t for t in base_terms if len(t) == 2]
        hits = sum(1 for g in grams if g in title)
        if hits:
            score = round(score + 0.15 * hits, 4)
            if "title_phrase" not in routes:
                routes = routes + ["title_phrase"]
        return score, routes

    knowledge._keyword_score = kw_boosted
    judge("标题 2-gram 连续命中加权（+0.15/命中）", run_deep2(cases, playbooks),
          None, lambda: setattr(knowledge, "_keyword_score", orig_kw))
    title_kept = records[-1]["kept"]
    if not title_kept:
        knowledge._keyword_score = orig_kw

    # (d) 扩展词权重 0.5→0.7（同义词命中与原词命中差距缩小；gr-13 类排序）
    cur_kw = knowledge._keyword_score

    def kw_expanded_weight(p, terms, base_terms):
        title, steps, kws = knowledge._doc_text(p)
        doc_len = max(1.0, (len(title) + len(steps)) ** 0.5)
        score, routes = 0.0, []
        for t in terms:
            w = 1.0 if t in base_terms else 0.7
            hits = title.count(t) * 3 + kws.count(t) * 2 + steps.count(t)
            if hits:
                score += w * hits / doc_len
                routes.append("keyword" if t in base_terms else "rewrite")
        if title_kept:  # 与已保留的标题加权组合，避免后项覆盖前项
            hits = sum(1 for g in base_terms if len(g) == 2 and g in title)
            if hits:
                score = round(score + 0.15 * hits, 4)
                routes = routes + ["title_phrase"]
        return score, sorted(set(routes))

    knowledge._keyword_score = kw_expanded_weight
    judge("扩展词权重 0.5→0.7", run_deep2(cases, playbooks),
          None, lambda: setattr(knowledge, "_keyword_score", cur_kw))
    expanded_kept = records[-1]["kept"]
    if not expanded_kept:
        knowledge._keyword_score = cur_kw

    # (f) 相对分数截断：丢弃融合分 < 0.35×最高分 的弱尾结果（护栏同探针）
    orig_search = knowledge.multi_route_search

    def cutoff_search(*args, **kwargs):
        got = orig_search(*args, **kwargs)
        if not got:
            return got
        top = got[0].get("_score", 0.0)
        if top <= 0:
            return got
        kept_rows = [p for p in got if p.get("_score", 0.0) >= 0.35 * top]
        return kept_rows or got[:1]

    knowledge.multi_route_search = cutoff_search
    probe_cut = _probe_em()

    def _guard_cut():
        ok = probe_cut["hit5"] >= probe_base["hit5"] and probe_cut["mrr"] >= probe_base["mrr"]
        return ok, (f"探针 hit@5 {probe_base['hit5']}→{probe_cut['hit5']}、"
                    f"MRR {probe_base['mrr']}→{probe_cut['mrr']}")

    judge("相对分数截断（<0.35×最高分丢弃）", run_deep2(cases, playbooks),
          None, lambda: setattr(knowledge, "multi_route_search", orig_search),
          extra_guard=_guard_cut)
    cutoff_kept = records[-1]["kept"]
    records[-1]["probe_embedding"] = probe_cut
    if not cutoff_kept:
        knowledge.multi_route_search = orig_search
    return {"records": records, "final": _summary(cur),
            "final_config": {"embedding_min_cos": knowledge.EMBEDDING_MIN_COS,
                             "synonyms_added": {k: v for k, v in knowledge.SYNONYMS.items()
                                                if k in SYNONYM_ADDITIONS},
                             "title_boost_kept": title_kept,
                             "expanded_weight_kept": expanded_kept,
                             "relative_cutoff_kept": cutoff_kept}}


def render_report(result, experiments=None, kb_info=None):
    t, e = result["tfidf"], result["embedding"]
    prev = result["prev_baseline"]
    L = ["# RAG 第二轮评测报告：扩充黄金集多 k 实测与达标门复测", "",
         f"- 生成时间：{result['generated_at']}",
         f"- 黄金检索集：`{result['golden']}`（{result['cases']} 条：legacy 14 + deep2 新增 29；"
         "选品 9 / 客服政策 8 / 热点运营 8 / 定价 6 / 物料 6 / 开店 6；改写 8、难查询 5、多期望 6）",
         f"- 知识库口径：{(kb_info or {}).get('db', '隔离临时 DB（种子 playbook）')}，playbook {(kb_info or {}).get('playbooks', '—')} 条",
         f"- token 成本口径：{t['token_method']}（top5 上下文标题+步骤估算，非真实计费）",
         "", "## 与上一轮对比（legacy 14 条同口径）", "",
         "| 指标 | 上轮 TF-IDF | 本轮 TF-IDF（legacy） | 上轮 embedding | 本轮 embedding（legacy） |",
         "|---|---|---|---|---|",
         f"| Recall@5 | {prev['tfidf']['recall_at_5']} | {t['legacy']['recall_at_5']} | {prev['embedding']['recall_at_5']} | {e['legacy']['recall_at_5']} |",
         f"| MRR | {prev['tfidf']['mrr']} | {t['legacy']['mrr']} | {prev['embedding']['mrr']} | {e['legacy']['mrr']} |",
         f"| 引用精确率@5 | {prev['tfidf']['citation_precision']} | {t['legacy']['citation_precision']} | {prev['embedding']['citation_precision']} | {e['legacy']['citation_precision']} |",
         f"| Top1 命中率 | {prev['tfidf']['top1_hit_rate']} | {t['legacy']['top1_hit_rate']} | {prev['embedding']['top1_hit_rate']} | {e['legacy']['top1_hit_rate']} |",
         "", f"上一轮结论：{prev['gate']}。上轮语义改写探针 hit@5：TF-IDF {prev['probe']['tfidf_hit5']} vs embedding {prev['probe']['embedding_hit5']}（探针不参与达标门）。",
         "", "## 扩充集全集指标（43 条）", "",
         "| 指标 | TF-IDF | embedding | 差值（emb−tfidf） |", "|---|---|---|---|"]
    for label, key in [("Recall@1", "recall_at_1"), ("Recall@3", "recall_at_3"),
                       ("Recall@5", "recall_at_5"), ("MRR（top10）", "mrr"),
                       ("引用精确率@5（分母=实际返回数）", "citation_precision"),
                       ("引用精确率@5（固定分母 5）", "citation_precision_fixed"),
                       ("Top1 命中率", "top1_hit_rate"), ("命中率@5", "hit_rate5"),
                       ("平均返回条数（top5 内）", "avg_returned"),
                       ("平均上下文 token/查询（top5）", "avg_context_tokens")]:
        L.append(f"| {label} | {t['all'][key]} | {e['all'][key]} | {round(e['all'][key] - t['all'][key], 4)} |")
    L += [f"| 平均查询延迟 ms | {t['latency']['avg_ms']} | {e['latency']['avg_ms']} | — |",
          f"| embedding 预热 ms（不计入均值） | — | {e['latency']['warmup_ms']} | — |",
          "", "## 分场景与分查询类型（Recall@5 / 引用精确率）", "",
          "| 分组 | 条数 | TF-IDF R@5 | emb R@5 | TF-IDF 精度 | emb 精度 |", "|---|---|---|---|---|---|"]
    for name, src in [("场景", "by_category"), ("查询类型", "by_qtype")]:
        for k in t[src]:
            L.append(f"| {name}·{k} | {t[src][k]['cases']} | {t[src][k]['recall_at_5']} | "
                     f"{e[src][k]['recall_at_5']} | {t[src][k]['citation_precision']} | "
                     f"{e[src][k]['citation_precision']} |")
    L += ["", "## 达标门复测（扩充集）", "",
          f"- Recall@5 不低于 TF-IDF：{'是' if result['gate']['recall_not_lower'] else '否'}",
          f"- 引用精度不降：{'是' if result['gate']['precision_not_lower'] else '否'}",
          f"- embedding 是否降级：{'是' if result['gate']['embedding_degraded'] else '否'}",
          f"- **结论：{result['conclusion']}**",
          f"- 默认向量路定版：`DEFAULT_VECTOR_KIND = \"{result['gate']['default_vector_kind']}\"`"]
    if experiments:
        L += ["", "## 检索改进 A/B（单变量，数字定去留）", ""]
        for r in experiments["records"]:
            L.append(f"### {r['experiment']}")
            if "before" in r:
                for kind in ("tfidf", "embedding"):
                    b, a = r["before"][kind], r["after"][kind]
                    L.append(f"- {kind}：Recall@1 {b['recall_at_1']}→{a['recall_at_1']}，"
                             f"Recall@5 {b['recall_at_5']}→{a['recall_at_5']}，"
                             f"MRR {b['mrr']}→{a['mrr']}，引用精度 {b['citation_precision']}→{a['citation_precision']}")
                L.append(f"- 判定：{r['verdict']}")
                if r.get("probe_embedding"):
                    L.append(f"- 探针（embedding）：hit@5 {r['probe_embedding']['hit5']}、"
                             f"MRR {r['probe_embedding']['mrr']}")
            elif r.get("probe_embedding"):
                L.append(f"- 探针（embedding）：hit@5 {r['probe_embedding']['hit5']}、"
                         f"MRR {r['probe_embedding']['mrr']}")
            else:
                L.append(f"- 基线：TF-IDF R@5 {r['summary']['tfidf']['recall_at_5']} / 精度 "
                         f"{r['summary']['tfidf']['citation_precision']}；embedding R@5 "
                         f"{r['summary']['embedding']['recall_at_5']} / 精度 "
                         f"{r['summary']['embedding']['citation_precision']}")
        fc = experiments["final_config"]
        L.append(f"- 定版配置：EMBEDDING_MIN_COS={fc['embedding_min_cos']}；"
                 f"同义词新增 {len(fc['synonyms_added'])} 键；标题加权保留={fc['title_boost_kept']}；"
                 f"扩展词权重 0.7 保留={fc.get('expanded_weight_kept')}；"
                 f"相对分数截断保留={fc.get('relative_cutoff_kept')}")
    L += ["", "## 逐用例明细", "",
          "| 用例 | 场景/类型 | 查询 | 期望 | TF-IDF R@5/RR/精度 | emb R@5/RR/精度 |",
          "|---|---|---|---|---|---|"]
    erows = {r["id"]: r for r in e["rows"]}
    for r in t["rows"]:
        x = erows[r["id"]]
        L.append(f"| {r['id']} | {r['category']}/{r['qtype']} | {r['query']} | "
                 f"{','.join(r['expected_seed'])} | {r['recall_at_5']}/{r['rr']}/{r['precision5']} | "
                 f"{x['recall_at_5']}/{x['rr']}/{x['precision5']} |")
    L += ["", "## 口径与限制", "", f"- {result['method']}。",
          "- 期望标注以 playbook 标题/步骤可溯源为准；多期望仅用于两条均直接相关时。",
          "- 原 golden_retrieval.jsonl（14 条）保留不动（既有测试断言其口径）；deep2 集为超集，"
          "协调者可后续将默认评测集切换至 deep2 并同步更新 test_rag_embedding 的 14 条断言。",
          "- 原始数据：`backend/evidence/deep2-rag/rag_deep2.json`。", ""]
    return "\n".join(L)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="RAG 第二轮评测（deep2-rag）")
    ap.add_argument("--experiments", action="store_true", help="跑改进候选 A/B 并按数字定版")
    ap.add_argument("--report", default=str(REPORT_PATH))
    ap.add_argument("--evidence", default=str(EVIDENCE_PATH))
    args = ap.parse_args(argv)
    kb_info = setup_isolated_kb()
    experiments = run_experiments() if args.experiments else None
    result = run_deep2()
    result["kb"] = kb_info
    if experiments:
        result["experiments"] = experiments
    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = Path(args.report)
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(render_report(result, experiments, kb_info), encoding="utf-8")
    print(json.dumps({"cases": result["cases"], "gate": result["gate"],
                      "tfidf": {k: result["tfidf"]["all"][k] for k in
                                ("recall_at_1", "recall_at_3", "recall_at_5", "mrr",
                                 "citation_precision", "avg_context_tokens")},
                      "embedding": {k: result["embedding"]["all"][k] for k in
                                    ("recall_at_1", "recall_at_3", "recall_at_5", "mrr",
                                     "citation_precision", "avg_context_tokens")},
                      "conclusion": result["conclusion"]}, ensure_ascii=False, indent=1))
    if experiments:
        for r in experiments["records"]:
            print(r["experiment"], "→", r.get("verdict", "基线"))
    print(f"报告: {rep}\n证据: {ev}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
