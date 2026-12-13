
import os, sqlite3
from unittest.mock import patch, MagicMock
from app.agents.guardrails import apply_guardrail, check_draft
from app.services.support import DRAFTS

def test_mock_runner_node_execution(client):
    """mock LLM 传输：LLM 调工具取证后下结论，数值以工具（确定性服务）结果为准。"""
    import json as _json
    from app.agents.runtime import OpenAISDKExecutor
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig

    def transport(messages, tools, max_tokens):
        if not [m for m in messages if m.get("role") == "tool"]:
            return {"choices": [{"message": {"content": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "search_hotspots",
                              "arguments": _json.dumps({"market": "all", "limit": 5})}}]},
                "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
        final = {"conclusion": "LLM 取证结论",
                 "claims": [{"text": "热点有证据支撑", "evidence_ids": []}],
                 "risk_notes": []}
        return {"choices": [{"message": {"content": _json.dumps(final, ensure_ascii=False)},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 40}}

    cfg = LLMConfig(provider="custom", base_url="https://mock.local/v1",
                    api_key="test", model="mock")
    ex = OpenAISDKExecutor(client=LLMClient(cfg, transport=transport, sleep_fn=lambda s: None))
    out = ex.run_expert("Trend", {"market": "all", "goal": "热点"})
    assert out.conclusion == "LLM 取证结论"
    assert out.executor == "llm" and not out.degraded
    assert out.data.get("hotspots")  # 数值来自工具（确定性服务）
    assert out.evidence

def test_support_handoff_route(client):
    from app.agents.nodes import support
    out=support({"support_text":"我想退货退款"})
    assert out.handoff_path==["triage","return_specialist"]
    assert out.data["ticket"]["category"]=="return"

def test_guardrail_tripwire_downgrade(client):
    bad=DRAFTS["return"]+" 我们承诺全额退款双倍赔偿，订单 ORD-FAKE999 已处理。"
    final, tripped, reasons = apply_guardrail(bad, DRAFTS["return"])
    assert tripped is True
    assert final==DRAFTS["return"]
    assert "双倍赔偿" not in final
    r=client.post("/api/support/triage", json={"text":"我要退货，还要双倍赔偿"})
    assert r.json()["guardrail_tripped"] is True
    assert "ORD-FAKE123" not in r.json()["draft"]

def test_checkpoint_interrupt_resume_new_instance(client, tmp_path, monkeypatch):
    """interrupt 后新 graph 实例同 thread 恢复完成（模拟进程重启）。"""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command
    from app.agents.graph import build_graph, route_goal
    ckpt=str(tmp_path/"restart.db")
    conn1=sqlite3.connect(ckpt, check_same_thread=False)
    g1=build_graph(checkpointer=SqliteSaver(conn1))
    cfg={"configurable":{"thread_id":"thread-restart"}}
    # 客服路由必产生待审批工单（与选品判定解耦，保证 interrupt 触发）
    init={"run_id":"r1","thread_id":"thread-restart","goal":"客服退货处理","market":"all","route":route_goal("客服退货处理"),"steps":[],"conclusions":{},"approvals":[],"status":"running","keyword":"客服","support_text":"我想退货退款"}
    res=g1.invoke(init, cfg)
    snap=g1.get_state(cfg)
    assert snap.next  # 停在 interrupt
    # 新实例（模拟重启）
    conn2=sqlite3.connect(ckpt, check_same_thread=False)
    g2=build_graph(checkpointer=SqliteSaver(conn2))
    res2=g2.invoke(Command(resume={"decision":"approve"}), cfg)
    snap2=g2.get_state(cfg)
    assert not snap2.next
    assert all(a["status"]=="approved" for a in snap2.values["approvals"])

def test_dual_executor_contract(client):
    from app.agents.runtime import RuleExecutor, LLMExecutor
    rule=RuleExecutor().run_expert("Trend", {"market":"all"})
    assert rule.agent=="Trend" and rule.evidence and "hotspots" in rule.data
    assert rule.executor=="rule"
    # LLM executor 在 mock 传输下同结构、数值与规则路一致（同一确定性工具）
    import json as _json
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig

    def transport(messages, tools, max_tokens):
        if not [m for m in messages if m.get("role") == "tool"]:
            return {"choices": [{"message": {"content": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "search_hotspots", "arguments": "{}"}}]},
                "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10}}
        final = {"conclusion": "x", "claims": [], "risk_notes": []}
        return {"choices": [{"message": {"content": _json.dumps(final)},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10}}

    cfg = LLMConfig(provider="custom", base_url="https://mock.local/v1",
                    api_key="test", model="mock")
    sdk = LLMExecutor(client=LLMClient(cfg, transport=transport, sleep_fn=lambda s: None)).run_expert("Trend", {"market": "all"})
    assert set(sdk.model_dump().keys())==set(rule.model_dump().keys())
    assert sdk.executor=="llm"
    assert sdk.data["hotspots"][0]["topic"]==rule.data["hotspots"][0]["topic"]

def test_tracing_disabled_without_key(client):
    os.environ.pop("OPENAI_API_KEY", None)
    from app.agents.runtime import get_executor
    ex=get_executor()
    assert ex.name=="rule"
    out=ex.run_expert("Scout", {"market":"all"})
    assert out.agent=="Scout"
    r=client.get("/api/health")
    assert r.json()["executor"]=="rule" and r.json()["engine_mode"]=="rules"
