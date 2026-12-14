"""deep2-loop 路由测试：三类入口 + 轮询 + 回放（独立 FastAPI app，不依赖 main.py 合并）。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.loop_router import router


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """临时 DB 隔离（不碰试用 8000 库）+ perf 死锁绕过（B 线待修）。"""
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "LLM_API_KEY", "MUSE_BRIDGE"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_support_loop_via_api(client):
    resp = client.post("/api/loop/support/start",
                       json={"text": "我的包裹到哪了？想查一下物流",
                             "mode": "rule", "wait": True})
    assert resp.status_code == 200
    run = resp.json()
    assert run["status"] == "completed"
    assert run["conclusion"]["verdict"] == "draft_ready"
    assert run["conclusion"]["ticket_status"] == "pending_approval"

    detail = client.get(f"/api/loop/runs/{run['run_id']}")
    assert detail.status_code == 200
    assert detail.json()["rounds"]

    replay = client.get(f"/api/loop/runs/{run['run_id']}/replay")
    assert replay.status_code == 200
    body = replay.json()
    assert body["rounds"] == body["rounds_from_store"]
    assert body["evidence_growth"]


def test_hotspot_loop_via_api_async_poll(client):
    resp = client.post("/api/loop/hotspot/start",
                       json={"market": "all", "mode": "rule", "wait": False})
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    import time
    deadline = time.time() + 30
    status = "running"
    while time.time() < deadline:
        detail = client.get(f"/api/loop/runs/{run_id}").json()
        status = detail["status"]
        if status != "running":
            break
        time.sleep(0.2)
    assert status in ("completed", "blocked_by_critic")


def test_analysis_loop_validation(client):
    resp = client.post("/api/loop/analysis/start", json={"question": "短"})
    assert resp.status_code == 422
    resp = client.post("/api/loop/support/start", json={"text": "  "})
    assert resp.status_code == 422


def test_runs_list_and_not_found(client):
    client.post("/api/loop/support/start",
                json={"text": "想退货，怎么操作？", "mode": "rule", "wait": True})
    resp = client.get("/api/loop/runs", params={"task_kind": "support"})
    assert resp.status_code == 200
    assert any(r["task_kind"] == "support" for r in resp.json()["runs"])
    assert client.get("/api/loop/runs/loop-nonexistent").status_code == 404
    assert client.get("/api/loop/runs/loop-nonexistent/replay").status_code == 404


def test_step_budget_configurable_via_api(client):
    resp = client.post("/api/loop/hotspot/start",
                       json={"market": "all", "mode": "rule", "wait": True,
                             "max_steps": 1})
    run = resp.json()
    assert run["steps"] == 1
    assert run["stop_reason"] == "step_budget"
    assert run["max_steps"] == 1
