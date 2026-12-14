"""治理控制台测试（deep2-governance）：15 项逐项 + 权限矩阵。

governance_router 尚未由协调者合并进 main.py，故自建与合并后等价
接线的测试 app（中间件序 RequestId→Auth→Audit→handler，另含 gap
路由验证令牌复用）。owner/admin/operator 三账号验证矩阵：
operator 治理接口一律 403；自定义角色权限点放行对应端点。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from tests.conftest import ADMIN_PASS, ADMIN_USER, _base_env, _login

OWNER_USER = "gov-owner"
OWNER_PASS = "gov-owner-pass-1"
OP_USER = "gov-op"
OP_PASS = "gov-op-pass-123"


def _build_app():
    from app.audit import AuditMiddleware
    from app.auth import AuthMiddleware, RequestIdMiddleware
    from app.auth import router as auth_router
    from app.gap_router import router as gap_router
    from app.governance_router import router as gov_router

    app = FastAPI(title="CommercePilot-governance-test")
    app.add_middleware(AuditMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(auth_router)
    app.include_router(gov_router)
    app.include_router(gap_router)

    @app.get("/api/health")
    def _health():
        return {"status": "ok"}

    return app


@pytest.fixture()
def gapp(tmp_path, monkeypatch):
    _base_env(tmp_path, monkeypatch)
    monkeypatch.setenv("OWNER_USERNAME", OWNER_USER)
    monkeypatch.setenv("OWNER_PASSWORD", OWNER_PASS)
    from app.auth import bootstrap_admin, bootstrap_owner
    bootstrap_admin()
    bootstrap_owner()
    return _build_app()


@pytest.fixture()
def admin(gapp):
    with TestClient(gapp) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        yield c


@pytest.fixture()
def owner(gapp):
    with TestClient(gapp) as c:
        _login(c, OWNER_USER, OWNER_PASS)
        yield c


@pytest.fixture()
def operator(gapp, admin):
    r = admin.post("/api/auth/users", json={
        "username": OP_USER, "password": OP_PASS, "role": "operator"})
    assert r.status_code == 200, r.text
    with TestClient(gapp) as c:
        _login(c, OP_USER, OP_PASS)
        yield c


def _seed_usage(actor=OP_USER, calls=3, cost_cny=1.5):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    for i in range(calls):
        db.add_trace(f"run-gov-{i}", i + 1, "llm_usage", "Selector",
                     {"agent": "Selector",
                      "usage": {"actor": actor, "model": "test-model"},
                      "cost_cny": cost_cny},
                     now, executor="llm", model="test-model",
                     tokens_in=100, tokens_out=50, cost_usd=0.2)


def _audit_actions():
    return [i["action"] for i in db.list_audit(limit=500)]


# ---- 权限矩阵 ----
def test_operator_forbidden_everywhere(operator):
    for method, path in [
            ("GET", "/api/governance/overview"),
            ("GET", "/api/governance/org"),
            ("GET", "/api/governance/security/policy"),
            ("GET", "/api/governance/terminals"),
            ("GET", "/api/governance/employees"),
            ("GET", "/api/governance/assets"),
            ("GET", "/api/governance/publish"),
            ("GET", "/api/governance/usage/summary"),
            ("GET", "/api/governance/stats"),
            ("GET", "/api/governance/audit/search"),
            ("GET", "/api/governance/openplatform"),
            ("GET", "/api/governance/integrations")]:
        r = operator.request(method, path)
        assert r.status_code == 403, (path, r.text)
        assert "权限" in r.json()["error"]["message"]
    assert "access.denied" in _audit_actions()


def test_admin_and_owner_allowed(admin, owner):
    for c in (admin, owner):
        r = c.get("/api/governance/overview")
        assert r.status_code == 200, r.text
        m = r.json()["metrics"]
        assert m["user_count"] >= 2
        assert "today_calls" in m and "pending_governance" in m


def test_custom_role_point_grants_endpoint(admin, operator, gapp):
    r = admin.post("/api/governance/org/roles", json={
        "name": "审计员", "permissions": ["gov.audit.view"]})
    assert r.status_code == 200, r.text
    op = db.get_user_by_name(OP_USER)
    r = admin.put(f"/api/governance/org/members/{op['id']}",
                  json={"custom_role": "审计员"})
    assert r.status_code == 200, r.text
    assert operator.get("/api/governance/audit/search").status_code == 200
    assert operator.get("/api/governance/overview").status_code == 403


# ---- 1 概览 / 2 用户详情 ----
def test_overview_metrics_real(admin, operator):
    _seed_usage(calls=3)
    r = admin.get("/api/governance/overview")
    m = r.json()["metrics"]
    assert m["today_calls"] == 3
    assert m["today_tokens"] == 450
    assert abs(m["today_cost_cny"] - 4.5) < 1e-6


def test_user_detail(admin, operator):
    _seed_usage(calls=2)
    op = db.get_user_by_name(OP_USER)
    r = admin.get(f"/api/governance/users/{op['id']}/detail")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["username"] == OP_USER
    assert d["login_history"]["total"] >= 1
    assert d["usage_month"]["calls"] == 2
    assert len(d["sessions"]) >= 1
    assert admin.get("/api/governance/users/99999/detail").status_code == 404


# ---- 3 个性化 ----
def test_prefs_self_service(operator):
    r = operator.put("/api/governance/prefs",
                     json={"theme": "dark", "default_channel": "jd"})
    assert r.status_code == 200, r.text
    r = operator.get("/api/governance/prefs")
    assert r.json()["prefs"]["theme"] == "dark"
    assert r.json()["prefs"]["default_channel"] == "jd"
    assert operator.put("/api/governance/prefs",
                        json={"theme": "neon"}).status_code == 422


def test_brand_admin_write_operator_read(admin, operator):
    assert operator.put("/api/governance/brand",
                        json={"site_name": "X"}).status_code == 403
    r = admin.put("/api/governance/brand",
                  json={"site_name": "小店运营台", "theme_color": "#0f766e"})
    assert r.status_code == 200, r.text
    r = operator.get("/api/governance/brand")
    assert r.json()["brand"]["site_name"] == "小店运营台"
    assert admin.put("/api/governance/brand",
                     json={"theme_color": "red"}).status_code == 422


# ---- 4 组织 ----
def test_org_department_member_role(admin, operator):
    r = admin.post("/api/governance/org/departments", json={"name": "运营部"})
    assert r.status_code == 200, r.text
    dept_id = r.json()["id"]
    op = db.get_user_by_name(OP_USER)
    r = admin.put(f"/api/governance/org/members/{op['id']}",
                  json={"dept_id": dept_id, "data_scope": "dept"})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/org")
    assert r.json()["overview"]["dept_count"] == 1
    assert "单商家" in r.json()["overview"]["boundary"]
    matrix = r.json()["matrix"]
    owner_role = [x for x in matrix["builtin_roles"]
                  if x["name"] == "owner"][0]
    assert owner_role["locked"] and len(owner_role["permissions"]) == 19
    assert "governance.org.department_create" in _audit_actions()
    r = admin.delete(f"/api/governance/org/departments/{dept_id}")
    assert r.status_code == 200
    r = admin.get("/api/governance/org")
    assert r.json()["overview"]["dept_count"] == 0


def test_custom_role_update_requires_confirm(admin):
    r = admin.post("/api/governance/org/roles", json={
        "name": "只读观察", "permissions": ["gov.stats.view"]})
    rid = r.json()["id"]
    r = admin.put(f"/api/governance/org/roles/{rid}",
                  json={"permissions": ["gov.usage.view"]})
    assert r.status_code == 409
    r = admin.put(f"/api/governance/org/roles/{rid}",
                  json={"permissions": ["gov.usage.view"], "confirm": True})
    assert r.status_code == 200
    assert admin.post("/api/governance/org/roles", json={
        "name": "坏角色", "permissions": ["gov.nope"]}).status_code == 422


# ---- 5 安全管控 / 10 终端 ----
def test_security_policy_and_ip_whitelist(admin):
    r = admin.get("/api/governance/security/policy")
    assert r.json()["is_default"] is True
    assert len(r.json()["sensitive_actions"]) >= 5
    r = admin.put("/api/governance/security/policy",
                  json={"policy": {"login_fail_limit": 3}})
    assert r.status_code == 409  # 敏感操作二次确认
    r = admin.put("/api/governance/security/policy",
                  json={"policy": {"login_fail_limit": 3}, "confirm": True})
    assert r.status_code == 200, r.text
    assert r.json()["policy"]["login_fail_limit"] == 3
    # 开启白名单（仅允许 10.0.0.1）后治理接口对 testclient 拒绝
    r = admin.put("/api/governance/security/policy", json={
        "policy": {"ip_whitelist_enabled": True,
                   "ip_whitelist": ["10.0.0.1"]}, "confirm": True})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/overview")
    assert r.status_code == 403
    assert "白名单" in r.json()["error"]["message"]
    # 直接改库恢复（白名单生效后接口不可达，验证拒绝真实性后清理）
    from app.services.governance_store import kv_set
    kv_set("security_policy", {"ip_whitelist_enabled": False,
                               "ip_whitelist": []}, "test")
    assert admin.get("/api/governance/overview").status_code == 200


def test_terminals_kick_and_flag(admin, operator, gapp):
    r = admin.get("/api/governance/terminals")
    items = r.json()["items"]
    op_sessions = [t for t in items if t["username"] == OP_USER]
    assert op_sessions
    sid = op_sessions[0]["session_id"]
    r = admin.post(f"/api/governance/terminals/{sid}/flag",
                   json={"flagged": True, "note": "异地登录待核"})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/terminals")
    flagged = [t for t in r.json()["items"] if t["session_id"] == sid]
    assert flagged and flagged[0]["flagged"] is True
    r = admin.post(f"/api/governance/terminals/{sid}/kick", json={})
    assert r.status_code == 409
    r = admin.post(f"/api/governance/terminals/{sid}/kick",
                   json={"confirm": True})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/terminals")
    assert not [t for t in r.json()["items"] if t["session_id"] == sid]
    assert "governance.terminals.kick" in _audit_actions()
    # 被踢会话失效：operator 再访问需重新登录（401）
    assert operator.get("/api/governance/prefs").status_code == 401


def test_anomaly_alerts(admin):
    from app import audit as audit_mod
    for _ in range(6):
        audit_mod.record("badactor", "", "login_failed", "user", "badactor",
                         {"reason": "invalid_credentials"}, ip="1.2.3.4")
    r = admin.get("/api/governance/security/alerts")
    assert r.status_code == 200
    kinds = [i["kind"] for i in r.json()["items"]]
    assert "login_failures" in kinds


# ---- 7 数字员工 / 8 AI 资产 ----
def test_digital_employees(admin):
    _seed_usage(calls=2)
    r = admin.get("/api/governance/employees")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 11
    selector = [i for i in items if i["id"] == "Selector"][0]
    assert selector["performance"]["llm_calls"] == 2
    assert selector["work_status"] == "在岗"
    r = admin.post("/api/governance/employees/Selector/toggle",
                   json={"enabled": False})
    assert r.status_code == 409
    r = admin.post("/api/governance/employees/Selector/toggle",
                   json={"enabled": False, "confirm": True})
    assert r.status_code == 200
    r = admin.get("/api/governance/employees")
    selector = [i for i in r.json()["items"] if i["id"] == "Selector"][0]
    assert selector["work_status"] == "已停用"


def test_ai_assets_and_offline(admin):
    r = admin.get("/api/governance/assets")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    kinds = {i["kind"] for i in items}
    assert {"skill", "evalset", "finetune"} <= kinds
    skill = [i for i in items if i["kind"] == "skill"][0]
    key = skill["key"]
    r = admin.post(f"/api/governance/assets/{key}/status",
                   json={"status": "offline", "confirm": True})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/assets")
    again = [i for i in r.json()["items"] if i["key"] == key][0]
    assert again["status"] == "offline"
    assert "governance.assets.offline" in _audit_actions()


# ---- 9 网页发布 ----
def test_publish_flow_and_sanitize(admin):
    r = admin.post("/api/governance/publish", json={"kind": "daily_report"})
    assert r.status_code == 200, r.text
    pub = r.json()
    assert pub["slug"] and pub["share_path"].endswith(pub["slug"])
    r = admin.get(pub["share_path"])
    assert r.status_code == 200, r.text
    assert r.json()["views"] == 1
    assert "sk-" not in r.json()["content_md"]
    r = admin.post(f"/api/governance/publish/{pub['id']}/status",
                   json={"status": "offline", "confirm": True})
    assert r.status_code == 200
    r = admin.get(pub["share_path"])
    # 已下线分享页按 404 返回（扫荡 F13：请求本身合法，不再误用 422），
    # message 明示下线状态，内容不外泄。
    assert r.status_code == 404
    assert "下线" in r.json()["error"]["message"]


def test_publish_selection_requires_data(admin):
    r = admin.post("/api/governance/publish", json={"kind": "selection"})
    assert r.status_code == 422  # 无分析结论时明示缺失，不伪造


def test_sanitize_unit():
    from app.services.governance_publish import sanitize_content
    text, hits = sanitize_content(
        "key=sk-abcdefgh12345678 run ana-XYZ12345 token: cp_abcdefgh99")
    assert "sk-abcdefgh" not in text and "ana-XYZ12345" not in text
    assert hits >= 2


# ---- 11 用量配额 / 12 统计 ----
def test_usage_and_quota(admin, operator):
    _seed_usage(calls=4, cost_cny=2.0)
    r = admin.get("/api/governance/usage/summary?period=month")
    d = r.json()
    assert d["total"]["calls"] == 4
    by_user = {i["username"]: i for i in d["by_user"]}
    assert by_user[OP_USER]["calls"] == 4
    assert d["attributed_ratio"] == 1.0
    r = admin.put("/api/governance/usage/quotas", json={
        "scope_type": "user", "scope_id": OP_USER, "monthly_calls": 3,
        "over_action": "disable_bridge", "confirm": True})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/usage/quotas")
    q = r.json()["items"][0]
    assert q["exceeded"] is True and q["bridge_disabled"] is True
    r = admin.get("/api/governance/usage/report.csv")
    assert r.status_code == 200 and OP_USER in r.text
    r = admin.delete("/api/governance/usage/quotas",
                     params={"scope_type": "user", "scope_id": OP_USER})
    assert r.status_code == 200


def test_stats(admin, operator):
    _seed_usage(calls=2)
    r = admin.get("/api/governance/stats?days=7")
    d = r.json()
    assert d["total_users"] >= 2
    assert len(d["series"]) == 7
    assert sum(s["calls"] for s in d["series"]) == 2
    r = admin.get("/api/governance/stats/report.csv?days=7")
    assert "日期" in r.text


# ---- 13 审计 ----
def test_audit_search_export_sensitive(admin, operator):
    r = admin.get("/api/governance/audit/search",
                  params={"action": "login_success"})
    assert r.status_code == 200
    assert r.json()["total"] >= 1
    r = admin.get("/api/governance/audit/search",
                  params={"sensitive_only": True})
    assert all(i["sensitive"] for i in r.json()["items"])
    assert r.json()["sensitive_count"] >= 1
    r = admin.get("/api/governance/audit/export.csv",
                  params={"action": "login"})
    assert r.status_code == 200 and "敏感操作" in r.text
    assert operator.get("/api/governance/audit/export.csv").status_code == 403


# ---- 14 开放平台 / 15 集成 ----
def test_openplatform_tokens_webhooks(admin):
    r = admin.post("/api/gap/tokens", json={"name": "ERP 对接"})
    assert r.status_code == 200, r.text
    r = admin.get("/api/governance/openplatform")
    d = r.json()
    token_items = d["tokens"]["items"]
    assert token_items and "token_hash" not in str(token_items)
    assert "masked" in token_items[0]
    assert d["docs"]["endpoints"]
    r = admin.post("/api/governance/webhooks", json={
        "name": "日报推送", "event": "report.daily",
        "url": "https://example.invalid/hook"})
    assert r.status_code == 200, r.text
    secret = r.json()["signing_secret_once"]
    assert secret.startswith("whsec_")
    wid = r.json()["id"]
    r = admin.get("/api/governance/openplatform")
    assert secret not in str(r.json()["webhooks"])
    r = admin.post(f"/api/governance/webhooks/{wid}/test")
    assert r.status_code == 200
    assert r.json()["ok"] is False  # 不可达域名如实记录失败
    assert "投递失败" in r.json()["status"]
    r = admin.post(f"/api/governance/webhooks/{wid}/delete", json={})
    assert r.status_code == 409
    r = admin.post(f"/api/governance/webhooks/{wid}/delete",
                   json={"confirm": True})
    assert r.status_code == 200


def test_webhook_signature_verify():
    from app.services.governance_publish import _sign, verify_signature
    body = b'{"event":"test.ping"}'
    header = _sign("whsec_test", body, ts=1700000000)
    assert verify_signature("whsec_test", body, header)
    assert not verify_signature("whsec_wrong", body, header)


def test_integrations_overview(admin):
    r = admin.get("/api/governance/integrations")
    assert r.status_code == 200
    assert r.json()["total"] >= 7
    kinds = {i["kind"] for i in r.json()["items"]}
    assert "通知平台" in kinds and "项目管理平台" in kinds


def test_governance_actions_audited(admin, operator):
    admin.post("/api/governance/org/departments", json={"name": "审计部"})
    actions = _audit_actions()
    assert any(a.startswith("governance.") for a in actions)
