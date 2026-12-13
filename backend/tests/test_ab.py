"""A/B 同口径对比测试（v0.3 第二批）：bootstrap 确定性、已知差异方向、API。"""
from app.eval import ab
from app.services import knowledge


def test_bootstrap_deterministic():
    diffs = [1, 0, 1, 1, 0, 1, 0, 0, 1, 1]
    r1 = ab.paired_bootstrap(diffs, n_boot=500, seed=42)
    r2 = ab.paired_bootstrap(diffs, n_boot=500, seed=42)
    assert r1 == r2  # 固定种子 → 同输入同 CI
    assert r1["ci95"][0] <= r1["mean_diff"] <= r1["ci95"][1]


def test_bootstrap_known_difference_direction():
    # 已知差异：A 全面优于 B → CI 全在 0 上方，显著
    r = ab.paired_bootstrap([1.0] * 14, n_boot=500, seed=1)
    assert r["mean_diff"] == 1.0 and r["ci95"] == [1.0, 1.0] and r["significant"]
    # 已知无差异
    r0 = ab.paired_bootstrap([0.0] * 14, n_boot=500, seed=1)
    assert r0["mean_diff"] == 0.0 and not r0["significant"]
    # 多数优于：均值 .8，CI 下限 > 0
    r2 = ab.paired_bootstrap([1] * 8 + [0] * 2, n_boot=1000, seed=7)
    assert r2["mean_diff"] == 0.8 and r2["ci95"][0] > 0 and r2["significant"]
    # B 优于 A：方向为负
    r3 = ab.paired_bootstrap([-1] * 8 + [0] * 2, n_boot=1000, seed=7)
    assert r3["mean_diff"] == -0.8 and r3["ci95"][1] < 0 and r3["significant"]


def _fake_eval_factory(hits_by_config):
    def fake(k=5, path=None, use_rewrite=True, use_rerank=True, use_vector=True, **kw):
        hits = hits_by_config[(use_rewrite, use_rerank, use_vector)]
        details = []
        for i, h in enumerate(hits):
            details.append({"id": f"gr-{i:02d}", "query": f"q{i}", "scene": "客服",
                            "expected_ids": [1], "retrieved_ids": [1] if h else [2],
                            f"recall_at_{k}": 1.0 if h else 0.0,
                            "citation_precision": 0.2 if h else 0.0, "hit": h,
                            "context_chars_topk": 100, "context_tokens_topk": 50})
        n = len(hits)
        return {"k": k, "cases": n, f"recall_at_{k}": sum(hits) / n,
                "hit_rate": sum(hits) / n, "top1_hit_rate": sum(hits) / n,
                "token_cost": {"method": "fake", "avg_context_tokens_per_query": 50.0,
                               "total_context_tokens": 50 * n,
                               "avg_context_chars_per_query": 100.0},
                "details": details}
    return fake


def test_ab_compare_known_difference(monkeypatch):
    # 构造已知差异：A 全中，B（关 Rewrite）半中 → 差异方向为正且显著
    fake = _fake_eval_factory({(True, True, True): [1] * 14, (False, True, True): [1] * 7 + [0] * 7})
    monkeypatch.setattr(ab.knowledge, "evaluate_retrieval", fake)
    r = ab.ab_compare(k=5, b_mode="no_rewrite", n_boot=1000, seed=3)
    assert r["variant_a"]["hit_rate"] == 1.0 and r["variant_b"]["hit_rate"] == 0.5
    boot = r["paired"]["recall_at_5"]
    assert boot["mean_diff"] == 0.5 and boot["ci95"][0] > 0 and boot["significant"]
    assert r["suite_hit_rate_diff"][0]["hit_rate_diff"] == 0.5
    # 确定性：同种子复跑一致
    r2 = ab.ab_compare(k=5, b_mode="no_rewrite", n_boot=1000, seed=3)
    assert r2["paired"] == r["paired"]


def test_ab_compare_real_golden(client):
    r = ab.ab_compare(k=5, b_mode="no_rewrite")
    assert r["cases"] == len(knowledge.load_golden_retrieval())
    assert sum(s["cases"] for s in r["suite_hit_rate_diff"]) == r["cases"]
    # 当前实现不应劣于关 Rewrite 对照（Rewrite 是为 gr-13 类查询设计的）
    assert r["variant_a"]["recall_at_5"] >= r["variant_b"]["recall_at_5"]
    assert r["variant_a"]["top1_hit_rate"] >= r["variant_b"]["top1_hit_rate"]
    boot = r["paired"]["recall_at_5"]
    assert boot["ci95"][0] <= boot["mean_diff"] <= boot["ci95"][1]
    print(f"A recall@5={r['variant_a']['recall_at_5']} B={r['variant_b']['recall_at_5']} "
          f"diff={boot['mean_diff']} CI={boot['ci95']} {boot['conclusion']}")


def test_retrieval_token_cost(client):
    r = knowledge.evaluate_retrieval(k=5)
    tc = r["token_cost"]
    assert tc["method"] and tc["total_context_tokens"] > 0
    assert tc["avg_context_tokens_per_query"] > 0
    assert all(d["context_tokens_topk"] > 0 for d in r["details"])
    # 口径一致性：总 token = 逐查询之和
    assert tc["total_context_tokens"] == sum(d["context_tokens_topk"] for d in r["details"])
    print(f"token_cost: avg={tc['avg_context_tokens_per_query']} total={tc['total_context_tokens']} "
          f"method={tc['method']}")


def test_ab_api(client):
    from app.eval.router import router as eval_router
    from app.main import app
    if not any(getattr(rt, "path", "") == "/api/eval/ab" for rt in app.routes):
        app.include_router(eval_router)
    r = client.get("/api/eval/ab", params={"b_mode": "plain"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["variant_b"]["b_mode"] == "plain" and body["conclusion"]
    r2 = client.get("/api/eval/ab", params={"b_mode": "bogus"})
    assert r2.status_code == 422
