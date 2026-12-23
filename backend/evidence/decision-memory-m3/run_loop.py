#!/usr/bin/env python3
"""M3 全闭环实证（本地隔离栈，真实代码路径）。

登记（agent_approvals.approve_and_execute 真实审批落账）→ 结果
回填（人工录入实际值；无真实店铺数据，数据未连接口径诚实标注）
→ 验证（status=已验证+自动教训）→ 再注入（memory_adapter.
build_run_prompt 新 run 上下文含历史决策参考+注入记录落账）。
另含 owner 迁移 dry-run/执行/双读校验/回滚实证。

诚实口径：本地隔离 SQLite 栈 + 确定性路径，credits=0，未跑真实
模型任务；试用栈真实审批闭环需集成线部署 M3 代码后以商家账号
操作补证（试用栈当前为 M3 前代码，本线不重启试用栈、不持有
登录凭据）。种子决策为验收场景数据，非真实经营数据。

用法：COMMERCEPILOT_DB_PATH=<隔离库路径> python run_loop.py
输出：同目录 loop-evidence.json
"""
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("AUTOMATION_ENABLED", "0")
os.environ.setdefault("CP_OBS_POLLER", "0")
os.environ.setdefault("BACKUP_ENABLED", "0")


def main() -> int:
    from app import agent_approvals, agent_memory as mem, db
    from app import agent_run_store as store
    from app import decision_records as dr, owner_keys
    from app.codex_kernel import memory_adapter

    db.init_db()
    now = datetime.now(timezone.utc).isoformat()
    # 商家账号（验收种子）：admin 超管 + 第二商家验防串户
    c = db.conn()
    try:
        from app.auth import password_helper
        for username, role, su in (("m3-admin", "owner", 1),
                                   ("m3-merchant-b", "operator", 0)):
            c.execute(
                "INSERT OR IGNORE INTO users(email, username,"
                " hashed_password, is_active, is_superuser, is_verified,"
                " role, created_at) VALUES(?,?,?,1,?,1,?,?)",
                (f"{username}@local", username,
                 password_helper.hash("m3-loop-password"), su, role, now))
        c.commit()
        admin_id = str(c.execute(
            "SELECT id FROM users WHERE username='m3-admin'"
        ).fetchone()[0])
    finally:
        c.close()

    evidence = {"generated_at": now, "credits": 0,
                "scope": "本地隔离栈真实代码路径（确定性），非试用栈、"
                         "非模型真跑；种子为验收场景数据",
                "admin_user_id": admin_id}

    # 1) 登记：真实审批路径 approve_and_execute
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    store.ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status,"
            " payload_json, created_at, run_status, owner_id, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,1)",
            (run_id, run_id, "给宠物饮水机做上架物料", "waiting_approval",
             "{}", now, "waiting_approval", "m3-admin"))
        c.commit()
    finally:
        c.close()
    art = store.create_artifact(
        run_id, "listing_draft",
        {"product": "宠物饮水机", "expected_units": 100,
         "expected_margin_rate": 0.3,
         "hypothesis": "夏季饮水需求上升，上架后 14 天销量达预期"},
        evidence_ids=["ev_m3_loop_1"])
    appr = store.create_approval(
        run_id, "step1", art["artifact_id"],
        {"action": "deliver_listing_draft", "tool": "listing.deliver_draft"})
    out = agent_approvals.approve_and_execute(
        appr["approval_id"], "m3-admin",
        executor=lambda a, ap, ar: {"business_ref": {"type": "listing_draft"}})
    dec = dr.list_decisions("m3-admin")[0]
    evidence["register"] = {
        "run_id": run_id, "artifact_id": art["artifact_id"],
        "approval_id": appr["approval_id"],
        "execution_status": out["execution_status"],
        "decision_id": dec["decision_id"], "owner_id": dec["owner_id"],
        "scene": dec["scene"], "status": dec["status"],
        "expected_metrics": dec["expected_metrics"]}

    # 2) 回填：先数据未连接诚实空状态，再人工录入实际验证
    r0 = dr.backfill_outcome(dec["decision_id"], actor="admin:m3-admin")
    evidence["backfill_data_not_connected"] = {
        "status": r0["decision"]["status"],
        "data_status": r0["decision"]["actual_result"]["data_status"],
        "note": r0["decision"]["actual_result"].get("note")}
    r1 = dr.backfill_outcome(
        dec["decision_id"], actor="admin:m3-admin",
        manual_actual={"units": 126, "margin_rate": 0.34,
                       "matched_records": 14})
    evidence["backfill_verify"] = {
        "status": r1["decision"]["status"],
        "attribution_confidence": r1["decision"]["attribution_confidence"],
        "lesson": r1["decision"]["lesson"],
        "checks": r1["decision"]["actual_result"].get("checks")}

    # 3) 再注入：新 run prompt 含历史决策参考 + 注入记录
    mem.write_memory("m3-admin", "cost", "宠物饮水机进价为 42元",
                     value={"key": "进价"}, source_kind="correction",
                     actor="m3-admin")
    built = memory_adapter.build_run_prompt(
        {"run_id": "run_m3_loop_next", "owner_id": "m3-admin",
         "goal": "宠物饮水机再上架一款，销量预期怎么定"})
    evidence["reinject"] = {
        "run_id": "run_m3_loop_next",
        "decision_count": built["decision_count"],
        "memory_count": built["memory_count"],
        "prompt_excerpt": built["prompt"][:1200],
        "injections": dr.list_injections("m3-admin")}

    # 4) owner 迁移：存量文本行 → dry-run/执行/双读/回滚
    # 三表存量种子：成本配置（新建即归默认商家）+ 案例/打法无 owner 存量
    from app.services import merchant_config
    merchant_config.upsert_config("taobao", "宠物用品", "宠物饮水机",
                                  purchase_cost_cny=42.0)
    c = db.conn()
    try:
        c.execute("INSERT OR IGNORE INTO cases(id, analysis_id, question,"
                  " keyword, keywords_json, conclusion, verdict,"
                  " confidence, created_at) VALUES('case-m3-loop',NULL,"
                  "'饮水机选品','饮水机','[]','建议上架','go',0.8,?)",
                  (now,))
        c.execute("INSERT OR IGNORE INTO playbooks(scene, title,"
                  " steps_json, source_url, source_type, market,"
                  " evidence, origin, keywords_json, created_at)"
                  " VALUES('listing','饮水机上架打法','[]','',"
                  "'manual','cn','','seed','[]',?)", (now,))
        c.commit()
    finally:
        c.close()
    c = db.conn()
    try:
        c.execute("UPDATE merchant_memories SET owner_id='m3-admin'"
                  " WHERE owner_id=?", (admin_id,))
        c.commit()
    finally:
        c.close()
    dry = owner_keys.migrate_owner_keys(actor="admin:m3-admin",
                                       dry_run=True)
    mig = owner_keys.migrate_owner_keys(actor="admin:m3-admin")
    evidence["owner_migration"] = {
        "dry_run_total_to_rewrite": dry["total_to_rewrite"],
        "batch_id": mig["batch_id"], "rewritten": mig["rewritten"],
        "dual_read_check": mig["dual_read_check"]["status"],
        "tables": mig["tables"]}
    rb = owner_keys.rollback_owner_migration(mig["batch_id"],
                                             actor="admin:m3-admin")
    evidence["owner_migration"]["rollback_restored"] = rb["restored"]
    # 回滚后双读仍可召回；再执行迁移收尾为 canonical 态供截图
    evidence["owner_migration"]["dual_read_after_rollback"] = bool(
        mem.list_memories(admin_id))
    mig2 = owner_keys.migrate_owner_keys(actor="admin:m3-admin")
    evidence["owner_migration"]["re_migrated_rewritten"] = \
        mig2["rewritten"]
    evidence["sweep"] = dr.sweep_due_outcomes(actor="admin:m3-admin")

    out_path = Path(__file__).with_name("loop-evidence.json")
    out_path.write_text(json.dumps(evidence, ensure_ascii=False,
                                   indent=2, default=str),
                        encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in
                      ("register", "backfill_verify", "sweep")},
                     ensure_ascii=False, indent=2, default=str))
    print("decision_count=", built["decision_count"],
          "injections=", len(evidence["reinject"]["injections"]))
    print("evidence ->", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
