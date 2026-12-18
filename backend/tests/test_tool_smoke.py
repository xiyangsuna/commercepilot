"""工具活体冒烟契约测试（C 线：工具健康体系）。

CI 契约：本文件随 backend/tests 全量运行——
1. 覆盖守卫：每个注册工具必须有冒烟用例（新工具无用例即红）；
2. 活体冒烟：每工具经统一网关真实调用一次并断言结果结构；
   needs_config 工具断言「诚实返回未配置而非崩溃」；
   commit 写工具断言审批门拦截（gate）或批准后真实执行（隔离库）；
   网络工具断言结构或诚实降级（CI 无外网时不误红）；
3. 结构化错误回喂：失败结果带 error_kind/retryable/suggested_action/
   fallback_tools，循环引擎回填模型时包含 error_detail；
4. 健康聚合：冒烟结果落库后管理端聚合口径正确（成功率带分母）。
"""
import pytest

from app import tool_health
from app.tools_robust import classify_error, classify_value_status, execute_tool


_REPORT_CACHE = {}


def _full_report(client):
    """全量冒烟只跑一次（client 夹具提供隔离 DB 环境；写工具真实执行）。"""
    if "report" not in _REPORT_CACHE:
        _REPORT_CACHE["report"] = tool_health.run_smoke(
            allow_writes=True, persist=False, source="pytest")
    return _REPORT_CACHE["report"]


def test_every_registered_tool_has_smoke_case():
    missing = tool_health.missing_smoke_cases()
    assert missing == [], f"已注册但无冒烟用例的工具：{missing}"


def test_smoke_case_tools_all_registered():
    registered = {s.name for s in tool_health.all_registered_tools()}
    orphan = set(tool_health.SMOKE_CASES) - registered
    assert orphan == set(), f"冒烟用例指向未注册工具：{orphan}"


def test_tool_inventory_complete():
    inv = tool_health.tool_inventory()
    assert len(inv) == 50
    for t in inv:
        assert t["has_smoke_case"], t["name"]
        assert t["category"] in ("perception", "execution", "collaboration")
        assert t["side_effect"] in ("read", "draft", "commit")


def test_office_read_tools_not_misclassified_as_commit():
    """办公只读工具不得误标 commit（曾因 idempotent=True 误判，
    会导致派生幂等键跨运行去重返回旧快照）。"""
    specs = {s.name: s for s in tool_health.all_registered_tools()}
    for name in ("office_qa", "office_analyze_sheet", "office_data_snapshot"):
        assert specs[name].side_effect == "read", name


def test_full_smoke_no_failures(client):
    smoke_report = _full_report(client)
    failures = smoke_report["failures"]
    assert failures == [], (
        "冒烟失败工具："
        + "; ".join(f"{f['tool']}={f['error_kind']}:{f['error_summary'][:100]}"
                    for f in failures))
    assert smoke_report["total"] == 50
    # §2.1 口径：network_degraded/degraded 是环境降级而非坏工具，
    # 不计入 failures 也不得拖垮健康率断言——非健康项只允许这两类
    non_healthy = [r for r in smoke_report["results"]
                   if r["status"] not in ("pass", "needs_config",
                                          "gate_ok", "skipped_write")]
    assert all(r["status"] in ("network_degraded", "degraded")
               for r in non_healthy), non_healthy
    checked = [r for r in smoke_report["results"]
               if r["status"] != "skipped_write"]
    assert smoke_report["healthy_rate"] == round(
        (len(checked) - len(non_healthy)) / len(checked), 4)


def test_smoke_statuses_are_honest(client):
    smoke_report = _full_report(client)
    by_tool = {r["tool"]: r for r in smoke_report["results"]}
    # 无密钥环境（conftest 清场）下必须诚实 needs_config，不许假 pass
    for name in ("sorftime_call", "query_amap_poi", "query_express",
                 "browser.open_page", "freefall.health"):
        assert by_tool[name]["status"] == "needs_config", by_tool[name]
    # commit 写工具审批门
    for name in ("send_feishu_card", "browser.click", "freefall.act",
                 "orders.create_anomaly_ticket"):
        assert by_tool[name]["status"] == "gate_ok", by_tool[name]
    # 确定性工具必须真 pass
    for name in ("calc_profit", "selection.calc_profit", "triage_ticket",
                 "inventory.overview", "office_analyze_sheet",
                 "support.create_ticket", "listing.deliver_draft"):
        assert by_tool[name]["status"] == "pass", by_tool[name]


def test_structured_error_classification():
    cases = {
        "schema_invalid: 缺少必填参数 app": "schema_invalid",
        "permission_denied: Scout 无权调用": "permission_denied",
        "approval_required: 须人工批准": "approval_required",
        "budget_exceeded: 预算不足": "budget_exceeded",
        "timeout after 10.0s": "timeout",
        "NeedsConfig: BROWSER_ALLOWLIST_DOMAINS 未配置": "needs_config",
        "FreefallNeedsConfig: needs_config: 未就绪": "needs_config",
        "ConnectionError: connection refused": "network",
        "BrowserBlocked: 域名不在商家授权白名单内": "blocked",
        "KeyError: 'x'": "tool_exception",
    }
    for text, kind in cases.items():
        cls = classify_error(text, "selection.analyze")
        assert cls["error_kind"] == kind, (text, cls)
        assert cls["suggested_action"], text
    cls = classify_error("timeout after 30.0s", "selection.analyze")
    assert cls["retryable"] is True
    assert "analyze_selection" in cls["fallback_tools"] or cls["fallback_tools"]


def test_classify_value_status_nested_needs_key():
    v = {"error": {"code": "needs_key", "message": "未配置 SORFTIME_KEY"}}
    cls = classify_value_status(v)
    assert cls["error_kind"] == "needs_config"
    assert classify_value_status({"status": "connected", "ok": True}) == {}
    assert classify_value_status({"ok": False, "status": "needs_key"})[
        "error_kind"] == "needs_config"


def test_gateway_failure_carries_structured_error():
    r = execute_tool("calc_profit", agent="Supervisor",
                     price_cny="not-a-number", cost_cny=40)
    assert not r.ok
    assert r.error_kind == "schema_invalid"
    assert r.retryable is True
    assert r.suggested_action
    d = r.to_dict()
    assert d["error_detail"]["error_kind"] == "schema_invalid"

    r2 = execute_tool("send_feishu_card", agent="Supervisor",
                      approved=False, title="冒烟")
    assert not r2.ok and r2.error_kind == "approval_required"
    assert r2.retryable is False


def test_gateway_needs_config_value_is_structured():
    r = execute_tool("sorftime_call", agent="Supervisor",
                     tool_name="product_search", arguments="{}")
    assert r.ok  # 工具没崩，诚实返回未配置
    assert r.error_kind == "needs_config"
    assert r.fallback_tools  # 推理层可据此换路线


def test_loop_unknown_tool_feedback_does_not_crash():
    """未知工具回填：条目键齐全且带结构化建议（旧实现 KeyError 崩轮次）。"""
    from app.agents.loop_engine import LLMPlanner

    class _StubPlanner(LLMPlanner):
        def __init__(self):
            self.messages = []
            self._pending_tool_msgs = ["call-0"]

    planner = _StubPlanner()
    planner.observe_tool_results([{
        "tool": "no.such.tool", "status": "failed", "summary": "工具不存在",
        "new_evidence_ids": [], "evidence": [],
        "error_detail": {"error_kind": "unknown_tool", "error": "unknown_tool",
                         "retryable": False, "suggested_action": "重选工具",
                         "fallback_tools": ["selection.analyze"],
                         "failed_args": {}}}])
    assert planner.messages and planner.messages[0]["role"] == "tool"
    assert "unknown_tool" in planner.messages[0]["content"]


def test_smoke_persistence_and_health_summary(client):
    report = tool_health.run_smoke(tools=["calc_profit", "sorftime_call"],
                                   allow_writes=True, persist=True,
                                   source="pytest")
    assert report["persisted"] is True
    summary = tool_health.health_summary()
    assert summary["available"] is True
    by_name = {t["name"]: t for t in summary["tools"]}
    cp = by_name["calc_profit"]
    assert cp["health"] == "healthy" and cp["samples"] >= 1
    assert cp["success_rate"] == 1.0 and cp["last_checked_at"]
    sf = by_name["sorftime_call"]
    assert sf["health"] == "needs_config"
    # 无样本工具诚实 unknown + 成功率 None（不伪装 0%）
    assert by_name["freefall.act"]["health"] in ("unknown", "healthy")


def test_admin_tool_health_endpoint(client):
    r = client.get("/api/admin/tool-health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] is True
    assert body["total_tools"] == 50
    assert all("success_rate" in t and "consecutive_failures" in t
               for t in body["tools"])

    r2 = client.post("/api/admin/tool-health/smoke/run",
                     json={"tools": ["calc_profit"]})
    assert r2.status_code == 200, r2.text
    rep = r2.json()
    assert rep["total"] == 1 and rep["failures"] == []
