"""版本中心截图用 8001 临时实例：主 app + versioning_router（等价协调者合并后接线）。

运行：cd backend && ../.venv/bin/python evidence/deep2-versioning/serve_8001.py
临时 DB 于 /tmp/cp-versioning-shot/，不触碰试用 8000。
种子：版本同步基线 + Prompt 发布 v2 + 政策待审批 + 成本草稿，截图有真实状态。
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
TMP = Path("/tmp/cp-versioning-shot")
TMP.mkdir(parents=True, exist_ok=True)
os.environ["COMMERCEPILOT_DB_PATH"] = str(TMP / "shot.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(TMP / "ckpt.db")
os.environ["COMMERCEPILOT_BACKUP_DIR"] = str(TMP / "backups")
os.environ["LOG_DIR"] = str(TMP / "logs")
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "shot-admin-password"
os.environ["BACKUP_ENABLED"] = "0"
os.environ["AUTOMATION_ENABLED"] = "0"
os.environ["SHOPME_OFFLINE"] = "1"
os.environ.setdefault(
    "CORS_ALLOW_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,"
    "http://127.0.0.1:5191,http://localhost:5191")
for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
          "LLM_API_KEY", "MUSE_BRIDGE"):
    os.environ.pop(k, None)

from app.main import app  # noqa: E402
from app.versioning_router import router as versioning_router  # noqa: E402

if "/api/versioning/assets" not in {getattr(r, "path", "") for r in app.routes}:
    app.include_router(versioning_router)


def seed():
    from app import db
    from app.auth import bootstrap_admin
    from app.services import merchant_config, versioning
    from app.services.knowledge import load_seed_playbooks
    db.init_db()
    bootstrap_admin()
    load_seed_playbooks()
    merchant_config.upsert_config(
        platform="taobao", category="汽车用品", product_key="座椅缝隙收纳盒",
        purchase_cost_cny=12.5, shipping_cny=3.0, platform_fee_rate=0.05,
        ad_rate=0.1, return_rate=0.08, return_loss_rate=0.5,
        supplier="截图种子供应商")
    versioning.sync_assets("admin")
    # Prompt：发布 v2（时间线+diff 截图素材）
    prompts = versioning.list_assets("prompt")["items"]
    pid = prompts[0]["asset_id"]
    detail = versioning.asset_detail("prompt", pid)
    content = dict(detail["current"]["content"])
    content["template"] = content["template"] + \
        "\n输出须附证据引用与置信度，证据不足时明示缺失项。"
    draft = versioning.create_version(
        "prompt", pid, content, "强化证据引用与置信度要求", "admin")
    sub = versioning.submit_version(draft["id"], "admin")
    assert not sub["blocked"], sub["message"]
    versioning.decide_approval(sub["approval_id"], "approve", "admin",
                               "截图种子发布")
    # 政策：留一个待审批版本（审批队列截图素材）
    pdetail = versioning.asset_detail("support_policy", "POL-RETURN-01")
    pcontent = dict(pdetail["current"]["content"])
    pcontent["text"] = "签收后 7 天内可申请无理由退货，退款原路返回（大促期间延长至 15 天）"
    pdraft = versioning.create_version(
        "support_policy", "POL-RETURN-01", pcontent, "大促退货期延长", "admin")
    psub = versioning.submit_version(pdraft["id"], "admin")
    assert not psub["blocked"], psub["message"]
    # 成本：留一个草稿
    costs = versioning.list_assets("merchant_cost")["items"]
    cdetail = versioning.asset_detail("merchant_cost", costs[0]["asset_id"])
    ccontent = dict(cdetail["current"]["content"])
    ccontent["purchase_cost_cny"] = 11.8
    versioning.create_version("merchant_cost", costs[0]["asset_id"],
                              ccontent, "供应商降价待发布", "admin")
    print("seeded prompt asset:", pid, flush=True)


if __name__ == "__main__":
    seed()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("SHOT_PORT", "8001")), log_level="warning")
