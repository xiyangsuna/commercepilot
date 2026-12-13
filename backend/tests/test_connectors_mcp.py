"""连接器 MCP 工具与国内 MCP 注册表测试（离线，天气用 MockTransport）。"""
import json
import os

import httpx
import pytest

from app.connectors import domestic_mcp, mcp_tools
from app.connectors.registry import reset_registry, set_http_client
from app.connectors.weather import query_weather
from app.tools_robust import execute_tool

MOCK_ENVS = {
    "DINGTALK_WEBHOOK_URL": "http://mock.local/mock/dingtalk",
    "FEISHU_WEBHOOK_URL": "http://mock.local/mock/feishu",
    "FEISHU_VERIFICATION_TOKEN": "MOCK_VERIFY_TOKEN",
}


@pytest.fixture()
def mock_env(monkeypatch):
    for k, v in MOCK_ENVS.items():
        monkeypatch.setenv(k, v)
    for k in ("AMAP_MAPS_API_KEY", "KUAIDI100_API_KEY", "QWEATHER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    reset_registry()
    calls = {"count": 0}

    def handler(request):
        calls["count"] += 1
        if "dingtalk" in str(request.url):
            return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
        return httpx.Response(200, json={"code": 0, "msg": "success"})

    set_http_client(httpx.Client(transport=httpx.MockTransport(handler),
                                 base_url="http://mock.local"))
    mcp_tools.register_connector_tools()
    yield calls
    set_http_client(None)
    reset_registry()


def test_tool_specs_registered_with_scopes():
    specs = {s.name: s for s in mcp_tools.build_connector_tool_specs()}
    for name in ("send_dingtalk_card", "send_feishu_card", "send_wecom_message",
                 "send_webhook_message", "request_approval",
                 "query_connector_status", "query_weather",
                 "query_amap_poi", "query_express"):
        assert name in specs
    assert specs["send_feishu_card"].idempotent is True
    assert specs["send_feishu_card"].category == "execution"
    assert "Support" in specs["send_feishu_card"].permission_scope
    assert specs["query_weather"].category == "perception"
    desc_names = {d["name"] for d in mcp_tools.MCP_TOOL_DESCRIPTORS}
    assert desc_names == set(specs)
    for d in mcp_tools.MCP_TOOL_DESCRIPTORS:
        assert d["inputSchema"]["type"] == "object"


def test_send_tool_via_robust_layer(client, mock_env):
    r = execute_tool("send_dingtalk_card", agent="Reporter",
                     title="分析报告", body="结论：Go")
    assert r.ok and r.value["ok"] is True
    assert mock_env["count"] == 1


def test_send_tool_permission_denied(client, mock_env):
    r = execute_tool("send_feishu_card", agent="Scout", title="越权发送")
    assert r.ok is False
    assert "permission_denied" in r.error
    assert mock_env["count"] == 0


def test_send_tool_idempotent_dedupe(client, mock_env):
    r1 = execute_tool("send_dingtalk_card", agent="Supervisor",
                      title="日报", body="热点", idempotency_key="daily-2026-12-13")
    r2 = execute_tool("send_dingtalk_card", agent="Supervisor",
                      title="日报", body="热点", idempotency_key="daily-2026-12-13")
    assert r1.ok and r2.ok and r2.deduped is True
    assert mock_env["count"] == 1


def test_domestic_mcp_status_honest(monkeypatch):
    for k in ("AMAP_MAPS_API_KEY", "KUAIDI100_API_KEY", "QWEATHER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    items = {i["id"]: i for i in domestic_mcp.list_domestic_mcp_status()}
    assert items["open-meteo-weather"]["status"] == "connected"
    assert items["amap-maps-mcp"]["status"] == "needs_key"
    assert items["kuaidi100-mcp"]["status"] == "needs_key"
    assert items["qweather"]["status"] == "needs_key"
    monkeypatch.setenv("AMAP_MAPS_API_KEY", "test-key")
    items = {i["id"]: i for i in domestic_mcp.list_domestic_mcp_status()}
    assert items["amap-maps-mcp"]["status"] == "configured_unverified"


def test_needs_key_queries_do_not_fabricate(monkeypatch):
    monkeypatch.delenv("AMAP_MAPS_API_KEY", raising=False)
    monkeypatch.delenv("KUAIDI100_API_KEY", raising=False)
    poi = domestic_mcp.query_amap_poi("宠物店", "杭州")
    assert poi["ok"] is False and poi["status"] == "needs_key"
    assert "申请" in poi["detail"]
    exp = domestic_mcp.query_express("SF123456789")
    assert exp["ok"] is False and exp["status"] == "needs_key"


def _weather_client():
    def handler(request):
        url = str(request.url)
        if "geocoding-api" in url:
            return httpx.Response(200, json={"results": [{
                "name": "杭州", "latitude": 30.29365, "longitude": 120.16142,
                "admin1": "浙江", "country": "中国"}]})
        return httpx.Response(200, json={
            "current": {"time": "2026-12-13T18:15", "temperature_2m": 11.3,
                        "relative_humidity_2m": 81, "weather_code": 61,
                        "wind_speed_10m": 9.4},
            "daily": {"time": ["2026-12-13", "2026-12-14", "2026-12-15"],
                      "weather_code": [61, 3, 0],
                      "temperature_2m_max": [13.0, 15.2, 16.8],
                      "temperature_2m_min": [8.1, 7.4, 6.9],
                      "precipitation_probability_max": [80, 20, 0]}})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_weather_query_parsed():
    r = query_weather("杭州", client=_weather_client())
    assert r["ok"] and r["status"] == "connected"
    assert r["current"]["temperature_c"] == 11.3
    assert r["current"]["label"] == "小雨"
    assert [d["label"] for d in r["daily"]] == ["小雨", "阴", "晴"]


@pytest.mark.skipif(os.environ.get("CONNECTORS_LIVE_TEST") != "1",
                    reason="真实网络测试默认关闭，CONNECTORS_LIVE_TEST=1 时运行")
def test_weather_live():
    r = query_weather("杭州")
    assert r["ok"] and r["current"]["temperature_c"] is not None
