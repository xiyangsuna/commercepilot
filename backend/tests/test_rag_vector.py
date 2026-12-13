"""TF-IDF 向量路测试（P0-2 多路检索）：向量命中、改写查询靠向量召回、融合不退化。"""
from app import db
from app.services import knowledge


def test_vector_tokens_bigram():
    toks = knowledge._vector_tokens("退货处理 Dify客服")
    assert "退货" in toks and "货处" in toks and "处理" in toks
    assert "dify" in toks


def test_vector_scores_self_similarity(client):
    items = db.list_playbooks(limit=500)
    target = next(p for p in items if "话术库" in p["title"])
    scores = knowledge._vector_scores(items, target["title"] + " " + target["steps"][0])
    assert scores[target["id"]] > 0.5  # 与自身文本余弦高
    assert max(scores, key=scores.get) == target["id"]


def test_vector_route_recalls_rewritten_query(client):
    """同义改写查询：整词不命中文档原文，靠 bigram 向量路召回。

    文档含「退货时先安抚情绪，处理时限要明确」；查询「退货的 处理法」
    的整词（退货的/处理法）均非文档子串，关键词路（关 Rewrite/向量）
    召回不到；向量路以 bigram（退货/处理）重叠召回。
    """
    pb_id = db.upsert_playbook({
        "scene": "客服", "title": "售后处理经验汇总",
        "steps": ["退货时先安抚情绪，处理时限要明确告知客户", "先确认问题再给出方案"],
        "source_url": "https://example.com/vector-test", "source_type": "测试",
        "market": "通用", "evidence": "medium", "origin": "curated",
        "keywords": ["售后"]}, "2026-12-13T00:00:00+00:00")
    kw_only = knowledge.multi_route_search(
        q="退货的 处理法", limit=10, use_rewrite=False, use_rerank=False, use_vector=False)
    assert all(p["id"] != pb_id for p in kw_only), "关键词路不应命中（整词非子串）"
    fused = knowledge.multi_route_search(
        q="退货的 处理法", limit=10, use_rewrite=False, use_rerank=False, use_vector=True)
    hit = [p for p in fused if p["id"] == pb_id]
    assert hit, "向量路应召回改写查询"
    assert "vector" in hit[0]["_routes"] and hit[0]["_vector_cos"] >= knowledge.VECTOR_MIN_COS


def test_fusion_not_worse_than_v02_baseline(client):
    base = knowledge.evaluate_retrieval(k=5, use_rewrite=False, use_rerank=False,
                                        use_vector=False)
    fused = knowledge.evaluate_retrieval(k=5)
    assert fused["config"]["use_vector"] is True
    assert fused["recall_at_5"] >= base["recall_at_5"]
    assert fused["top1_hit_rate"] >= base["top1_hit_rate"] - 0.15  # 融合不明显退化
    print(f"v0.2基线 Recall@5={base['recall_at_5']} Top1={base['top1_hit_rate']} "
          f"prec={base['citation_precision']} tok={base['token_cost']['avg_context_tokens_per_query']}")
    print(f"多路融合 Recall@5={fused['recall_at_5']} Top1={fused['top1_hit_rate']} "
          f"prec={fused['citation_precision']} tok={fused['token_cost']['avg_context_tokens_per_query']}")


def test_vector_weight_configurable(client):
    q = "客服话术 退货"
    low = knowledge.multi_route_search(q=q, limit=5, vector_weight=0.0)
    high = knowledge.multi_route_search(q=q, limit=5, vector_weight=5.0)
    assert low and high
    # 权重为 0 时向量分不进入 _score（与关向量同分）
    off = knowledge.multi_route_search(q=q, limit=5, use_vector=False)
    assert [p["_score"] for p in low] == [p["_score"] for p in off]
    assert any(p["_score"] != o["_score"] for p, o in zip(high, off))
