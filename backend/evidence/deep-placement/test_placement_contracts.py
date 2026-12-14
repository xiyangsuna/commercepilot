"""deep-placement 放置契约冒烟：运营端可审批提案；知识治理与成本配置 admin-only。

验证前端放置调整依赖的后端权限口径（auth.py ADMIN_ONLY）：
- operator 可 POST /api/automation/proposals/{id}/decide（decision=approved/rejected）
- operator 对 POST /api/knowledge/import、POST /api/review/deep/conclusions/approve、
  GET /api/merchant/costs 得 403
- admin 可完成结论沉淀批准
"""
from app import db


def _seed_proposal():
    db.save_proposal(
        pid="placement-test-1",
        title="放置契约测试提案",
        pattern="test",
        detail={"rationale": "契约冒烟"},
        auto_eval={"result": "pass"},
        status="pending",
        created_at="2026-12-13T00:00:00+00:00",
    )


def test_operator_can_decide_proposal(operator_client):
    _seed_proposal()
    # 前端旧映射 approve 与契约不一致，应被拒绝（422）
    r = operator_client.post(
        "/api/automation/proposals/placement-test-1/decide",
        json={"decision": "approve"},
    )
    assert r.status_code == 422
    # 正确契约 approved：operator 放行
    r = operator_client.post(
        "/api/automation/proposals/placement-test-1/decide",
        json={"decision": "approved"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"


def test_operator_blocked_from_knowledge_governance(operator_client):
    r = operator_client.post(
        "/api/knowledge/import",
        json={"text": "测试经验文本", "scene": "选品", "market": "both"},
    )
    assert r.status_code == 403
    r = operator_client.post(
        "/api/review/deep/conclusions/approve",
        json={"title": "t", "body": "b", "approved": True},
    )
    assert r.status_code == 403
    r = operator_client.get("/api/merchant/costs")
    assert r.status_code == 403
    # 只读检索对 operator 放行
    r = operator_client.get("/api/knowledge/playbooks")
    assert r.status_code == 200
    r = operator_client.get("/api/review/deep/conclusions/draft")
    assert r.status_code == 200
    r = operator_client.get("/api/team/runs")
    assert r.status_code == 200


def test_admin_can_approve_conclusion(client):
    r = client.post(
        "/api/review/deep/conclusions/approve",
        json={
            "title": "放置契约测试结论",
            "body": "管理员批准后应写入 playbook。",
            "approved": True,
            "approved_by": "管理员",
            "category": "测试",
            "evidence": {},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "written"
    assert body["playbook_id"]
    r = client.get("/api/review/deep/conclusions")
    assert r.status_code == 200
    assert any(item["title"] == "放置契约测试结论" for item in r.json()["items"])
