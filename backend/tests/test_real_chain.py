"""Codex 式真实回答链路测试：计划→工具→反思→补查→Critic→结论全程可见。

覆盖每条结论路径的真实步骤事件与证据硬门：
- LLM 循环 / 规则循环（analysis/hotspot/support/custom）
- Supervisor 确定性编排（闭环 A/B、通用路径经闭环 B 证据不足场景）
- 瞬间出答案（规划器直接 finish）、单来源、无引用断言均被拦截

指标实测写入 evidence/agent-first/real-chain-metrics.json：
首个工具事件延迟、平均工具调用数/任务、证据引用覆盖率、
无证据结论拦截率。
"""
import importlib.util
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.agents.loop_engine import (LLMPlanner, LoopConfig, LoopTool,
                                    PlanAction, RulePlanner, ToolOutcome,
                                    make_evidence, make_reflect_fn,
                                    run_loop_custom, run_loop_task)

BACKEND = Path(__file__).resolve().parent.parent
METRICS_PATH = BACKEND / "evidence" / "agent-first" / "real-chain-metrics.json"
ENV_NOTE = ("pytest 隔离测试库（SQLite tmp），无真实 LLM Key；"
            "LLM 路径为注入 mock transport，规则路径为真实服务/假价格源")

_METRICS: dict = {}
_SAMPLES = {"first_tool_latency_ms": [], "tool_calls": [],
            "citation": {"cited": 0, "total": 0},
            "block": {"blocked": 0, "total": 0}}


def _record_metric(name, threshold, measured, unit, passed, note):
    _METRICS[name] = {"name": name, "threshold": threshold,
                      "measured": measured, "unit": unit, "passed": passed,
                      "measured_at": datetime.now(timezone.utc).isoformat(),
                      "environment": ENV_NOTE, "note": note}


def _write_metrics():
    if not _METRICS:
        return
    existing = {}
    if METRICS_PATH.exists():
        try:
            data = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
            existing = {m["name"]: m for m in data.get("metrics") or []}
        except Exception:
            existing = {}
    existing.update(_METRICS)
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(),
               "source": "backend/tests/test_real_chain.py",
               "metrics": [existing[k] for k in sorted(existing)]}
    METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = METRICS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(METRICS_PATH)


@pytest.fixture(scope="module", autouse=True)
def _metrics_flush():
    yield
    lat = _SAMPLES["first_tool_latency_ms"]
    if lat:
        med = round(statistics.median(lat), 1)
        p95 = round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 1)
        _record_metric("first_tool_event_latency_ms", "实测记录（中位/p95）",
                       {"median": med, "p95": p95, "n": len(lat)}, "ms",
                       True, "run 起点（plan.created）→首个 tool.started 的"
                             "链路 elapsed_ms；Supervisor 路径另以事件"
                             "occurred_at 差计入样本")
    if _SAMPLES["tool_calls"]:
        _record_metric("avg_tool_calls_per_task", "实测记录",
                       round(statistics.mean(_SAMPLES["tool_calls"]), 2),
                       "calls/task", True,
                       f"样本任务数 {len(_SAMPLES['tool_calls'])}"
                       "（循环+Supervisor 场景）")
    cit = _SAMPLES["citation"]
    if cit["total"]:
        cov = round(cit["cited"] / cit["total"], 4)
        _record_metric("evidence_citation_coverage", "1.0", cov, "ratio",
                       cov == 1.0,
                       f"放行结论断言 {cit['cited']}/{cit['total']} 带有效"
                       "evidence 引用（无引用断言经 critic.revision 剥离）")
    blk = _SAMPLES["block"]
    if blk["total"]:
        rate = round(blk["blocked"] / blk["total"], 4)
        _record_metric("no_evidence_block_rate", "1.0", rate, "ratio",
                       rate == 1.0,
                       f"无证据/单来源/无引用场景 {blk['blocked']}/"
                       f"{blk['total']} 被拦截为证据不足")
    _write_metrics()


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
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
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)


# ---------------------------------------------------------------- 工具
def _chain(run):
    return run["conclusion"]["real_chain"]["events"]


def _types(events):
    return [e["type"] for e in events]


def _sample_loop(run):
    chain = run["conclusion"]["real_chain"]
    if chain.get("first_tool_latency_ms") is not None:
        _SAMPLES["first_tool_latency_ms"].append(chain["first_tool_latency_ms"])
    _SAMPLES["tool_calls"].append(chain["tool_call_count"])
    if run["status"] == "completed":
        for c in run["conclusion"].get("claims") or []:
            _SAMPLES["citation"]["total"] += 1
            if c.get("evidence_ids"):
                _SAMPLES["citation"]["cited"] += 1


def _assert_chain_order(events):
    types = _types(events)
    assert types[0] == "plan.created"
    assert types[-1] == "conclusion.emitted"
    # 工具 started 必先于其 completed/failed
    open_calls = set()
    for e in events:
        if e["type"] == "tool.started":
            open_calls.add(e["payload"]["tool_call_id"])
        if e["type"] in ("tool.completed", "tool.failed"):
            assert e["payload"]["tool_call_id"] in open_calls
    assert types.index("critic.completed") < types.index("conclusion.emitted")
    return types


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


def _src_tool(name, source, kind="product"):
    counter = {"n": 0}

    def fn(state, **_args):
        counter["n"] += 1
        ev = make_evidence(state.next_ev_seq(), kind,
                           f"{name}证据{counter['n']}", source,
                           key_numbers={"n": counter["n"]}, tool=name)
        return ToolOutcome(ok=True, evidence=[ev], summary=f"{name} 第{counter['n']}条")

    return LoopTool(name, f"{name} 工具", (kind,), fn)


def _conclude_cited(state):
    ids = [e["id"] for e in state.evidence]
    return ({"verdict": "done", "conclusion": "完成",
             "claims": [{"text": "有证据支撑的断言", "evidence_ids": ids[:1]}]},
            {"passed": True, "reasons": [], "challenges": []}, "completed")


class _InstantPlanner:
    mode = "llm"

    def cost_cny(self):
        return 0.0

    def plan(self, state, reflection):
        return PlanAction(finish=True, rationale="直接出答案（测试）",
                          claims=[{"text": "无据断言", "evidence_ids": []}],
                          conclusion_text="瞬间结论")


# ---------------------------------------------------------------- 规则路径
def test_rule_analysis_chain_complete_and_cited(monkeypatch, merchant_cfg):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("multi")])
    run = run_loop_task("analysis", {"question": "车载收纳现在入场晚不晚",
                                     "market": "both", "budget_cny": 10000},
                        config=LoopConfig(mode="rule"))
    _sample_loop(run)
    assert run["status"] == "completed"
    events = _chain(run)
    types = _assert_chain_order(events)
    for t in ("plan.round", "tool.started", "tool.completed",
              "evidence.added", "reflection.round", "requery.started",
              "critic.completed", "conclusion.emitted"):
        assert t in types, t
    plan_created = events[0]["payload"]
    assert plan_created["execution_mode"] == "rule"
    assert "非 LLM 推理" in plan_created["rationale"]
    # 每轮反思带决定；补查关联原缺口
    reflections = [e for e in events if e["type"] == "reflection.round"]
    assert all(e["payload"]["decision"] for e in reflections)
    assert any(e["payload"]["decision"] == "continue_requery"
               for e in reflections)
    req = [e for e in events if e["type"] == "requery.started"][0]
    assert req["payload"]["gap"]["missing_kinds"] or req["payload"]["gap"]["blockers"]
    assert req["payload"]["origin"]["reflection_round"] >= 1
    # 结论带证据引用且断言全引用
    concl = events[-1]["payload"]
    assert concl["status"] == "concluded"
    assert concl["evidence_ids"]
    assert concl["missing"] == []
    for c in run["conclusion"]["claims"]:
        assert c["evidence_ids"], c
    assert run["conclusion"]["citation_coverage_assertive"] == 1.0
    # 工具事件字段：参数摘要/耗时/证据摘要
    started = [e for e in events if e["type"] == "tool.started"][0]
    assert started["payload"]["args_summary"]
    done = [e for e in events if e["type"] == "tool.completed"][0]
    assert done["payload"]["duration_ms"] is not None
    assert "evidence_summary" in done["payload"]


def test_rule_analysis_no_source_blocked_with_missing(monkeypatch, merchant_cfg):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("needs_key")])
    run = run_loop_task("analysis", {"question": "车载收纳现在入场晚不晚",
                                     "market": "both", "budget_cny": 10000},
                        config=LoopConfig(mode="rule"))
    _sample_loop(run)
    _SAMPLES["block"]["total"] += 1
    assert run["status"] == "blocked_by_critic"
    _SAMPLES["block"]["blocked"] += 1
    events = _chain(run)
    _assert_chain_order(events)
    concl = events[-1]["payload"]
    # 统一事件契约：结论事件 status=concluded + quality=partial；
    # 循环域裁决（run status/verdict）保持 blocked_by_critic/
    # insufficient_evidence 不变（分析域口径）
    assert concl["status"] == "concluded"
    assert concl["quality"] == "partial"
    assert concl["confidence"]["level"] == "low"
    assert concl["gaps"], "缺口节必须明示缺什么"
    assert concl["missing"], "被拦截结论必须明示缺什么"
    assert any("独立" in m or "带价" in m for m in concl["missing"])
    assert run["conclusion"]["verdict"] == "insufficient_evidence"
    assert run["conclusion"]["missing"]
    challenges = [e for e in events if e["type"] == "critic.challenge"]
    assert challenges and all(e["payload"]["detail"] for e in challenges)
    revisions = [e for e in events if e["type"] == "critic.revision"]
    assert any(e["payload"]["action"] == "block_conclusion" for e in revisions)


def test_instant_answer_blocked():
    tools = [_src_tool("t1", "src-a")]
    reflect = make_reflect_fn(["product"], tools)
    run = run_loop_custom(tools, _InstantPlanner(), reflect, _conclude_cited,
                          config=LoopConfig(mode="llm"), question="瞬间出答案测试")
    _sample_loop(run)
    _SAMPLES["block"]["total"] += 1
    assert run["status"] == "blocked_by_critic"
    _SAMPLES["block"]["blocked"] += 1
    events = _chain(run)
    types = _types(events)
    assert "tool.started" not in types  # 确实一步工具都没调
    assert "plan.round" in types and "reflection.round" in types
    concl = events[-1]["payload"]
    assert concl["status"] == "concluded"
    assert concl["quality"] == "partial"
    assert any("独立" in m for m in concl["missing"])
    assert run["conclusion"]["verdict"] == "insufficient_evidence"


def test_single_source_blocked_despite_conclude_pass():
    tools = [_src_tool("only", "src-only")]
    reflect = make_reflect_fn(["product"], tools)
    run = run_loop_custom(tools, RulePlanner(tools), reflect, _conclude_cited,
                          config=LoopConfig(mode="rule"), question="单来源测试")
    _sample_loop(run)
    _SAMPLES["block"]["total"] += 1
    assert run["status"] == "blocked_by_critic"
    _SAMPLES["block"]["blocked"] += 1
    concl = _chain(run)[-1]["payload"]
    assert concl["independent_source_count"] == 1
    assert any("独立" in m for m in concl["missing"])


def test_two_sources_pass_with_full_chain():
    tools = [_src_tool("ta", "src-a", "product"),
             _src_tool("tb", "src-b", "price")]
    reflect = make_reflect_fn(["product", "price"], tools)
    run = run_loop_custom(tools, RulePlanner(tools), reflect, _conclude_cited,
                          config=LoopConfig(mode="rule"), question="双来源测试")
    _sample_loop(run)
    assert run["status"] == "completed"
    events = _chain(run)
    _assert_chain_order(events)
    assert run["conclusion"]["evidence_ids"]
    assert run["conclusion"]["real_chain"]["first_tool_latency_ms"] is not None


def test_uncited_claim_stripped_partial():
    tools = [_src_tool("ta", "src-a", "product"),
             _src_tool("tb", "src-b", "price")]

    def conclude_mixed(state):
        ids = [e["id"] for e in state.evidence]
        return ({"verdict": "done", "conclusion": "混合断言",
                 "claims": [{"text": "有据断言", "evidence_ids": ids[:1]},
                            {"text": "编造断言", "evidence_ids": ["ev-不存在"]}]},
                {"passed": True, "reasons": [], "challenges": []}, "completed")

    reflect = make_reflect_fn(["product", "price"], tools)
    run = run_loop_custom(tools, RulePlanner(tools), reflect, conclude_mixed,
                          config=LoopConfig(mode="rule"), question="无引用剥离测试")
    _sample_loop(run)
    assert run["status"] == "completed"
    assert run["conclusion"]["result_quality"] == "partial"
    assert [c["text"] for c in run["conclusion"]["claims"]] == ["有据断言"]
    assert len(run["conclusion"]["speculations"]) == 1
    revisions = [e for e in _chain(run) if e["type"] == "critic.revision"]
    assert any(e["payload"]["action"] == "strip_uncited_claims"
               for e in revisions)


def test_support_chain_and_gate():
    run = run_loop_task("support", {"text": "我的包裹到哪了？想查一下物流"},
                        config=LoopConfig(mode="rule"))
    _sample_loop(run)
    assert run["conclusion"]["verdict"] == "draft_ready"
    events = _chain(run)
    _assert_chain_order(events)
    concl = events[-1]["payload"]
    assert concl["status"] == "concluded"
    assert concl["evidence_ids"]
    assert concl["independent_source_count"] >= 2


def test_hotspot_chain_visible():
    run = run_loop_task("hotspot", {"market": "all", "keyword": ""},
                        config=LoopConfig(mode="rule"))
    _sample_loop(run)
    events = _chain(run)
    _assert_chain_order(events)
    concl = events[-1]["payload"]
    if concl["quality"] == "partial":
        assert concl["gaps"] or concl["missing"]
    else:
        assert concl["evidence_ids"]


# ---------------------------------------------------------------- LLM 路径
def _mock_transport(script):
    calls = {"n": 0}

    def transport(messages, tools, max_tokens):
        idx = min(calls["n"], len(script) - 1)
        calls["n"] += 1
        tool_calls, content = script[idx]
        msg = {"role": "assistant", "content": content, "tool_calls": tool_calls}
        return {"id": f"mock-{calls['n']}", "model": "mock-model",
                "choices": [{"message": msg,
                             "finish_reason": "tool_calls" if tool_calls else "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50}}

    return transport


def _tc(name, cid="call-1"):
    return {"id": cid, "type": "function",
            "function": {"name": name, "arguments": "{}"}}


def test_llm_loop_chain_mode_and_citation():
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    tools = [_src_tool("ta", "src-a", "product"),
             _src_tool("tb", "src-b", "price"),
             _src_tool("tc", "src-c", "trend")]
    config = LoopConfig(max_steps=12, max_cost_cny=10.0, mode="llm")
    cfg = LLMConfig(provider="mock", base_url="http://mock", model="mock-model",
                    api_key="mock", price_in_per_1k=0.01, price_out_per_1k=0.02,
                    max_cost_cny=10.0)
    finish = json.dumps({"finish": True, "conclusion": "证据齐备",
                         "claims": [{"text": "双源证据齐备",
                                     "evidence_ids": ["ev-l1", "ev-l2"]}],
                         "reflection": "两类证据均已取得"}, ensure_ascii=False)
    # 第1轮双工具取证后仍有 trend 缺口可补 → 第2轮由规划器主动 finish
    script = [([_tc("ta", "c1"), _tc("tb", "c2")], ""), (None, finish)]
    planner = LLMPlanner(tools, "custom", config,
                         client=LLMClient(cfg, transport=_mock_transport(script)))
    planner.fallback = RulePlanner(tools)
    reflect = make_reflect_fn(["product", "price", "trend"], tools)
    run = run_loop_custom(tools, planner, reflect, _conclude_cited,
                          config=config, question="LLM 真实链路测试")
    _sample_loop(run)
    assert run["status"] == "completed"
    events = _chain(run)
    _assert_chain_order(events)
    assert events[0]["payload"]["execution_mode"] == "llm"
    rounds = [e for e in events if e["type"] == "plan.round"]
    assert rounds[0]["payload"]["tool_calls"]
    assert rounds[-1]["payload"]["finish"] is True
    assert run["conclusion"]["real_chain"]["first_tool_latency_ms"] is not None


# ---------------------------------------------------------------- 契约字段
def test_event_contract_fields(monkeypatch, merchant_cfg):
    from app.agent_events import EVENT_CONTRACT
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("multi")])
    run = run_loop_task("analysis", {"question": "车载收纳现在入场晚不晚",
                                     "market": "both", "budget_cny": 10000},
                        config=LoopConfig(mode="rule"))
    events = _chain(run)
    seen = {}
    for e in events:
        seen.setdefault(e["type"], e["payload"])
    # supervisor 专属事件（计划更新/修订、推理流、运行回执）由
    # Agent-first 路径发射，循环链路不发；其完整发射由专项契约
    # 测试覆盖。此处校验：循环链路已发事件字段齐备，且新事件均已
    # 登记契约表（无未登记事件被吞）。
    supervisor_only = {"plan.updated", "plan.revised", "reasoning.delta",
                       "reasoning.completed", "run.completed"}
    for etype in supervisor_only:
        assert etype in EVENT_CONTRACT, f"{etype} 未登记契约表"
    for etype, fields in EVENT_CONTRACT.items():
        if etype in ("critic.challenge", "critic.revision", "tool.failed"):
            continue  # 放行路径可无质疑/修正；拦截路径另测
        if etype in supervisor_only:
            continue
        assert etype in seen, etype
        for f in fields:
            assert f in seen[etype], f"{etype} 缺字段 {f}"
    # plan.round 结构化引用：基于证据与工具结果映射齐备
    pr = seen["plan.round"]
    assert "based_on_evidence_ids" in pr and "tool_result_refs" in pr
    # 脱敏：链路事件不得含敏感键
    blob = json.dumps(events, ensure_ascii=False).lower()
    for bad in ("api_key", "password", "secret", "authorization"):
        assert bad not in blob


def test_loop_hooks_events_land_in_run_event_stream(monkeypatch, merchant_cfg):
    """统一运行时：循环链路事件经 agent_events 落库，seq 保序连续。"""
    from app import agent_events, agent_run_store
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_fake_provider("multi")])
    _task_id, run_id = agent_run_store.create_task_run(
        "owner-test", {"instruction": "车载收纳现在入场晚不晚"})
    run = run_loop_task("analysis",
                        {"question": "车载收纳现在入场晚不晚", "market": "both",
                         "budget_cny": 10000, "root_run_id": run_id},
                        config=LoopConfig(mode="rule"))
    _sample_loop(run)
    evs = agent_events.list_events(run_id, after_seq=0, limit=500)
    seqs = [e["seq"] for e in evs]
    assert seqs == list(range(1, len(seqs) + 1)), "seq 必须连续保序"
    types = [e["type"] for e in evs]
    for t in ("plan.created", "plan.round", "tool.started", "tool.completed",
              "reflection.round", "requery.started", "critic.completed",
              "conclusion.emitted"):
        assert t in types, t
    concl = [e for e in evs if e["type"] == "conclusion.emitted"][-1]
    assert concl["payload"]["evidence_ids"]
    assert concl["payload"]["execution_mode"] == "rule"
    # 落库事件与链路账本同序（账本是事件流子序列；底座另有
    # run.queued/budget.updated 等自身事件交错）
    ledger_types = _types(_chain(run))
    it = iter(types)
    assert all(any(x == t for x in it) for t in ledger_types)


# ---------------------------------------------------------------- Supervisor
def _load_loops_test_module():
    spec = importlib.util.spec_from_file_location(
        "test_agent_loops_mod", BACKEND / "tests" / "test_agent_loops.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def sup_fake(client, monkeypatch):
    mod = _load_loops_test_module()
    from app import agent_supervisor as sup
    store = mod.FakeStore()
    events = mod.FakeEvents(store)
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    return mod, sup, store


def test_supervisor_loop_a_chain_events(sup_fake):
    mod, sup, store = sup_fake
    mod._seed_orders_inventory()
    store.create_run("run-chain-a", "检查订单异常并巡检库存",
                     context={"shop_id": "shop-1"})
    sup.execute_run("run-chain-a")
    evs = store.events
    types = [e["type"] for e in evs]
    plan_created = [e for e in evs if e["type"] == "plan.created"][0]
    assert plan_created["payload"]["execution_mode"] == "rule"
    assert "非 LLM 推理" in plan_created["payload"]["rationale"]
    started = [e for e in evs if e["type"] == "tool.started"]
    assert started and all(e["payload"]["args_summary"] for e in started)
    done = [e for e in evs if e["type"] == "tool.completed"]
    assert done and all(e["payload"]["duration_ms"] is not None
                        and "evidence_summary" in e["payload"] for e in done)
    assert "reflection.round" in types
    refl = [e for e in evs if e["type"] == "reflection.round"][0]
    assert refl["payload"]["decision"]
    assert "independent_source_count" in refl["payload"]
    critic = [e for e in evs if e["type"] == "critic.completed"][0]
    assert critic["payload"]["passed"] is True
    assert critic["payload"]["independent_source_count"] >= 2
    concl = [e for e in evs if e["type"] == "conclusion.emitted"][0]
    assert concl["payload"]["status"] in ("concluded", "awaiting_approval")
    assert concl["payload"]["evidence_ids"]
    assert types.index("critic.completed") < types.index("conclusion.emitted")
    _SAMPLES["tool_calls"].append(len(done))


def test_supervisor_loop_b_no_evidence_blocked(sup_fake):
    mod, sup, store = sup_fake
    store.create_run("run-chain-b", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection"})
    sup.execute_run("run-chain-b")
    evs = store.events
    concl = [e for e in evs if e["type"] == "conclusion.emitted"]
    assert concl, "证据不足也必须发出结论事件（降级 partial）"
    payload = concl[-1]["payload"]
    _SAMPLES["block"]["total"] += 1
    # 终态两档制：无证据降级为 partial 结论（无法判断），不再 blocked
    assert payload["status"] == "concluded"
    assert payload["quality"] == "partial"
    assert payload["confidence"]["level"] == "low"
    assert payload["gaps"], "缺口节必须列明缺什么"
    assert all("无法判断" in c["text"] or c["evidence_ids"]
               for c in payload["claims"]), "无证据不得产方向判断"
    _SAMPLES["block"]["blocked"] += 1
    assert payload["missing"]
    assert any("独立" in m or "证据" in m for m in payload["missing"])
    challenges = [e for e in evs if e["type"] == "critic.challenge"]
    assert challenges and all(e["payload"]["detail"] for e in challenges)
    run = store.get_run("run-chain-b")
    # 新口径：证据不足先诊断+自动修复，修不齐降级 partial 结论收尾
    # （completed/partial + 缺口节 + 行动卡），不无限等待、不假成功。
    assert run["status"] == "completed"
    assert run.get("result_quality") == "partial"
    types = [e["type"] for e in evs]
    assert "evidence.gap_diagnosed" in types
    assert "evidence.action_required" in types
    assert payload.get("repair_attempts") is not None
    assert payload.get("next_actions")
    _SAMPLES["tool_calls"].append(
        len([e for e in evs if e["type"] == "tool.completed"]))


def test_supervisor_http_first_tool_latency(client):
    """真实事件流口径：run.started→首个 tool.started 延迟实测。"""
    spec = importlib.util.spec_from_file_location(
        "test_agent_acceptance_mod",
        BACKEND / "tests" / "test_agent_acceptance.py")
    acc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(acc)
    task, _elapsed = acc._create(client, {
        "instruction": "判断宠物喂食器是否适合进入",
        "context": {"domain": "selection",
                    "selection": {"cost_cny": 45, "price_cny": 129}}})
    run = acc._wait_status(client, task["run_id"],
                           {"waiting_approval", "completed", "waiting_input",
                            "failed"})
    evs = [e["data"] for e in acc._events(client, task["run_id"])]
    started = [e for e in evs if e["type"] == "run.started"]
    tools = [e for e in evs if e["type"] == "tool.started"]
    assert started and tools
    t0 = datetime.fromisoformat(started[0]["occurred_at"])
    t1 = datetime.fromisoformat(tools[0]["occurred_at"])
    latency = (t1 - t0).total_seconds() * 1000
    assert latency >= 0
    _SAMPLES["first_tool_latency_ms"].append(round(latency, 1))
    _SAMPLES["tool_calls"].append(
        len([e for e in evs if e["type"] == "tool.completed"]))
    concl = [e for e in evs if e["type"] == "conclusion.emitted"]
    assert concl and concl[-1]["payload"]["execution_mode"] in ("rule", "llm")
    if run.get("result_quality") in ("verified", "partial"):
        assert concl[-1]["payload"]["evidence_ids"]
        for c in concl[-1]["payload"]["claims"]:
            _SAMPLES["citation"]["total"] += 1
            if c["evidence_ids"]:
                _SAMPLES["citation"]["cited"] += 1
