
import os, sqlite3
from unittest.mock import patch, MagicMock
from app.agents.guardrails import apply_guardrail, check_draft
from app.services.support import DRAFTS

def test_mock_runner_node_execution(client):
    """mock Runner.run_sync 返回结构化结果，验证 SDK 节点写回状态且数值以确定性结果为准。"""
    from app.agents.runtime import OpenAISDKExecutor, ExpertOutput
    fake_out=ExpertOutput(agent="Trend", conclusion="SDK 组织结论", evidence=[], data={})
    fake_result=MagicMock(); fake_result.final_output=fake_out
    with patch("agents.Runner.run_sync", return_value=fake_result):
        ex=OpenAISDKExecutor()
        out=ex.run_expert("Trend", {"market":"all","goal":"热点"})
    assert out.conclusion=="SDK 组织结论"
    assert out.data.get("hotspots")  # 确定性数值/证据写回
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
    init={"run_id":"r1","thread_id":"thread-restart","goal":"宠物用品选品","market":"all","route":route_goal("宠物用品选品"),"steps":[],"conclusions":{},"approvals":[],"status":"running","keyword":"宠物用品"}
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
    from app.agents.runtime import RuleExecutor, OpenAISDKExecutor
    rule=RuleExecutor().run_expert("Trend", {"market":"all"})
    assert rule.agent=="Trend" and rule.evidence and "hotspots" in rule.data
    # SDK executor 在 mock 下同结构
    fake_result=MagicMock()
    from app.agents.runtime import ExpertOutput
    fake_result.final_output=ExpertOutput(agent="Trend", conclusion="x", evidence=[], data={})
    with patch("agents.Runner.run_sync", return_value=fake_result):
        sdk=OpenAISDKExecutor().run_expert("Trend", {"market":"all"})
    assert set(sdk.model_dump().keys())==set(rule.model_dump().keys())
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
