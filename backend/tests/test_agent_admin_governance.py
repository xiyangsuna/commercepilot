"""管理端 v19 运行治理契约测试（管理端同步更新线）。

覆盖：线程级审计（分页/轮次/steer/取消原因/终态分布）、会话授权
治理（全量列表/撤销落审计/used 事件查询）、两级模型配置（生效版本/
运行引用/只影响新运行/测试连接诚实）、Crawl4AI 治理（校验/落库/
env 生效）、浏览器工具治理（停用真实停用/dry-run 默认/分级）、
MCP 暴露（写工具须确认审批门/diff 审计）、真实链路门禁指标
（证据文件 + 实时聚合，缺失诚实空态）、operator 403。

替身说明：运行/线程/授权经既有 store 真实落库（create_task_run /
create_grant / add_steer / apply_pending_steers），不 mock 聚合逻辑；
两级模型快照段以直写 config_snapshot_json 模拟执行期契约写入
（与 test_agent_admin 同口径）。
"""
import json
import os

import pytest

from app import agent_admin, agent_events, agent_run_store as store, db
from app.agent_dto import BudgetSpec, CreateTaskRequest, TaskContext


def _create(owner="alice", domain="orders", snapshot=None):
    req = CreateTaskRequest(
        instruction="检查最近7天发货异常，生成处置方案",
        context=TaskContext(domain=domain), budget=BudgetSpec())
    task_id, run_id = store.create_task_run(owner, req)
    if snapshot:
        run = store.get_run(run_id)
        snap = dict(run.get("config_snapshot") or {})
        snap.update(snapshot)
        c = db.conn()
        try:
            c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                      (json.dumps(snap, ensure_ascii=False), run_id))
            c.commit()
        finally:
            c.close()
    return task_id, run_id


def _audit_rows(action_like):
    return agent_admin._rows(
        "SELECT * FROM audit_log WHERE action LIKE ? ORDER BY id ASC",
        (action_like,))


# ------------------------------------------------------------ 线程审计

def test_thread_governance_list_and_detail(client):
    task_id, run_id = _create()
    # steer：运行中转向 → 应用（产生 latency_ms）
    steer, deduped = store.add_steer(run_id, "先查华东仓", idem_key="s1")
    assert not deduped
    applied = store.apply_pending_steers(run_id, "step_boundary",
                                         step_id="step_orders")
    assert len(applied) == 1
    # 取消一个运行（带原因）
    _task2, run2 = _create(owner="bob")
    store.transition(run2, "planning")
    store.transition(run2, "running")
    store.transition(run2, "cancelling")
    store.transition(run2, "cancelled", stop_reason="用户取消：改查库存")

    resp = client.get("/api/admin/agent-governance/threads" )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is True and data["total"] >= 2
    assert data["terminal_distribution"].get("cancelled", 0) >= 1
    item = next(t for t in data["items"] if t["thread_id"] == task_id)
    assert item["steer_count"] == 1
    assert item["turn_count"] >= 1

    # 分页：page_size=1 只回 1 条
    resp = client.get("/api/admin/agent-governance/threads?page_size=1" )
    assert len(resp.json()["items"]) == 1

    detail = client.get(f"/api/admin/agent-governance/threads/{task_id}",
                         ).json()
    assert detail["thread"]["thread_id"] == task_id
    assert any(t["run_id"] == run_id for t in detail["turns"])
    assert len(detail["steers"]) == 1
    assert detail["steers"][0]["status"] == "applied"
    assert detail["steers"][0]["latency_ms"] is not None

    detail2 = client.get(f"/api/admin/agent-governance/threads/{_task2}",
                          ).json()
    assert detail2["terminal_distribution"]["cancelled"] == 1
    assert detail2["cancels"][0]["cancel_reason"] == "用户取消：改查库存"

    missing = client.get("/api/admin/agent-governance/threads/nope",
                          )
    assert missing.status_code == 404


# ------------------------------------------------------------ 会话授权

def test_grants_governance_revoke_and_usage(client):
    task_id, run_id = _create()
    grant, _ = store.create_grant(task_id, "browser_click", "alice")
    agent_events.emit(run_id, "session_grant.used", {
        "grant_id": grant["grant_id"], "tool_name": "browser_click",
        "thread_id": task_id, "step_id": "step_orders"})

    resp = client.get("/api/admin/agent-governance/grants" )
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    mine = next(g for g in items if g["grant_id"] == grant["grant_id"])
    assert mine["status"] == "active" and mine["owner_id"] == "alice"
    assert mine["tool_name"] == "browser_click"

    usage = client.get("/api/admin/agent-governance/grants/usage",
                        ).json()
    assert usage["counts"].get("session_grant.used", 0) >= 1
    assert any(e["grant_id"] == grant["grant_id"] for e in usage["items"])

    # 撤销：走既有撤销路径 + 审计 + revoked 事件
    resp = client.delete(
        f"/api/admin/agent-governance/grants/{task_id}/browser_click",
         )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "revoked"
    assert _audit_rows("agent_governance.grant_revoke")
    usage = client.get("/api/admin/agent-governance/grants/usage",
                        ).json()
    assert usage["counts"].get("session_grant.revoked", 0) >= 1

    # 重复撤销 → 404
    resp = client.delete(
        f"/api/admin/agent-governance/grants/{task_id}/browser_click",
         )
    assert resp.status_code == 404


# ------------------------------------------------------------ 两级模型

def test_two_tier_config_and_run_refs(client, monkeypatch):
    monkeypatch.delenv("PLANNER_MODEL", raising=False)
    monkeypatch.delenv("DECIDER_MODEL", raising=False)
    task_id, run_id = _create(snapshot={
        "planner_model": "qwen-max", "decider_model": "qwen-turbo",
        "provider": "dashscope", "model": "qwen-max"})
    _create()  # 未记录快照的运行

    data = client.get("/api/admin/agent-governance/two-tier-model" ).json()
    assert data["applies_to"] == "new_runs_only"
    usage = {(g["planner_model"], g["decider_model"]): g
             for g in data["run_usage"]}
    assert usage[("qwen-max", "qwen-turbo")]["run_count"] == 1
    assert ("未记录模型快照", "未记录") in usage

    resp = client.put("/api/admin/agent-governance/two-tier-model",
                      json={"planner_model": "deepseek-chat",
                            "decider_model": "qwen-turbo"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["version"] == 1 and body["applies_to"] == "new_runs_only"
    assert body["effective"]["two_tier"] is True
    assert os.environ.get("PLANNER_MODEL") == "deepseek-chat"
    assert _audit_rows("agent_governance.two_tier_model")

    # 在途运行快照不随配置变更改变
    detail = client.get(f"/api/admin/agent-runs/{run_id}/effective-config",
                         ).json()
    assert detail["effective"]["model"] == "qwen-max"

    # 校验：含空格的模型名 422
    resp = client.put("/api/admin/agent-governance/two-tier-model",
                      json={"planner_model": "bad name", "decider_model": ""})
    assert resp.status_code == 422

    # 测试连接：无提供商时诚实 not_configured（不假成功）
    resp = client.post("/api/admin/agent-governance/two-tier-model/test",
                        json={"role": "planner"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is False
    assert resp.json()["status"] == "not_configured"


# ------------------------------------------------------------ Crawl4AI

def test_crawl4ai_governance(client, monkeypatch):
    monkeypatch.delenv("CRAWL4AI_ALLOWLIST_DOMAINS", raising=False)
    data = client.get("/api/admin/agent-governance/crawl4ai" ).json()
    assert data["truth_tier"]["tier"] == "web_extracted"
    assert data["truth_tier"]["label"] == "网页抽取·待核验"
    assert data["registry"] is not None
    assert data["registry"]["id"] == "crawl4ai-web"

    # 模板域名不在白名单 → 422
    resp = client.put("/api/admin/agent-governance/crawl4ai",
                      json={"enabled": True, "allowlist": ["example.com"],
                            "search_templates":
                                ["https://other.com/s?q={keyword}"],
                            "min_interval_s": 3})
    assert resp.status_code == 422

    # 非法域名 → 422
    resp = client.put("/api/admin/agent-governance/crawl4ai",
                      json={"enabled": True, "allowlist": ["not a domain"],
                            "search_templates": [], "min_interval_s": 2})
    assert resp.status_code == 422

    resp = client.put("/api/admin/agent-governance/crawl4ai",
                      json={"enabled": True,
                            "allowlist": ["Example.com", "shop.example.org"],
                            "search_templates":
                                ["https://example.com/search?q={keyword}"],
                            "min_interval_s": 3.5})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["value"]["allowlist"] == ["example.com", "shop.example.org"]
    assert body["status"]["allowlist"] == ["example.com", "shop.example.org"]
    assert body["status"]["min_interval_s"] == 3.5
    assert os.environ.get("CRAWL4AI_ENABLED") == "1"
    assert _audit_rows("agent_governance.crawl4ai")

    # 停用：env 同步为 0
    resp = client.put("/api/admin/agent-governance/crawl4ai",
                      json={"enabled": False, "allowlist": ["example.com"],
                            "search_templates": [], "min_interval_s": 2})
    assert resp.status_code == 200
    assert resp.json()["status"]["enabled"] is False


# ------------------------------------------------------------ 浏览器工具

def test_browser_governance(client, monkeypatch):
    monkeypatch.delenv("BROWSER_ALLOWLIST_DOMAINS", raising=False)
    data = client.get("/api/admin/agent-governance/browser-tools" ).json()
    names = {t["name"]: t for t in data["tools"]}
    assert "browser.click" in names
    assert names["browser.click"]["side_effect"] == "commit"
    assert names["browser.snapshot"]["side_effect"] == "read"

    resp = client.put("/api/admin/agent-governance/browser-tools",
                      json={"enabled": True,
                            "allowlist": ["seller.example.com"],
                            "dry_run_default": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["dry_run_default"] is True
    assert os.environ.get("BROWSER_ALLOWLIST_DOMAINS") == "seller.example.com"
    assert os.environ.get("CP_DRY_RUN") == "1"
    assert _audit_rows("agent_governance.browser_tools")

    # 停用：生效白名单清空（工具真实停用），配置白名单保留
    resp = client.put("/api/admin/agent-governance/browser-tools",
                      json={"enabled": False,
                            "allowlist": ["seller.example.com"],
                            "dry_run_default": False})
    assert resp.status_code == 200
    assert resp.json()["status"]["allowlist"] == []
    data = client.get("/api/admin/agent-governance/browser-tools" ).json()
    assert data["config"]["value"]["allowlist"] == ["seller.example.com"]
    assert data["effective_allowlist"] == []


# ------------------------------------------------------------ MCP 暴露

def test_mcp_exposure_governance(client):
    data = client.get("/api/admin/agent-governance/mcp-exposure" ).json()
    assert data["config"]["value"]["enabled"] is False
    read_tools = [t["name"] for t in data["catalog"].get("read", [])]
    commit_tools = [t["name"] for t in data["catalog"].get("commit", [])]
    assert read_tools and commit_tools
    assert "审批门" in data["approval_gate_note"]

    # 未知工具 → 422
    resp = client.put("/api/admin/agent-governance/mcp-exposure",
                      json={"enabled": True, "exposed_tools": ["nope_tool"]})
    assert resp.status_code == 422

    # 写工具未确认审批门 → 422
    resp = client.put("/api/admin/agent-governance/mcp-exposure",
                      json={"enabled": True,
                            "exposed_tools": [commit_tools[0]]})
    assert resp.status_code == 422
    assert "审批门" in resp.json()["error"]["message"]

    # 确认后保存 + diff 入审计
    resp = client.put("/api/admin/agent-governance/mcp-exposure",
                      json={"enabled": True,
                            "exposed_tools": [read_tools[0], commit_tools[0]],
                            "acknowledge_approval_gate": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["diff"]["added"]) == {read_tools[0], commit_tools[0]}
    assert body["exposed_commit_tools"] == [commit_tools[0]]
    rows = _audit_rows("agent_governance.mcp_exposure")
    assert rows and "diff" in rows[-1]["detail_json"]


# ------------------------------------------------------------ 门禁指标

def test_chain_metrics_in_gate_metrics(client):
    task_id, run_id = _create()
    store.add_steer(run_id, "改查库存", idem_key="s-chain")
    store.apply_pending_steers(run_id, "step_boundary", step_id="s1")

    data = client.get("/api/admin/eval/agent-gate-metrics" ).json()
    chain = data["chain_metrics"]
    by_key = {i["key"]: i for i in chain["items"]}
    assert set(by_key) == {"evidence_citation_coverage",
                           "no_evidence_block_rate",
                           "steer_effect_latency",
                           "dry_run_zero_side_effect"}
    # 证据文件口径（repo 内 real-chain-metrics.json 真实存在）
    assert by_key["evidence_citation_coverage"]["available"] is True
    assert by_key["evidence_citation_coverage"]["measured"] == 1.0
    assert by_key["no_evidence_block_rate"]["available"] is True
    # steer 延迟走实时聚合（本测试真实应用了 1 条 steer）
    steer = by_key["steer_effect_latency"]
    assert steer["available"] is True
    assert steer["measured"]["n"] >= 1
    assert "实时聚合" in steer["source"]
    # 无 dry-run 样本时诚实空态（不造假）
    dry = by_key["dry_run_zero_side_effect"]
    if not dry["available"]:
        assert "暂无" in dry["note"]


def test_smoothness_metrics_in_gate_metrics(client):
    """丝滑度治理指标：看门狗/自动填充/证据修复真实聚合（体验重做轮）。"""
    _task_id, run_id = _create()
    agent_events.emit(run_id, "watchdog.triggered",
                      {"diagnosis": "stall", "action": "redispatch", "stall_s": 61})
    agent_events.emit(run_id, "watchdog.recovered",
                      {"diagnosis": "stall", "action": "redispatch"})
    agent_events.emit(run_id, "input.auto_filled",
                      {"field": "shop_scope", "value": "全店",
                       "reason": "推荐值", "touchpoint": {"required": False}})
    agent_events.emit(run_id, "evidence.gap_diagnosed",
                      {"gaps": [], "missing_items": [], "repair_plan": [],
                       "max_repair_rounds": 3, "touchpoint": {"required": False}})
    agent_events.emit(run_id, "evidence.repaired",
                      {"gap_kind": "candidate_no_data",
                       "action": "expand_query", "attempt": 1})

    data = client.get("/api/admin/eval/agent-gate-metrics").json()
    sm = data["smoothness"]
    assert sm["available"] is True
    assert sm["watchdog_triggered"] >= 1
    assert sm["watchdog_recovered"] >= 1
    assert sm["auto_filled"] >= 1
    assert sm["evidence_gap_diagnosed"] >= 1
    assert sm["evidence_repaired"] >= 1
    assert sm["evidence_repair_success_rate"] is not None
    assert 0 <= sm["evidence_repair_success_rate"] <= 1
    assert "看门狗" in sm["basis"]


def test_chain_metrics_dry_run_live(client):
    task_id, run_id = _create(snapshot={"constraints": {"dry_run": True}})
    chain = agent_admin.chain_metrics()
    by_key = {i["key"]: i for i in chain["items"]}
    dry = by_key["dry_run_zero_side_effect"]
    assert dry["available"] is True
    assert dry["measured"] == 0 and dry["passed"] is True


# ------------------------------------------------------------ 权限

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/admin/agent-governance/threads"),
    ("GET", "/api/admin/agent-governance/grants"),
    ("GET", "/api/admin/agent-governance/two-tier-model"),
    ("PUT", "/api/admin/agent-governance/two-tier-model"),
    ("GET", "/api/admin/agent-governance/crawl4ai"),
    ("PUT", "/api/admin/agent-governance/crawl4ai"),
    ("GET", "/api/admin/agent-governance/browser-tools"),
    ("PUT", "/api/admin/agent-governance/browser-tools"),
    ("GET", "/api/admin/agent-governance/mcp-exposure"),
    ("PUT", "/api/admin/agent-governance/mcp-exposure"),
    ("DELETE", "/api/admin/agent-governance/grants/t1/browser_click"),
])
def test_governance_operator_forbidden(operator_client, method, path):
    resp = operator_client.request(method, path,
                          json={} if method in ("PUT", "POST") else None)
    assert resp.status_code == 403, (method, path, resp.text)
