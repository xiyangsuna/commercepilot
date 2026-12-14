"""版本中心证据（deep2-versioning）：四类资产全链路 + 门禁拦截 + 运行版本钉住。

运行：cd backend && ../.venv/bin/python evidence/deep2-versioning/run_evidence.py
输出：同目录 evidence.json（原始结果）与 evidence.md（摘要）。
临时数据库 + Skill/评测集/微调 tmp 副本隔离，不污染开发库与仓库文件；
门禁走真实 eval 发布门禁（runner.release_check）。
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
TMP = Path(tempfile.mkdtemp(prefix="cp-deep2-versioning-"))
os.environ["COMMERCEPILOT_DB_PATH"] = str(TMP / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(TMP / "ckpt.db")
os.environ["COMMERCEPILOT_BACKUP_DIR"] = str(TMP / "backups")
os.environ["LOG_DIR"] = str(TMP / "logs")
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "evidence-admin-password"
os.environ["BACKUP_ENABLED"] = "0"
os.environ["AUTOMATION_ENABLED"] = "0"
os.environ["SHOPME_OFFLINE"] = "1"
for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
          "LLM_API_KEY", "MUSE_BRIDGE"):
    os.environ.pop(k, None)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, skills_registry  # noqa: E402
from app.audit import AuditMiddleware  # noqa: E402
from app.auth import AuthMiddleware, RequestIdMiddleware, bootstrap_admin  # noqa: E402
from app.auth import router as auth_router  # noqa: E402
from app.services import merchant_config, support_policy, versioning  # noqa: E402
from app.versioning_router import router as versioning_router  # noqa: E402

skills_copy = TMP / "skills"
shutil.copytree(BACKEND / "skills", skills_copy)
skills_registry.SKILLS_DIR = skills_copy
eval_copy = TMP / "eval"
shutil.copytree(BACKEND / "eval", eval_copy)
versioning.EVAL_DIR = eval_copy
ft_copy = TMP / "versions.json"
shutil.copy2(BACKEND / "finetune" / "versions.json", ft_copy)
versioning.FINETUNE_VERSIONS_PATH = ft_copy

app = FastAPI(title="CommercePilot-versioning-evidence")
app.add_middleware(AuditMiddleware)
app.add_middleware(AuthMiddleware)
app.add_middleware(RequestIdMiddleware)
app.include_router(auth_router)
app.include_router(versioning_router)

out = {"generated_at": datetime.now(timezone.utc).isoformat(), "steps": {}}


def chain(c, asset_type, asset_id, mutate, note):
    detail = c.get(f"/api/versioning/assets/{asset_type}/{asset_id}").json()
    content = mutate(dict(detail["current"]["content"]))
    draft = c.post(f"/api/versioning/assets/{asset_type}/{asset_id}/versions",
                   json={"content": content, "note": note}).json()["version"]
    diff = c.get("/api/versioning/diff", params={
        "asset_type": asset_type, "asset_id": asset_id,
        "from_version": 1, "to_version": draft["version"]}).json()
    sub = c.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert not sub["blocked"], sub["message"]
    dec = c.post(f"/api/versioning/approvals/{sub['approval_id']}/decide",
                 json={"decision": "approve"}).json()
    rb = c.post(f"/api/versioning/assets/{asset_type}/{asset_id}/rollback",
                json={"target_version": 1}).json()
    timeline = c.get(f"/api/versioning/assets/{asset_type}/{asset_id}").json()
    return {
        "draft_version": draft["version"],
        "diff_fields": [f["path"] for f in diff["fields"]],
        "gate_checks": [(g["name"], g["passed"]) for g in sub["gate"]["checks"]],
        "published_version": dec["version"]["version"],
        "apply": dec["apply"],
        "rollback_new_version": rb["version"]["version"],
        "timeline": {v["version"]: v["status"] for v in timeline["versions"]},
        "drift_after_rollback": timeline["drift"],
    }


with TestClient(app) as c:
    db.init_db()
    bootstrap_admin()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    r = c.post("/api/auth/login", json={
        "username": "admin", "password": "evidence-admin-password"})
    assert r.status_code == 200, r.text

    assets = c.get("/api/versioning/assets").json()
    out["steps"]["coverage"] = {"total": assets["total"],
                                "kinds": assets["kinds"],
                                "types": [t["type"] for t in assets["types"]]}

    # 1) Prompt 全链路
    pid = c.get("/api/versioning/assets", params={"type": "prompt"}) \
        .json()["items"][0]["asset_id"]
    out["steps"]["prompt_chain"] = chain(
        c, "prompt", pid,
        lambda ct: {**ct, "template": ct["template"] + "\n证据须逐条引用来源。"},
        "证据引用强化")
    from app import platform_admin_router as par
    row = par._rows("SELECT template, version FROM platform_prompts WHERE id=?",
                    (pid,))[0]
    out["steps"]["prompt_chain"]["source_after_rollback"] = {
        "native_version": row["version"],
        "appendix_present": "证据须逐条引用来源" in row["template"]}

    # 2) Skill 全链路
    out["steps"]["skill_chain"] = chain(
        c, "skill", "support-returns",
        lambda ct: {**ct, "version": "9.9.9-evidence",
                    "prompt_points": list(ct["prompt_points"]) + ["证据提示要点"]},
        "提示要点补充")
    manifest = json.loads((skills_copy / "support-returns" / "manifest.json")
                          .read_text(encoding="utf-8"))
    out["steps"]["skill_chain"]["manifest_version_after_rollback"] = \
        manifest["version"]

    # 3) 客服政策全链路
    out["steps"]["policy_chain"] = chain(
        c, "support_policy", "POL-RETURN-01",
        lambda ct: {**ct, "text": "签收后 7 天内可申请无理由退货，退款原路返回（证据版）"},
        "退货口径更新")
    out["steps"]["policy_chain"]["policy_native_version"] = \
        support_policy.get_policy("POL-RETURN-01")["version"]

    # 4) 商家成本全链路
    cfg = merchant_config.upsert_config(
        platform="taobao", category="汽车用品", product_key="座椅缝隙收纳盒",
        purchase_cost_cny=12.5, shipping_cny=3.0, platform_fee_rate=0.05,
        ad_rate=0.1, return_rate=0.08, return_loss_rate=0.5)
    out["steps"]["cost_chain"] = chain(
        c, "merchant_cost", cfg["id"],
        lambda ct: {**ct, "purchase_cost_cny": 11.0}, "供应商降价")
    out["steps"]["cost_chain"]["resolved_cost_after_rollback"] = \
        merchant_config.resolve("taobao", "汽车用品", "座椅缝隙收纳盒")[
            "config"]["purchase_cost_cny"]

    # 5) 门禁拦截：非法政策分类
    detail = c.get("/api/versioning/assets/support_policy/POL-SHIP-01").json()
    bad = dict(detail["current"]["content"])
    bad["category"] = "不存在的分类"
    bad["text"] = "改动文本"
    draft = c.post("/api/versioning/assets/support_policy/POL-SHIP-01/versions",
                   json={"content": bad}).json()["version"]
    sub = c.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    out["steps"]["gate_block_validation"] = {
        "blocked": sub["blocked"], "message": sub["message"],
        "blocked_reasons": sub["gate"]["blocked_reasons"]}

    # 6) 门禁拦截：黄金集回归失败（注入失败门禁验证拦截路径）
    orig_runner = versioning.gate_runner
    versioning.gate_runner = lambda t, i, ct: {
        "passed": False, "checks": [],
        "blocked_reasons": ["指标低于基线门槛：hit_rate 当前 0.5 vs 基线 1.0（下限 0.95）"]}
    try:
        detail = c.get("/api/versioning/assets/support_policy/POL-ADDR-01").json()
        content = dict(detail["current"]["content"])
        content["text"] = "订单未发货时可修改收货地址（回归拦截验证）"
        draft = c.post(
            "/api/versioning/assets/support_policy/POL-ADDR-01/versions",
            json={"content": content}).json()["version"]
        sub = c.post(f"/api/versioning/versions/{draft['id']}/submit").json()
        out["steps"]["gate_block_regression"] = {
            "blocked": sub["blocked"], "message": sub["message"]}
    finally:
        versioning.gate_runner = orig_runner

    # 7) 运行版本钉住
    from app.agents.graph import run_team
    payload = run_team("汽车座椅缝隙收纳盒选品分析")
    run_data = c.get(f"/api/versioning/runs/{payload['run_id']}/versions").json()
    out["steps"]["run_versions"] = {
        "run_id": payload["run_id"], "found": run_data["found"],
        "source": run_data["source"],
        "pinned_types": sorted(k for k in run_data["versions"]
                               if k != "captured_at"),
        "prompt_versions": run_data["versions"].get("prompt"),
        "skill_versions": run_data["versions"].get("skill"),
        "model_routing": run_data["versions"].get("model_routing")}

    # 8) 审计留痕
    conn = db.conn()
    try:
        rows = conn.execute(
            "SELECT action, COUNT(*) AS n FROM audit_log"
            " WHERE action LIKE 'versioning.%' GROUP BY action").fetchall()
        out["steps"]["audit"] = {r["action"]: r["n"] for r in rows}
    finally:
        conn.close()

here = Path(__file__).resolve().parent
(here / "evidence.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

cov = out["steps"]["coverage"]
lines = [
    "# 版本中心证据（deep2-versioning）",
    "",
    f"生成时间：{out['generated_at']}（临时 DB + 真实评测门禁，数字为实测）",
    "",
    f"- 资产覆盖：{cov['total']} 项 / 13 类（{cov['kinds']}）",
]
for name in ("prompt_chain", "skill_chain", "policy_chain", "cost_chain"):
    s = out["steps"][name]
    lines.append(
        f"- {name}：草稿 v{s['draft_version']} → diff 字段 {s['diff_fields']}"
        f" → 门禁 {[g for g, _ in s['gate_checks']]} 全过 → 发布"
        f" v{s['published_version']} → 回滚生成 v{s['rollback_new_version']}"
        f"；时间线 {s['timeline']}；回滚后漂移={s['drift_after_rollback']}")
lines += [
    f"- 门禁拦截（内容校验）：{out['steps']['gate_block_validation']['message']}",
    f"- 门禁拦截（回归失败注入）：{out['steps']['gate_block_regression']['message']}",
    f"- 运行钉住：{out['steps']['run_versions']['run_id']} 钉住类型"
    f" {out['steps']['run_versions']['pinned_types']}，回放接口 found="
    f"{out['steps']['run_versions']['found']}（{out['steps']['run_versions']['source']}）",
    f"- 审计：{out['steps']['audit']}",
    "- 截图：docs/screenshots/v13-versioning.png（总览）、"
    "v13-versioning-diff.png（时间线+diff），8001 口径临时实例（实际端口 8011，"
    "8001 被并行线占用）+ 临时 DB，Playwright 实拍",
]
(here / "evidence.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(json.dumps({"coverage": cov["total"],
                  "audit": out["steps"]["audit"]}, ensure_ascii=False))
print("evidence written")
