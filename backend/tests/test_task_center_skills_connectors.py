"""deep2-taskcenter：技能市场（同源/启停/试运行/导入审查）+ 连接器目录。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.task_center_router import router


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("TASKCENTER_ATTACH_DIR", str(tmp_path / "attachments"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.setenv("AUTOMATION_ENABLED", "0")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "LLM_API_KEY", "MUSE_BRIDGE",
              "DINGTALK_WEBHOOK_URL", "DINGTALK_SECRET", "FEISHU_WEBHOOK_URL",
              "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)
    from app.connectors import registry as conn_registry
    conn_registry.reset_registry()


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_skills_same_source_and_toggle(client):
    body = client.get("/api/taskcenter/skills").json()
    names = {s["name"] for s in body["items"]}
    assert {"selection-scoring", "support-returns", "hotspot-interpretation",
            "competitor-teardown"} <= names
    assert all(s["source"] == "registry" for s in body["items"] if s["name"] in names)
    assert "同源" in body["source_note"]

    r = client.post("/api/taskcenter/skills/selection-scoring/toggle", json={"enabled": False})
    assert r.json()["enabled"] is False
    # 停用技能在路由结果中明示为 disabled_skills，不再进入可用技能集
    route = client.post("/api/taskcenter/route-preview",
                        json={"instruction": "选品入场评估", "suite_id": "selection"}).json()
    assert "selection-scoring" in route["disabled_skills"]
    assert "selection-scoring" not in route["skills"]
    client.post("/api/taskcenter/skills/selection-scoring/toggle", json={"enabled": True})


def test_skill_trial_runs_real_cases(client):
    r = client.post("/api/taskcenter/skills/selection-scoring/trial")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "registry"
    assert body["total"] >= 3
    assert body["passed"] >= 1  # 自带用例确定性执行真实通过
    assert body["details"]


def test_skill_import_review_flow(client):
    manifest = {
        "name": "weekly-digest", "version": "0.1.0", "title": "周报摘要",
        "description": "把周报要点压缩成三行摘要", "category": "office",
        "tools": ["search_hotspots"], "prompt_points": ["先列数字再列结论"],
        "eval_cases": [
            {"id": "c1", "input": {"text": "a"}, "expect": {"lines": 3}},
            {"id": "c2", "input": {"text": "b"}, "expect": {"lines": 3}},
            {"id": "c3", "input": {"text": "c"}, "expect": {"lines": 3}},
        ],
    }
    imp = client.post("/api/taskcenter/skills/import",
                      json={"manifest": manifest, "filename": "weekly-digest.json"})
    assert imp.status_code == 200, imp.text
    imp = imp.json()
    assert imp["status"] == "pending_review"
    assert imp["review"]["valid"] is True
    # 审查前不进入可用技能列表
    names = {s["name"] for s in client.get("/api/taskcenter/skills").json()["items"]}
    assert "weekly-digest" not in names

    decided = client.post(f"/api/taskcenter/skills/imports/{imp['id']}/decide",
                          json={"decision": "approve"})
    assert decided.json()["status"] == "approved"
    items = client.get("/api/taskcenter/skills").json()["items"]
    imported = next(s for s in items if s["name"] == "weekly-digest")
    assert imported["source"] == "imported"

    # 导入技能试运行：明示 skipped，不冒充通过
    trial = client.post("/api/taskcenter/skills/weekly-digest/trial").json()
    assert trial["source"] == "imported"
    assert trial["skipped"] == 3
    assert trial["passed"] == 0


def test_skill_import_invalid_cannot_approve(client):
    bad = {"name": "bad-skill", "version": "0.1", "tools": ["no_such_tool"],
           "prompt_points": [], "eval_cases": [{"id": "only-one"}]}
    imp = client.post("/api/taskcenter/skills/import", json={"manifest": bad}).json()
    assert imp["review"]["valid"] is False
    r = client.post(f"/api/taskcenter/skills/imports/{imp['id']}/decide",
                    json={"decision": "approve"})
    assert r.status_code == 422
    assert "不可批准" in r.json()["error"]["message"]


def test_connector_catalog_honest_status(client):
    body = client.get("/api/taskcenter/connectors").json()
    im = {i["id"]: i for i in body["im"]}
    assert im["dingtalk"]["status"] == "needs_config"
    assert im["dingtalk"]["missing_env"]
    # M 线适配器已落地：Slack 为真实适配器，未配置如实 needs_config
    assert im["slack"]["status"] == "needs_config"
    assert im["slack"]["adapter"] == "real"
    assert im["mock"]["status"] == "connected"
    assert body["data_source_total"] >= 10
    assert "管理后台" in im["dingtalk"]["config_entry"]


def test_connector_tests(client):
    r = client.post("/api/taskcenter/connectors/im/dingtalk/test").json()
    assert r["ok"] is False
    assert r["status"] == "needs_config"  # 未配置如实呈现，不冒充连通

    r = client.post("/api/taskcenter/connectors/im/mock/test").json()
    assert r["ok"] is True
    assert r["adapter"] == "mock"

    r = client.post("/api/taskcenter/connectors/im/slack/test").json()
    assert r["ok"] is False
    assert r["status"] == "needs_config"  # M 线真实适配器，未配置如实呈现
    assert r["adapter"] == "real"

    catalog = client.get("/api/taskcenter/connectors").json()
    ds_id = catalog["data_sources"][0]["id"]
    r = client.post(f"/api/taskcenter/connectors/data_source/{ds_id}/test").json()
    assert r["kind"] == "data_source"
    assert "status" in r
