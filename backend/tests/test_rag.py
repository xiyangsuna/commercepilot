from app.services import knowledge


def test_rewrite_expands_synonyms():
    rw = knowledge.rewrite_query("退款售后怎么回复")
    assert "退货" in rw["expanded_terms"] and "话术" in rw["expanded_terms"]


def test_multi_route_search_routes(client):
    items = knowledge.multi_route_search(q="客服话术 退货", limit=5)
    assert items and items[0]["_score"] > 0
    assert items[0]["_routes"]
    titles = [i["title"] for i in items]
    assert any("话术" in t for t in titles[:2])


def test_retrieval_eval_recall_at_5(client):
    golden = knowledge.load_golden_retrieval()
    assert len(golden) >= 10
    r = knowledge.evaluate_retrieval(k=5)
    assert r["cases"] == len(golden)
    assert r["recall_at_5"] >= 0.9, r["details"]
    assert r["citation_precision"] > 0
    assert r["top1_hit_rate"] >= 0.8
    print(f"Recall@5={r['recall_at_5']} citation_precision={r['citation_precision']} top1={r['top1_hit_rate']}")


def test_scene_market_filters_still_strict(client):
    items = knowledge.search(scene="selection", limit=50)
    assert items and all(p["scene"] in ("选品", "selection") for p in items)
    items2 = knowledge.search(q="定价", limit=5)
    assert items2
