"""线6 Agent 记忆系统测试：门槛/敏感拦截/召回/冲突/删除不召回/摘要保留。"""
import pytest

from app import agent_memory as mem


@pytest.fixture()
def owner(client):
    # client 夹具已建库；用独立 owner 隔离
    return "mem-test-owner"


def test_write_gate_rejects_noise_category(client, owner):
    r = mem.write_memory(owner, "chitchat", "今天天气不错随便聊聊",
                         source_kind="correction", actor="user")
    assert not r["ok"] and not r["written"]
    assert "门槛" in r["reason"]


def test_sensitive_blocked_and_audited(client, owner):
    r = mem.write_memory(owner, "cost", "进价为 12 元 api_key=sk-1234567890abcdefghij",
                         source_kind="correction", actor="user")
    assert not r["ok"] and r.get("blocked_sensitive")
    r2 = mem.write_memory(owner, "preference", "身份证 110101199001011234 记住",
                          source_kind="correction", actor="user")
    assert not r2["ok"] and r2.get("blocked_sensitive")
    audit = mem.list_audit(owner)
    assert any(a["action"] == "blocked_sensitive" for a in audit)


def test_cost_write_and_recall_with_citation(client, owner):
    r = mem.write_memory(owner, "cost", "进价为 12.5元",
                         value={"key": "进价", "amount": 12.5, "unit": "元"},
                         source_kind="correction", source_thread_id="th-1",
                         actor="user", basis="商家确认成本参数")
    assert r["ok"] and r["written"] and r["op"] == "ADD"
    out = mem.recall(owner, "帮我测算利润 进价 成本", k=5)
    assert out["citations"], "应召回成本记忆"
    cit = out["citations"][0]
    assert cit["memory_id"] == r["memory_id"]
    assert cit["source_thread_id"] == "th-1" and cit["created_at"]
    assert "非业务证据" in cit["note"]


def test_conflict_latest_wins_and提示(client, owner):
    mem.write_memory(owner, "cost", "毛利率为 30%",
                     value={"key": "毛利率", "amount": 30, "unit": "%"},
                     source_kind="correction", actor="user")
    r = mem.write_memory(owner, "cost", "毛利率为 35%",
                         value={"key": "毛利率", "amount": 35, "unit": "%"},
                         source_kind="correction", actor="user")
    assert r["op"] == "UPDATE" and r["conflicts"]
    out = mem.recall(owner, "毛利率 利润测算", k=5)
    contents = [c["content"] for c in out["citations"]]
    assert any("35%" in c for c in contents)
    assert not any("30%" in c for c in contents), "旧值不得再被召回"
    assert out["conflicts"], "冲突应提示以最新为准"


def test_delete_and_disable_not_recalled(client, owner):
    r = mem.write_memory(owner, "preference", "偏好只做国产平价品牌",
                         value={"key": "品牌偏好"}, source_kind="correction",
                         actor="user")
    mid = r["memory_id"]
    mem.set_status(owner, mid, "disabled", actor="user")
    out = mem.recall(owner, "品牌偏好 选品", k=5)
    assert all(c["memory_id"] != mid for c in out["citations"])
    mem.set_status(owner, mid, "active", actor="user")
    out = mem.recall(owner, "品牌偏好 选品", k=5)
    assert any(c["memory_id"] == mid for c in out["citations"])
    mem.set_status(owner, mid, "deleted", actor="user")
    out = mem.recall(owner, "品牌偏好 选品", k=5)
    assert all(c["memory_id"] != mid for c in out["citations"])


def test_rejected_memory_recalled(client, owner):
    mem.write_memory(owner, "rejected", "否决做跨境直邮方案，因为物流时效不可控且退货率高",
                     value={"key": "跨境直邮"}, source_kind="correction",
                     actor="user")
    out = mem.recall(owner, "跨境直邮 方案评估", k=5)
    assert any(c["category"] == "rejected" for c in out["citations"])


def test_extractor_rules(client):
    cands = mem.extract_candidates(
        "进价为 12.5元，物流费为 3元。否决低价引流方案，因为毛利太薄。偏好只做国产平价品牌。主营类目：家居用品")
    cats = {c["category"] for c in cands}
    assert "cost" in cats and "rejected" in cats and "preference" in cats
    cost = [c for c in cands if c["category"] == "cost"]
    assert any(c["value"]["amount"] == 12.5 for c in cost)


def test_thread_summary_keeps_key_facts(client):
    from app import agent_events, agent_run_store as store
    store.ensure_schema()
    # 构造线程与 3 轮运行（直接落库，模拟多轮）
    from app import db
    c = db.conn()
    try:
        c.execute("INSERT INTO agent_threads(thread_id, task_id, owner_id, title,"
                  " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)"
                  " ON CONFLICT(thread_id) DO NOTHING",
                  ("th-sum", "th-sum", "mem-test-owner", "摘要测试", "active",
                   "2026-12-16T00:00:00+00:00", "2026-12-16T00:00:00+00:00"))
        for i in (1, 2, 3):
            c.execute("INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
                      " created_at, task_id, turn_index, owner_id, run_status)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO NOTHING",
                      (f"run-sum-{i}", "th-sum", f"第{i}轮测算", "completed", "{}",
                       "2026-12-16T00:00:00+00:00", "th-sum", i,
                       "mem-test-owner", "completed"))
        c.execute("INSERT INTO agent_steer_messages(id, run_id, thread_id, message,"
                  " status, received_at) VALUES(?,?,?,?,?,?)"
                  " ON CONFLICT(id) DO NOTHING",
                  ("steer-sum-1", "run-sum-2", "th-sum",
                   "纠正：进价改成 12.5 元不是 15 元", "received",
                   "2026-12-16T00:01:00+00:00"))
        c.commit()
    finally:
        c.close()
    agent_events.emit("run-sum-1", "conclusion.emitted",
                      {"status": "concluded", "evidence_ids": ["ev-1"],
                       "claims": [{"text": "测算毛利率 35%，进价 12.5 元时利润为正",
                                   "evidence_ids": ["ev-1"]}], "missing": []})
    summary = mem.summarize_thread("th-sum")
    assert summary["turns"] == 3
    assert summary["conclusions"], "摘要须保留结论"
    assert summary["key_numbers"], "摘要须保留关键数字"
    assert summary["corrections"], "摘要须保留用户纠正"
    ctx = mem.thread_context("th-sum")
    assert ctx["summary"] is not None and ctx["recent_turns"]


def test_api_crud_and_clear(client):
    r = client.post("/api/agent/memories", json={
        "category": "cost", "content": "进价为 9.9元",
        "value": {"key": "进价", "amount": 9.9, "unit": "元"}})
    assert r.status_code == 200, r.text
    mid = r.json()["memory_id"]
    r = client.get("/api/agent/memories")
    assert any(m["id"] == mid for m in r.json()["memories"])
    r = client.post("/api/agent/memories", json={
        "category": "cost", "content": "api_key=sk-1234567890abcdefghij"})
    assert r.status_code == 422
    r = client.post(f"/api/agent/memories/{mid}/disable")
    assert r.status_code == 200
    r = client.post("/api/agent/memories/recall",
                    json={"query": "进价 成本", "k": 5})
    assert all(c["memory_id"] != mid for c in r.json()["citations"])
    r = client.post("/api/agent/memories/clear")
    assert r.status_code == 200 and r.json()["cleared"] >= 1
    r = client.get("/api/admin/agent/memories/audit")
    assert r.status_code == 200 and r.json()["blocked_count"] >= 1
