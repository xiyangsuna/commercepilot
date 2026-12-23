"""M2 决策记忆记录测试：登记率/回填流转/证伪零注入/删除纠正审计/
存量链接回填/管理 API 权限。时间全部相对化，不读仓外文件。"""
import uuid
from datetime import datetime, timedelta, timezone

from app import agent_approvals, db, decision_records as dr
from app import agent_run_store as store


def _now():
    return datetime.now(timezone.utc)


def _make_run(owner="owner-m2", goal="给宠物饮水机做上架物料"):
    store.ensure_schema()
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, run_status, owner_id, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,1)",
            (run_id, run_id, goal, "waiting_approval", "{}",
             _now().isoformat(), "waiting_approval", owner))
        c.commit()
    finally:
        c.close()
    return run_id


def _approve_draft(owner="owner-m2", actor=None, content=None,
                   action=None, goal="给宠物饮水机做上架物料"):
    actor = actor or owner
    run_id = _make_run(owner, goal)
    art = store.create_artifact(
        run_id, "listing_draft",
        content or {"product": "宠物饮水机", "expected_units": 100,
                    "expected_margin_rate": 0.3,
                    "hypothesis": "夏季饮水需求上升，上架后 14 天销量达预期"},
        evidence_ids=["ev_test_1"])
    appr = store.create_approval(
        run_id, "step1", art["artifact_id"],
        action or {"action": "deliver_listing_draft",
                   "tool": "listing.deliver_draft"})
    out = agent_approvals.approve_and_execute(
        appr["approval_id"], actor,
        executor=lambda a, ap, ar: {"business_ref": {"type": "listing_draft"}})
    assert out["execution_status"] == "succeeded", out
    return run_id, art, appr


def _seed_sales(product, rows):
    from app.services.sales import ensure_sales_schema
    ensure_sales_schema()
    c = db.conn()
    try:
        for i, (qty, amount, cost) in enumerate(rows):
            c.execute(
                "INSERT INTO sales_records(sale_date, product, category,"
                " quantity, amount, refund_amount, cost, order_id, source,"
                " dedupe_hash, raw_json, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ((_now() - timedelta(days=1)).date().isoformat(), product,
                 "宠物用品", qty, amount, 0, cost, f"ord-{i}", "test",
                 f"hash-{product}-{i}-{uuid.uuid4().hex[:8]}", "{}",
                 _now().isoformat()))
        c.commit()
    finally:
        c.close()


# ---------------------------------------------------------------- 登记
def test_approved_write_decision_registered_with_provenance(client):
    run_id, art, appr = _approve_draft()
    decs = dr.list_decisions("owner-m2")
    assert len(decs) == 1
    d = decs[0]
    assert d["run_id"] == run_id and d["artifact_id"] == art["artifact_id"]
    assert d["approval_id"] == appr["approval_id"]
    assert d["scene"] == "listing" and d["scene_label"] == "上架"
    assert d["status"] == "pending_observation"
    assert d["product"] == "宠物饮水机"
    assert d["expected_metrics"]["expected_units"] == 100
    assert d["evidence_ids"] == ["ev_test_1"]
    assert d["approval"]["mode"] == "manual"
    assert d["observe_until"] > d["created_at"]
    assert d["valid_until"] > d["observe_until"]


def test_registration_rate_100_percent_including_auto(client):
    _approve_draft()
    _approve_draft(actor="auto_approval_mode",
                   content={"product": "猫砂", "expected_units": 50},
                   goal="猫砂上架")
    stats = dr.registration_stats()
    assert stats["approved_approvals"] == 2
    assert stats["registered_decisions"] == 2
    assert stats["registration_rate"] == 1.0
    assert stats["registration_failures"] == 0
    auto = [d for d in dr.list_decisions("owner-m2")
            if d["approval"]["mode"] == "auto"]
    assert len(auto) == 1
    assert auto[0]["approval"]["mode_label"] == "免审批自动批准"


def test_bridge_elicitation_accept_registers_decline_does_not(client):
    from app.codex_kernel.approval_bridge import ApprovalBridge
    bridge = ApprovalBridge(timeout_s=5)
    run_id = _make_run(goal="客服回复草稿发送")
    art = store.create_artifact(run_id, "support_draft",
                                {"product": "宠物饮水机"})
    appr = store.create_approval(
        run_id, "codex_elicitation", art["artifact_id"],
        {"kind": "mcp_elicitation", "tool": "support.send_reply",
         "elicitation_id": "elic-1", "message": "发送客服回复"})
    bridge.decide(appr["approval_id"], "accept", decided_by="owner-m2")
    decs = dr.list_decisions("owner-m2")
    assert len(decs) == 1 and decs[0]["scene"] == "support"
    assert decs[0]["approval"]["source"] == "codex_elicitation"
    # 重放 decide 不双登记
    bridge.decide(appr["approval_id"], "accept", decided_by="owner-m2")
    assert len(dr.list_decisions("owner-m2")) == 1
    # decline 不登记写决策
    appr2 = store.create_approval(
        run_id, "codex_elicitation", art["artifact_id"],
        {"kind": "mcp_elicitation", "tool": "support.send_reply",
         "elicitation_id": "elic-2"})
    bridge.decide(appr2["approval_id"], "decline", decided_by="owner-m2")
    assert len(dr.list_decisions("owner-m2")) == 1


def test_registration_failure_isolated_and_counted(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("登记落库模拟故障")
    monkeypatch.setattr(dr, "register_from_approval", boom)
    # 主链路不受影响：审批执行照常成功
    _approve_draft()
    stats = dr.registration_stats()
    assert stats["registration_failures"] == 1
    assert stats["registered_decisions"] == 0


# ---------------------------------------------------------------- 回填
def test_backfill_verified_from_sales(client):
    _approve_draft()
    _seed_sales("宠物饮水机", [(60, 6000, 60), (50, 5000, 60)])
    d = dr.list_decisions("owner-m2")[0]
    r = dr.backfill_outcome(d["decision_id"], actor="admin")
    dec = r["decision"]
    assert dec["status"] == "verified", dec
    assert dec["actual_result"]["data_status"] == "connected"
    assert dec["actual_result"]["units"] == 110
    assert dec["attribution_confidence"] is not None
    assert all(ch["passed"] for ch in dec["actual_result"]["checks"])


def test_backfill_falsified_and_zero_injection(client):
    _approve_draft(content={"product": "滞销玩具", "expected_units": 1000,
                            "hypothesis": "玩具会大卖"}, goal="滞销玩具上架")
    _seed_sales("滞销玩具", [(5, 250, 30)])
    d = dr.list_decisions("owner-m2")[0]
    r = dr.backfill_outcome(d["decision_id"], actor="admin")
    assert r["decision"]["status"] == "falsified"
    # 证伪零注入接点断言
    assert dr.injectable_experiences("owner-m2") == []


def test_backfill_data_not_connected_honest_empty(client):
    _approve_draft(content={"expected_units": 10}, goal="无商品决策")
    d = dr.list_decisions("owner-m2")[0]
    r = dr.backfill_outcome(d["decision_id"], actor="admin")
    dec = r["decision"]
    assert dec["status"] == "pending_observation"
    assert dec["actual_result"]["data_status"] == "not_connected"
    assert "不编造" in dec["actual_result"]["note"]
    assert "units" not in dec["actual_result"]


def test_sweep_due_and_expiry_not_deleted(client):
    past = (_now() - timedelta(days=1)).isoformat()
    # 到期观察 + 有销售 → 验证；已验证但有效期过 → 过期失效不删除
    r1 = dr.register_decision(
        owner_id="owner-m2", scene="selection", title="选品决策A",
        product="宠物饮水机", expected_metrics={"expected_units": 10},
        approval={"decision": "approve", "mode": "manual"})
    _seed_sales("宠物饮水机", [(20, 2000, 60)])
    dr.correct_decision(r1["decision"]["decision_id"], actor="admin",
                        observe_until=past)
    r2 = dr.register_decision(
        owner_id="owner-m2", scene="selection", title="已验证旧经验",
        product="猫砂", expected_metrics={"expected_units": 1},
        approval={"decision": "approve", "mode": "manual"})
    dr.backfill_outcome(r2["decision"]["decision_id"], actor="admin",
                        manual_actual={"units": 5, "matched_records": 3})
    assert dr.get_decision(
        r2["decision"]["decision_id"])["status"] == "verified"
    dr.correct_decision(r2["decision"]["decision_id"], actor="admin",
                        valid_until=past)
    out = dr.sweep_due_outcomes(actor="admin")
    assert out["verified"] == 1 and out["verified_expired"] == 1
    expired = dr.get_decision(r2["decision"]["decision_id"])
    assert expired["status"] == "expired" and not expired["deleted_at"]
    # 过期经验零注入；新验证经验可注入且带出处
    inj = dr.injectable_experiences("owner-m2")
    assert [x["title"] for x in inj] == ["选品决策A"]
    assert inj[0]["provenance"]["decision_id"] if "decision_id" in \
        inj[0]["provenance"] else inj[0]["decision_id"]


# ---------------------------------------------------------------- 纠正/删除/审计
def test_correct_delete_and_audit(client):
    _approve_draft()
    d = dr.list_decisions("owner-m2")[0]
    r = dr.correct_decision(d["decision_id"], actor="admin:boss",
                            lesson="夏季上架饮水机销量达预期，可复用",
                            hypothesis="纠正后的假设")
    assert r["ok"] and set(r["changed"]) == {"lesson", "hypothesis"}
    assert dr.get_decision(d["decision_id"])["lesson"].startswith("夏季")
    audit = dr.list_audit("owner-m2")
    actions = [a["action"] for a in audit]
    assert "registered" in actions and "corrected" in actions
    corr = next(a for a in audit if a["action"] == "corrected")
    assert corr["actor"] == "admin:boss"
    assert corr["detail"]["changes"]["lesson"]["to"].startswith("夏季")
    # 删除软删：列表不可见、审计留痕、不可注入
    assert dr.delete_decision(d["decision_id"], actor="admin:boss")["ok"]
    assert dr.list_decisions("owner-m2") == []
    assert dr.get_decision(d["decision_id"])["deleted_at"]
    assert "deleted" in [a["action"] for a in dr.list_audit("owner-m2")]


# ---------------------------------------------------------------- 存量回填
def test_legacy_backfill_links_with_confidence(client):
    from app import cases as cases_mod
    from app.services.hypotheses import create_hypothesis
    from app.services.review import record_prediction
    run_id, art, _ = _approve_draft()
    # case-run 前缀存量 case（模拟 M2 前沉淀：直写表绕过直填）
    dr.ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO cases(id,analysis_id,question,keyword,"
            "keywords_json,conclusion,verdict,confidence,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (f"case-run-{run_id}", run_id, "饮水机选品?", "饮水机", "[]",
             "建议上架", "go", 0.8, _now().isoformat()))
        c.execute(
            "INSERT INTO cases(id,analysis_id,question,keyword,"
            "keywords_json,conclusion,verdict,confidence,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            ("case-orphan", "analysis-x", "无线索?", "", "[]", "?", None,
             None, _now().isoformat()))
        c.commit()
    finally:
        c.close()
    hyp = create_hypothesis("宠物饮水机", "上架后销量达预期",
                            expected_units=100, source_type="case",
                            source_id=f"case-run-{run_id}")
    pred = record_prediction("宠物饮水机", 100, 100, 0.05, 0.1, 60,
                             case_id=f"case-run-{run_id}")
    report = dr.backfill_legacy_links(actor="admin")
    assert report["tables"]["cases"]["linked_run"] == 1
    assert report["tables"]["cases"]["unlinked"] == 1
    assert report["tables"]["hypotheses"]["linked_run"] == 1
    assert report["tables"]["review_predictions"]["linked_run"] == 1
    c = db.conn()
    try:
        case = dict(c.execute("SELECT run_id, artifact_id,"
                              " link_confidence, link_basis FROM cases"
                              " WHERE id=?", (f"case-run-{run_id}",)
                              ).fetchone())
        hyp_row = dict(c.execute(
            "SELECT run_id, link_confidence FROM hypotheses WHERE id=?",
            (hyp["id"],)).fetchone())
        pred_row = dict(c.execute(
            "SELECT run_id, link_confidence FROM review_predictions"
            " WHERE id=?", (pred["id"],)).fetchone())
    finally:
        c.close()
    assert case["run_id"] == run_id and case["link_confidence"] == 1.0
    assert case["artifact_id"] == art["artifact_id"]
    assert hyp_row["run_id"] == run_id and hyp_row["link_confidence"] == 0.9
    assert pred_row["run_id"] == run_id
    # save_case 重跑不清除已回填链接
    cases_mod.save_case_from_run(run_id, "饮水机选品?", "饮水机",
                                 "建议上架", "go", 0.8)
    c = db.conn()
    try:
        again = dict(c.execute("SELECT run_id, artifact_id FROM cases"
                               " WHERE id=?", (f"case-run-{run_id}",)
                               ).fetchone())
    finally:
        c.close()
    assert again["run_id"] == run_id
    assert again["artifact_id"] == art["artifact_id"]


# ---------------------------------------------------------------- 管理 API
def test_admin_api_decisions_crud_and_audit(client):
    _approve_draft(owner="admin")
    r = client.get("/api/admin/decisions")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    assert body["stats"]["registration_rate"] == 1.0
    did = body["decisions"][0]["decision_id"]
    r = client.put(f"/api/admin/decisions/{did}",
                   json={"lesson": "管理端纠正的教训"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/admin/decisions/{did}/backfill",
                    json={"manual_actual": {"units": 120,
                                            "margin_rate": 0.35,
                                            "matched_records": 9}})
    assert r.status_code == 200, r.text
    assert r.json()["decision"]["status"] == "verified"
    r = client.get("/api/admin/decisions/audit")
    actions = [a["action"] for a in r.json()["audit"]]
    assert "corrected" in actions and "outcome_backfilled" in actions
    r = client.delete(f"/api/admin/decisions/{did}")
    assert r.status_code == 200
    assert client.get("/api/admin/decisions").json()["total"] == 0
    r = client.post("/api/admin/decisions/backfill-legacy")
    assert r.status_code == 200 and "summary" in r.json()
    r = client.post("/api/admin/decisions/backfill-sweep")
    assert r.status_code == 200 and "checked" in r.json()


def test_admin_api_forbidden_for_operator(operator_client):
    r = operator_client.get("/api/admin/decisions")
    assert r.status_code == 403
    r = operator_client.post("/api/admin/decisions/backfill-sweep")
    assert r.status_code == 403


def test_admin_memory_correct_delete_audited(client):
    from app import agent_memory as mem
    mem.write_memory("admin", "cost", "进价为 12.5元",
                     value={"key": "进价", "amount": 12.5, "unit": "元"},
                     source_kind="correction", actor="admin")
    items = client.get("/api/admin/agent/memories").json()["memories"]
    assert items
    mid = items[0]["id"]
    r = client.put(f"/api/admin/agent/memories/{mid}",
                   json={"content": "进价为 13元（已纠正）"})
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/admin/agent/memories/{mid}")
    assert r.status_code == 200
    audit = client.get("/api/admin/agent/memories/audit").json()["audit"]
    assert any(a["action"] == "deleted" and "admin:" in a["actor"]
               for a in audit)
