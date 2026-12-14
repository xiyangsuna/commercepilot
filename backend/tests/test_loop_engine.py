"""deep2-loop 自主循环引擎测试：四道缰绳 + 三类任务 + trace 回放。

缰绳证据：
1. 步数预算：永不满足的工具集 + max_steps=3 → 恰好 3 步停。
2. 成本上限：mock LLM 传输带 token 用量 + 极小上限 → cost_cap 停，
   成本台账可按 run_id 查到逐轮 llm_usage。
3. 证据增量：工具恒返回同指纹证据 → 连续两轮无增量停。
4. Critic 门禁：真实源不可用（needs_key）→ 结论被拦截为证据不足；
   双平台真实样本 → 门禁放行。
"""
import json

import pytest

from app.agents.loop_engine import (LLMPlanner, LoopConfig, LoopTool,
                                    RulePlanner, build_replay,
                                    evidence_fingerprint, make_evidence,
                                    make_reflect_fn, run_loop_custom,
                                    run_loop_task)


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """临时 DB 隔离（与 conftest._base_env 同口径，不碰试用 8000 库）。"""
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
              "LLM_API_KEY", "MUSE_BRIDGE", "SHOPME_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()


@pytest.fixture(autouse=True)
def _perf_deadlock_workaround(monkeypatch):
    """deep2-perf 自死锁绕过：perf_cache.schema_once 曾持非重入锁
    调 fn、fn 内 invalidate 再抢同锁 → 死锁（B 线已改 RLock 修复）。
    保留置空绕过，修复后无害。"""
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)


def _conclude_ok(state):
    return ({"verdict": "done", "conclusion": "完成"},
            {"passed": True, "reasons": [], "challenges": []}, "completed")


def _novel_tool():
    counter = {"n": 0}

    def fn(state, **_args):
        counter["n"] += 1
        from app.agents.loop_engine import ToolOutcome
        ev = make_evidence(state.next_ev_seq(), "product",
                           f"新证据{counter['n']}", "src-x",
                           key_numbers={"n": counter["n"]}, tool="novel")
        return ToolOutcome(ok=True, evidence=[ev], summary=f"第{counter['n']}条")

    return LoopTool("novel", "恒产新证据", ("product", "price"), fn)


def _stale_tool():
    def fn(state, **_args):
        from app.agents.loop_engine import ToolOutcome
        ev = make_evidence(state.next_ev_seq(), "product", "同一证据", "src-x",
                           key_numbers={"n": 1}, tool="stale")
        return ToolOutcome(ok=True, evidence=[ev], summary="同证据")

    return LoopTool("stale", "恒返回同证据", ("product", "price"), fn)


class _StubbornPlanner:
    """永不结束、恒调同一工具的规划器：验证缰绳由引擎强制执行。"""
    mode = "rule"

    def __init__(self, tool_name):
        self.tool_name = tool_name

    def cost_cny(self):
        return 0.0

    def plan(self, state, reflection):
        from app.agents.loop_engine import PlanAction
        return PlanAction(finish=False, tool_calls=[(self.tool_name, {})],
                          rationale="固执规划器（测试）")


# --------------------------------------------------------------- 缰绳1 步数预算
def test_step_budget_stops_at_cap():
    tools = [_novel_tool()]
    # price 种类永不被补齐 → 反思永不充分，靠步数预算停
    reflect = make_reflect_fn(["product", "price"], tools)
    run = run_loop_custom(tools, _StubbornPlanner("novel"), reflect, _conclude_ok,
                          config=LoopConfig(max_steps=3, mode="rule"),
                          question="步数预算测试")
    assert run["steps"] == 3
    assert run["stop_reason"] == "step_budget"
    assert len(run["rounds"]) == 3
    assert run["rounds"][-1]["reins"]["step_budget"] is True
    assert run["conclusion"]["loop"]["within_budget"] is False


def test_default_max_steps_is_12():
    assert LoopConfig().max_steps == 12


# --------------------------------------------------------------- 缰绳3 证据增量
def test_no_new_evidence_stops_after_two_stale_rounds():
    tools = [_stale_tool()]
    reflect = make_reflect_fn(["product", "price"], tools)
    run = run_loop_custom(tools, _StubbornPlanner("stale"), reflect, _conclude_ok,
                          config=LoopConfig(max_steps=12, mode="rule"),
                          question="证据增量测试")
    assert run["stop_reason"] == "no_new_evidence"
    # 第1轮有增量，第2、3轮无增量 → 第3轮后停
    assert run["steps"] == 3
    assert [r["evidence_delta"] for r in run["rounds"]] == [1, 0, 0]
    assert len(run["evidence"]) == 1  # 重复证据不入账


def test_evidence_fingerprint_dedupes_duplicates():
    a = make_evidence(1, "product", "商品", "src", key_numbers={"price_cny": 99})
    b = make_evidence(2, "product", "商品", "src", key_numbers={"price_cny": 99})
    c = make_evidence(3, "product", "商品", "src", key_numbers={"price_cny": 129})
    assert evidence_fingerprint(a) == evidence_fingerprint(b)
    assert evidence_fingerprint(a) != evidence_fingerprint(c)


# --------------------------------------------------------------- 缰绳2 成本上限
def _mock_transport_factory(script):
    """script: 每轮返回的 (tool_calls, content) 列表；用量固定高 token。"""
    calls = {"n": 0}

    def transport(messages, tools, max_tokens):
        idx = min(calls["n"], len(script) - 1)
        calls["n"] += 1
        tool_calls, content = script[idx]
        msg = {"role": "assistant", "content": content, "tool_calls": tool_calls}
        return {"id": f"mock-{calls['n']}", "model": "mock-model",
                "choices": [{"message": msg,
                             "finish_reason": "tool_calls" if tool_calls else "stop"}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 1000}}

    return transport


def _tc(name, args=None, cid="call-1"):
    return {"id": cid, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args or {})}}


def _llm_planner(tools, config, transport):
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    cfg = LLMConfig(provider="mock", base_url="http://mock", model="mock-model",
                    api_key="mock", price_in_per_1k=0.01, price_out_per_1k=0.02,
                    max_cost_cny=config.cost_cap())
    client = LLMClient(cfg, transport=transport)
    planner = LLMPlanner(tools, "custom", config, client=client)
    planner.fallback = RulePlanner(tools)
    return planner


def test_cost_cap_stops_and_ledger_records():
    tools = [_novel_tool()]
    reflect = make_reflect_fn(["product", "price"], tools)
    # 每轮成本 = 2*0.01 + 1*0.02 = 0.04 元；上限 0.05 → 第2轮后停
    config = LoopConfig(max_steps=12, max_cost_cny=0.05, mode="llm")
    script = [([_tc("novel")], "")] * 6
    planner = _llm_planner(tools, config, _mock_transport_factory(script))
    run = run_loop_custom(tools, planner, reflect, _conclude_ok,
                          config=config, question="成本上限测试")
    assert run["stop_reason"] == "cost_cap"
    assert run["steps"] == 2
    assert run["cost_cny"] >= 0.05
    assert run["rounds"][-1]["reins"]["cost_cap"] is True
    # 成本台账联动：按 run_id 可查逐轮用量
    from app.agents.llm_client import cost_ledger
    ledger = cost_ledger(run["run_id"])
    assert ledger["total"]["calls"] == 2
    assert ledger["total"]["cost_cny"] == pytest.approx(run["cost_cny"], abs=1e-6)


def test_llm_planner_tool_loop_and_finish():
    tools = [_novel_tool()]
    reflect = make_reflect_fn(["product", "price"], tools)
    config = LoopConfig(max_steps=12, max_cost_cny=10.0, mode="llm")
    finish = json.dumps({"finish": True, "conclusion": "证据齐备",
                         "claims": [{"text": "有新证据", "evidence_ids": ["ev-l1"]}],
                         "reflection": "证据已足够支撑结论"}, ensure_ascii=False)
    script = [([_tc("novel")], ""), (None, finish)]
    planner = _llm_planner(tools, config, _mock_transport_factory(script))
    run = run_loop_custom(tools, planner, reflect, _conclude_ok,
                          config=config, question="LLM 规划测试")
    assert run["mode"] == "llm"
    assert run["steps"] == 1
    assert run["stop_reason"] == "planner_finish"
    assert run["cost_cny"] > 0


def test_llm_failure_degrades_to_rule_with_label():
    tools = [_novel_tool()]
    reflect = make_reflect_fn(["product"], tools)
    config = LoopConfig(max_steps=12, max_cost_cny=10.0, mode="llm")

    def bad_transport(messages, tools_, max_tokens):
        raise RuntimeError("provider down")

    planner = _llm_planner(tools, config, bad_transport)
    run = run_loop_custom(tools, planner, reflect, _conclude_ok,
                          config=config, question="降级测试")
    assert run["mode"] == "rule"
    assert run["conclusion"]["loop"]["degraded"] is True
    assert "规则版循环" in run["conclusion"]["loop"]["mode_label"]
    assert run["steps"] == 1  # 规则规划补齐 product 后停


# --------------------------------------------------------------- 缰绳4 Critic 门禁
def _fake_provider(mode):
    from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable

    def mk(i, platform):
        prices = [99, 129, 159, 189, 229, 259, 299, 349]
        return {"product_id": f"p-{platform}-{i}", "title": f"车载收纳 大容量款{i}",
                "price_cny": float(prices[i % 8]), "currency": "CNY",
                "platform": platform, "url": f"https://example.com/{platform}/{i}",
                "sales": 100 * (i + 1), "shop": f"店铺{i % 6}",
                "fetched_at": "2026-12-13T10:00:00+00:00", "is_demo": False,
                "price_note": "终端零售价口径", "source": "fake"}

    class P(DomesticPriceProvider):
        name = "fake"
        supported_platforms = ["taobao", "tmall", "xhs"]

        def search(self, keyword, platform=None, limit=20):
            if mode == "needs_key":
                raise ProviderUnavailable("needs_key", "假源：需要 API Key")
            if platform == "1688":
                raise ProviderUnavailable("unsupported_platform", "假源不支持 1688")
            return [mk(i, "taobao" if i % 2 == 0 else "tmall") for i in range(24)]

        def detail(self, product_id=None, url=None, platform=None):
            it = mk(0, platform or "taobao")
            it.update({"description": "假详情", "skus": [], "reviews": [],
                       "reviews_available": False})
            return it

        def health(self):
            return {"status": "ok", "detail": "fake"}

    return P()


@pytest.fixture()
def merchant_cfg():
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")


def test_analysis_loop_critic_gate_blocks_without_real_source(monkeypatch, merchant_cfg):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("needs_key")])
    run = run_loop_task("analysis", {"question": "车载收纳现在入场晚不晚",
                                     "market": "both", "budget_cny": 10000},
                        config=LoopConfig(mode="rule"))
    assert run["status"] == "blocked_by_critic"
    assert run["conclusion"]["verdict"] == "insufficient_evidence"
    assert run["gate"]["passed"] is False
    assert run["gate"]["reasons"]
    assert run["mode"] == "rule"
    # 循环确实尝试过扩查（再查通道）
    tools_used = [r["plan"]["tool_calls"][0] for r in run["rounds"]]
    assert "selection.expand" in tools_used


def test_analysis_loop_critic_gate_passes_with_real_samples(monkeypatch, merchant_cfg):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("multi")])
    run = run_loop_task("analysis", {"question": "车载收纳现在入场晚不晚",
                                     "market": "both", "budget_cny": 10000},
                        config=LoopConfig(mode="rule"))
    assert run["status"] == "completed"
    assert run["gate"]["passed"] is True
    assert run["conclusion"]["verdict"] in ("go", "watch", "no_go")
    assert run["steps"] <= 12
    # 证据逐轮增长且回放一致
    totals = [r["evidence_total"] for r in run["rounds"]]
    assert totals == sorted(totals) and totals[-1] == len(run["evidence"])


# --------------------------------------------------------------- 三类任务与回放
def test_hotspot_loop_runs_and_replay_matches():
    run = run_loop_task("hotspot", {"market": "all", "keyword": ""},
                        config=LoopConfig(mode="rule"))
    assert run["steps"] >= 2
    assert run["conclusion"]["verdict"] in ("interpreted", "insufficient_evidence")
    assert run["conclusion"]["loop"]["mode_label"].startswith("规则版循环")
    replay = build_replay(run["run_id"])
    assert replay["rounds"] == replay["rounds_from_store"]
    assert replay["evidence_growth"][-1]["total"] == len(run["evidence"])
    assert replay["gate"] is not None and replay["stop"] is not None


def test_support_loop_produces_pending_draft_never_sends():
    run = run_loop_task("support", {"text": "我的包裹到哪了？想查一下物流"},
                        config=LoopConfig(mode="rule"))
    assert run["conclusion"]["verdict"] == "draft_ready"
    assert run["conclusion"]["ticket_status"] == "pending_approval"
    from app import db
    ticket = db.get_ticket(run["conclusion"]["ticket_id"])
    assert ticket["status"] == "pending_approval"
    assert ticket["sent_at"] is None
    tools_used = [r["plan"]["tool_calls"][0] for r in run["rounds"]]
    assert tools_used == ["triage_ticket", "support.policy_evidence", "support.draft"]


def test_support_loop_gate_blocks_without_policy(monkeypatch):
    from app.services import support as support_svc
    monkeypatch.setattr(support_svc, "_policy_refs", lambda ids: [])
    from app.services import knowledge
    monkeypatch.setattr(knowledge, "search", lambda **kw: [])
    run = run_loop_task("support", {"text": "我要投诉！你们的客服太差了"},
                        config=LoopConfig(mode="rule"))
    assert run["status"] == "blocked_by_critic"
    assert run["conclusion"]["verdict"] == "insufficient_evidence"
    assert any("政策" in r for r in run["gate"]["reasons"])


def test_loop_node_skeleton_entry(monkeypatch, merchant_cfg):
    from app.sources import domestic_price
    from app.agents.loop_engine import loop_node
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("multi")])
    out = loop_node({"question": "车载收纳现在入场晚不晚", "market": "both",
                     "budget_cny": 10000, "loop_mode": "rule"})
    assert out["loop_status"] == "completed"
    assert out["loop_conclusion"]["verdict"] in ("go", "watch", "no_go")
    assert out["loop_rounds"]


def test_trace_events_cover_each_round():
    tools = [_novel_tool()]
    reflect = make_reflect_fn(["product", "price"], tools)
    run = run_loop_custom(tools, _StubbornPlanner("novel"), reflect, _conclude_ok,
                          config=LoopConfig(max_steps=2, mode="rule"),
                          question="trace 测试")
    from app.observability import replay as trace_replay
    rep = trace_replay(run["run_id"])
    types = [e["event_type"] for e in rep["events"]]
    assert types.count("loop_round") == 2
    assert "loop_start" in types and "loop_stop" in types
    assert "critic_gate" in types and "loop_conclusion" in types
    round_payload = [e["payload"] for e in rep["events"]
                     if e["event_type"] == "loop_round"][0]
    assert round_payload["plan"]["tool_calls"] == ["novel"]
    assert round_payload["evidence_delta"] == 1
    assert round_payload["reflection"]["missing_kinds"]
    assert round_payload["budget"]["max_steps"] == 2
