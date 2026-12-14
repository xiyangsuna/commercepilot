"""deep2-taskcenter：新任务路由/全链路/待批准 + 专家套件（独立 app，不依赖 main.py 合并）。"""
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
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "LLM_API_KEY",
              "MUSE_BRIDGE", "DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL"):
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


def test_route_rules(client):
    r = client.post("/api/taskcenter/route-preview",
                    json={"instruction": "帮我看看宠物喂食器选品入场晚不晚"})
    assert r.status_code == 200
    route = r.json()
    assert route["suite_id"] == "selection"
    assert route["route_source"] == "rule_keyword"
    assert route["llm_used"] is False  # 无 LLM key 时明示仅规则分类

    r = client.post("/api/taskcenter/route-preview",
                    json={"instruction": "买家要退货退款，帮我处理"})
    assert r.json()["suite_id"] == "support"

    r = client.post("/api/taskcenter/route-preview",
                    json={"instruction": "帮我处理一下这个文件", "attachment_names": ["sales.csv"]})
    route = r.json()
    assert route["suite_id"] == "office"
    assert route["route_source"] == "rule_attachment"

    r = client.post("/api/taskcenter/route-preview",
                    json={"instruction": "随便看看", "template_id": "hotspot_brief"})
    route = r.json()
    assert route["suite_id"] == "content"
    assert route["route_source"] == "template"


def test_new_task_full_chain_office_with_attachment(client):
    resp = client.post("/api/taskcenter/tasks", json={
        "instruction": "生成本周经营周报草稿",
        "template_id": "weekly_report",
        "wait": True,
        "attachments": [{"filename": "sales.csv",
                         "content_text": "商品,销量,金额\n喂食器,10,1990\n饮水机,5,995\n"}],
    })
    assert resp.status_code == 200, resp.text
    task = resp.json()
    assert task["status"] == "completed"
    assert task["approval_status"] == "pending"
    assert task["route"]["suite_id"] == "office"
    result = task["result"]
    assert result["verdict"] == "draft_ready"
    assert result["loop_run_id"]
    assert result["evidence_count"] >= 3  # 附件+站内快照+草稿
    assert "2985" in result["draft_excerpt"]  # 附件金额合计真实汇总

    detail = client.get(f"/api/taskcenter/tasks/{task['id']}").json()
    att = detail["attachment_details"][0]
    assert att["summary"]["rows"] == 2
    assert att["summary"]["numeric_sums"]["金额"] == 2985.0
    assert att["sha256"]

    decided = client.post(f"/api/taskcenter/tasks/{task['id']}/decide",
                          json={"decision": "approve"})
    assert decided.json()["approval_status"] == "approved"


def test_new_task_support_loop_creates_ticket(client):
    resp = client.post("/api/taskcenter/tasks", json={
        "instruction": "买家说包裹三天没更新了，想查物流并退货",
        "template_id": "support_batch",
        "wait": True,
    })
    assert resp.status_code == 200, resp.text
    task = resp.json()
    assert task["route"]["suite_id"] == "support"
    assert task["status"] == "completed"
    assert task["result"]["ticket_id"]  # 客服循环真实建工单
    assert task["approval_status"] == "pending"  # 草稿待人工审批，永不自动发送


def test_new_task_selection_analysis_loop(client):
    resp = client.post("/api/taskcenter/tasks", json={
        "instruction": "宠物智能喂食器现在入场晚不晚，利润空间如何",
        "template_id": "selection_investigation",
        "wait": True,
    })
    assert resp.status_code == 200, resp.text
    task = resp.json()
    assert task["route"]["suite_id"] == "selection"
    assert task["route"]["loop_kind"] == "analysis"
    assert task["status"] == "completed"
    assert task["result"]["loop_run_id"]
    assert task["result"]["steps"] >= 1
    assert task["approval_status"] == "pending"


def test_suites_preset_toggle_and_custom(client):
    suites = client.get("/api/taskcenter/suites").json()["items"]
    assert {s["id"] for s in suites} >= {"selection", "content", "support", "data", "office"}
    selection = next(s for s in suites if s["id"] == "selection")
    assert "Selector" in selection["agents"]
    assert "selection-scoring" in selection["skills"]

    # 停用后显式指定被拒绝
    client.post("/api/taskcenter/suites/data/toggle", json={"enabled": False})
    r = client.post("/api/taskcenter/tasks", json={
        "instruction": "做一次经营数据分析复盘", "suite_id": "data", "wait": True})
    assert r.status_code == 422
    assert "已停用" in r.json()["error"]["message"]

    # 自动路由到停用套件时回退办公套件并明示
    r = client.post("/api/taskcenter/route-preview",
                    json={"instruction": "做一次经营数据分析复盘"})
    route = r.json()
    assert route["suite_id"] == "office"
    assert "已停用" in route["fallback_note"]
    client.post("/api/taskcenter/suites/data/toggle", json={"enabled": True})

    # 自定义套件：增删 Agent 与技能后可承接任务
    created = client.post("/api/taskcenter/suites", json={
        "label": "周报专用套件", "description": "测试自定义", "loop_kind": "custom",
        "agents": ["Reporter", "Knowledge"], "skills": ["hotspot-interpretation"],
        "tools": ["search_hotspots"], "model_route": {"mode": "rule"}})
    assert created.status_code == 200, created.text
    custom = created.json()
    assert custom["is_preset"] is False
    updated = client.patch(f"/api/taskcenter/suites/{custom['id']}",
                           json={"agents": ["Reporter", "Supervisor"], "skills": []})
    assert updated.json()["agents"] == ["Reporter", "Supervisor"]
    assert updated.json()["skills"] == []

    resp = client.post("/api/taskcenter/tasks", json={
        "instruction": "用自定义套件整理一份资料草稿", "suite_id": custom["id"], "wait": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"

    # 预置套件不可删除
    r = client.delete("/api/taskcenter/suites/selection")
    assert r.status_code == 422


def test_task_validation_errors_are_friendly(client):
    r = client.post("/api/taskcenter/tasks", json={"instruction": "嗯", "wait": True})
    assert r.status_code == 422
    assert "至少 4 个字" in r.json()["error"]["message"]
    r = client.post("/api/taskcenter/tasks", json={
        "instruction": "处理这个附件文件", "wait": True,
        "attachments": [{"filename": "evil.exe", "content_text": "x"}]})
    assert r.status_code == 422
    assert "不支持" in r.json()["error"]["message"]
