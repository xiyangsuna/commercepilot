"""M3 决策反哺注入测试：防污染零注入/降权标注/上限/出处、owner
键统一迁移双读回滚防串户、全闭环登记→回填→验证→再注入。
时间全部相对化，不读仓外文件。"""
import uuid
from datetime import datetime, timedelta, timezone

from app import agent_memory as mem
from app import db, decision_records as dr, owner_keys


def _now():
    return datetime.now(timezone.utc)


def _user_id(username):
    c = db.conn()
    try:
        r = c.execute("SELECT id FROM users WHERE username=?",
                      (username,)).fetchone()
        return str(r[0]) if r else None
    finally:
        c.close()


def _make_user(username, role="operator"):
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO users(email, username, hashed_password,"
            " is_active, is_superuser, is_verified, role, created_at)"
            " VALUES(?,?,?,1,0,1,?,?)",
            (f"{username}@test.local", username, "x", role,
             _now().isoformat()))
        c.commit()
        return _user_id(username)
    finally:
        c.close()


def _decision(owner, *, title="上架决策：宠物饮水机", product="宠物饮水机",
              mode="manual", expected=None, decided_days_ago=1,
              valid_days=90):
    r = dr.register_decision(
        owner_id=owner, run_id=f"run_{uuid.uuid4().hex[:10]}",
        artifact_id=f"art_{uuid.uuid4().hex[:8]}",
        approval_id=f"appr_{uuid.uuid4().hex[:10]}",
        scene="listing", title=title, product=product,
        hypothesis="夏季饮水需求上升，上架后销量达预期",
        action_summary="上架宠物饮水机物料",
        approval={"decision": "approve", "mode": mode,
                  "mode_label": "免审批自动批准" if mode == "auto"
                  else "人工批准",
                  "decided_by": "auto_approval_mode" if mode == "auto"
                  else str(owner)},
        expected_metrics=expected or {"expected_units": 100.0},
        valid_days=valid_days,
        decided_at=(_now() - timedelta(days=decided_days_ago)).isoformat(),
        actor="test")
    assert r["registered"], r
    return r["decision"]


def _verify(decision_id, units=120):
    r = dr.backfill_outcome(
        decision_id, actor="admin",
        manual_actual={"units": units, "matched_records": 12})
    assert r["decision"]["status"] == "verified", r
    return r["decision"]


# ---------------------------------------------------------------- 注入
def test_injection_only_verified_unexpired_with_provenance(client):
    owner = "owner-m3"
    good = _verify(_decision(owner)["decision_id"])
    bad = _decision(owner, title="上架决策：宠物饮水机二代")
    dr.backfill_outcome(bad["decision_id"], actor="admin",
                        manual_actual={"units": 10,
                                       "matched_records": 12})
    assert dr.get_decision(bad["decision_id"])["status"] == "falsified"
    expired = _verify(_decision(owner, title="上架决策：宠物饮水机旧款",
                                decided_days_ago=100,
                                valid_days=90)["decision_id"])
    # 有效期已过（decided 100 天前 + 90 天有效期）→ 不注入
    pending = _decision(owner, title="上架决策：宠物饮水机新款")
    items = dr.recall_experiences_for_injection(
        owner, "给宠物饮水机做上架物料，参考历史销量")
    ids = [i["decision_id"] for i in items]
    assert ids == [good["decision_id"]], ids
    assert bad["decision_id"] not in ids
    assert expired["decision_id"] not in ids
    assert pending["decision_id"] not in ids
    it = items[0]
    assert it["status_label"] == "已验证"
    assert it["attribution_confidence"] is not None
    assert it["valid_until"] and it["actual_result"]["units"] == 120
    assert it["provenance"]["run_id"] and it["provenance"]["approval_id"]
    assert "非证据" in it["note"]
    seg = dr.format_experience_segment(items)
    assert "历史决策参考（非证据）" in seg
    assert "销量 120" in seg and good["decision_id"] in seg


def test_injection_auto_and_corrected_downweighted_labeled(client):
    owner = "owner-m3-auto"
    auto = _verify(_decision(owner, mode="auto")["decision_id"])
    manual = _verify(_decision(owner)["decision_id"])
    items = dr.recall_experiences_for_injection(
        owner, "宠物饮水机上架物料")
    assert [i["decision_id"] for i in items] == [
        manual["decision_id"], auto["decision_id"]]
    assert any("auto" in f for f in items[1]["flags"])
    seg = dr.format_experience_segment(items)
    assert "auto 批准（降权）" in seg
    # 纠正后降权标注
    dr.correct_decision(manual["decision_id"], actor="admin",
                        lesson="人工纠正后的教训")
    items2 = dr.recall_experiences_for_injection(
        owner, "宠物饮水机上架物料")
    corrected = next(i for i in items2
                     if i["decision_id"] == manual["decision_id"])
    assert any("纠正" in f for f in corrected["flags"])
    assert corrected["score"] < items[0]["score"]


def test_injection_limit_and_irrelevant_empty(client):
    owner = "owner-m3-limit"
    for i in range(10):
        _verify(_decision(owner, title=f"上架决策：宠物饮水机{i}代")
                ["decision_id"])
    items = dr.recall_experiences_for_injection(
        owner, "宠物饮水机上架", limit=50)
    assert len(items) == dr.INJECTION_HARD_LIMIT
    items = dr.recall_experiences_for_injection(owner, "宠物饮水机上架")
    assert len(items) == dr.INJECTION_DEFAULT_LIMIT
    # 场景与关键词皆不相关 → 诚实无注入，不拿无关经验凑数
    assert dr.recall_experiences_for_injection(
        owner, "写一首关于秋天的诗") == []


def test_injection_record_and_admin_view(client):
    owner = _user_id("admin")
    dec = _verify(_decision(owner)["decision_id"])
    from app.codex_kernel import memory_adapter
    built = memory_adapter.build_run_prompt(
        {"run_id": "run_m3_inject", "owner_id": "admin",
         "goal": "宠物饮水机上架物料怎么做"})
    assert built["decision_count"] == 1
    assert "历史决策参考（非证据）" in built["prompt"]
    assert dec["decision_id"] in built["prompt"]
    injections = dr.list_injections(owner)
    assert len(injections) == 1
    assert injections[0]["run_id"] == "run_m3_inject"
    assert injections[0]["decision_ids"] == [dec["decision_id"]]
    audit = dr.list_audit(owner)
    assert any(a["action"] == "injected"
               and a["decision_id"] == dec["decision_id"] for a in audit)
    r = client.get("/api/admin/decisions/injections")
    assert r.status_code == 200 and r.json()["total"] == 1


def test_backfill_generates_lesson_and_data_not_connected(client):
    dec = _decision("owner-m3-lesson")
    r = dr.backfill_outcome(dec["decision_id"], actor="admin")
    # 无销售数据（商品无记录）诚实空状态，不编造、不注入
    assert r["decision"]["status"] == "pending_observation"
    assert r["decision"]["actual_result"]["data_status"] in (
        "no_data", "not_connected")
    assert dr.recall_experiences_for_injection(
        "owner-m3-lesson", "宠物饮水机上架") == []
    r = dr.backfill_outcome(
        dec["decision_id"], actor="admin",
        manual_actual={"units": 130, "matched_records": 15})
    assert r["decision"]["status"] == "verified"
    assert "预期 100" in r["decision"]["lesson"]
    assert "实际 130" in r["decision"]["lesson"]
    # 人工教训不被自动教训覆盖
    dr.correct_decision(dec["decision_id"], actor="admin",
                        lesson="人工教训保留")
    dr.backfill_outcome(dec["decision_id"], actor="admin",
                        manual_actual={"units": 140,
                                       "matched_records": 15})
    assert dr.get_decision(dec["decision_id"])["lesson"] == "人工教训保留"


# ---------------------------------------------------------------- owner
def test_owner_canonical_mapping_and_no_guess_merge(client):
    admin_id = _user_id("admin")
    assert admin_id
    assert owner_keys.canonical_owner_id("admin") == admin_id
    assert owner_keys.canonical_owner_id(int(admin_id)) == admin_id
    assert owner_keys.canonical_owner_id(admin_id) == admin_id
    # operator/空 → 默认商家（admin 为超管/owner 引导账号）
    assert owner_keys.canonical_owner_id("operator") == \
        owner_keys.default_merchant_id()
    assert owner_keys.canonical_owner_id("") == \
        owner_keys.default_merchant_id()
    # 未知文本保留原值，绝不猜测合并到默认商家（防串户）
    assert owner_keys.canonical_owner_id("ghost-merchant") == \
        "ghost-merchant"
    variants = owner_keys.owner_variants("admin")
    assert admin_id in variants and "admin" in variants


def test_owner_migration_dual_read_rollback_idempotent(client):
    admin_id = _user_id("admin")
    other_id = _make_user("merchant-b")
    # 存量：username 文本记忆 + operator 决策 + 另一商家记忆
    mem.write_memory("admin", "cost", "进价为 12.5元",
                     value={"key": "进价"}, source_kind="correction",
                     actor="admin")
    # write 已 canonical 化；手工改回文本写法模拟迁移前存量
    c = db.conn()
    try:
        c.execute("UPDATE merchant_memories SET owner_id='admin'"
                  " WHERE owner_id=?", (admin_id,))
        c.execute("INSERT INTO cases(id, analysis_id, question, keyword,"
                  " keywords_json, conclusion, verdict, confidence,"
                  " created_at) VALUES('case-m3-owner',NULL,'q','k',"
                  "'[]','c','go',0.8,?)", (_now().isoformat(),))
        c.commit()
    finally:
        c.close()
    mem.write_memory("merchant-b", "cost", "进价为 99元",
                     value={"key": "进价"}, source_kind="correction",
                     actor="merchant-b")
    dec = _decision("operator")
    # 双读：迁移前按 users.id 也能读到 username 存量
    assert mem.list_memories(admin_id)
    assert dr.list_decisions(owner_keys.default_merchant_id())
    dry = owner_keys.migrate_owner_keys(actor="admin", dry_run=True)
    assert dry["dry_run"] and dry["total_to_rewrite"] >= 2
    report = owner_keys.migrate_owner_keys(actor="admin")
    assert report["batch_id"] and report["rewritten"] >= 2
    assert report["dual_read_check"]["status"] == "pass", report
    # 改写后 canonical 落库，另一商家不串户
    c = db.conn()
    try:
        owners = {r[0] for r in c.execute(
            "SELECT DISTINCT owner_id FROM merchant_memories").fetchall()}
        case_owner = c.execute(
            "SELECT owner_id FROM cases WHERE id='case-m3-owner'"
        ).fetchone()[0]
        dec_owner = c.execute(
            "SELECT owner_id FROM decision_records WHERE decision_id=?",
            (dec["decision_id"],)).fetchone()[0]
    finally:
        c.close()
    assert owners == {admin_id, other_id}, owners
    assert case_owner == owner_keys.default_merchant_id()
    assert dec_owner == owner_keys.default_merchant_id()
    assert mem.list_memories(other_id)[0]["content"].startswith("进价为 99")
    # 幂等：重复执行改写 0
    again = owner_keys.migrate_owner_keys(actor="admin")
    assert again["rewritten"] == 0, again
    # 回滚恢复原值
    rb = owner_keys.rollback_owner_migration(report["batch_id"],
                                             actor="admin")
    assert rb["ok"] and rb["restored"] == report["rewritten"]
    c = db.conn()
    try:
        assert c.execute(
            "SELECT owner_id FROM merchant_memories"
            " WHERE content LIKE '进价为 12.5%'").fetchone()[0] == "admin"
        assert c.execute(
            "SELECT owner_id FROM cases WHERE id='case-m3-owner'"
        ).fetchone()[0] is None
    finally:
        c.close()
    # 回滚后双读仍可达
    assert mem.list_memories(admin_id)


def test_owner_migration_admin_api_and_forbidden(client, operator_client):
    r = client.post("/api/admin/decisions/owner-migration",
                    json={"dry_run": True})
    assert r.status_code == 200, r.text
    assert r.json()["dry_run"] is True
    r = client.get("/api/admin/decisions/owner-migration/batches")
    assert r.status_code == 200 and "batches" in r.json()
    r = operator_client.post("/api/admin/decisions/owner-migration",
                             json={"dry_run": True})
    assert r.status_code == 403
    r = operator_client.get("/api/admin/decisions/injections")
    assert r.status_code == 403


# ---------------------------------------------------------------- 闭环
def test_full_loop_register_backfill_verify_reinject(client):
    """登记（真实审批路径）→回填→验证→再注入（新 run prompt）。"""
    from app import agent_approvals
    from app import agent_run_store as store
    owner = "admin"
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    store.ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status,"
            " payload_json, created_at, run_status, owner_id, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,1)",
            (run_id, run_id, "给宠物饮水机做上架物料", "waiting_approval",
             "{}", _now().isoformat(), "waiting_approval", owner))
        c.commit()
    finally:
        c.close()
    art = store.create_artifact(
        run_id, "listing_draft",
        {"product": "宠物饮水机", "expected_units": 100,
         "hypothesis": "夏季饮水需求上升，上架后销量达预期"},
        evidence_ids=["ev_m3_loop"])
    appr = store.create_approval(
        run_id, "step1", art["artifact_id"],
        {"action": "deliver_listing_draft", "tool": "listing.deliver_draft"})
    out = agent_approvals.approve_and_execute(
        appr["approval_id"], owner,
        executor=lambda a, ap, ar: {"business_ref": {"type": "listing_draft"}})
    assert out["execution_status"] == "succeeded", out
    decs = dr.list_decisions(owner)
    assert len(decs) == 1 and decs[0]["status"] == "pending_observation"
    dec = decs[0]
    # owner 已 canonical 为 users.id
    assert dec["owner_id"] == _user_id("admin")
    # 回填实际 → 验证
    r = client.post(f"/api/admin/decisions/{dec['decision_id']}/backfill",
                    json={"manual_actual": {"units": 126,
                                            "matched_records": 14}})
    assert r.status_code == 200, r.text
    assert r.json()["decision"]["status"] == "verified"
    # 再注入：新 run prompt 含历史决策参考 + 注入记录
    from app.codex_kernel import memory_adapter
    built = memory_adapter.build_run_prompt(
        {"run_id": "run_m3_loop_next", "owner_id": owner,
         "goal": "宠物饮水机再上架一款，销量预期怎么定"})
    assert built["decision_count"] == 1
    assert "历史决策参考（非证据）" in built["prompt"]
    assert "销量 126" in built["prompt"]
    injections = dr.list_injections(owner)
    assert injections[0]["decision_ids"] == [dec["decision_id"]]
    # sweep 结果含可注入数
    sweep = dr.sweep_due_outcomes(actor="admin")
    assert sweep["injectable_now"] >= 1
