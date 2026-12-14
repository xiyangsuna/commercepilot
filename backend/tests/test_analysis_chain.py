"""六阶段深度分析链条测试（deep-analysis-chain 变更）。

覆盖：任务理解/计划生成与编辑驱动、取证真实工具记录、专家发现
引用有效性、Critic 质疑-回应成对、硬门槛（来源<2/样本不足→
证据不足；富样本→go/watch/no_go）、阶段落库与轮询、路由、
快速初筛标注。全离线（假源注入）。
"""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.analysis_chain import (
    STAGE_KEYS, get_run, list_runs, make_plan, start_chain, synthesize, understand,
)
from app.agents.analysis_chain_router import router as chain_router
from tests.fakes import FakeProvider, install_fake


@pytest.fixture()
def chain_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "chain.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.delenv("SHOPME_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    return monkeypatch


def _seed_cost():
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")


# ---------------------------------------------------------------- 理解与计划
def test_understand_decision_types(chain_env):
    assert understand("车载收纳现在入场晚不晚")["decision_type"] == "category_entry"
    assert understand("车载收纳竞品都在卖多少钱，头部集中度多高")["decision_type"] == "competitor_compare"
    assert understand("车载收纳价格战打得有多凶，要不要跟价")["decision_type"] == "price_war"
    assert understand("车载收纳怎么样")["decision_type"] == "general"
    u = understand("车载收纳现在入场晚不晚")
    assert u["keyword"] == "车载收纳"
    assert u["restated"] and u["missing_info"]  # 缺失信息清单非空
    assert any("预算" in m["item"] for m in u["missing_info"])


def test_make_plan_structure(chain_env):
    out = make_plan("车载收纳现在入场晚不晚")
    subs = out["plan"]["sub_questions"]
    assert len(subs) >= 3
    for s in subs:
        assert s["question"] and s["evidence_needed"]
        assert s["tools"] and all(t["name"] and t["description"] for t in s["tools"])
        assert "min_independent_sources" in s["evidence_standard"]
    tool_names = {t["name"] for s in subs for t in s["tools"]}
    assert "selection.analyze" in tool_names
    assert "knowledge.search" in tool_names
    assert "merchant_config.calc_profit" in tool_names


def test_edited_plan_drives_tools(chain_env):
    install_fake(chain_env, FakeProvider(mode="rich"))
    subs = [{"question": "有哪些入场经验可借鉴？", "evidence_types": ["playbook"],
             "tools": [{"name": "knowledge.search"}]}]
    run = start_chain("车载收纳现在入场晚不晚", sub_questions=subs, wait=True)
    tools_run = {t["tool"] for t in run["tool_calls"]}
    assert tools_run == {"knowledge.search"}  # 只调用确认计划引用的工具
    assert run["conclusion"]["verdict"] == "insufficient_evidence"


# ---------------------------------------------------------------- 硬门槛
def test_gate_insufficient_when_no_real_source(chain_env):
    install_fake(chain_env, FakeProvider(mode="needs_key"))
    run = start_chain("车载收纳现在入场晚不晚", wait=True)
    # 终态语义与自主循环一致：门禁拦截 → blocked_by_critic（bugsweep 线4 观察项2）
    assert run["status"] == "blocked_by_critic"
    assert [s["stage"] for s in run["stages"]] == STAGE_KEYS
    assert all(s["status"] == "completed" for s in run["stages"])
    assert all(s["duration_ms"] is not None for s in run["stages"])
    concl = run["conclusion"]
    assert concl["verdict"] == "insufficient_evidence"
    assert concl["verdict_label"] == "证据不足"
    assert concl["gate"]["passed"] is False
    assert concl["gate"]["reasons"]
    assert concl["missing_items"]
    assert concl["confidence"]["score"] is not None
    # 工具失败/缺失被记录，不静默
    assert run["tool_calls"]
    assert len(run["critic_pairs"]) >= 1


def test_gate_pass_with_rich_samples(chain_env):
    install_fake(chain_env, FakeProvider(mode="rich"))
    _seed_cost()
    run = start_chain("车载收纳现在入场晚不晚", wait=True)
    assert run["status"] == "completed"
    assert len(run["plan"]["sub_questions"]) >= 3
    assert len(run["evidence"]) >= 3
    real_ev = [e for e in run["evidence"] if not e["is_demo"]]
    assert len(real_ev) >= 3
    assert all(e["fetched_at"] and e["tool"] for e in run["evidence"])
    assert len(run["findings"]) >= 2
    ev_ids = {e["id"] for e in run["evidence"]}
    for f in run["findings"]:
        assert set(f["evidence_ids"]) <= ev_ids  # 引用必须指向真实证据
        assert f["caliber"] in ("rule", "llm")
    assert len(run["critic_pairs"]) >= 1
    for pair in run["critic_pairs"]:
        assert pair["challenge"]["detail"]
        assert pair["response"]["stance"] in ("accepted", "refuted", "needs_evidence")
        assert pair["response"]["text"]
    concl = run["conclusion"]
    assert concl["gate"]["independent_source_count"] >= 2
    assert concl["gate"]["critic_completed"] is True
    assert concl["verdict"] in ("go", "watch", "no_go")
    assert concl["evidence_chain"]["summary"]["claim_count"] == len(run["findings"])
    assert concl["sensitivity"] is not None
    assert concl["next_actions"] and concl["risks_and_unknowns"]


def test_stage_persistence_and_list(chain_env):
    install_fake(chain_env, FakeProvider(mode="rich"))
    run = start_chain("车载收纳现在入场晚不晚", wait=True)
    again = get_run(run["run_id"])
    assert again["run_id"] == run["run_id"]
    assert again["understanding"]["decision_type"] == "category_entry"
    assert again["stages"][2]["evidence_refs"]  # gather 阶段证据引用落库
    listed = list_runs()
    assert any(r["run_id"] == run["run_id"] for r in listed["runs"])
    assert get_run("chain-not-exist") is None


def test_background_start_polling(chain_env):
    install_fake(chain_env, FakeProvider(mode="rich"))
    started = start_chain("车载收纳现在入场晚不晚", wait=False)
    assert started["status"] == "running" and started["run_id"]
    deadline = time.time() + 30
    run = None
    while time.time() < deadline:
        run = get_run(started["run_id"])
        if run["status"] in ("completed", "failed", "blocked_by_critic"):
            break
        time.sleep(0.2)
    assert run and run["status"] in ("completed", "blocked_by_critic")
    assert run["conclusion"] is not None
    # 终态与门禁一致：gate.passed ⇔ completed
    assert (run["status"] == "completed") == bool(run["conclusion"]["gate"]["passed"])


# ---------------------------------------------------------------- 路由
def test_chain_router(chain_env):
    install_fake(chain_env, FakeProvider(mode="rich"))
    _seed_cost()
    app = FastAPI()
    app.include_router(chain_router)
    with TestClient(app) as c:
        r = c.post("/api/analysis/chain/plan", json={"question": "车载收纳现在入场晚不晚"})
        assert r.status_code == 200
        body = r.json()
        assert body["understanding"]["decision_type"] == "category_entry"
        assert len(body["plan"]["sub_questions"]) >= 3

        r = c.post("/api/analysis/chain/plan", json={"question": "短"})
        assert r.status_code == 422

        subs = body["plan"]["sub_questions"][:3]
        r = c.post("/api/analysis/chain/start", json={
            "question": "车载收纳现在入场晚不晚", "sub_questions": subs, "wait": True})
        assert r.status_code == 200
        run = r.json()
        assert run["status"] in ("completed", "blocked_by_critic")
        assert (run["status"] == "completed") == bool(run["conclusion"]["gate"]["passed"])
        assert run["conclusion"]["verdict"] in ("go", "watch", "no_go", "insufficient_evidence")

        r = c.get(f"/api/analysis/chain/{run['run_id']}")
        assert r.status_code == 200
        assert len(r.json()["stages"]) == 6

        r = c.get("/api/analysis/chain/runs")
        assert r.status_code == 200 and r.json()["total"] >= 1

        r = c.get("/api/analysis/chain/chain-missing")
        assert r.status_code == 404

        r = c.post("/api/analysis/chain/start", json={
            "question": "车载收纳现在入场晚不晚", "sub_questions": []})
        assert r.status_code == 422


# ---------------------------------------------------------------- 快速初筛标注
def test_quick_screen_label(chain_env):
    from app.agents.analysis_graph import run_analysis
    result = run_analysis("车载收纳现在入场晚不晚", "both")
    assert result["analysis_mode"] == "quick_screen"
    assert result["mode_label"] == "快速初筛"
    assert "六阶段" in result["mode_note"]
    assert result["conclusion"]  # 既有字段兼容


# ---------------------------------------------------------------- bugsweep 回归
def test_synthesize_passes_selection_missing(chain_env):
    """选品层缺失项（拿货价等）必须透传到结论 missing_items（bugsweep 线4 观察项1）。"""
    ctx = {
        "keyword": "车载收纳", "independent_source_count": 3, "priced_count": 10,
        "candidate": {"verdict": "insufficient_data", "name": "候选A"},
        "selection_missing": ["拿货价未确认（商家成本未配置该品类）"],
        "missing_evidence": [], "trend": {"stage": "growth"},
    }
    out = synthesize(ctx, [], [], {"unresolved": []}, critic_completed=True)
    assert out["verdict"] == "insufficient_evidence"
    assert any("拿货价" in m for m in out["missing_items"]), out["missing_items"]
