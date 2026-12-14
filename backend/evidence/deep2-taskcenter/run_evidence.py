"""deep2-taskcenter 五项实测证据（临时 DB，独立 app，不碰试用 8000）。

运行：cd backend && ../.venv/bin/python evidence/deep2-taskcenter/run_evidence.py
产出：同目录 evidence.json（逐项实测记录）+ summary.md。
"""
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="tc-evidence-")
os.environ["COMMERCEPILOT_DB_PATH"] = f"{TMP}/evidence.db"
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = f"{TMP}/ckpt.db"
os.environ["TASKCENTER_ATTACH_DIR"] = f"{TMP}/attachments"
os.environ["SHOPME_OFFLINE"] = "1"
os.environ["AUTOMATION_ENABLED"] = "0"
os.environ["BACKUP_ENABLED"] = "0"
for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "LLM_API_KEY",
          "MUSE_BRIDGE", "DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL"):
    os.environ.pop(k, None)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
db.init_db()
from app.services.knowledge import load_seed_playbooks
load_seed_playbooks()
from app.services.support import seed_tickets
seed_tickets()
from app.services import perf_cache
perf_cache.invalidate_table_set = lambda: None

from app.task_center_router import router
app = FastAPI()
app.include_router(router)
client = TestClient(app)

E = {"db": os.environ["COMMERCEPILOT_DB_PATH"], "items": {}}


def record(key, value):
    E["items"][key] = value
    print(f"[{key}] {json.dumps(value, ensure_ascii=False)[:300]}")


# ---- 1. 新任务：路由 + 全链路（办公/选品/客服） ----
routes = {}
for name, payload in {
    "selection_keyword": {"instruction": "帮我看看宠物喂食器选品入场晚不晚"},
    "support_keyword": {"instruction": "买家要退货退款，帮我处理"},
    "attachment_csv": {"instruction": "帮我处理一下这个文件", "attachment_names": ["sales.csv"]},
    "template_hotspot": {"instruction": "随便看看", "template_id": "hotspot_brief"},
    "fallback": {"instruction": "帮我弄一下这个事情看看"},
}.items():
    routes[name] = client.post("/api/taskcenter/route-preview", json=payload).json()
record("1_route_rules", routes)

import openpyxl
wb = openpyxl.Workbook()
ws = wb.active
ws.append(["商品", "库存"])
ws.append(["喂食器", 42])
buf = io.BytesIO()
wb.save(buf)
import base64
xlsx_b64 = base64.b64encode(buf.getvalue()).decode()

office = client.post("/api/taskcenter/tasks", json={
    "instruction": "生成本周经营周报草稿", "template_id": "weekly_report", "wait": True,
    "attachments": [
        {"filename": "sales.csv", "content_text": "商品,销量,金额\n喂食器,10,1990\n饮水机,5,995\n"},
        {"filename": "stock.xlsx", "content_base64": xlsx_b64},
    ]}).json()
record("1_office_task", {"status": office["status"], "approval": office["approval_status"],
                         "route": office["route"]["suite_id"], "result": office["result"]})
detail = client.get(f"/api/taskcenter/tasks/{office['id']}").json()
record("1_attachments", detail["attachment_details"])
approved = client.post(f"/api/taskcenter/tasks/{office['id']}/decide", json={"decision": "approve"}).json()
record("1_approve", {"approval_status": approved["approval_status"]})

selection = client.post("/api/taskcenter/tasks", json={
    "instruction": "宠物智能喂食器现在入场晚不晚，利润空间如何",
    "template_id": "selection_investigation", "wait": True}).json()
record("1_selection_task", {"status": selection["status"], "route": selection["route"]["suite_id"],
                            "verdict": (selection["result"] or {}).get("verdict"),
                            "steps": (selection["result"] or {}).get("steps"),
                            "evidence": (selection["result"] or {}).get("evidence_count")})

support = client.post("/api/taskcenter/tasks", json={
    "instruction": "买家说包裹三天没更新了，想查物流并退货",
    "template_id": "support_batch", "wait": True}).json()
record("1_support_task", {"status": support["status"], "ticket_id": (support["result"] or {}).get("ticket_id"),
                          "verdict": (support["result"] or {}).get("verdict")})

# ---- 2. 专家套件 ----
suites = client.get("/api/taskcenter/suites").json()["items"]
record("2_preset_suites", [{"id": s["id"], "label": s["label"], "agents": s["agents"],
                            "skills": s["skills"], "loop_kind": s["loop_kind"]} for s in suites])
client.post("/api/taskcenter/suites/data/toggle", json={"enabled": False})
rejected = client.post("/api/taskcenter/tasks", json={
    "instruction": "做一次经营数据分析复盘", "suite_id": "data", "wait": True})
record("2_disabled_reject", {"status_code": rejected.status_code, "body": rejected.json()})
client.post("/api/taskcenter/suites/data/toggle", json={"enabled": True})
custom = client.post("/api/taskcenter/suites", json={
    "label": "周报专用套件", "description": "证据用自定义套件", "loop_kind": "custom",
    "agents": ["Reporter", "Knowledge"], "skills": ["hotspot-interpretation"],
    "tools": ["search_hotspots"], "model_route": {"mode": "rule"}}).json()
custom_task = client.post("/api/taskcenter/tasks", json={
    "instruction": "用自定义套件整理一份资料草稿", "suite_id": custom["id"], "wait": True}).json()
record("2_custom_suite", {"suite": custom, "task_status": custom_task["status"]})

# ---- 3. 技能 ----
skills = client.get("/api/taskcenter/skills").json()
record("3_skills", {"total": skills["total"], "names": [s["name"] for s in skills["items"]],
                    "source_note": skills["source_note"]})
trial = client.post("/api/taskcenter/skills/selection-scoring/trial").json()
record("3_trial", trial)
imp = client.post("/api/taskcenter/skills/import", json={"manifest": {
    "name": "weekly-digest", "version": "0.1.0", "title": "周报摘要",
    "tools": ["search_hotspots"], "prompt_points": ["先列数字再列结论"],
    "eval_cases": [{"id": f"c{i}", "input": {"text": "x"}, "expect": {"lines": 3}} for i in range(3)],
}}).json()
decided = client.post(f"/api/taskcenter/skills/imports/{imp['id']}/decide", json={"decision": "approve"}).json()
record("3_import", {"review": imp["review"], "after_decide": decided["status"]})

# ---- 4. 连接器目录 ----
catalog = client.get("/api/taskcenter/connectors").json()
record("4_catalog", {"im": [{"id": i["id"], "status": i["status"], "adapter": i["adapter"]} for i in catalog["im"]],
                     "data_source_total": catalog["data_source_total"]})
record("4_tests", {
    "dingtalk": client.post("/api/taskcenter/connectors/im/dingtalk/test").json(),
    "mock": client.post("/api/taskcenter/connectors/im/mock/test").json(),
    "slack": client.post("/api/taskcenter/connectors/im/slack/test").json(),
})

# ---- 5. 定时任务真实触发 ----
sched = client.post("/api/taskcenter/schedules", json={
    "name": "短周期实测", "instruction": "生成本周经营周报草稿",
    "template_id": "weekly_report", "period_kind": "interval",
    "period": {"seconds": 5}, "push_channel": "in_site"}).json()
record("5_schedule_created", {"id": sched["id"], "sync": sched["scheduler_sync"],
                              "next_run_at": sched["next_run_at"]})
fired = None
deadline = time.time() + 40
while time.time() < deadline:
    cur = next(s for s in client.get("/api/taskcenter/schedules").json()["items"] if s["id"] == sched["id"])
    if cur["run_count"] >= 1:
        fired = cur
        break
    time.sleep(1)
runs = client.get(f"/api/taskcenter/schedules/{sched['id']}/runs").json()["items"]
replay = client.get(f"/api/taskcenter/schedules/runs/{runs[0]['id']}/replay").json() if runs else {}
record("5_schedule_fired", {"schedule": fired, "runs": runs,
                            "replay_rounds": len((replay.get("replay") or {}).get("rounds") or []),
                            "replay_note": replay.get("replay_note")})
client.post(f"/api/taskcenter/schedules/{sched['id']}/toggle", json={"enabled": False})

# ---- 6. IM 频道 mock 全链路 ----
binding = client.post("/api/taskcenter/im/bindings", json={
    "platform": "mock", "channel_id": "group-1", "channel_name": "运营群",
    "suite_id": "office", "owner_sender_id": "owner-1",
    "allowed_users": ["member-1"], "require_mention": True, "approval_mode": "auto"}).json()
cb = client.post("/api/taskcenter/im/callback/mock", json={
    "channel_id": "group-1", "sender_id": "member-1", "sender_name": "小王",
    "text": "@机器人 生成本周经营周报草稿", "mentioned_bot": True}).json()
outbox = client.get("/api/taskcenter/im/outbox").json()["items"]
push = next((o for o in outbox if o["task_id"] == cb["task"]["id"]), None)
card = client.post("/api/taskcenter/im/callback/mock", json={
    "channel_id": "group-1", "sender_id": "owner-1", "sender_name": "老板",
    "kind": "approval_decision", "task_id": cb["task"]["id"], "decision": "approve", "text": "同意"}).json()
final = client.get(f"/api/taskcenter/tasks/{cb['task']['id']}").json()
denied = client.post("/api/taskcenter/im/callback/mock", json={
    "channel_id": "group-1", "sender_id": "stranger-9", "sender_name": "路人",
    "text": "@机器人 生成周报", "mentioned_bot": True}).json()
audits = db.list_audit(action="taskcenter.im.denied")
record("6_im_chain", {"binding": binding["id"], "accepted": cb["accepted"],
                      "task_status": cb["task"]["status"], "adapter": cb["adapter"],
                      "push": push, "card_decision_accepted": card["accepted"],
                      "final_approval": final["approval_status"],
                      "denied": denied, "denied_audit_count": len(audits)})

out = Path(__file__).parent / "evidence.json"
out.write_text(json.dumps(E, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\nevidence written: {out}")
