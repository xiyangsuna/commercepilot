"""B 组 router 模块冒烟（协调者接线前以独立 app 验证路由本身可用）。"""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import automation_router, live_router as sse, analysis_async, skills_registry
from app.agents.analysis_graph import run_analysis
from tests.fakes import FakeProvider, install_fake


def _app():
    app = FastAPI()
    app.include_router(automation_router.router)
    app.include_router(sse.router)
    app.include_router(analysis_async.router)
    app.include_router(skills_registry.router)
    return app


def test_b_routers(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    result = run_analysis("宠物用品能做吗", "both")
    with TestClient(_app()) as c:
        r = c.get("/api/skills")
        # 技能库随办公/任务中心扩充（原 4 个核心技能仍在）
        assert r.status_code == 200 and r.json()["total"] >= 4
        assert any(s["name"] == "support-returns" for s in r.json()["items"])
        r = c.post("/api/skills/support-returns/eval")
        assert r.status_code == 200 and r.json()["passed"] == 3

        r = c.post("/api/automation/run/hotspot_scan")
        assert r.status_code == 200 and r.json()["status"] == "success"
        r = c.get("/api/automation/logs")
        assert r.json()["total"] >= 1
        r = c.post("/api/automation/run/evolution_proposals")
        assert r.status_code == 200
        r = c.get("/api/automation/proposals")
        assert r.status_code == 200
        pending = [p for p in r.json()["items"] if p.get("status") == "pending"]
        if pending:
            pid = pending[0]["id"]
            r2 = c.post(f"/api/automation/proposals/{pid}/decide",
                        json={"decision": "approved", "decided_by": "tester"})
            assert r2.status_code == 200 and r2.json()["status"] == "approved"
            r3 = c.post(f"/api/automation/proposals/{pid}/decide",
                        json={"decision": "rejected", "decided_by": "tester"})
            assert r3.status_code == 409

        r = c.get(f"/api/analysis/{result['id']}/events")
        assert r.status_code == 200 and "event: plan" in r.text and "event: done" in r.text
        r = c.get(f"/api/analysis/{result['id']}/events", headers={"Last-Event-ID": "3"})
        assert "id: 1\n" not in r.text and "id: 4\n" in r.text

        r = c.post("/api/analysis/async", json={"question": "瑜伽垫能做吗", "market": "both"})
        assert r.status_code == 202 and r.json()["status"] == "queued"
        aid = r.json()["analysis_id"]
        import time
        for _ in range(100):
            st = c.get(f"/api/analysis/async/{aid}/status").json()
            if st["result_ready"]:
                break
            time.sleep(0.1)
        assert st["result_ready"] is True
