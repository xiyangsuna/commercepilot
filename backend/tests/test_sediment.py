"""交付沉淀回流测试（v0.3 第二批）：完成态 pipeline → case + playbook 候选可检索。"""
from app import cases, db
from app.delivery_sediment import sediment_pipeline
from app.services import knowledge

PID = "pipe-test-sediment"


def _save_completed_pipeline(status="completed"):
    payload = {
        "id": PID, "category": "宠物喂食器", "market": "domestic", "budget_cny": 10000,
        "status": status, "stage": "completed", "current_gate": None,
        "thread_id": "thread-test", "engine_mode": "rule",
        "artifacts": {
            "selection": {"kind": "selection_report", "status": "completed",
                          "payload": {"candidate": {"name": "宠物喂食器 Pro",
                                                    "total_score": 78.5, "verdict": "go"},
                                      "real_product_count": 5}},
            "listing": {"kind": "listing_strategy", "status": "finalized",
                        "payload": {"title_cn": "宠物喂食器 定时定量 家用优选款",
                                    "selling_points": [{"text": "主打「定时定量」：实拍参数佐证",
                                                        "evidence_ids": ["ev-prod-1"]}],
                                    "pricing_script": ["锚点价 ¥199，以规格档位做价格梯度"]}},
            "launch": {"kind": "launch_plan", "status": "finalized",
                       "payload": {"platform_recommendation": {
                                       "recommended": {"platform": "抖音小店",
                                                       "reasons": ["预算匹配", "类目准入低"]}},
                                   "sku_plan": [{"sku": "标准版", "price_cny": 199, "role": "主推"}],
                                   "checklist": [{"item": "缴纳类目保证金", "owner": "商家本人"}],
                                   "calendar_30d": [{"week": 1, "theme": "冷启动", "tasks": ["上架"]}]}},
        },
        "approvals": [], "reruns": {},
        "created_at": "2026-12-13T10:00:00+00:00", "updated_at": "2026-12-13T11:00:00+00:00",
    }
    db.save_pipeline(PID, "宠物喂食器", "domestic", 10000, status, None,
                     "thread-test", payload, payload["created_at"], payload["updated_at"])
    return payload


def test_sediment_completed_pipeline(client):
    _save_completed_pipeline()
    r = sediment_pipeline(PID)
    assert r["ok"] is True and r["kind"] == "pipeline"
    assert r["case_id"] == f"case-pipe-{PID}"
    assert len(r["playbook_ids"]) == 2  # 开店 + Listing 两条候选
    # case 已入库且可被先例检索命中
    saved = [c for c in db.list_cases() if c["id"] == r["case_id"]]
    assert saved and "宠物喂食器" in saved[0]["conclusion"]
    prec = cases.find_similar_cases("宠物喂食器开店怎么做", "宠物喂食器")
    assert any(p["id"] == r["case_id"] for p in prec)
    # playbook 候选：imported / weak / pipeline 来源 / 待复核标注
    pbs = [p for p in db.list_playbooks(limit=500) if p["id"] in r["playbook_ids"]]
    assert len(pbs) == 2
    for p in pbs:
        assert p["origin"] == "imported" and p["evidence"] == "weak"
        assert p["source_type"] == f"pipeline:{PID}"
        assert "交付沉淀·待复核" in p["title"] and p["steps"]
    assert {p["scene"] for p in pbs} == {"开店", "运营"}
    # 可检索到
    assert r["searchable"] is True
    found = knowledge.search(q="宠物喂食器", limit=20)
    assert any("交付沉淀" in p["title"] for p in found)


def test_sediment_idempotent(client):
    _save_completed_pipeline()
    r1 = sediment_pipeline(PID)
    count1 = db.playbook_count()
    r2 = sediment_pipeline(PID)
    assert r2["ok"] and r2["playbook_ids"] == r1["playbook_ids"]
    assert db.playbook_count() == count1  # 重复沉淀不产生重复条目
    assert len([c for c in db.list_cases() if c["id"] == r1["case_id"]]) == 1


def test_sediment_rejects_unfinished_and_missing(client):
    _save_completed_pipeline(status="awaiting_approval")
    r = sediment_pipeline(PID)
    assert r["ok"] is False and r["error"] == "not_completed"
    assert not [c for c in db.list_cases() if c["id"] == f"case-pipe-{PID}"]
    r2 = sediment_pipeline("pipe-does-not-exist")
    assert r2["ok"] is False and r2["error"] == "not_found"
