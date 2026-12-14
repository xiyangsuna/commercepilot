"""refactor-rc：驻场显形规则/映射校正/resident 可操作字段/提案忽略。

独立临时 DB（conftest client 夹具），只测本变更新增字段与端点。
"""
from datetime import datetime, timezone


def _resident(client, domain):
    r = client.get(f"/api/team/resident/{domain}")
    assert r.status_code == 200, r.text
    return r.json()


def test_resident_domain_agent_mapping_corrected(client):
    orders = _resident(client, "orders")
    assert orders["agents"][0]["id"] == "Order"
    assert orders["agents"][0]["label"] == "Order Agent"
    inv = _resident(client, "inventory")
    assert inv["agents"][0]["id"] == "Inventory"
    mkt = _resident(client, "marketing")
    assert mkt["agents"][0]["id"] == "Campaign"
    prod = _resident(client, "products")
    assert prod["agents"][0]["id"] == "Selector"
    sub = {s["agent"] for s in prod["sub_actions"]}
    assert sub == {"Scout", "PriceWatch"}


def test_resident_alias_domains(client):
    sel = _resident(client, "selection")
    assert sel["domain"] == "products" and sel["requested_domain"] == "selection"
    sup = _resident(client, "support")
    assert sup["domain"] == "customers"
    hot = _resident(client, "hotspots")
    assert hot["domain"] == "insight"


def test_resident_outputs_and_pending_action_fields(client):
    # 种子工单使 customers 域有待批准与产出
    d = _resident(client, "customers")
    assert d["pending_count"] == len(d["pending"])
    assert d["visible"] is (d["pending_count"] > 0 or d["running_count"] > 0)
    for item in d["pending"]:
        assert "action" in item and "source_agent" in item
        act = item["action"]
        assert act["kind"] in ("ticket_approve", "navigate",
                               "supervisor_todo_decide")
        assert isinstance(act["actionable"], bool)
    ticket_actions = [i for i in d["pending"]
                      if i["action"]["kind"] == "ticket_approve"]
    assert ticket_actions, "待批准工单应带 ticket_approve 可操作标识"
    assert all(i["source_agent"] == "Support" for i in ticket_actions)
    for o in d["outputs"]:
        assert set(("kind", "title", "at", "ref")) <= set(o)
        assert set(("kind", "id", "route")) <= set(o["ref"])
    # 向后兼容：旧字段仍在
    assert "recent_outputs" in d and "doing" in d
    assert d["primary_action"]["api"] == "/api/team/supervisor/today"
    assert isinstance(d["doing_text"], str)


def test_resident_visible_false_when_nothing_pending(client):
    d = _resident(client, "knowledge")
    if d["pending_count"] == 0 and d["running_count"] == 0:
        assert d["visible"] is False
    assert d["running"] == [] or d["running_count"] == len(d["running"])


def test_overview_running_fields(client):
    r = client.get("/api/team/overview")
    assert r.status_code == 200
    d = r.json()
    assert isinstance(d["running"], list)
    assert d["summary"]["running_count"] == len(d["running"])
    assert "on_duty" in d["summary"]
    assert "today_completed_runs" in d["summary"]
    assert "pending_total" in d["summary"]


def test_running_task_elapsed_and_tool(client):
    from app import db
    from app.services import team as team_svc
    now = datetime.now(timezone.utc).isoformat()
    run = {"run_id": "run-rc-test", "goal": "测试运行中任务",
           "status": "running", "created_at": now,
           "steps": [{"agent": "Selector", "action": "调用价格带采集工具",
                      "conclusion": "", "duration_ms": 0}],
           "approvals": [], "conclusions": {}}
    db.save_run("run-rc-test", "thread-rc", "测试运行中任务",
                "running", run, now)
    d = _resident(client, "products")
    assert d["visible"] is True
    assert d["running"], "运行中团队运行应出现在 resident.running"
    task = d["running"][0]
    assert task["agent"] == "Selector"
    assert "价格带" in task["current_tool"]
    assert task["elapsed_seconds"] is not None and task["elapsed_seconds"] >= 0
    ov = client.get("/api/team/overview").json()
    assert ov["summary"]["running_count"] >= 1


def test_ignore_proposal_records_reason(client):
    from app import db
    db.save_proposal("prop-rc-1", "建议调整客服话术", "pattern-x",
                     {"issue_type": "tone"}, {}, "pending",
                     datetime.now(timezone.utc).isoformat())
    r = client.post("/api/team/proposals/prop-rc-1/ignore",
                    json={"reason": "证据不足"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "rejected" and d["ignore_reason"] == "证据不足"
    assert db.get_proposal("prop-rc-1")["status"] == "rejected"
    c = db.conn()
    row = c.execute("SELECT reason, actor FROM proposal_ignores"
                    " WHERE proposal_id='prop-rc-1'").fetchone()
    c.close()
    assert row and row["reason"] == "证据不足"
    # 重复忽略冲突
    r2 = client.post("/api/team/proposals/prop-rc-1/ignore",
                     json={"reason": "其他"})
    assert r2.status_code == 409
    r3 = client.post("/api/team/proposals/nope/ignore", json={})
    assert r3.status_code == 404


def test_resident_unknown_domain_404(client):
    r = client.get("/api/team/resident/nonexistent-domain")
    assert r.status_code == 404
