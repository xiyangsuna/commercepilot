"""A/B 同口径对比（v0.3 第二批集成，Boss JD「A/B 实验」能力项）。

同一黄金检索集（eval/golden_retrieval.jsonl）、同一知识库、同一指标口径下
对比两个检索配置版本：
- 变体 A（当前实现）：Query Rewrite 开 + 重排序开；
- 变体 B（对照）：按 b_mode 关闭 Rewrite（no_rewrite）/ 关闭重排序（no_rerank）
  / 两者都关（plain），经 knowledge 参数注入，不改默认行为。

统计：逐用例配对差异（recall@k 与 hit），配对 bootstrap（固定随机种子，
确定性可复现）给出 95% 置信区间；CI 不含 0 判显著。逐场景（套件）报
hit_rate 差异。离线确定性，无网络。
"""
import random

from ..services import knowledge

B_MODES = {
    "no_rewrite": {"use_rewrite": False, "use_rerank": True, "use_vector": True,
                   "label": "关 Query Rewrite（重排序+向量开）"},
    "no_rerank": {"use_rewrite": True, "use_rerank": False, "use_vector": True,
                  "label": "关重排序（Rewrite+向量开）"},
    "no_vector": {"use_rewrite": True, "use_rerank": True, "use_vector": False,
                  "label": "关 TF-IDF 向量路（Rewrite+重排序开）"},
    "plain": {"use_rewrite": False, "use_rerank": False, "use_vector": True,
              "label": "关 Rewrite+重排序（向量开）"},
    "v02_baseline": {"use_rewrite": False, "use_rerank": False, "use_vector": False,
                     "label": "v0.2 基线（仅关键词）"},
}
DEFAULT_SEED = 20261213
DEFAULT_BOOT = 2000


def paired_bootstrap(diffs, n_boot=DEFAULT_BOOT, seed=DEFAULT_SEED):
    """配对 bootstrap：对逐用例差异重采样，返回均值差异与 95% CI（确定性）。

    diffs: [a_i - b_i]。固定种子 → 同输入同输出（测试锁定）。
    """
    diffs = list(diffs)
    n = len(diffs)
    if n == 0:
        return {"n": 0, "mean_diff": None, "ci95": [None, None],
                "significant": False, "conclusion": "无样本，无法判定"}
    mean_diff = round(sum(diffs) / n, 4)
    rng = random.Random(seed)
    boot_means = []
    for _ in range(max(1, n_boot)):
        sample = [diffs[rng.randrange(n)] for _ in range(n)]
        boot_means.append(sum(sample) / n)
    boot_means.sort()
    lo = boot_means[int(0.025 * len(boot_means))]
    hi = boot_means[min(len(boot_means) - 1, int(0.975 * len(boot_means)))]
    ci = [round(lo, 4), round(hi, 4)]
    significant = ci[0] > 0 or ci[1] < 0
    if significant:
        conclusion = "显著（95% CI 不含 0）"
    elif mean_diff == 0:
        conclusion = "不显著（差异为 0）"
    else:
        conclusion = "不显著（95% CI 含 0，小样本下证据不足）"
    return {"n": n, "mean_diff": mean_diff, "ci95": ci,
            "significant": significant, "conclusion": conclusion,
            "n_boot": n_boot, "seed": seed}


def _variant(k, cfg):
    return knowledge.evaluate_retrieval(k=k, use_rewrite=cfg["use_rewrite"],
                                        use_rerank=cfg["use_rerank"],
                                        use_vector=cfg.get("use_vector", True))


def ab_compare(k=5, b_mode="no_rewrite", n_boot=DEFAULT_BOOT, seed=DEFAULT_SEED):
    """A/B 同口径对比入口（供 eval/router GET /api/eval/ab 调用）。

    返回逐套件（场景）hit_rate 差异、配对 bootstrap CI 与显著性结论，
    以及两变体的 token 成本对照（同口径）。
    """
    if b_mode not in B_MODES:
        raise ValueError(f"未知 b_mode: {b_mode}（可选 {sorted(B_MODES)}）")
    cfg_a = {"use_rewrite": True, "use_rerank": True, "use_vector": True}
    cfg_b = B_MODES[b_mode]
    ra = _variant(k, cfg_a)
    rb = _variant(k, cfg_b)
    by_id_b = {d["id"]: d for d in rb["details"]}
    pairs = []
    for da in ra["details"]:
        db_ = by_id_b.get(da["id"], {})
        pairs.append({
            "id": da["id"], "query": da["query"], "scene": da["scene"],
            "recall_a": da[f"recall_at_{k}"], "recall_b": db_.get(f"recall_at_{k}", 0.0),
            "hit_a": da["hit"], "hit_b": db_.get("hit", 0),
            "top1_a": 1 if da["retrieved_ids"] and da["retrieved_ids"][0] in da["expected_ids"] else 0,
            "top1_b": 1 if db_.get("retrieved_ids") and db_["retrieved_ids"][0] in db_.get("expected_ids", []) else 0,
        })
    recall_diffs = [round(p["recall_a"] - p["recall_b"], 4) for p in pairs]
    hit_diffs = [p["hit_a"] - p["hit_b"] for p in pairs]
    top1_diffs = [p["top1_a"] - p["top1_b"] for p in pairs]
    # 逐套件（按期望 playbook 场景分组）hit_rate 差异
    suites = {}
    for p in pairs:
        s = suites.setdefault(p["scene"], {"cases": 0, "hit_a": 0, "hit_b": 0})
        s["cases"] += 1
        s["hit_a"] += p["hit_a"]
        s["hit_b"] += p["hit_b"]
    suite_rows = []
    for scene in sorted(suites):
        s = suites[scene]
        ha = round(s["hit_a"] / s["cases"], 4)
        hb = round(s["hit_b"] / s["cases"], 4)
        suite_rows.append({"suite": scene, "cases": s["cases"],
                           "hit_rate_a": ha, "hit_rate_b": hb,
                           "hit_rate_diff": round(ha - hb, 4)})
    boot_recall = paired_bootstrap(recall_diffs, n_boot=n_boot, seed=seed)
    boot_hit = paired_bootstrap(hit_diffs, n_boot=n_boot, seed=seed)
    boot_top1 = paired_bootstrap(top1_diffs, n_boot=n_boot, seed=seed)
    return {
        "k": k, "cases": len(pairs),
        "variant_a": {"label": "当前实现（Rewrite+TF-IDF 向量+重排序全开）", "config": cfg_a,
                      f"recall_at_{k}": ra[f"recall_at_{k}"], "hit_rate": ra["hit_rate"],
                      "top1_hit_rate": ra["top1_hit_rate"],
                      "token_cost": ra["token_cost"]},
        "variant_b": {"label": cfg_b["label"], "b_mode": b_mode,
                      "config": {"use_rewrite": cfg_b["use_rewrite"],
                                 "use_rerank": cfg_b["use_rerank"],
                                 "use_vector": cfg_b.get("use_vector", True)},
                      f"recall_at_{k}": rb[f"recall_at_{k}"], "hit_rate": rb["hit_rate"],
                      "top1_hit_rate": rb["top1_hit_rate"],
                      "token_cost": rb["token_cost"]},
        "suite_hit_rate_diff": suite_rows,
        "paired": {
            f"recall_at_{k}": boot_recall,
            "hit_rate": boot_hit,
            "top1_hit_rate": boot_top1,
        },
        "pairs": pairs,
        "conclusion": boot_recall["conclusion"],
        "method": "同一 golden 检索集/同一知识库/同一指标口径；逐用例配对差异 + "
                  "配对 bootstrap 95% CI（固定种子确定性）；CI 不含 0 判显著",
    }
