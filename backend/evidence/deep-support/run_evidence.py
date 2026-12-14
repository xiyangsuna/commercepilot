"""模块 C 客服深化证据：种子工单 + 导入样本跑通复用/批量/升级/统计全链路。

运行：cd backend && ../.venv/bin/python evidence/deep-support/run_evidence.py
输出：同目录 evidence.json（原始结果）与 evidence.md（摘要）。
使用临时数据库，不污染开发库；连接器未配置时升级推送如实记录 needs_config。
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
TMP = tempfile.mkdtemp(prefix="cp-deep-support-")
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(TMP) / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(TMP) / "ckpt.db")
os.environ["COMMERCEPILOT_BACKUP_DIR"] = str(Path(TMP) / "backups")
os.environ["LOG_DIR"] = str(Path(TMP) / "logs")
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "evidence-admin-password"
os.environ["BACKUP_ENABLED"] = "0"
os.environ["SHOPME_OFFLINE"] = "1"
for k in ("DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL",
          "GENERIC_WEBHOOK_URL", "OPENAI_API_KEY"):
    os.environ.pop(k, None)

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.services.support_deep_router import router as deep_router  # noqa: E402

if "/api/support/policies" not in {getattr(r, "path", "") for r in app.routes}:
    app.include_router(deep_router)

out = {"generated_at": datetime.now(timezone.utc).isoformat(), "steps": {}}

with TestClient(app) as c:
    r = c.post("/api/auth/login", json={"username": "admin",
                                        "password": "evidence-admin-password"})
    assert r.status_code == 200, r.text

    # 1) 种子工单（启动时已 seed）+ 批量导入样本
    tickets = c.get("/api/support/tickets").json()
    out["steps"]["seed_tickets"] = {
        "total": len(tickets["items"]),
        "demo": sum(1 for t in tickets["items"] if t["is_demo"])}

    imp = c.post("/api/support/import", json={"records": [
        {"text": "我的包裹到哪了？下单三天了还没动静，物流一直不更新", "order_id": "SO-1001"},
        {"text": "包裹到哪了，下单三天物流没动静", "order_id": "SO-1002"},
        {"text": "收到货不合适，想退货退款"},
        {"text": "地址写错了，能帮我改地址吗"},
        {"text": "这个多少钱？还有货吗，想咨询一下"},
        {"text": "物流显示已签收但我没收到包裹"},
    ]})
    assert imp.status_code == 200, imp.text
    out["steps"]["import"] = imp.json()
    created = {row["line"]: row["ticket_id"] for row in imp.json()["created"]}

    # 2) 批量批准两张物流工单并确认发送（形成可复用历史回复）
    batch = c.post("/api/support/deep/batch-decide", json={
        "ticket_ids": [created[1], created[6], "TKT-not-exist"],
        "decision": "approve"})
    assert batch.status_code == 200, batch.text
    out["steps"]["batch_approve"] = batch.json()
    for tid in (created[1], created[6]):
        s = c.post(f"/api/support/tickets/{tid}/confirm-sent",
                   json={"sender": "admin", "channel": "manual_copy"})
        assert s.status_code == 200, s.text

    # 3) 新相似工单 → 复用推荐 → 一键采用
    sim = c.get(f"/api/support/deep/tickets/{created[2]}/similar")
    assert sim.status_code == 200, sim.text
    out["steps"]["similar"] = sim.json()
    top = sim.json()["recommendations"][0]
    reuse = c.post(f"/api/support/deep/tickets/{created[2]}/reuse",
                   json={"source_ticket_id": top["ticket_id"]})
    assert reuse.status_code == 200, reuse.text
    out["steps"]["reuse"] = {
        "ticket_id": created[2], "source_ticket_id": top["ticket_id"],
        "similarity": top["similarity"],
        "draft_source": reuse.json()["draft_source"],
        "reuse_of": reuse.json()["reuse_of"]}

    # 4) 政策更新 → 新工单引用新版本
    upd = c.put("/api/support/policies/POL-RETURN-01", json={
        "text": "签收后 15 天内可申请无理由退货，退款原路返回",
        "change_note": "证据演示：退货期延长至 15 天"})
    assert upd.status_code == 200, upd.text
    tri = c.post("/api/support/triage", json={"text": "刚收到货想退货退款"})
    assert tri.status_code == 200, tri.text
    detail = c.get(f"/api/support/deep/tickets/{tri.json()['ticket_id']}").json()
    versions = c.get("/api/support/policies/POL-RETURN-01/versions").json()
    out["steps"]["policy_versioning"] = {
        "updated_policy": upd.json(),
        "new_ticket_policy_version": detail["policy_version"],
        "new_ticket_draft": detail["draft"],
        "versions": versions["items"]}

    # 5) 分类回填：改类一张 + 确认一张 → 统计
    recat = c.post(f"/api/support/deep/tickets/{created[5]}/recategorize",
                   json={"category": "order_status", "reason": "客户实际在问物流时效"})
    assert recat.status_code == 200, recat.text
    confirm = c.post(f"/api/support/deep/tickets/{created[3]}/recategorize",
                     json={"category": "return"})
    assert confirm.status_code == 200, confirm.text
    stats = c.get("/api/support/deep/category-stats").json()
    out["steps"]["category_feedback"] = {
        "recategorize": recat.json()["correction"],
        "confirm": confirm.json()["correction"],
        "stats": {k: stats[k] for k in ("total_reviewed", "correction_count",
                                         "correct_count", "accuracy",
                                         "confusion_pairs", "per_category")}}

    # 6) SLA 升级：回填一张 3 小时前的待审批工单后扫描
    from app.services.support import make_ticket
    old = make_ticket("我的包裹到哪了？下单三天了还没动静",
                      now=datetime.now(timezone.utc) - timedelta(hours=3))
    scan = c.post("/api/support/deep/escalations/scan",
                  json={"timeout_minutes": 60, "notify": True})
    assert scan.status_code == 200, scan.text
    out["steps"]["escalation"] = {
        "backdated_ticket_id": old["id"],
        "scan": {k: scan.json()[k] for k in
                 ("timeout_minutes", "scanned_overdue", "created",
                  "skipped_existing")},
        "events_for_backdated": [e for e in scan.json()["events"]
                                 if e["ticket_id"] == old["id"]],
        "notify": scan.json()["notify"]}
    rescan = c.post("/api/support/deep/escalations/scan",
                    json={"timeout_minutes": 60, "notify": True}).json()
    out["steps"]["escalation"]["rescan_created"] = rescan["created"]

    # 7) 总览
    out["steps"]["overview"] = c.get("/api/support/deep/overview").json()

here = Path(__file__).resolve().parent
(here / "evidence.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

s = out["steps"]
md = f"""# 客服深化证据（模块 C）

生成时间：{out['generated_at']}（临时库，种子工单 + 导入样本；连接器未配置，升级推送如实 needs_config）

## 1. 种子 + 导入
- 种子工单：{s['seed_tickets']['total']} 张（demo {s['seed_tickets']['demo']}）
- 批量导入：成功 {s['import']['success_count']} / 失败 {s['import']['failure_count']}，类别 {[r['category'] for r in s['import']['created']]}

## 2. 批量审批
- 批量批准 3 个 id（含 1 个不存在）：成功 {s['batch_approve']['success_count']}，失败 {s['batch_approve']['failure_count']}（逐个结果见 evidence.json）

## 3. 相似复用
- 候选历史回复 {s['similar']['candidate_count']} 条，阈值 {s['similar']['threshold']}
- 推荐：{[(r['ticket_id'], r['similarity']) for r in s['similar']['recommendations']]}
- 采用结果：工单 {s['reuse']['ticket_id']} 复用 {s['reuse']['source_ticket_id']}（相似度 {s['reuse']['similarity']}），draft_source={s['reuse']['draft_source']}

## 4. 政策版本
- POL-RETURN-01 更新到 v{s['policy_versioning']['updated_policy']['version']}（{s['policy_versioning']['updated_policy']['updated_by']}）
- 新退货工单 policy_version={s['policy_versioning']['new_ticket_policy_version']}，草稿：{s['policy_versioning']['new_ticket_draft']}
- 版本历史：{[(v['version'], v['changed_by']) for v in s['policy_versioning']['versions']]}

## 5. 分类回填统计
- 改类：{s['category_feedback']['recategorize']['original_category']} → {s['category_feedback']['recategorize']['corrected_category']}；确认：{s['category_feedback']['confirm']['corrected_category']}
- 准确率 {s['category_feedback']['stats']['accuracy']}（{s['category_feedback']['stats']['correct_count']}/{s['category_feedback']['stats']['total_reviewed']}），混淆对 {s['category_feedback']['stats']['confusion_pairs']}

## 6. SLA 升级
- 回填工单 {s['escalation']['backdated_ticket_id']}（3 小时前）；扫描超时 {s['escalation']['scan']['scanned_overdue']} 张，新升级 {s['escalation']['scan']['created']} 张
- 该工单事件：{[(e['level'], e['age_minutes']) for e in s['escalation']['events_for_backdated']]}
- 连接器推送：any_sent={s['escalation']['notify']['any_sent']}，summary_status={s['escalation']['notify']['summary_status']}
- 重复扫描新事件：{s['escalation']['rescan_created']}（去重生效）
"""
(here / "evidence.md").write_text(md, encoding="utf-8")
print("evidence written:", here / "evidence.json", here / "evidence.md")
print(md)
