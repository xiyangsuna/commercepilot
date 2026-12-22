"""50 工具冒烟（P1b 验收①）：直调网关路径（无 credits），逐一真实
调用；0 失败或失败均为诚实结构化错误（needs_config/错误态带原因）。
delegate_qoder 在测试环境无 PAT → needs_config 诚实冒烟（真跑由
三例验收覆盖）。"""
import json

import pytest

from app.mcp_servers import base, registry

SAMPLE_ARGS = {
    "analyze_selection": {"keyword": "猫砂", "market": "both"},
    "selection.analyze": {"keyword": "猫砂", "market": "both"},
    "calc_profit": {"price_cny": 29.9, "cost_cny": 12.0},
    "selection.calc_profit": {"price_cny": 29.9, "cost_cny": 12.0},
    "get_brand": {"name": "测试品牌"},
    "list_brands": {"market": "all"},
    "list_data_sources": {},
    "sorftime_call": {"tool_name": "ping"},
    "listing.deliver_draft": {},
    "station.write_draft": {"kind": "listing"},
    "browser.open_page": {"url": "https://example.com/"},
    "browser.snapshot": {},
    "browser.preview": {"action": "browser.open_page",
                        "url": "https://example.com/"},
    "browser.plan": {"actions": [{"action": "browser.open_page",
                                  "url": "https://example.com/"}]},
    "browser.click": {"ref": "e1"},
    "browser.fill": {"ref": "e1", "value": "x"},
    "browser.loop": {"steps": [{"action": "browser.open_page",
                                "url": "https://example.com/"}]},
    "freefall.health": {},
    "freefall.observe": {},
    "freefall.preview": {"actions": [{"action": "wait", "ms": 1}],
                         "app": "测试应用"},
    "freefall.decide": {"questions": [{"name": "q", "kind": "predicate",
                                       "instructions": "是否就绪"}]},
    "freefall.task_status": {"task_id": 1},
    "freefall.tasks": {},
    "freefall.act": {"actions": [{"action": "wait", "ms": 1}],
                     "app": "测试应用", "dry_run": True},
    "freefall.point": {"instruction": "点击确定", "app": "测试应用",
                       "dry_run": True},
    "freefall.run_task": {"text": "打开页面", "app": "测试应用",
                          "dry_run": True},
    "freefall.set_mode": {"mode": "dry-run", "dry_run": True},
    "freefall.stop": {},
    "triage_ticket": {"text": "快递三天没到，怎么办"},
    "support.create_ticket": {"text": "快递三天没到，怎么办"},
    "query_connector_status": {},
    "query_express": {"tracking_no": "SF1234567890"},
    "request_approval": {"kind": "custom", "ref_id": "smoke-1",
                         "title": "冒烟审批", "summary": "冒烟测试"},
    "send_dingtalk_card": {"title": "冒烟", "body": "测试"},
    "send_feishu_card": {"title": "冒烟", "body": "测试"},
    "send_wecom_message": {"title": "冒烟", "body": "测试"},
    "send_webhook_message": {"title": "冒烟", "body": "测试"},
    "orders.create_anomaly_ticket": {"order_id": 999999,
                                     "anomaly_type": "smoke"},
    "search_hotspots": {"market": "all", "limit": 3},
    "query_weather": {"city": "杭州"},
    "query_amap_poi": {"keyword": "咖啡"},
    "office_generate_report": {"kind": "weekly"},
    "office_qa": {"question": "本周经营情况如何"},
    "office_extract_minutes": {"text": "会议决定：下周上架新品。负责人：小王。"},
    "office_analyze_sheet": {"csv_text": "a,b\n1,2\n3,4\n"},
    "office_data_snapshot": {"days": 7},
    "inventory.overview": {},
    "inventory.low_stock": {},
    "orders.anomaly_scan": {"days": 7},
}

ALL_TOOLS = sorted(set(registry.all_tools()) - {"delegate_qoder"})


@pytest.fixture(autouse=True)
def _reset():
    base.reset_toggles_for_test()
    yield
    base.reset_toggles_for_test()


def test_registry_covers_50_tools():
    tools = registry.all_tools()
    assert len(tools) == 50  # 49 catalog + delegate_qoder
    assert registry.unmapped_tools() == []
    assert set(SAMPLE_ARGS) == set(ALL_TOOLS)
    for name, spec in tools.items():
        assert spec["server"] in registry.SERVERS
        assert spec["approval_mode"] in ("approve", "prompt")
        assert spec["timeout_s"] >= 60
        assert spec["quota_per_run"] >= 1
        if spec["side_effect"] == "commit":
            assert spec["approval_mode"] == "prompt", name
        if spec["readonly"]:
            assert spec["approval_mode"] == "approve", name


@pytest.mark.parametrize("tool", ALL_TOOLS)
def test_tool_smoke(tool):
    out = json.loads(base.run_tool(tool, SAMPLE_ARGS[tool],
                                   scope=f"smoke-{tool}"))
    prov = out["provenance"]
    assert prov["source"] == tool
    assert prov["data_time"] and len(prov["content_hash"]) == 64
    status = out["status"]
    assert status in ("ok", "needs_config", "error", "draft_only",
                      "needs_key"), (tool, out)
    if status != "ok":
        data = out["data"]
        assert isinstance(data, dict), (tool, out)
        reason = (data.get("message") or data.get("detail")
                  or data.get("error") or data.get("status"))
        assert reason, (tool, out)


def test_delegate_qoder_smoke_honest_without_pat():
    from app.mcp_servers.delegate_server import _delegate_sync
    result = _delegate_sync("冒烟任务", "[domain=general]")
    # 测试环境无 QODER PAT：诚实 needs_config（真跑见三例验收）
    assert result["status"] in ("needs_config", "ok")
    if result["status"] == "needs_config":
        assert result["credits"] == 0


def test_servers_expose_registry_tools():
    import asyncio
    from app.mcp_servers.delegate_server import mcp as dm
    from app.mcp_servers.hotspots_server import mcp as hm
    from app.mcp_servers.listing_server import mcp as lm
    from app.mcp_servers.review_server import mcp as rm
    from app.mcp_servers.selection_server import mcp as sm
    from app.mcp_servers.support_server import mcp as supm
    servers = {"selection": sm, "listing": lm, "support": supm,
               "hotspots": hm, "review": rm, "delegate": dm}

    async def _check():
        total = 0
        for server, m in servers.items():
            listed = await m.list_tools()
            names = {t.name for t in listed}
            expected = {registry.all_tools()[n]["mcp_name"]
                        for n in registry.tools_for_server(server)}
            assert names == expected, server
            total += len(names)
            for t in listed:
                assert "ctx" not in (t.inputSchema.get("properties")
                                     or {})
        return total

    assert asyncio.run(_check()) == 50
