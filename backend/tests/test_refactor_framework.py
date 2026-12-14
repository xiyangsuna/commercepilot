"""refactor-framework：待批准集合聚合/批量决定/进行中任务。"""


def test_approvals_groups_shape(client):
    r = client.get("/api/team/approvals")
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) >= {"groups", "total", "expired_total", "expire_days"}
    classes = {g["class"] for g in data["groups"]}
    assert classes == {"price_watch", "support_drafts", "proposals", "campaigns"}
    assert data["total"] == sum(g["count"] for g in data["groups"])


def test_approvals_batch_decide_proposal(client):
    # 种子工单草稿进入客服草稿类（seed_tickets 有草稿工单时）或提案类为空时跳过决定断言
    r = client.get("/api/team/approvals")
    groups = {g["class"]: g for g in r.json()["groups"]}
    drafts = groups["support_drafts"]["items"]
    if drafts:
        item_id = drafts[0]["id"]
        resp = client.post("/api/team/approvals/batch-decide",
                           json={"class_": "support_drafts", "ids": [item_id], "decision": "reject"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["decided"] == 1
        after = client.get("/api/team/approvals").json()
        after_ids = {i["id"] for g in after["groups"] for i in g["items"]}
        assert item_id not in after_ids


def test_approvals_batch_decide_guards(client):
    r = client.post("/api/team/approvals/batch-decide",
                    json={"class_": "nope", "ids": ["x"], "decision": "approve"})
    assert r.status_code == 422
    r = client.post("/api/team/approvals/batch-decide",
                    json={"class_": "proposals", "ids": ["missing-id"], "decision": "approve"})
    assert r.status_code == 200
    assert r.json()["decided"] == 1 or r.json()["failed"] == 1  # 不存在 id 不阻断整批


def test_running_tasks_shape(client):
    r = client.get("/api/team/running")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["count"] == len(data["tasks"])
