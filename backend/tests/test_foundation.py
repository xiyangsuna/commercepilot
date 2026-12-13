"""企业级底座测试：登录/权限/审计/备份恢复演练/任务恢复/CORS/request_id。"""
import asyncio
import json

import pytest

from app import db
from tests.conftest import ADMIN_PASS, ADMIN_USER, OPERATOR_PASS, OPERATOR_USER


# ---- 登录与权限 ----
def test_unauthenticated_api_returns_401(anon_client):
    assert anon_client.get("/api/hotspots").status_code == 401
    assert anon_client.get("/api/dashboard/summary").status_code == 401
    assert anon_client.post("/api/selection/profit", json={}).status_code == 401


def test_health_public_without_login(anon_client):
    r = anon_client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.json()["foundation"]["auth_enabled"] is True


def test_login_wrong_password_generic_401(anon_client):
    r = anon_client.post("/api/auth/login",
                         json={"username": ADMIN_USER, "password": "wrong-pass"})
    assert r.status_code == 401
    r2 = anon_client.post("/api/auth/login",
                          json={"username": "no-such-user", "password": "wrong-pass"})
    assert r2.status_code == 401
    assert r.json()["error"]["message"] == r2.json()["error"]["message"]


def test_login_me_logout(client, anon_client):
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == {"username": ADMIN_USER, "role": "admin",
                         "frontends": ["ops", "admin"]}
    assert anon_client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_password_stored_hashed(client):
    # fastapi-users PasswordHelper（argon2id）
    user = db.get_user_by_name(ADMIN_USER)
    assert user["hashed_password"].startswith("$argon2")
    assert ADMIN_PASS not in user["hashed_password"]


def test_session_cookie_httponly(anon_client):
    r = anon_client.post("/api/auth/login",
                         json={"username": ADMIN_USER, "password": ADMIN_PASS})
    assert r.status_code == 200
    assert "httponly" in r.headers["set-cookie"].lower()


def test_operator_ops_frontend_allowed_admin_frontend_forbidden(operator_client):
    """两端矩阵：运营端（选品/物料/客服/热点/复盘/分析）operator 可用；
    管理端（数据源/连接器/成本/用户/审计/自动化/评估门禁/备份/LLM）403。"""
    # 运营端可用：热点、客服分诊+审批（审批人绑定 operator 会话）
    assert operator_client.get("/api/hotspots").status_code == 200
    t = operator_client.post("/api/support/triage", json={"text": "包裹到哪了"})
    assert t.status_code == 200
    tid = t.json()["ticket_id"]
    r = operator_client.post(f"/api/support/tickets/{tid}/approve",
                             json={"approver": "someone-else"})
    assert r.status_code == 200 and r.json()["approved_by"] == OPERATOR_USER
    # 运营端可用：选品测算、复盘报表、评估报告查看
    assert operator_client.post("/api/selection/profit", json={
        "price_cny": 100, "cost_cny": 40}).status_code == 200
    assert operator_client.get("/api/reports/daily").status_code == 200
    assert operator_client.get("/api/eval/report").status_code == 200
    # 登录响应角色供前端守卫
    me = operator_client.get("/api/auth/me").json()
    assert me["role"] == "operator" and me["frontends"] == ["ops"]
    # 管理端 403：数据源、连接器、LLM、自动化触发、评估门禁、备份、审计、用户
    assert operator_client.get("/api/sources").status_code == 403
    assert operator_client.post("/api/sources/import",
                                json={"source_name": "x", "records": []}).status_code == 403
    assert operator_client.get("/api/connectors/status").status_code == 403
    assert operator_client.post("/api/connectors/dingtalk/test").status_code == 403
    assert operator_client.get("/api/llm/status").status_code == 403
    assert operator_client.post("/api/automation/run/hotspot_scan").status_code == 403
    assert operator_client.post("/api/eval/run", json={}).status_code == 403
    assert operator_client.post("/api/admin/backups").status_code == 403
    assert operator_client.get("/api/audit/logs").status_code == 403
    assert operator_client.get("/api/auth/users").status_code == 403


def test_approver_bound_to_session(client):
    t = client.post("/api/support/triage", json={"text": "想退货"})
    tid = t.json()["ticket_id"]
    r = client.post(f"/api/support/tickets/{tid}/approve",
                    json={"approver": "someone-else"})
    assert r.status_code == 200
    assert r.json()["approved_by"] == ADMIN_USER


def test_admin_creates_operator(client):
    r = client.post("/api/auth/users", json={
        "username": "op2", "password": "operator-pass-2", "role": "operator"})
    assert r.status_code == 200 and r.json()["role"] == "operator"
    dup = client.post("/api/auth/users", json={
        "username": "op2", "password": "operator-pass-2", "role": "operator"})
    assert dup.status_code == 409
    users = client.get("/api/auth/users").json()["items"]
    assert {u["username"] for u in users} == {ADMIN_USER, "op2"}
    assert all("password_hash" not in u for u in users)


# ---- 审计 ----
def test_audit_records_login_failure_and_approval(client, anon_client):
    anon_client.post("/api/auth/login",
                     json={"username": ADMIN_USER, "password": "bad-pass"})
    t = client.post("/api/support/triage", json={"text": "发票怎么开"})
    tid = t.json()["ticket_id"]
    client.post(f"/api/support/tickets/{tid}/approve", json={"approver": "x"})
    logs = client.get("/api/audit/logs").json()["items"]
    actions = {(l["action"], l["actor"]) for l in logs}
    assert ("login_failed", ADMIN_USER) in actions
    assert ("approval.approve", ADMIN_USER) in actions
    approve_log = next(l for l in logs if l["action"] == "approval.approve")
    assert approve_log["target_id"] == tid
    assert approve_log["request_id"]


def test_audit_records_import(client):
    client.post("/api/sources/import", json={
        "source_name": "manual-test",
        "records": [{"title": "测试商品", "price": 10}]})
    logs = client.get("/api/audit/logs", params={"action": "data.import"}).json()["items"]
    assert logs and logs[0]["actor"] == ADMIN_USER


# ---- 备份与恢复演练 ----
def test_backup_restore_drill(client):
    db.add_import("drill", {"marker": "before-backup"}, "2026-12-13T00:00:00+00:00")
    r = client.post("/api/admin/backups")
    assert r.status_code == 200
    filename = r.json()["filename"]
    # 备份后改数据
    db.add_import("drill", {"marker": "after-backup"}, "2026-12-13T01:00:00+00:00")
    markers = [i.get("marker") for i in db.list_imports()]
    assert "after-backup" in markers
    # 恢复
    rr = client.post("/api/admin/backups/restore", json={"filename": filename})
    assert rr.status_code == 200, rr.text
    assert rr.json()["pre_restore_backup"]
    markers = [i.get("marker") for i in db.list_imports()]
    assert "before-backup" in markers
    assert "after-backup" not in markers
    # 审计有恢复记录
    logs = client.get("/api/audit/logs", params={"action": "backup.restore"}).json()["items"]
    assert logs and logs[0]["actor"] == ADMIN_USER


def test_backup_retention_prunes(client, monkeypatch):
    monkeypatch.setenv("BACKUP_KEEP", "3")
    names = []
    for _ in range(5):
        names.append(db.create_backup(kind="manual")["filename"])
    backups = db.list_backups()
    assert len(backups) == 3
    assert backups[0]["filename"] == names[-1]


def test_restore_missing_backup_404(client):
    r = client.post("/api/admin/backups/restore",
                    json={"filename": "commercepilot-19990101-000000-manual.db"})
    assert r.status_code == 404


# ---- 任务持久化与恢复 ----
def test_task_persistence_and_recovery(client):
    from app.task_queue import AnalysisTaskQueue, recover_interrupted

    async def _run():
        q = AnalysisTaskQueue(concurrency=1, max_size=5)
        tid = await q.submit(lambda: {"answer": 42}, task_id="task-drill-1",
                             meta={"kind": "analysis", "question": "演练"})
        rec = await q.wait(tid, timeout=10)
        assert rec["status"] == "completed"
        return q

    q = asyncio.run(_run())
    # 落库可查
    row = db.get_task("task-drill-1")
    assert row["status"] == "completed" and row["result"] == {"answer": 42}
    # 模拟重启：新队列实例（内存空）仍可查
    q2 = AnalysisTaskQueue(concurrency=1, max_size=5)
    st = q2.status("task-drill-1")
    assert st["status"] == "completed" and st["persisted"] is True
    assert q2.result("task-drill-1") == {"answer": 42}
    # 未完成任务 → interrupted
    db.save_task("task-drill-2", "analysis", "running", {}, "2026-12-13T00:00:00+00:00")
    db.save_analysis("ana-drill", "q", "both", "running", None,
                     {"id": "ana-drill", "status": "running"},
                     "2026-12-13T00:00:00+00:00", "2026-12-13T00:00:00+00:00")
    out = recover_interrupted()
    assert out["interrupted_tasks"] >= 1 and out["interrupted_analyses"] >= 1
    st2 = q2.status("task-drill-2")
    assert st2["status"] == "interrupted" and st2["recovered"] is True
    assert "可重跑" in st2["error"]
    assert db.get_analysis("ana-drill")["status"] == "interrupted"


def test_scheduler_heartbeat_recorded(client):
    state = db.get_scheduler_state()
    assert state and state["heartbeat_at"]
    r = client.get("/api/admin/scheduler")
    assert r.status_code == 200
    assert r.json()["scheduler"]["heartbeat_at"] == state["heartbeat_at"]


# ---- CORS 与 request_id ----
def test_cors_whitelist(client):
    ok = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert ok.headers.get("access-control-allow-credentials") == "true"
    bad = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert bad.headers.get("access-control-allow-origin") != "https://evil.example.com"


def test_request_id_header_and_log(client, tmp_path):
    r = client.get("/api/health")
    rid = r.headers.get("x-request-id")
    assert rid
    log_file = tmp_path / "logs" / "app.log"
    assert log_file.exists()
    found = False
    for line in log_file.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("request_id") == rid:
            found = True
            assert rec["level"] and rec["msg"] is not None
    assert found, "日志中应有对应 request_id 的 JSON 记录"


def test_login_rate_limited_after_failures(anon_client):
    for _ in range(5):
        r = anon_client.post("/api/auth/login", json={
            "username": "ratelimit-user", "password": "bad-pass"})
        assert r.status_code == 401
    r = anon_client.post("/api/auth/login", json={
        "username": "ratelimit-user", "password": "bad-pass"})
    assert r.status_code == 429
    # 管理员登录不受影响（按 IP+用户名计数）
    ok = anon_client.post("/api/auth/login", json={
        "username": ADMIN_USER, "password": ADMIN_PASS})
    assert ok.status_code == 200


def test_jwt_logout_revokes_token(anon_client):
    r = anon_client.post("/api/auth/login", json={
        "username": ADMIN_USER, "password": ADMIN_PASS})
    assert r.status_code == 200
    token = anon_client.cookies.get("cp_session")
    assert token and token.count(".") == 2  # JWT 三段式
    assert anon_client.get("/api/auth/me").status_code == 200
    anon_client.post("/api/auth/logout")
    # 即使手动带回旧 JWT，会话已撤销 → 401
    anon_client.cookies.set("cp_session", token)
    assert anon_client.get("/api/auth/me").status_code == 401


def test_apscheduler_jobs_persisted(client):
    r = client.get("/api/admin/scheduler")
    assert r.status_code == 200
    jobs = {j["id"]: j for j in r.json()["jobs"]}
    assert "foundation-heartbeat" in jobs
    assert "foundation-backup-check" in jobs
    assert jobs["foundation-heartbeat"]["next_run_time"]
    # jobstore 落库：apscheduler_jobs 表存在且有记录
    c = db.conn()
    n = c.execute("SELECT COUNT(*) FROM apscheduler_jobs").fetchone()[0]
    c.close()
    assert n >= 2


def test_arq_fallback_and_enqueue(client, monkeypatch):
    import asyncio
    from app import task_queue
    # 无 REDIS_URL：兜底模式，命名任务本地执行并落库
    assert task_queue.arq_enabled() is False

    async def _fallback():
        q = task_queue.AnalysisTaskQueue(concurrency=1, max_size=5)
        tid = await q.submit_named("run_analysis_job",
                                   ("ana-fb-1", "宠物喂食器能做吗", "both"),
                                   task_id="ana-fb-1", meta={"kind": "analysis"})
        rec = await q.wait(tid, timeout=60)
        return rec
    rec = asyncio.run(_fallback())
    assert rec["status"] == "completed"
    assert db.get_task("ana-fb-1")["status"] == "completed"

    # Arq 模式：假 pool 验证入队参数与落库（无真实 Redis 时的契约测试）
    enqueued = {}

    class FakePool:
        async def queued_jobs(self):
            return []

        async def enqueue_job(self, name, *args, _job_id=None):
            enqueued["name"] = name
            enqueued["args"] = args
            enqueued["job_id"] = _job_id
            return object()

    async def _fake_pool():
        return FakePool()

    monkeypatch.setattr(task_queue, "arq_enabled", lambda: True)
    monkeypatch.setattr(task_queue, "get_arq_pool", _fake_pool)

    async def _arq():
        q = task_queue.AnalysisTaskQueue(concurrency=1, max_size=5)
        return await q.submit_named("run_analysis_job",
                                    ("ana-arq-1", "车载香氛", "domestic"),
                                    task_id="ana-arq-1", meta={"kind": "analysis"})
    tid = asyncio.run(_arq())
    assert tid == "ana-arq-1"
    assert enqueued == {"name": "run_analysis_job",
                        "args": ("ana-arq-1", "车载香氛", "domestic"),
                        "job_id": "ana-arq-1"}
    assert db.get_task("ana-arq-1")["status"] == "queued"


def test_public_webhook_paths_not_blocked(anon_client):
    # ERP webhook 自带 secret 校验：未配 secret 时不因会话鉴权被 401 拦截
    r = anon_client.post("/api/integrations/erp/order-event", json={
        "event_id": "evt-foundation-1", "event_type": "order.shipped",
        "order_id": "ORD-1", "payload": {}})
    assert r.status_code != 401 or "未登录" not in r.text
    assert anon_client.get("/api/integrations/erp/health").status_code == 200
