
def test_selection_goal_full_chain(client):
    r=client.post("/api/team/run", json={"goal":"帮我看看宠物用品选品，跨境和国内哪个更值得做","market":"all"})
    assert r.status_code==200
    d=r.json()
    agents=[s["agent"] for s in d["steps"]]
    for a in ("Scout","Trend","Selector","Reporter"):
        assert a in agents
    assert d["engine_mode"]=="rules"
    for s in d["steps"]:
        assert "duration_ms" in s and "conclusion" in s

def _rich_go_setup(monkeypatch):
    """真实 go 结论需要带价样本+商家成本（企业级语义：无数据不出 go）。"""
    from app.services import merchant_config
    from tests.fakes import FakeProvider, install_fake
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    merchant_config.upsert_config(
        platform="taobao", category="宠物用品", purchase_cost_cny=60,
        shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.05, return_loss_rate=0.5, supplier="测试供应商")

def test_awaiting_and_resume_approve(client, monkeypatch):
    _rich_go_setup(monkeypatch)
    r=client.post("/api/team/run", json={"goal":"宠物用品选品值得做吗"})
    d=r.json()
    assert d["status"]=="awaiting_approval"
    assert any(a["status"]=="pending" for a in d["approvals"])
    rr=client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision":"approve"})
    assert rr.status_code==200
    assert rr.json()["status"]=="completed"
    assert all(a["status"]=="approved" for a in rr.json()["approvals"] if a["type"] in ("selection_order","support_send"))

def test_resume_reject(client, monkeypatch):
    _rich_go_setup(monkeypatch)
    r=client.post("/api/team/run", json={"goal":"宠物用品选品值得做吗"})
    d=r.json()
    rr=client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision":"reject"})
    assert rr.json()["status"]=="completed"
    assert any(a["status"]=="rejected" for a in rr.json()["approvals"])

def test_run_replay_consistent(client):
    r=client.post("/api/team/run", json={"goal":"看看热点趋势"})
    d=r.json()
    g=client.get(f"/api/team/runs/{d['run_id']}")
    assert g.status_code==200
    assert g.json()["steps"]==d["steps"]
    lst=client.get("/api/team/runs")
    assert lst.json()["total"]>=1


# ============================================================
# Agent 团队中心（domain-team-center）：总览/工作台/流水线/回放/
# 驻场卡/Supervisor 编排/协作图/渠道（独立挂载 team_router 验证）
# ============================================================
import json as _json
from datetime import datetime as _dt, timedelta as _td, timezone as _tz

import pytest as _pytest
from fastapi import FastAPI as _FastAPI
from fastapi.testclient import TestClient as _TestClient


@_pytest.fixture()
def team_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    from app import db
    db.init_db()
    app = _FastAPI()
    from app.team_router import router
    app.include_router(router)
    with _TestClient(app) as c:
        yield c


def _t_now():
    from app.services import team
    return team._now()


def _t_ticket(text="我的订单还没发货，麻烦查一下"):
    from app.services.support import make_ticket
    return make_ticket(text)


def _t_trace(run_id, event_type, agent, payload=None, **kw):
    from app import db
    db.add_trace(run_id, db.next_trace_seq(run_id), event_type, agent,
                 payload or {}, kw.pop("created_at", _t_now()),
                 node=kw.pop("node", agent), **kw)


def _t_chain_run(status="running", stage_status=None, verdict=None, keyword="车载香氛"):
    from app import db
    from app.agents import analysis_chain
    analysis_chain.ensure_chain_schema()
    run = analysis_chain.create_run(f"{keyword} 值得做吗", "both", 10000)
    rid = run["id"] if isinstance(run, dict) else run
    c = db.conn()
    concl = {"verdict": verdict, "verdict_label": "Go" if verdict == "go" else verdict,
             "conclusion": f"「{keyword}」结论"} if verdict else {}
    c.execute("UPDATE analysis_chain_runs SET status=?, keyword=?, conclusion_json=?,"
              " finished_at=? WHERE id=?",
              (status, keyword, _json.dumps(concl, ensure_ascii=False),
               _t_now() if status == "completed" else None, rid))
    for stage, st in (stage_status or {}).items():
        c.execute("UPDATE analysis_stages SET status=?, started_at=?, finished_at=?,"
                  " duration_ms=?, output_json=? WHERE run_id=? AND stage=?",
                  (st, _t_now(), _t_now() if st == "completed" else None, 120,
                   _json.dumps({"summary": f"{stage} 完成"}, ensure_ascii=False),
                   rid, stage))
    c.commit()
    c.close()
    return rid


def _t_pipeline(status="awaiting_approval", gate="selection_go", artifacts=None):
    from app import db
    pid = "pipe-test-1"
    payload = {"id": pid, "category": "车载香氛", "market": "both",
               "budget_cny": 10000, "status": status, "current_gate": gate,
               "artifacts": artifacts or {
                   "selection": {"kind": "selection_report", "status": "completed",
                                 "payload": {"candidate": {"name": "固体香氛",
                                                           "verdict": "go"}}}},
               "created_at": _t_now(), "updated_at": _t_now()}
    db.save_pipeline(pid, "车载香氛", "both", 10000, status, gate,
                     "thread-test", payload, _t_now(), _t_now())
    return pid


def test_center_overview_pending_attribution(team_env):
    _t_ticket()
    _t_ticket("想退货退款")
    from app import db
    db.save_proposal("prop-1", "进化提案", "pat", {}, None, "pending", _t_now())
    r = team_env.get("/api/team/overview")
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["agents"]) == 11
    by_id = {a["id"]: a for a in data["agents"]}
    assert by_id["Support"]["pending_approvals"] == 2
    assert by_id["Supervisor"]["pending_approvals"] == 1
    assert data["summary"]["pending_total"] == 3
    assert by_id["Selector"]["domain"] == "products"
    assert by_id["Selector"]["domain_label"] == "商品中心"
    assert by_id["Support"]["domain"] == "customers"
    assert by_id["Knowledge"]["domain_label"] == "知识库"
    assert by_id["Support"]["status"]["state"] == "awaiting_approval"
    assert data["sources"]["tickets"]["available"] is True


def test_center_overview_outputs_and_runs(team_env):
    _t_ticket()
    _t_trace("run-x1", "step", "Scout", {"action": "Scout 执行", "conclusion": "证据齐"})
    _t_trace("run-x1", "step", "Selector", {"action": "Selector 执行", "conclusion": "go"})
    data = team_env.get("/api/team/overview").json()
    by_id = {a["id"]: a for a in data["agents"]}
    assert by_id["Scout"]["today_runs"] == 1
    assert by_id["Scout"]["today_outputs"] == 1
    assert by_id["Support"]["today_outputs"] == 1
    assert by_id["Scout"]["output_basis"]
    assert data["summary"]["on_duty"] >= 2


def test_center_overview_missing_domain_tables_not_error(team_env):
    data = team_env.get("/api/team/overview").json()
    assert data["sources"]["inventory"]["available"] is False
    assert data["sources"]["orders"]["available"] is False


def test_center_workbench_cost_aggregation(team_env):
    _t_trace("run-c1", "llm_usage", "Selector", {"cost_cny": 1.5},
             cost_usd=0.2, tokens_in=100, tokens_out=50, executor="llm")
    _t_trace("run-c1", "llm_usage", "Selector", {"cost_cny": 2.5},
             cost_usd=0.3, tokens_in=200, tokens_out=80, executor="llm")
    r = team_env.get("/api/team/agents/Selector/workbench")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["cost"]["today"]["calls"] == 2
    assert data["cost"]["today"]["cost_cny"] == 4.0
    assert data["cost"]["today"]["cost_usd"] == 0.5
    assert data["cost"]["total"]["tokens_in"] == 300
    assert "llm_usage" in data["cost"]["basis"]


def test_center_workbench_pending_targets_and_404(team_env):
    t = _t_ticket()
    data = team_env.get("/api/team/agents/Support/workbench").json()
    assert data["pending_count"] == 1
    item = data["pending"][0]
    assert item["target"]["kind"] == "ticket" and item["target"]["id"] == t["id"]
    assert any(o["kind"] == "support_draft" for o in data["outputs"])
    assert team_env.get("/api/team/agents/Nope/workbench").status_code == 404


def test_center_pipelines_idle_when_no_runs(team_env):
    data = team_env.get("/api/team/pipelines").json()
    by_id = {p["id"]: p for p in data["items"]}
    assert set(by_id) == {"selection_chain", "support_chain",
                          "analysis_chain", "listing_chain"}
    assert all(s["status"] == "idle" for s in by_id["listing_chain"]["steps"])
    assert all(s["status"] == "idle" for s in by_id["analysis_chain"]["steps"])
    assert len(by_id["analysis_chain"]["steps"]) == 6


def test_center_pipelines_real_states(team_env):
    _t_ticket()
    _t_pipeline()
    _t_chain_run(status="running",
                 stage_status={"understand": "completed", "plan": "completed",
                               "gather": "completed", "experts": "completed",
                               "critic": "completed", "synthesize": "running"})
    data = team_env.get("/api/team/pipelines").json()
    by_id = {p["id"]: p for p in data["items"]}
    chain = {s["key"]: s for s in by_id["analysis_chain"]["steps"]}
    assert chain["critic"]["status"] == "completed"
    assert chain["synthesize"]["status"] == "running"
    sel = {s["key"]: s for s in by_id["selection_chain"]["steps"]}
    assert sel["selector"]["status"] == "completed"
    assert sel["conclusion"]["status"] == "waiting_approval"
    sup = {s["key"]: s for s in by_id["support_chain"]["steps"]}
    assert sup["approval"]["status"] == "waiting_approval"
    assert sup["send"]["status"] == "idle"


def test_center_replay_merges_chain_stages(team_env):
    rid = _t_chain_run(status="completed", verdict="go",
                       stage_status={k: "completed" for k in
                                     ("understand", "plan", "gather", "experts",
                                      "critic", "synthesize")})
    _t_trace(rid, "llm_usage", "Selector", {"cost_cny": 1.0}, cost_usd=0.1,
             duration_ms=500, executor="llm")
    r = team_env.get(f"/api/team/runs/{rid}/replay")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["kind"] == "analysis_chain"
    assert data["summary"]["stage_records"] == 6
    assert data["summary"]["total_cost_usd"] == 0.1
    stage_events = [t for t in data["timeline"] if t["source"] == "analysis_stage"]
    assert len(stage_events) == 6
    assert any(t["stage"] == "critic" and t["status"] == "completed"
               for t in stage_events)
    assert data["conclusion"]["verdict"] == "go"


def test_center_replay_trace_run_and_404(team_env):
    _t_trace("run-r1", "step", "Scout", {"action": "采集", "conclusion": "完成"},
             duration_ms=300)
    _t_trace("run-r1", "step", "Reporter", {"action": "汇总", "conclusion": "报告"},
             duration_ms=200)
    data = team_env.get("/api/team/runs/run-r1/replay").json()
    assert data["summary"]["trace_events"] == 2
    assert data["summary"]["total_duration_ms"] == 500
    assert set(data["summary"]["agents"]) == {"Scout", "Reporter"}
    assert team_env.get("/api/team/runs/run-none/replay").status_code == 404


def test_center_resident_customers_and_404(team_env):
    t = _t_ticket()
    data = team_env.get("/api/team/resident/customers").json()
    assert data["domain_label"] == "客户中心"
    assert data["agents"][0]["id"] == "Support"
    assert data["pending_count"] == 1
    assert data["pending"][0]["id"] == t["id"]
    assert team_env.get("/api/team/resident/nope").status_code == 404


def test_center_resident_inventory_alerts(team_env):
    from app.services import inventory
    inventory.create_sku("SKU-1", "车载香氛", quantity=2, alert_threshold=10)
    data = team_env.get("/api/team/resident/inventory").json()
    assert data["pending_count"] == 1
    assert data["pending"][0]["type"] == "inventory_alert"


def _t_seed_supervisor_world():
    _t_ticket()
    from app.services import inventory, marketing, orders
    inventory.create_sku("SKU-9", "座椅收纳盒", quantity=3, alert_threshold=10)
    old = (_dt.now(_tz.utc) - _td(hours=72)).isoformat()
    orders.create_order({"order_no": "TB-OLD-1", "platform": "taobao",
                         "product_name": "车载香氛", "quantity": 1, "amount": 49.9,
                         "ordered_at": old, "status": "pending_ship"})
    today = _dt.now(_tz.utc).date()
    marketing.create_campaign("双十二大促", "taobao",
                              (today + _td(days=1)).isoformat(),
                              (today + _td(days=5)).isoformat())
    _t_chain_run(status="completed", verdict="go",
                 stage_status={k: "completed" for k in
                               ("understand", "plan", "gather", "experts",
                                "critic", "synthesize")})


def test_center_supervisor_generate_and_dedupe(team_env):
    _t_seed_supervisor_world()
    r = team_env.post("/api/team/supervisor/today")
    assert r.status_code == 200, r.text
    data = r.json()
    types = {c["type"] for c in data["created"]}
    assert {"support_approval", "inventory_alert", "order_anomaly",
            "campaign_reminder", "selection_suggestion"} <= types
    inv = next(c for c in data["created"] if c["type"] == "inventory_alert")
    assert inv["refs"] and inv["refs"][0]["kind"] == "inventory_sku"
    assert inv["source_agent"] == "Supervisor"
    r2 = team_env.post("/api/team/supervisor/today").json()
    assert r2["created_count"] == 0
    assert r2["skipped_existing"] >= data["created_count"]
    todos = team_env.get("/api/team/supervisor/todos?status=pending").json()
    assert todos["total"] == data["created_count"]


def test_center_supervisor_approve_actions(team_env):
    _t_seed_supervisor_world()
    team_env.post("/api/team/supervisor/today")
    todos = team_env.get("/api/team/supervisor/todos?status=pending").json()["items"]
    by_type = {}
    for t in todos:
        by_type.setdefault(t["type"], []).append(t)
    sup = by_type["support_approval"][0]
    r = team_env.post(f"/api/team/supervisor/todos/{sup['id']}/approve", json={})
    assert r.status_code == 200, r.text
    assert r.json()["action"]["kind"] == "manual_jump"
    from app import db
    assert db.get_ticket(sup["refs"][0]["id"])["status"] == "pending_approval"
    r = team_env.post(f"/api/team/supervisor/todos/{sup['id']}/approve", json={})
    assert r.status_code == 409
    sel = by_type["selection_suggestion"][0]
    r = team_env.post(f"/api/team/supervisor/todos/{sel['id']}/approve", json={})
    assert r.json()["action"]["kind"] == "selection_investigation_created"
    inv_id = r.json()["action"]["investigation_id"]
    rows = db.conn().execute(
        "SELECT status FROM selection_investigations WHERE id=?", (inv_id,)).fetchall()
    assert rows and rows[0][0] == "queued"
    inv_todo = by_type["inventory_alert"][0]
    r = team_env.post(f"/api/team/supervisor/todos/{inv_todo['id']}/approve", json={})
    assert r.json()["action"]["kind"] == "purchase_draft_created"
    assert r.json()["action"]["suggested_qty"] == 17  # 10*2-3
    camp = by_type["campaign_reminder"][0]
    r = team_env.post(f"/api/team/supervisor/todos/{camp['id']}/reject",
                      json={"note": "暂不跟进"})
    assert r.json()["todo"]["status"] == "rejected"
    assert r.json()["todo"]["decision_note"] == "暂不跟进"
    assert team_env.post("/api/team/supervisor/todos/todo-none/approve",
                         json={}).status_code == 404


def test_center_graph_structure_and_status(team_env):
    _t_trace("run-g1", "step", "Critic", {"action": "质疑", "conclusion": "补查"})
    data = team_env.get("/api/team/graph").json()
    graphs = {g["id"]: g for g in data["graphs"]}
    assert set(graphs) == {"team_graph", "analysis_graph",
                           "pipeline_graph", "analysis_chain_graph"}
    team_g = graphs["team_graph"]
    node_ids = {n["id"] for n in team_g["nodes"]}
    assert {"Scout", "Selector", "approval"} <= node_ids
    assert any(e["to"] == "approval" for e in team_g["edges"])
    assert "route_goal" in team_g["source"]
    critic = next(a for a in data["agents"] if a["id"] == "Critic")
    assert critic["state"] == "active"
    chain_nodes = {n["id"] for n in graphs["analysis_chain_graph"]["nodes"]}
    assert chain_nodes == {"understand", "plan", "gather", "experts",
                           "critic", "synthesize"}


def test_center_channels(team_env):
    from app.services import orders
    orders.create_order({"order_no": "TB-CH-1", "platform": "taobao",
                         "product_name": "香氛", "quantity": 1, "amount": 39.9})
    data = team_env.get("/api/team/channels").json()
    assert data["total"] == 5
    by_key = {i["channel"]: i for i in data["items"]}
    assert by_key["taobao"]["adapter_status"] == "needs_config"
    assert by_key["taobao"]["orders"] == 1
    assert by_key["taobao"]["data_source"] == "csv_import"
    assert by_key["cross_border"]["adapter_status"] == "needs_config"
    assert by_key["jd"]["orders"] == 0
