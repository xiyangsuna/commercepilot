from app import cases, db
from app.agents.analysis_graph import run_analysis
from tests.fakes import FakeProvider, install_fake


def test_case_saved_and_precedent_cited(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    r1 = run_analysis("宠物喂食器能做吗", "both")
    assert r1["case_id"] == f"case-{r1['id']}"
    saved = db.list_cases()
    assert any(c["id"] == r1["case_id"] and c["conclusion"] for c in saved)
    # 相似新分析引用先例 id
    r2 = run_analysis("宠物喂食器现在入场合适吗", "both")
    prec_ids = [p["id"] for p in r2["precedents"]]
    assert r1["case_id"] in prec_ids
    assert r1["case_id"] in r2["conclusion"]
    trace_prec = [e for e in db.list_trace(r2["id"]) if e["event_type"] == "precedents"]
    assert trace_prec and r1["case_id"] in trace_prec[0]["payload"]["precedent_ids"]


def test_find_similar_cases_ranking(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    run_analysis("宠物喂食器能做吗", "both")
    run_analysis("蓝牙耳机能做吗", "both")
    found = cases.find_similar_cases("宠物喂食器定价多少合适", "宠物喂食器")
    assert found and "宠物" in found[0]["question"]
    assert found[0]["similarity"] >= found[-1]["similarity"]
    # 排除自身
    found2 = cases.find_similar_cases("宠物喂食器定价多少合适", "宠物喂食器",
                                      exclude_analysis_id=found[0]["analysis_id"])
    assert all(f["analysis_id"] != found[0]["analysis_id"] for f in found2)
