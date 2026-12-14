"""8001 临时实例（截图专用）：main app + governance/model-providers 路由 + 临时 DB 播种。"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
TMP = Path("/tmp/gov-shot")
TMP.mkdir(parents=True, exist_ok=True)
os.environ.update({
    "COMMERCEPILOT_DB_PATH": str(TMP / "shot.db"),
    "COMMERCEPILOT_CHECKPOINT_PATH": str(TMP / "ckpt.db"),
    "COMMERCEPILOT_BACKUP_DIR": str(TMP / "backups"),
    "LOG_DIR": str(TMP / "logs"),
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD": "shot-admin-pass-1",
    "OWNER_USERNAME": "sang",
    "OWNER_PASSWORD": "shot-owner-pass-1",
    "BACKUP_ENABLED": "0",
    "RATE_LIMIT_ENABLED": "0",
    "AUTOMATION_ENABLED": "0",
    "SHOPME_OFFLINE": "1",
    "NO_PROXY": "127.0.0.1,localhost",
})

from app.main import app  # noqa: E402
from app.governance_router import router as gov_router  # noqa: E402
from app.agents.model_providers_router import router as mp_router  # noqa: E402

app.include_router(gov_router)
app.include_router(mp_router)

# ---- 播种：运营账号/用量/部门/角色/配额/发布/Webhook（真实写入临时库） ----
from app import db  # noqa: E402
from app.auth import bootstrap_admin, bootstrap_owner, password_helper  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

db.init_db()
bootstrap_admin()
bootstrap_owner()
now = datetime.now(timezone.utc).isoformat()
if not db.get_user_by_name("operator1"):
    db.create_user("operator1", password_helper.hash("shot-op-pass-123"),
                   "operator", now)
if not db.get_user_by_name("operator2"):
    db.create_user("operator2", password_helper.hash("shot-op2-pass-123"),
                   "operator", now)
for i in range(6):
    db.add_trace(f"run-shot-{i}", i + 1, "llm_usage", "Selector",
                 {"agent": "Selector",
                  "usage": {"actor": "operator1", "model": "deepseek-chat"},
                  "cost_cny": 0.42}, now, executor="llm",
                 model="deepseek-chat", tokens_in=1200, tokens_out=640,
                 cost_usd=0.06)
for i in range(3):
    db.add_trace(f"run-shot-s{i}", i + 1, "llm_usage", "Support",
                 {"agent": "Support",
                  "usage": {"actor": "operator2", "model": "qwen-plus"},
                  "cost_cny": 0.18}, now, executor="llm", model="qwen-plus",
                 tokens_in=800, tokens_out=420, cost_usd=0.025)
db.save_run("run-shot-team", "t1", "选品分析：车载收纳", "completed",
            {"run_id": "run-shot-team", "goal": "选品分析：车载收纳",
             "status": "completed", "created_at": now,
             "engine_mode": "rule"}, now)

from app.services import governance_org, governance_publish, governance_usage  # noqa: E402

try:
    dept = governance_org.create_department("运营部", 0, actor="admin")
    dept_id = dept["id"]
except ValueError:
    dept_id = governance_org.org_overview()["departments"][0]["id"]
op1 = db.get_user_by_name("operator1")
governance_org.assign_member(op1["id"], dept_id=dept_id, data_scope="dept",
                             actor="admin")
try:
    governance_org.create_custom_role("审计员", ["gov.audit.view",
                                                 "gov.stats.view"], actor="admin")
except ValueError:
    pass
governance_usage.set_quota("user", "operator1", monthly_calls=100,
                           monthly_cost_cny=50, over_action="warn",
                           actor="admin")
try:
    governance_publish.publish("daily_report", "经营日报（分享版）", 30,
                               actor="admin")
except Exception as e:
    print("publish seed skipped:", type(e).__name__)
try:
    governance_publish.create_webhook("日报推送", "report.daily",
                                      "https://example.com/hook",
                                      actor="admin")
except Exception as e:
    print("webhook seed skipped:", type(e).__name__)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8011, log_level="warning")
