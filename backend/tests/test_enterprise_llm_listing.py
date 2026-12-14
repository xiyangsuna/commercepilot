"""企业级 P0-6/P0-4：LLM 执行层 + 上架物料（mock LLM 全链路）。

覆盖：配置解析三路、客户端重试/成本熔断、执行器工具取证与证据引用
校验、降级明示、物料生成护栏全覆盖、无 key 规则模板草稿明示、
人工编辑保存与导出、路由端点。
"""
import json
import re

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

LLM_ENV_KEYS = ["OPENAI_API_KEY", "DEEPSEEK_API_KEY", "LLM_API_KEY",
                "LLM_BASE_URL", "LLM_MODEL", "OPENAI_MODEL", "DEEPSEEK_MODEL"]


@pytest.fixture()
def no_llm_env(monkeypatch):
    for k in LLM_ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


def _resp(content="", tool_calls=None, prompt_tokens=100, completion_tokens=50):
    msg = {"content": content}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": tc.get("id", f"call-{i}"), "type": "function",
             "function": {"name": tc["name"],
                          "arguments": json.dumps(tc.get("arguments", {}), ensure_ascii=False)}}
            for i, tc in enumerate(tool_calls)]
    return {"choices": [{"message": msg,
                         "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": {"prompt_tokens": prompt_tokens,
                      "completion_tokens": completion_tokens}}


def _mock_client(transport, **cfg_kwargs):
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    cfg = LLMConfig(provider="custom", base_url="https://mock.local/v1",
                    api_key="test-key", model="mock-model", **cfg_kwargs)
    return LLMClient(cfg, transport=transport, sleep_fn=lambda s: None)


# ---------- 配置解析 ----------

def test_config_deepseek_direct(no_llm_env, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    from app.config import llm_config, llm_status, executor_name, engine_mode
    cfg = llm_config()
    assert cfg.enabled and cfg.provider == "deepseek"
    assert cfg.base_url == "https://api.deepseek.com"
    assert cfg.model == "deepseek-chat"
    st = llm_status()
    assert st["mode"] == "llm" and st["mode_label"] == "LLM 模式"
    assert "sk-test" not in json.dumps(st)
    assert executor_name() == "llm" and engine_mode() == "llm"


def test_config_explicit_llm_overrides(no_llm_env, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    monkeypatch.setenv("LLM_API_KEY", "sk-custom")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1/")
    monkeypatch.setenv("LLM_MODEL", "my-model")
    monkeypatch.setenv("LLM_MAX_COST_CNY", "0.5")
    from app.config import llm_config
    cfg = llm_config()
    assert cfg.provider == "custom" and cfg.model == "my-model"
    assert cfg.base_url == "https://api.example.com/v1"
    assert cfg.max_cost_cny == 0.5


def test_config_no_key_rule_mode(no_llm_env):
    from app.config import llm_config, llm_status, executor_name
    assert not llm_config().enabled
    st = llm_status()
    assert st["mode"] == "rule" and "规则模式" in st["mode_label"]
    assert executor_name() == "rule"
    from app.agents.runtime import get_executor, executor_status
    assert get_executor().name == "rule"
    assert executor_status()["executor"] == "rule"


# ---------- LLM 客户端 ----------

def test_client_retry_then_success():
    calls = {"n": 0}

    def transport(messages, tools, max_tokens):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("boom")
        return _resp(content='{"ok": true}')

    client = _mock_client(transport, max_retries=2)
    out = client.chat_json([{"role": "user", "content": "hi"}])
    assert out["json"] == {"ok": True}
    assert client.usage["calls"] == 1 and client.usage["retries"] == 2
    assert client.usage["cost_cny"] > 0


def test_client_cost_cap():
    from app.agents.llm_client import CostCapExceeded
    client = _mock_client(lambda m, t, mt: _resp(content="{}",
                                                 prompt_tokens=100000,
                                                 completion_tokens=100000),
                          max_cost_cny=0.01)
    client.chat([{"role": "user", "content": "hi"}])
    with pytest.raises(CostCapExceeded):
        client.chat([{"role": "user", "content": "again"}])


def test_client_unavailable_after_retries():
    from app.agents.llm_client import LLMUnavailable

    def transport(messages, tools, max_tokens):
        raise httpx.ConnectError("down")

    client = _mock_client(transport, max_retries=1)
    with pytest.raises(LLMUnavailable):
        client.chat([{"role": "user", "content": "hi"}])


# ---------- 执行器：工具取证 + 证据引用 + 降级 ----------

def _trend_transport(messages, tools, max_tokens):
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    if not tool_msgs:
        return _resp(tool_calls=[{"name": "search_hotspots",
                                  "arguments": {"market": "all", "limit": 5}}])
    ids = re.findall(r"ev-hotspot-[\w\-]+", tool_msgs[-1]["content"])
    ev = ids[0] if ids else "ev-hotspot-x"
    final = {"conclusion": "热点证据显示品类热度可观，建议跟进",
             "claims": [{"text": "首位热点速度领先", "evidence_ids": [ev]},
                        {"text": "销量将翻倍", "evidence_ids": ["ev-fake-999"]}],
             "risk_notes": ["样本含演示数据"]}
    return _resp(content=json.dumps(final, ensure_ascii=False))


def test_llm_executor_tool_evidence_and_claim_validation(client):
    from app.agents.runtime import LLMExecutor
    ex = LLMExecutor(client=_mock_client(_trend_transport))
    out = ex.run_expert("Trend", {"market": "all", "goal": "热点"})
    assert out.executor == "llm" and not out.degraded
    assert out.data.get("hotspots")
    assert out.evidence and out.evidence[0]["id"].startswith("ev-hotspot-")
    assert out.claims[0]["speculated"] is False
    assert out.claims[1]["speculated"] is True
    assert out.data["claims_downgraded"] == 1
    assert out.usage["calls"] == 2 and out.usage["tool_calls"] == 1


def test_llm_executor_degrades_on_failure(client):
    from app.agents.runtime import LLMExecutor

    def transport(messages, tools, max_tokens):
        raise httpx.ConnectError("down")

    ex = LLMExecutor(client=_mock_client(transport, max_retries=0))
    out = ex.run_expert("Trend", {"market": "all"})
    assert out.executor == "rule" and out.degraded is True
    assert "LLM" in (out.degrade_reason or "")
    assert out.data.get("hotspots")


def test_llm_executor_degrades_on_cost_cap(client):
    from app.agents.runtime import LLMExecutor

    def transport(messages, tools, max_tokens):
        return _resp(tool_calls=[{"name": "search_hotspots", "arguments": {}}],
                     prompt_tokens=100000, completion_tokens=100000)

    ex = LLMExecutor(client=_mock_client(transport, max_cost_cny=0.01))
    out = ex.run_expert("Trend", {"market": "all"})
    assert out.degraded is True and "成本" in out.degrade_reason


def test_llm_executor_support_ticket_flow(client):
    from app.agents.runtime import LLMExecutor

    def transport(messages, tools, max_tokens):
        if not [m for m in messages if m.get("role") == "tool"]:
            return _resp(tool_calls=[{"name": "triage_ticket",
                                      "arguments": {"text": "我想退货退款"}}])
        final = {"conclusion": "退货工单已分流",
                 "claims": [{"text": "您好，已为您登记退货申请，请保留商品完好并按指引寄回，"
                             "签收后按政策处理退款。", "evidence_ids": ["ev-policy-POL-RETURN-01"]}],
                 "risk_notes": []}
        return _resp(content=json.dumps(final, ensure_ascii=False))

    ex = LLMExecutor(client=_mock_client(transport))
    out = ex.run_expert("Support", {"support_text": "我想退货退款"})
    assert out.executor == "llm" and not out.degraded
    assert out.data["ticket"]["category"] == "return"
    assert out.data["ticket"]["status"] == "pending_approval"
    assert "退货" in out.data["ticket"]["draft"]
    assert out.handoff_path == ["triage", "return_specialist"]


# ---------- 上架物料 ----------

def _params(**kw):
    from app.agents.listing import ProductParams
    base = {"product_name": "宠物智能喂食器", "category": "宠物用品",
            "material": "食品级 ABS + 不锈钢食盆",
            "specs": {"容量": "4L", "供电": "双供电（适配器+电池）", "分餐": "定时定量"},
            "scenarios": ["上班族定时喂养", "短途出行托管"],
            "core_selling_points": ["4L 大容量", "定时定量出粮", "双供电防断电"],
            "forbidden_words": ["清仓甩卖"],
            "target_platform": "taobao", "price_cny": 259}
    base.update(kw)
    return ProductParams(**base)


def _context():
    from app.agents.listing import SelectionContext
    return SelectionContext(
        competitor_keywords=[{"word": "智能", "count": 18}, {"word": "定时", "count": 15},
                             {"word": "大容量", "count": 11}],
        price_band={"min": 129, "median": 259, "max": 499, "count": 24},
        evidence=[{"id": "ev-prod-1", "kind": "product", "title": "竞品喂食器 4L", "is_demo": False}],
        brand_names=["宠乐派"])


def _listing_transport_factory(draft):
    def transport(messages, tools, max_tokens):
        return _resp(content=json.dumps(draft, ensure_ascii=False))
    return transport


_CLEAN_DRAFT = {
    "title_cn": "宠物智能喂食器 4L大容量 定时定量 双供电 猫狗通用",
    "title_en": "Automatic Pet Feeder 4L Timed Portion Control Dual Power",
    "selling_points": [
        {"text": "4L 大容量，约可供单猫一周粮量", "evidence_ids": ["product-params"]},
        {"text": "定时定量出粮，竞品高频需求词「定时」对应功能", "evidence_ids": ["competitor-keywords"]},
        {"text": "售价处于竞品价格带中位附近", "evidence_ids": ["price-band"]}],
    "detail_sections": [
        {"section": "首屏卖点", "content": "定时定量，双供电不断粮"},
        {"section": "功能参数", "content": "容量 4L；食品级 ABS + 不锈钢食盆；双供电"},
        {"section": "使用场景", "content": "上班族定时喂养、短途出行托管"},
        {"section": "售后保障", "content": "按店铺退换政策处理"},
        {"section": "常见问题", "content": "如何清洁：食盆可拆卸水洗"}],
    "pricing_script": ["锚点价 ¥259（竞品价格带中位），以规格档位做价格梯度"],
    "search_keywords": ["宠物喂食器", "自动喂食器", "定时喂食器", "猫咪喂食器"],
}


def test_listing_needs_llm_without_key(no_llm_env):
    from app.agents.listing import generate_listing_materials
    out = generate_listing_materials(_params(), _context())
    assert out["status"] in ("draft", "needs_review")
    assert out["generation_mode"] == "rule_template"
    assert out["title_cn"] and out["selling_points"] and out["detail_sections"]
    assert "规则模板草稿" in out["note"]


def test_listing_mock_full_chain(client):
    from app.agents.listing import (generate_listing_materials,
                                    export_listing_markdown, export_listing_text)
    client_mock = _mock_client(_listing_transport_factory(_CLEAN_DRAFT))
    out = generate_listing_materials(_params(), _context(), client=client_mock)
    assert out["status"] == "draft" and out["generation_mode"] == "llm"
    assert len(out["title_cn"]) <= 60
    assert out["guardrail_flags"] == []
    assert all(not sp["speculated"] for sp in out["selling_points"])
    assert "product-params" in out["evidence_ids"]
    md = export_listing_markdown(out)
    assert "宠物智能喂食器" in md and "## 详情页成稿" in md
    txt = export_listing_text(out)
    assert "【标题】" in txt and "自动喂食器" in txt


def test_listing_guardrails_full_coverage(client):
    from app.agents.listing import generate_listing_materials
    dirty = {
        "title_cn": "全网第一宠物喂食器 清仓甩卖 媲美宠乐派 " + "超长标题填充" * 12,
        "title_en": "Best Feeder",
        "selling_points": [
            {"text": "可治愈宠物肥胖，100%有效", "evidence_ids": ["ev-fake-1"]},
            {"text": "4L 大容量", "evidence_ids": ["product-params"]}],
        "detail_sections": [{"section": "首屏卖点", "content": "顶级静音，清仓甩卖中"}],
        "pricing_script": ["全网最低价"],
        "search_keywords": ["喂食器", "宠乐派同款"],
    }
    client_mock = _mock_client(_listing_transport_factory(dirty))
    out = generate_listing_materials(_params(), _context(), client=client_mock)
    types = {f["type"] for f in out["guardrail_flags"]}
    assert {"absolute_claim", "unproven_efficacy", "brand_infringement",
            "forbidden_word", "title_too_long"} <= types
    assert out["status"] == "needs_review"
    assert len(out["title_cn"]) <= 60
    assert "清仓甩卖" not in out["title_cn"]
    assert "宠乐派" not in " ".join(out["search_keywords"])
    assert out["selling_points"][0]["speculated"] is True


def test_listing_create_edit_export(client):
    from app.agents.listing import (create_listing_material,
                                    update_listing_material,
                                    export_listing_markdown)
    client_mock = _mock_client(_listing_transport_factory(_CLEAN_DRAFT))
    created = create_listing_material(_params(), _context(), client=client_mock)
    mid = created["material_id"]
    updated = update_listing_material(mid, {"title_cn": "宠物智能喂食器 定时定量 4L大容量 猫狗通用款"})
    assert updated["title_cn"].endswith("猫狗通用款") and updated["edited"] is True
    assert "猫狗通用款" in export_listing_markdown(updated)
    bad = update_listing_material(mid, {"title_cn": "全网第一喂食器"})
    assert bad["status"] == "needs_review" and "全网第一" not in bad["title_cn"]


def test_listing_router_endpoints(client, no_llm_env):
    from app.agents.listing_router import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    st = c.get("/api/llm/status").json()
    assert st["mode"] == "rule" and "规则模式" in st["mode_label"]
    r = c.post("/api/listing/materials", json={"params": _params().model_dump()})
    assert r.status_code == 200 and r.json()["generation_mode"] == "rule_template"
    mid = r.json()["material_id"]
    exp = c.get(f"/api/listing/materials/{mid}/export", params={"format": "txt"})
    assert "【标题】" in exp.text and "宠物" in exp.text
    assert c.get("/api/listing/materials/nope").status_code == 404


def test_listing_router_with_mock_llm(client, monkeypatch):
    import app.agents.llm_client as llm_client_mod
    from app.agents.listing_router import router

    real_client_cls = llm_client_mod.LLMClient
    monkeypatch.setattr(llm_client_mod, "LLMClient",
                        lambda cfg=None, **kw: real_client_cls(
                            cfg, transport=_listing_transport_factory(_CLEAN_DRAFT),
                            sleep_fn=lambda s: None))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.post("/api/listing/materials/from-selection", json={
        "params": _params().model_dump(),
        "breakdown": {"selling_points": [{"word": "智能", "count": 18}],
                      "price_band": {"min": 129, "median": 259, "max": 499, "count": 24}},
        "evidence": [{"id": "ev-prod-1", "kind": "product", "title": "竞品", "is_demo": False}],
        "brand_names": ["宠乐派"]})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "draft" and body["title_cn"]
    mid = body["material_id"]
    put = c.put(f"/api/listing/materials/{mid}", json={"title_cn": "宠物智能喂食器 定时定量 猫狗通用"})
    assert put.status_code == 200 and put.json()["edited"] is True
    md = c.get(f"/api/listing/materials/{mid}/export")
    assert "宠物智能喂食器" in md.text


# ---------- LiteLLM 网关与成本台账 ----------

def test_config_dashscope_and_fallback_chain(no_llm_env, monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-bailian")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    from app.config import llm_config, llm_status
    cfg = llm_config()
    assert cfg.provider == "dashscope"
    assert cfg.litellm_model == "dashscope/qwen-plus"
    assert [f["provider"] for f in cfg.fallbacks] == ["openai"]
    st = llm_status()
    assert st["fallbacks"] == ["openai"] and st["gateway"] in ("litellm", "httpx（未安装 litellm，直连回退）")


def test_config_ollama_no_key(no_llm_env, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:7b")
    from app.config import llm_config
    cfg = llm_config()
    assert cfg.enabled and cfg.provider == "ollama"
    assert cfg.litellm_model == "ollama/qwen2.5:7b"


def test_gateway_fallback_to_next_provider(client):
    from app.agents.llm_client import LLMClient, LLMUnavailable
    from app.config import LLMConfig
    cfg = LLMConfig(provider="deepseek", base_url="https://api.deepseek.com",
                    api_key="k1", model="deepseek-chat",
                    litellm_model="deepseek/deepseek-chat",
                    fallbacks=[{"provider": "openai",
                                "litellm_model": "openai/gpt-4o-mini",
                                "api_key": "k2",
                                "api_base": "https://api.openai.com/v1"}],
                    max_retries=0, rpm=0)
    gw = LLMClient(cfg, sleep_fn=lambda s: None)

    def fake_call(entry, messages, tools, max_tokens):
        if entry["provider"] == "deepseek":
            raise httpx.ConnectError("deepseek down")
        return _resp(content='{"ok": true}')

    gw._call_provider = fake_call
    out = gw.chat_json([{"role": "user", "content": "hi"}])
    assert out["json"] == {"ok": True}
    assert gw.usage["fallback_used"] == "openai"
    assert gw.usage["provider"] == "openai"


def test_litellm_library_mock_integration():
    litellm = pytest.importorskip("litellm")
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    cfg = LLMConfig(provider="openai", base_url="https://api.openai.com/v1",
                    api_key="sk-test", model="gpt-4o-mini",
                    litellm_model="openai/gpt-4o-mini", rpm=0)
    gw = LLMClient(cfg, sleep_fn=lambda s: None,
                   extra_kwargs={"mock_response": '{"conclusion": "litellm ok", "claims": [], "risk_notes": []}'})
    assert gw.gateway == "litellm"
    out = gw.chat_json([{"role": "user", "content": "hi"}])
    assert out["json"]["conclusion"] == "litellm ok"
    assert gw.usage["calls"] == 1


def test_cost_ledger_aggregation(client):
    from app.agents.runtime import LLMExecutor
    from app.agents.llm_client import cost_ledger
    ex = LLMExecutor(client=_mock_client(_trend_transport))
    out = ex.run_expert("Trend", {"market": "all", "run_id": "run-ledger-1"})
    assert out.executor == "llm"
    ledger = cost_ledger(run_id="run-ledger-1")
    assert ledger["total"]["calls"] == 1
    assert ledger["total"]["prompt_tokens"] == out.usage["prompt_tokens"]
    assert ledger["total"]["cost_cny"] == out.usage["cost_cny"]
    assert "Trend" in ledger["by_agent"]
    all_ledger = cost_ledger()
    assert all_ledger["total"]["calls"] >= 1


def test_costs_router_endpoint(client):
    from app.agents.runtime import LLMExecutor
    from app.agents.listing_router import router
    ex = LLMExecutor(client=_mock_client(_trend_transport))
    ex.run_expert("Trend", {"market": "all", "run_id": "run-costs-api"})
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.get("/api/llm/costs/run-costs-api")
    assert r.status_code == 200
    assert r.json()["total"]["calls"] == 1
    assert c.get("/api/llm/costs").json()["total"]["calls"] >= 1
