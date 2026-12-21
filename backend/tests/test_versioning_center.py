"""版本中心测试（deep2-versioning）：四类资产全链路 + 门禁/锁定/权限/运行钉住。

versioning_router 尚未由协调者合并进 main.py，故自建与合并后等价接线
的测试 app（中间件序 RequestId→Auth→Audit→handler）。Skill/评测集/
微调写回落盘于仓库文件，测试以 monkeypatch 指向 tmp 副本隔离。
"""
import json
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from tests.conftest import ADMIN_PASS, ADMIN_USER, OPERATOR_PASS, OPERATOR_USER
from tests.conftest import _base_env, _login

BACKEND = Path(__file__).resolve().parent.parent


def _build_app():
    from app.audit import AuditMiddleware
    from app.auth import AuthMiddleware, RequestIdMiddleware
    from app.auth import router as auth_router
    from app.versioning_router import router as versioning_router

    app = FastAPI(title="CommercePilot-versioning-test")
    app.add_middleware(AuditMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(auth_router)
    app.include_router(versioning_router)

    @app.get("/api/health")
    def _health():
        return {"status": "ok"}

    return app


@pytest.fixture()
def vapp(tmp_path, monkeypatch):
    _base_env(tmp_path, monkeypatch)
    from app.auth import bootstrap_admin
    bootstrap_admin()
    # Skill 写回隔离：复制真实 skills 到 tmp 并指向副本
    skills_copy = tmp_path / "skills"
    shutil.copytree(BACKEND / "skills", skills_copy)
    from app import skills_registry
    monkeypatch.setattr(skills_registry, "SKILLS_DIR", skills_copy)
    # 评测集/微调写回隔离
    eval_copy = tmp_path / "eval"
    shutil.copytree(BACKEND / "eval", eval_copy)
    from app.services import versioning
    monkeypatch.setattr(versioning, "EVAL_DIR", eval_copy)
    ft_copy = tmp_path / "versions.json"
    shutil.copy2(BACKEND / "finetune" / "versions.json", ft_copy)
    monkeypatch.setattr(versioning, "FINETUNE_VERSIONS_PATH", ft_copy)
    return _build_app()


@pytest.fixture()
def admin(vapp):
    with TestClient(vapp) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        yield c


@pytest.fixture()
def operator(vapp):
    with TestClient(vapp) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        r = c.post("/api/auth/users", json={
            "username": OPERATOR_USER, "password": OPERATOR_PASS,
            "role": "operator"})
        assert r.status_code == 200, r.text
        c.post("/api/auth/logout")
        _login(c, OPERATOR_USER, OPERATOR_PASS)
        yield c


def _audit_actions(action):
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT action, target_id, detail_json FROM audit_log"
            " WHERE action=?", (action,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def _publish_chain(client, asset_type, asset_id, new_content, note="测试改版"):
    """建草稿→diff→提交→审批通过，返回 (draft, diff, decision)。"""
    detail = client.get(f"/api/versioning/assets/{asset_type}/{asset_id}").json()
    current_v = detail["current"]["version"]
    r = client.post(f"/api/versioning/assets/{asset_type}/{asset_id}/versions",
                    json={"content": new_content, "note": note})
    assert r.status_code == 200, r.text
    draft = r.json()["version"]
    assert draft["status"] == "draft"
    diff = client.get("/api/versioning/diff", params={
        "asset_type": asset_type, "asset_id": asset_id,
        "from_version": current_v, "to_version": draft["version"]}).json()
    assert diff["summary"]["changed_fields"] >= 1, diff
    sub = client.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert sub["blocked"] is False, sub
    approvals = client.get("/api/versioning/approvals").json()
    assert any(a["id"] == sub["approval_id"] for a in approvals["items"])
    dec = client.post(
        f"/api/versioning/approvals/{sub['approval_id']}/decide",
        json={"decision": "approve", "note": "测试批准"}).json()
    assert dec["version"]["status"] == "published", dec
    return draft, diff, dec


def test_assets_overview_covers_all_types(admin):
    data = admin.get("/api/versioning/assets").json()
    types = {i["asset_type"] for i in data["items"]}
    assert {"prompt", "skill", "agent_config", "knowledge", "evalset",
            "support_policy", "model_routing", "finetune",
            "listing_template", "automation_rule"} <= types
    type_meta = {t["type"]: t for t in data["types"]}
    assert len(type_meta) == 13
    assert type_meta["expert_suite"]["reserved"] is True
    assert all(i["current_version"] == 1 for i in data["items"])
    # 类型筛选 + 搜索
    skills = admin.get("/api/versioning/assets",
                       params={"type": "skill"}).json()
    assert skills["total"] >= 3
    assert all(i["asset_type"] == "skill" for i in skills["items"])


def test_prompt_full_chain(admin):
    items = admin.get("/api/versioning/assets",
                      params={"type": "prompt"}).json()["items"]
    asset_id = items[0]["asset_id"]
    detail = admin.get(f"/api/versioning/assets/prompt/{asset_id}").json()
    content = dict(detail["current"]["content"])
    native_before = detail["source_version"]
    content["template"] = content["template"] + "\n（版本中心测试追加行）"
    draft, diff, dec = _publish_chain(admin, "prompt", asset_id, content)
    assert any(f["path"] == "template" for f in diff["fields"])
    assert diff["texts"], "文本字段应带行级 diff"
    # 源存储写回：模板更新 + 原生版本递增 + 历史快照
    from app import platform_admin_router as par
    row = par._rows("SELECT * FROM platform_prompts WHERE id=?",
                    (asset_id,))[0]
    assert "版本中心测试追加行" in row["template"]
    assert row["version"] == native_before + 1
    history = par._rows(
        "SELECT * FROM platform_prompt_history WHERE prompt_id=?", (asset_id,))
    assert history, "发布写回应保留 Prompt 历史快照"
    # 发布后源内容与发布版一致，不应误报漂移
    after = admin.get(f"/api/versioning/assets/prompt/{asset_id}").json()
    assert after["drift"] is False
    # 回滚到 v1 → 生成 v3，源内容恢复
    rb = admin.post(f"/api/versioning/assets/prompt/{asset_id}/rollback",
                    json={"target_version": 1, "note": "测试回滚"}).json()
    assert rb["version"]["version"] == 3
    assert rb["version"]["rollback_of"] == 1
    row = par._rows("SELECT * FROM platform_prompts WHERE id=?",
                    (asset_id,))[0]
    assert "版本中心测试追加行" not in row["template"]
    timeline = admin.get(f"/api/versioning/assets/prompt/{asset_id}").json()
    statuses = {v["version"]: v["status"] for v in timeline["versions"]}
    assert statuses == {1: "superseded", 2: "rolled_back", 3: "published"}
    assert _audit_actions("versioning.publish")
    assert _audit_actions("versioning.rollback")


def test_skill_full_chain(admin, vapp):
    from app import skills_registry
    detail = admin.get("/api/versioning/assets/skill/support-returns").json()
    content = dict(detail["current"]["content"])
    content["version"] = "9.9.9-test"
    content["prompt_points"] = list(content["prompt_points"]) + \
        ["版本中心测试提示要点"]
    draft, diff, dec = _publish_chain(admin, "skill", "support-returns",
                                      content)
    assert any(f["path"] == "prompt_points" for f in diff["fields"])
    # manifest 文件写回
    manifest = json.loads(
        (skills_registry.SKILLS_DIR / "support-returns" / "manifest.json")
        .read_text(encoding="utf-8"))
    assert manifest["version"] == "9.9.9-test"
    assert "版本中心测试提示要点" in manifest["prompt_points"]
    # 回滚恢复
    rb = admin.post("/api/versioning/assets/skill/support-returns/rollback",
                    json={"target_version": 1}).json()
    assert rb["version"]["status"] == "published"
    manifest = json.loads(
        (skills_registry.SKILLS_DIR / "support-returns" / "manifest.json")
        .read_text(encoding="utf-8"))
    assert manifest["version"] != "9.9.9-test"


def test_support_policy_full_chain(admin):
    from app.services import support_policy
    detail = admin.get(
        "/api/versioning/assets/support_policy/POL-RETURN-01").json()
    content = dict(detail["current"]["content"])
    content["text"] = "签收后 7 天内可申请无理由退货，退款原路返回（版本中心发布版）"
    _publish_chain(admin, "support_policy", "POL-RETURN-01", content)
    policy = support_policy.get_policy("POL-RETURN-01")
    assert "版本中心发布版" in policy["text"]
    assert policy["version"] == 2  # 政策原生版本同步递增
    rb = admin.post(
        "/api/versioning/assets/support_policy/POL-RETURN-01/rollback",
        json={"target_version": 1}).json()
    assert rb["version"]["version"] == 3
    policy = support_policy.get_policy("POL-RETURN-01")
    assert "版本中心发布版" not in policy["text"]
    assert policy["version"] == 3


def test_merchant_cost_full_chain(admin):
    from app.services import merchant_config
    cfg = merchant_config.upsert_config(
        platform="taobao", category="汽车用品", product_key="座椅缝隙收纳盒",
        purchase_cost_cny=12.5, shipping_cny=3.0, platform_fee_rate=0.05,
        ad_rate=0.1, return_rate=0.08, return_loss_rate=0.5,
        supplier="测试供应商")
    asset_id = cfg["id"]
    detail = admin.get(
        f"/api/versioning/assets/merchant_cost/{asset_id}").json()
    assert detail["current"]["version"] == 1
    content = dict(detail["current"]["content"])
    content["purchase_cost_cny"] = 11.0
    draft, diff, dec = _publish_chain(admin, "merchant_cost", asset_id,
                                      content)
    field = next(f for f in diff["fields"] if f["path"] == "purchase_cost_cny")
    assert field["before"] == 12.5 and field["after"] == 11.0
    resolved = merchant_config.resolve("taobao", "汽车用品", "座椅缝隙收纳盒")
    assert resolved["config"]["purchase_cost_cny"] == 11.0
    admin.post(f"/api/versioning/assets/merchant_cost/{asset_id}/rollback",
               json={"target_version": 1})
    resolved = merchant_config.resolve("taobao", "汽车用品", "座椅缝隙收纳盒")
    assert resolved["config"]["purchase_cost_cny"] == 12.5


def test_gate_blocks_invalid_content(admin):
    detail = admin.get(
        "/api/versioning/assets/support_policy/POL-SHIP-01").json()
    content = dict(detail["current"]["content"])
    content["category"] = "不存在的分类"
    content["text"] = "改动文本以便建草稿"
    draft = admin.post(
        "/api/versioning/assets/support_policy/POL-SHIP-01/versions",
        json={"content": content, "note": "非法分类"}).json()["version"]
    assert draft["warnings"], "草稿应带校验警告"
    sub = admin.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert sub["blocked"] is True
    assert "门禁" in sub["message"] and "category" in sub["message"]
    detail = admin.get(
        "/api/versioning/assets/support_policy/POL-SHIP-01").json()
    v2 = next(v for v in detail["versions"] if v["version"] == 2)
    assert v2["status"] == "draft"
    assert v2["gate"]["blocked_reasons"]
    assert _audit_actions("versioning.gate_blocked")


def test_gate_blocks_regression_failure(admin, monkeypatch):
    from app.services import versioning
    monkeypatch.setattr(versioning, "gate_runner", lambda t, i, c: {
        "passed": False, "checks": [],
        "blocked_reasons": ["指标低于基线门槛：hit_rate 当前 0.5 vs 基线 1.0"]})
    detail = admin.get(
        "/api/versioning/assets/support_policy/POL-ADDR-01").json()
    content = dict(detail["current"]["content"])
    content["text"] = "订单未发货时可修改收货地址（回归拦截测试）"
    draft = admin.post(
        "/api/versioning/assets/support_policy/POL-ADDR-01/versions",
        json={"content": content}).json()["version"]
    sub = admin.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert sub["blocked"] is True
    assert "hit_rate" in sub["message"]
    assert admin.get("/api/versioning/approvals").json()["total"] == 0


def test_published_version_locked_and_reject_flow(admin):
    detail = admin.get(
        "/api/versioning/assets/support_policy/POL-COMP-01").json()
    published_id = detail["current"]["id"]
    r = admin.put(f"/api/versioning/versions/{published_id}",
                  json={"note": "试图改已发布版"})
    assert r.status_code == 409
    assert "锁定" in r.json()["error"]["message"]
    # 驳回流：提交→驳回→版本 rejected，源内容不变
    content = dict(detail["current"]["content"])
    content["text"] = "投诉 24 小时内专人回访处理（待驳回版）"
    draft = admin.post(
        "/api/versioning/assets/support_policy/POL-COMP-01/versions",
        json={"content": content}).json()["version"]
    sub = admin.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    dec = admin.post(
        f"/api/versioning/approvals/{sub['approval_id']}/decide",
        json={"decision": "reject", "note": "口径待确认"}).json()
    assert dec["version"]["status"] == "rejected"
    from app.services import support_policy
    assert "待驳回版" not in support_policy.get_policy("POL-COMP-01")["text"]
    # 重复决定被拒
    again = admin.post(
        f"/api/versioning/approvals/{sub['approval_id']}/decide",
        json={"decision": "approve"})
    assert again.status_code == 409


def test_drift_detection(admin):
    from app.services import support_policy
    # 先同步建立基线版本，再绕过版本中心直改源存储
    admin.get("/api/versioning/assets", params={"type": "support_policy"})
    support_policy.update_policy(
        "POL-PRESALE-01", "tester", text="规格、库存与活动以详情页为准（源直改）")
    items = admin.get("/api/versioning/assets",
                      params={"type": "support_policy"}).json()["items"]
    target = next(i for i in items if i["asset_id"] == "POL-PRESALE-01")
    assert target["drift"] is True
    others = [i for i in items if i["asset_id"] != "POL-PRESALE-01"]
    assert all(i["drift"] is False for i in others)


def test_run_versions_pinned(admin):
    # 版本钉住已迁移至 supervisor 执行入口（旧 run_team 下线）：
    # 经 POST /api/agent/tasks 创建运行，执行启动时钉住版本。
    import time as _time

    from app import agent_run_store as _store
    from app.agent_dto import CreateTaskRequest
    _task_id, run_id = _store.create_task_run(
        "versioning-tester",
        CreateTaskRequest(instruction="汽车座椅缝隙收纳盒选品分析"))
    from app import agent_supervisor as _sup
    _sup.execute_run(run_id)
    payload = {"run_id": run_id}
    versions = {}
    for e in db.list_trace(run_id):
        if e["event_type"] == "versions_pinned":
            versions = e["payload"].get("versions") or {}
    assert versions.get("prompt"), "运行应钉住 Prompt 版本"
    assert versions.get("skill"), "运行应钉住 Skill 版本"
    assert versions.get("model_routing"), "运行应钉住模型路由版本"
    assert versions.get("support_policy"), "运行应钉住客服政策版本"
    data = admin.get(
        f"/api/versioning/runs/{payload['run_id']}/versions").json()
    assert data["found"] is True
    assert data["versions"]["skill"] == versions["skill"]
    # trace 亦有 versions_pinned 事件
    events = db.list_trace(payload["run_id"])
    assert any(e["event_type"] == "versions_pinned" for e in events)


def test_expert_suite_reserved_type(admin):
    r = admin.post("/api/versioning/assets/expert_suite/suite-demo/versions",
                   json={"content": {"name": "演示专家套件",
                                     "members": ["Selection"]},
                         "note": "预留类型登记"})
    assert r.status_code == 200, r.text
    draft = r.json()["version"]
    sub = admin.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert sub["blocked"] is False, sub
    dec = admin.post(
        f"/api/versioning/approvals/{sub['approval_id']}/decide",
        json={"decision": "approve"}).json()
    assert dec["version"]["status"] == "published"
    assert dec["apply"]["mode"] == "reserved"


def test_connector_config_toggle_chain(admin):
    items = admin.get("/api/versioning/assets",
                      params={"type": "connector_config"}).json()["items"]
    assert items, "连接器资产应覆盖内置 MCP 连接器"
    target = next(i for i in items if i["asset_id"] == "builtin-tools")
    detail = admin.get(
        "/api/versioning/assets/connector_config/builtin-tools").json()
    content = dict(detail["current"]["content"])
    assert content["enabled"] is True
    content["enabled"] = False
    _publish_chain(admin, "connector_config", "builtin-tools", content)
    from app import platform_admin_router as par
    server = next(s for s in par._mcp_servers() if s["id"] == "builtin-tools")
    assert server["enabled"] is False
    admin.post("/api/versioning/assets/connector_config/builtin-tools/rollback",
               json={"target_version": 1})
    server = next(s for s in par._mcp_servers() if s["id"] == "builtin-tools")
    assert server["enabled"] is True
    # 内置连接器不可变字段变更被门禁拦截
    detail = admin.get(
        "/api/versioning/assets/connector_config/builtin-tools").json()
    bad = dict(detail["current"]["content"])
    bad["name"] = "改名尝试"
    draft = admin.post(
        "/api/versioning/assets/connector_config/builtin-tools/versions",
        json={"content": bad}).json()["version"]
    sub = admin.post(f"/api/versioning/versions/{draft['id']}/submit").json()
    assert sub["blocked"] is True
    assert "代码注册定义" in sub["message"]


def test_operator_forbidden(operator):
    r = operator.get("/api/versioning/assets")
    assert r.status_code == 403
    r = operator.post("/api/versioning/sync")
    assert r.status_code == 403
