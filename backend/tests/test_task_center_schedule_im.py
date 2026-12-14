"""deep2-taskcenter：定时任务真实触发 + IM 频道 mock 全链路与权限拒绝。"""
import time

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
    monkeypatch.setenv("BACKUP_ENABLED", "0")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "LLM_API_KEY", "MUSE_BRIDGE",
              "DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL",
              "TASKCENTER_IM_CALLBACK_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    from app import db, foundation
    if foundation._scheduler is not None:
        try:
            foundation._scheduler.shutdown(wait=False)
        except Exception:
            pass
        foundation._scheduler = None
        foundation._scheduler_path = None
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)
    yield
    if foundation._scheduler is not None:
        try:
            foundation._scheduler.shutdown(wait=False)
        except Exception:
            pass
        foundation._scheduler = None
        foundation._scheduler_path = None


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_schedule_interval_really_fires(client):
    created = client.post("/api/taskcenter/schedules", json={
        "name": "短周期实测", "instruction": "生成本周经营周报草稿",
        "template_id": "weekly_report", "period_kind": "interval",
        "period": {"seconds": 5}, "push_channel": "in_site"})
    assert created.status_code == 200, created.text
    sched = created.json()
    assert sched["scheduler_sync"]["registered"] is True
    assert sched["next_run_at"]
    assert sched["period_label"] == "每 5 秒"

    deadline = time.time() + 30
    fired = None
    while time.time() < deadline:
        items = client.get("/api/taskcenter/schedules").json()["items"]
        cur = next(s for s in items if s["id"] == sched["id"])
        if cur["run_count"] >= 1:
            fired = cur
            break
        time.sleep(1)
    assert fired is not None, "APScheduler 短周期未在 30s 内真实触发"
    assert fired["last_status"] == "success"
    assert fired["success_count"] >= 1
    assert fired["last_task_id"]

    runs = client.get(f"/api/taskcenter/schedules/{sched['id']}/runs").json()["items"]
    assert runs and runs[0]["status"] == "success"
    replay = client.get(f"/api/taskcenter/schedules/runs/{runs[0]['id']}/replay").json()
    assert replay["replay"]["rounds"]  # 运行记录可经 loop trace 回放

    client.post(f"/api/taskcenter/schedules/{sched['id']}/toggle", json={"enabled": False})
    after = next(s for s in client.get("/api/taskcenter/schedules").json()["items"]
                 if s["id"] == sched["id"])
    assert after["enabled"] is False
    assert after["next_run_at"] is None


def test_schedule_run_now_and_period_validation(client):
    r = client.post("/api/taskcenter/schedules", json={
        "name": "坏周期", "instruction": "生成周报草稿", "period_kind": "interval",
        "period": {"seconds": 1}})
    assert r.status_code == 422

    created = client.post("/api/taskcenter/schedules", json={
        "name": "每日周报", "instruction": "生成本周经营周报草稿",
        "template_id": "weekly_report", "period_kind": "daily",
        "period": {"time": "09:00"}, "push_channel": "in_site"}).json()
    assert created["period_label"] == "每天 09:00"
    run = client.post(f"/api/taskcenter/schedules/{created['id']}/run-now").json()
    assert run["status"] == "success"
    assert run["task"]["source"] == "schedule"


def _make_binding(client, approval_mode="auto"):
    r = client.post("/api/taskcenter/im/bindings", json={
        "platform": "mock", "channel_id": "group-1", "channel_name": "运营群",
        "suite_id": "office", "owner_sender_id": "owner-1",
        "allowed_users": ["member-1"], "require_mention": True,
        "approval_mode": approval_mode})
    assert r.status_code == 200, r.text
    return r.json()


def test_im_mock_full_chain_and_card_approval(client):
    binding = _make_binding(client)
    assert binding["enabled"] is True

    resp = client.post("/api/taskcenter/im/callback/mock", json={
        "channel_id": "group-1", "sender_id": "member-1", "sender_name": "小王",
        "text": "@机器人 生成本周经营周报草稿", "mentioned_bot": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["accepted"] is True
    assert body["adapter"] == "mock"
    task = body["task"]
    assert task["status"] == "completed"
    assert task["source"] == "im"
    assert task["approval_status"] == "pending"

    outbox = client.get("/api/taskcenter/im/outbox").json()["items"]
    push = next(o for o in outbox if o["task_id"] == task["id"])
    assert push["status"] == "sent_mock"
    assert push["adapter"] == "mock"
    assert push["payload"]["approval_mode"] == "card"

    # IM 内卡片审批完成
    resp = client.post("/api/taskcenter/im/callback/mock", json={
        "channel_id": "group-1", "sender_id": "owner-1", "sender_name": "老板",
        "kind": "approval_decision", "task_id": task["id"], "decision": "approve",
        "text": "同意"})
    assert resp.json()["accepted"] is True
    final = client.get(f"/api/taskcenter/tasks/{task['id']}").json()
    assert final["approval_status"] == "approved"


def test_im_unauthorized_denied_and_audited(client):
    _make_binding(client)
    before = len(client.get("/api/taskcenter/tasks").json()["items"])
    resp = client.post("/api/taskcenter/im/callback/mock", json={
        "channel_id": "group-1", "sender_id": "stranger-9", "sender_name": "路人",
        "text": "@机器人 生成周报", "mentioned_bot": True})
    body = resp.json()
    assert body["accepted"] is False
    assert "权限拒绝" in body["reason"]
    after = len(client.get("/api/taskcenter/tasks").json()["items"])
    assert after == before  # 越权未建任务

    events = client.get("/api/taskcenter/im/events").json()["items"]
    assert any(e["kind"] == "denied" and e["sender_id"] == "stranger-9" for e in events)

    from app import db
    audits = db.list_audit(action="taskcenter.im.denied")
    assert audits, "越权拒绝须写审计"


def test_im_mention_gate_and_link_degrade(client):
    _make_binding(client, approval_mode="link")
    resp = client.post("/api/taskcenter/im/callback/mock", json={
        "channel_id": "group-1", "sender_id": "member-1",
        "text": "生成周报草稿", "mentioned_bot": False})
    assert resp.json()["accepted"] is False
    assert "@机器人" in resp.json()["reason"]

    resp = client.post("/api/taskcenter/im/callback/mock", json={
        "channel_id": "group-1", "sender_id": "member-1",
        "text": "@机器人 生成本周经营周报草稿", "mentioned_bot": True})
    task = resp.json()["task"]
    outbox = client.get("/api/taskcenter/im/outbox").json()["items"]
    push = next(o for o in outbox if o["task_id"] == task["id"])
    assert push["payload"]["approval_mode"] == "link"  # 不支持卡片时降级链接并明示
    assert "链接跳转" in push["payload"]["approval_note"]
    assert push["payload"]["approval_link"]
