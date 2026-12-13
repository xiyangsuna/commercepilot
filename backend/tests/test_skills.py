from app import db
from app.skills_registry import list_skills, load_skill, run_skill_eval, skill_prompt
from app.agents.analysis_graph import run_analysis
from tests.fakes import FakeProvider, install_fake


def test_four_skills_registered():
    items = list_skills()
    names = {i["name"] for i in items if i["valid"]}
    assert {"selection-scoring", "competitor-teardown", "support-returns",
            "hotspot-interpretation"} <= names
    for i in items:
        if i["valid"]:
            assert i["version"] and i["eval_case_count"] >= 3 and i["tools"]


def test_load_skill_and_prompt():
    s = load_skill("selection-scoring")
    assert s["valid"] and s["version"] == "1.0.0"
    p = skill_prompt(s)
    assert "selection-scoring" in p and "v1.0.0" in p
    assert load_skill("nonexistent") is None


def test_skill_mini_evals(client):
    for name in ("selection-scoring", "support-returns", "hotspot-interpretation"):
        r = run_skill_eval(load_skill(name))
        assert r["total"] >= 3, name
        assert r["passed"] == r["total"], (name, r["details"])


def test_competitor_teardown_mini_eval(client):
    """模块B复核：第 4 个技能 competitor-teardown 迷你评估可复现（3/3）。"""
    r = run_skill_eval(load_skill("competitor-teardown"))
    assert r["total"] == 3
    assert r["passed"] == 3 and r["skipped"] == 0, r["details"]


def test_all_four_skills_eval_reproducible(client):
    """模块B复核：四技能迷你评估连跑两次结果一致（确定性可复现）。"""
    names = ("selection-scoring", "competitor-teardown", "support-returns", "hotspot-interpretation")
    first = {n: run_skill_eval(load_skill(n)) for n in names}
    second = {n: run_skill_eval(load_skill(n)) for n in names}
    for n in names:
        assert first[n]["passed"] == first[n]["total"] == 3, (n, first[n]["details"])
        assert second[n]["passed"] == first[n]["passed"]
        assert [d["status"] for d in second[n]["details"]] == [d["status"] for d in first[n]["details"]]


def test_analysis_trace_records_skill_versions(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    result = run_analysis("宠物喂食器能做吗", "both")
    loaded = [e for e in db.list_trace(result["id"]) if e["event_type"] == "skill_loaded"]
    got = {(e["payload"]["skill"], e["payload"]["version"]) for e in loaded}
    assert ("selection-scoring", "1.0.0") in got
    assert ("competitor-teardown", "1.0.0") in got
    assert {s["name"] for s in result["skills"]} == {"selection-scoring", "competitor-teardown"}
    # 工具审计事件也在同一轨迹中（domestic_price 经健壮包装器）
    audits = [e for e in db.list_trace(result["id"]) if e["event_type"] == "tool_audit"]
    assert audits and audits[0]["payload"]["tool"] == "domestic_price.search"
    seqs = [e["seq"] for e in db.list_trace(result["id"])]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs)), "seq 不重不乱"
