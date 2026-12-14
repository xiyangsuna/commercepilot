"""RAG 向量路 A/B：TF-IDF 轻量向量 vs embedding 模型向量（deep-rag-eval）。

同一黄金检索集（eval/golden_retrieval.jsonl）、同一知识库、同一融合
参数（Rewrite/重排序/向量权重全开），仅向量来源不同。指标：
Recall@5、MRR（返回列表内首个期望命中的倒数秩均值）、引用精度
（top5 命中期望占比）、Top1 命中率、平均查询延迟。

达标门（OpenSpec knowledge-base「向量路 A/B 达标门」）：embedding 的
Recall@5 不低于 TF-IDF 且引用精度不降 → 可切默认；否则保留 TF-IDF。

运行：python -m app.eval.rag_ab（在 backend/ 下，venv 已装 fastembed 时
embedding 路真实运行；不可用时如实记录降级并给出未达标结论）。
默认用隔离临时 DB + 种子 playbook，保证可复现口径；--live-db 改用
当前 COMMERCEPILOT_DB_PATH 指向的库。
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ..services import knowledge
from .ab import paired_bootstrap

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_DIR = BACKEND_DIR.parent
REPORT_PATH = REPO_DIR / "docs" / "eval" / "rag-ab-report.md"
EVIDENCE_PATH = BACKEND_DIR / "evidence" / "deep-rag-eval" / "rag_ab.json"


def _now():
    return datetime.now(timezone.utc).isoformat()


def setup_isolated_kb() -> dict:
    """隔离临时 DB + 种子 playbook，返回知识库概况（可复现 A/B 口径）。"""
    tmp = tempfile.mkdtemp(prefix="rag-ab-")
    os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "rag_ab.db")
    os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
    from .. import db
    db.init_db()
    load = knowledge.load_seed_playbooks()
    return {"db": "隔离临时 DB（种子 playbook）", "seed_load": load,
            "playbooks": db.playbook_count()}


# 语义改写探针（补充证据，不参与达标门）：查询刻意避开文档原词，
# 检验词面不重叠时的语义召回——TF-IDF 的结构性弱项、embedding 的预期强项。
PROBE_QUERIES = [
    {"id": "probe-01", "query": "客人想把东西寄回来不想要了，先安慰他再给处理办法", "expected_ids": ["pb-016"]},
    {"id": "probe-02", "query": "同行偷偷降价了要第一时间知道", "expected_ids": ["pb-008"]},
    {"id": "probe-03", "query": "看看买家都在抱怨什么来决定卖什么", "expected_ids": ["pb-002"]},
    {"id": "probe-04", "query": "新店刚开张先把店铺基础配置弄好再卖货", "expected_ids": ["pb-019"]},
    {"id": "probe-05", "query": "自己建网站卖东西怎么让搜索引擎搜到", "expected_ids": ["pb-013"]},
    {"id": "probe-06", "query": "机器人先弄懂客人想干嘛，搞不定再转真人", "expected_ids": ["pb-014"]},
    {"id": "probe-07", "query": "卖一件到底能赚多少钱要把各种费用都扣掉", "expected_ids": ["pb-007"]},
    {"id": "probe-08", "query": "差评突然变多了要赶紧提醒我", "expected_ids": ["pb-024"]},
]


def run_paraphrase_probe(k: int = 5) -> dict:
    """语义改写探针：两路同口径跑探针集，报 hit@k 与 MRR（补充证据）。"""
    from .. import db
    playbooks = db.list_playbooks(limit=500)
    rows = []
    for case in PROBE_QUERIES:
        expected = knowledge._resolve_expected(case["expected_ids"], playbooks)
        row = {"id": case["id"], "query": case["query"],
               "expected_ids": sorted(expected)}
        for kind in ("tfidf", "embedding"):
            got = knowledge.multi_route_search(
                q=case["query"], limit=max(k, 10), vector_kind=kind)
            got_ids = [p["id"] for p in got]
            row[f"hit_{kind}"] = 1 if set(got_ids[:k]) & expected else 0
            row[f"rr_{kind}"] = knowledge.reciprocal_rank(got_ids, expected)
            row[f"top5_{kind}"] = got_ids[:k]
            row[f"actual_kind_{kind}"] = got[0].get("_vector_kind") if got else None
        rows.append(row)
    n = len(rows) or 1
    return {
        "cases": len(rows),
        "note": "补充探针，不参与达标门；查询避开文档原词，检验语义召回",
        "tfidf": {"hit_rate": round(sum(r["hit_tfidf"] for r in rows) / n, 4),
                  "mrr": round(sum(r["rr_tfidf"] for r in rows) / n, 4)},
        "embedding": {"hit_rate": round(sum(r["hit_embedding"] for r in rows) / n, 4),
                      "mrr": round(sum(r["rr_embedding"] for r in rows) / n, 4)},
        "rows": rows,
    }


def run_vector_ab(k: int = 5) -> dict:
    """跑 TF-IDF vs embedding 两路并判定达标门。调用前需备好知识库 DB。"""
    import time as _time
    _t0 = _time.perf_counter()
    status = knowledge.embedding_status()
    model_load_ms = round((_time.perf_counter() - _t0) * 1000, 1)
    r_tfidf = knowledge.evaluate_retrieval(k=k, vector_kind="tfidf")
    r_emb = knowledge.evaluate_retrieval(k=k, vector_kind="embedding")
    emb_actual = r_emb["config"]["vector_kind_actual"]
    degraded = emb_actual != "embedding"
    by_id_emb = {d["id"]: d for d in r_emb["details"]}
    pairs = []
    for d in r_tfidf["details"]:
        e = by_id_emb.get(d["id"], {})
        pairs.append({
            "id": d["id"], "query": d["query"], "scene": d["scene"],
            "recall_tfidf": d[f"recall_at_{k}"], "recall_embedding": e.get(f"recall_at_{k}", 0.0),
            "rr_tfidf": d["reciprocal_rank"], "rr_embedding": e.get("reciprocal_rank", 0.0),
            "precision_tfidf": d["citation_precision"],
            "precision_embedding": e.get("citation_precision", 0.0),
            "latency_tfidf_ms": d["latency_ms"],
            "latency_embedding_ms": e.get("latency_ms", 0.0),
            "expected_ids": d["expected_ids"],
            "top5_tfidf": d["retrieved_ids"], "top5_embedding": e.get("retrieved_ids", []),
        })
    boot_recall = paired_bootstrap(
        [round(p["recall_embedding"] - p["recall_tfidf"], 4) for p in pairs])
    boot_mrr = paired_bootstrap(
        [round(p["rr_embedding"] - p["rr_tfidf"], 4) for p in pairs])
    gate_recall = r_emb[f"recall_at_{k}"] >= r_tfidf[f"recall_at_{k}"]
    gate_precision = r_emb["citation_precision"] >= r_tfidf["citation_precision"]
    gate_pass = bool(gate_recall and gate_precision and not degraded)
    fixed_t = _fixed_precision(pairs, "tfidf", k)
    fixed_e = _fixed_precision(pairs, "embedding", k)
    diagnosis = (
        f"诊断：Recall@{k} 与 MRR 两路数值见指标表；引用精度主口径分母为实际返回条数，"
        f"固定分母 k={k} 对照口径下 TF-IDF={fixed_t}、embedding={fixed_e}。"
        "若主口径精度差仅来自返回条数差异（某用例 TF-IDF 返回不足 k 条而 embedding "
        "补满），则该差异为口径效应而非相关性退化——但达标门按既定主口径判定，"
        "不事后改口径放行；语义改写探针（补充证据）用于判断扩充黄金集后是否复测切换。")
    if degraded:
        conclusion = ("embedding 路不可用（已降级 TF-IDF 明示），A/B 无法成立，"
                      "默认保留 TF-IDF；待模型/依赖可用后重跑本报告再定版。")
    elif gate_pass:
        conclusion = ("embedding 达标（Recall@5 不低于 TF-IDF 且引用精度不降），"
                      "默认向量路切为 embedding（DEFAULT_VECTOR_KIND=embedding），"
                      "TF-IDF 路保留可切换。")
    else:
        fails = []
        if not gate_recall:
            fails.append(f"Recall@5 {r_emb[f'recall_at_{k}']} < TF-IDF {r_tfidf[f'recall_at_{k}']}")
        if not gate_precision:
            fails.append(f"引用精度 {r_emb['citation_precision']} < TF-IDF {r_tfidf['citation_precision']}")
        conclusion = ("embedding 未达标（" + "；".join(fails) + "），"
                      "默认保留 TF-IDF，embedding 路保留可切换（EMBEDDING_ENABLED=1）。")
    return {
        "generated_at": _now(), "k": k, "cases": r_tfidf["cases"],
        "embedding_status": status,
        "tfidf": {key: r_tfidf[key] for key in
                  (f"recall_at_{k}", "mrr", "hit_rate", "citation_precision",
                   "top1_hit_rate", "latency", "config")},
        "embedding": {key: r_emb[key] for key in
                      (f"recall_at_{k}", "mrr", "hit_rate", "citation_precision",
                       "top1_hit_rate", "latency", "config")},
        "paired_bootstrap": {"recall_embedding_minus_tfidf": boot_recall,
                             "mrr_embedding_minus_tfidf": boot_mrr},
        "gate": {"recall_not_lower": gate_recall,
                 "precision_not_lower": gate_precision,
                 "embedding_degraded": degraded,
                 "pass": gate_pass,
                 "fixed_precision_tfidf": fixed_t,
                 "fixed_precision_embedding": fixed_e,
                 "default_vector_kind": "embedding" if gate_pass else "tfidf"},
        "model_load_ms": model_load_ms,
        "diagnosis": diagnosis,
        "conclusion": conclusion,
        "pairs": pairs,
        "method": "同一 golden 检索集/同一知识库/同一融合参数，仅向量来源不同；"
                  "MRR=返回列表（top10）内首个期望命中的倒数秩均值；"
                  "引用精度=top5 命中期望占比（每查询 1 条期望时上限 0.2）；"
                  "延迟为墙钟毫秒，embedding 预热（模型加载+索引构建）单列不计入均值；"
                  "配对 bootstrap 固定种子 2000 次重采样，95% CI 不含 0 判显著",
    }


def _fixed_precision(pairs, kind, k):
    """固定分母引用精度：top-k 命中数 / k 的均值（对照口径，消除返回条数差异的影响）。"""
    if not pairs:
        return 0.0
    vals = [len(set(p[f"top5_{kind}"]) & set(p["expected_ids"])) / k for p in pairs]
    return round(sum(vals) / len(vals), 4)


def render_report(result: dict, kb_info: dict = None) -> str:
    k = result["k"]
    t, e = result["tfidf"], result["embedding"]
    gate = result["gate"]
    st = result["embedding_status"]
    lines = [
        "# RAG 向量路 A/B 报告：TF-IDF vs embedding",
        "",
        f"- 生成时间：{result['generated_at']}",
        f"- 黄金检索集：`backend/eval/golden_retrieval.jsonl`（{result['cases']} 条）",
        f"- 知识库口径：{(kb_info or {}).get('db', '当前 DB')}，playbook "
        f"{(kb_info or {}).get('playbooks', '—')} 条",
        f"- embedding 状态：{'可用' if st['available'] else '不可用'}"
        f"（模型 {st['model']}，索引目录 `{st['index_dir']}`"
        + (f"，原因：{st['reason']}" if st.get("reason") else "") + "）",
        "- 融合口径：关键词 + Query Rewrite + 向量路 + 重排序全开，向量权重 2.0，仅向量来源不同",
        "",
        "## 指标对比",
        "",
        "| 指标 | TF-IDF | embedding | 差值（emb − tfidf） |",
        "|---|---|---|---|",
        f"| Recall@{k} | {t[f'recall_at_{k}']} | {e[f'recall_at_{k}']} | "
        f"{round(e[f'recall_at_{k}'] - t[f'recall_at_{k}'], 4)} |",
        f"| MRR（top10） | {t['mrr']} | {e['mrr']} | {round(e['mrr'] - t['mrr'], 4)} |",
        f"| 引用精度（top{k}，分母=实际返回数） | {t['citation_precision']} | {e['citation_precision']} | "
        f"{round(e['citation_precision'] - t['citation_precision'], 4)} |",
        f"| 引用精度（固定分母 k={k}，对照口径） | {_fixed_precision(result['pairs'], 'tfidf', k)} | "
        f"{_fixed_precision(result['pairs'], 'embedding', k)} | — |",
        f"| Top1 命中率 | {t['top1_hit_rate']} | {e['top1_hit_rate']} | "
        f"{round(e['top1_hit_rate'] - t['top1_hit_rate'], 4)} |",
        f"| 命中率（top{k}） | {t['hit_rate']} | {e['hit_rate']} | "
        f"{round(e['hit_rate'] - t['hit_rate'], 4)} |",
        f"| 平均查询延迟 ms | {t['latency']['avg_ms_per_query']} | "
        f"{e['latency']['avg_ms_per_query']} | — |",
        f"| 预热 ms（索引构建/首查） | — | {e['latency'].get('warmup_ms')} | — |",
        f"| 模型加载 ms（本进程实测，缓存命中时含 ONNX 初始化） | — | "
        f"{result.get('model_load_ms')} | — |",
        "",
        "## 达标门判定",
        "",
        f"- Recall@{k} 不低于 TF-IDF：{'是' if gate['recall_not_lower'] else '否'}",
        f"- 引用精度不降：{'是' if gate['precision_not_lower'] else '否'}",
        f"- embedding 是否降级运行：{'是（实际跑的是 TF-IDF）' if gate['embedding_degraded'] else '否'}",
        f"- **结论：{result['conclusion']}**",
        f"- {result.get('diagnosis', '')}",
        f"- 默认向量路定版：`DEFAULT_VECTOR_KIND = \"{gate['default_vector_kind']}\"`",
        "",
        "## 配对统计（bootstrap 95% CI）",
        "",
        f"- Recall@{k} 差值：均值 {result['paired_bootstrap']['recall_embedding_minus_tfidf']['mean_diff']}，"
        f"CI {result['paired_bootstrap']['recall_embedding_minus_tfidf']['ci95']}，"
        f"{result['paired_bootstrap']['recall_embedding_minus_tfidf']['conclusion']}",
        f"- MRR 差值：均值 {result['paired_bootstrap']['mrr_embedding_minus_tfidf']['mean_diff']}，"
        f"CI {result['paired_bootstrap']['mrr_embedding_minus_tfidf']['ci95']}，"
        f"{result['paired_bootstrap']['mrr_embedding_minus_tfidf']['conclusion']}",
        "",
        f"## 逐用例配对（{result['cases']} 条）",
        "",
        f"| 用例 | 查询 | Recall@{k} TF-IDF | Recall@{k} emb | RR TF-IDF | RR emb | 精度 TF-IDF | 精度 emb |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in result["pairs"]:
        lines.append(
            f"| {p['id']} | {p['query']} | {p['recall_tfidf']} | {p['recall_embedding']} | "
            f"{p['rr_tfidf']} | {p['rr_embedding']} | {p['precision_tfidf']} | "
            f"{p['precision_embedding']} |")
    probe = result.get("paraphrase_probe")
    if probe:
        lines += [
            "",
            "## 语义改写探针（补充证据，不参与达标门）",
            "",
            f"探针集 {probe['cases']} 条：查询刻意避开文档原词（如「客人想把东西寄回来"
            "不想要了」→ 退货话术 playbook），检验词面不重叠时的语义召回。",
            "",
            "| 路径 | hit@5 | MRR |",
            "|---|---|---|",
            f"| TF-IDF | {probe['tfidf']['hit_rate']} | {probe['tfidf']['mrr']} |",
            f"| embedding | {probe['embedding']['hit_rate']} | {probe['embedding']['mrr']} |",
            "",
            "| 探针 | 查询 | TF-IDF hit/RR | embedding hit/RR |",
            "|---|---|---|---|",
        ]
        for r in probe["rows"]:
            lines.append(
                f"| {r['id']} | {r['query']} | {r['hit_tfidf']}/{r['rr_tfidf']} | "
                f"{r['hit_embedding']}/{r['rr_embedding']} |")
        lines += [
            "",
            "探针结论（补充）：见上表数值。探针不改达标门结论——达标门按 "
            "OpenSpec 以黄金检索集为准；探针用于判断黄金集扩充后是否值得复测切换。",
        ]
    lines += [
        "",
        "## 口径与限制",
        "",
        f"- {result['method']}。",
        "- 黄金集仅 14 条、每条 1 条期望，引用精度上限 0.2；小样本下 CI 宽，"
        "结论以达标门规则为准，不夸大显著性。",
        "- embedding 文档向量持久化于 `backend/data/models/embedding_index.npz`"
        "（gitignore 覆盖），按内容哈希增量更新；模型文件同目录缓存，约 91MB。",
        "- 原始数据：`backend/evidence/deep-rag-eval/rag_ab.json`。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="RAG 向量路 A/B（TF-IDF vs embedding）")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--live-db", action="store_true",
                    help="用当前 DB（默认隔离临时 DB + 种子 playbook）")
    ap.add_argument("--report", default=str(REPORT_PATH))
    ap.add_argument("--evidence", default=str(EVIDENCE_PATH))
    args = ap.parse_args(argv)
    kb_info = {"db": "当前 DB（--live-db）"} if args.live_db else setup_isolated_kb()
    if args.live_db:
        from .. import db
        kb_info["playbooks"] = db.playbook_count()
    result = run_vector_ab(k=args.k)
    result["paraphrase_probe"] = run_paraphrase_probe(k=args.k)
    result["kb"] = kb_info
    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = Path(args.report)
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(render_report(result, kb_info), encoding="utf-8")
    print(json.dumps({"gate": result["gate"],
                      "tfidf": {kk: result["tfidf"][kk] for kk in
                                (f"recall_at_{args.k}", "mrr", "citation_precision")},
                      "embedding": {kk: result["embedding"][kk] for kk in
                                    (f"recall_at_{args.k}", "mrr", "citation_precision")},
                      "conclusion": result["conclusion"]}, ensure_ascii=False, indent=1))
    print(f"报告: {rep}\n证据: {ev}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
