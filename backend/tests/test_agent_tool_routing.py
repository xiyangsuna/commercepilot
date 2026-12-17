"""工具调用优化（线3）测试：语义路由/历史加权/参数修复/并行/压缩/预算/测量。

硬标准：
- 语义路由命中率优于首个候选基线；历史成功率加权可改变排序；
  冷启动先验明示（cold_start + 样本量）。
- 参数：schema 前置校验、字符串数字/枚举确定性修复、商家记忆填参
  明示来源、模型修复注入点、修复轮次 ≤2。
- 并行：commit 永不入并行组；单飞去重；结果保序；控制异常上抛。
- 压缩：压缩率 <1、关键字段保留率=1、溯源字段（来源/时间/哈希）
  不丢、原文 blob 可回查。
- 预算：总量不超、缺口步骤分得更多、保底 1。
- 集成：通用执行发出 tool.routed/tool.budget_allocated/
  tool.parallel_started/tool.args_repaired 事件，证据硬门不变。
"""
import threading
import time

import pytest

from app import agent_tool_routing as routing
from app import agent_supervisor as sup
from app.agent_dto import Plan, PlanStep
from app.tools_robust import ToolSpec, register_tool


@pytest.fixture(autouse=True)
def _db_ready(tmp_path, monkeypatch):
    # conftest 的 _base_env 由 client 等夹具触发；本文件直用 db 的用例
    # 依赖其初始化（与 test_agent_memory 同口径：db 已由会话夹具就绪时
    # ensure_schema 幂等）。这里只保证路由表可建。
    routing.ensure_schema()


# ---------------------------------------------------------------- 路由

def test_rank_tools_semantic_hit_and_method_labeled():
    ranked = routing.rank_tools(
        "帮我测算利润毛利率",
        ["search_hotspots", "calc_profit", "list_data_sources"])
    assert ranked["ranked"][0]["tool"] == "calc_profit"
    assert "semantic_router_pattern" in ranked["method"]
    top = ranked["ranked"][0]
    assert top["semantic"] >= 0 and top["tags"]
    assert "profit" in top["tags"]


def test_rank_tools_history_weighting_changes_order():
    cands = ["search_hotspots", "list_data_sources"]
    cold = routing.rank_tools("看看数据源", cands, history={
        "search_hotspots": {"success_rate": 0.5, "calls": 0, "cold_start": True},
        "list_data_sources": {"success_rate": 0.5, "calls": 0, "cold_start": True}})
    assert cold["ranked"][0]["cold_start"] is True
    # 历史：search_hotspots 高成功率时分数被抬升（同查询下相对分差缩小/反超）
    warm = routing.rank_tools("看看数据源", cands, history={
        "search_hotspots": {"success_rate": 0.98, "calls": 50, "cold_start": False},
        "list_data_sources": {"success_rate": 0.1, "calls": 50, "cold_start": False}})
    scores = {r["tool"]: r["score"] for r in warm["ranked"]}
    cold_scores = {r["tool"]: r["score"] for r in cold["ranked"]}
    assert scores["search_hotspots"] > cold_scores["search_hotspots"]
    assert scores["list_data_sources"] < cold_scores["list_data_sources"]


def test_history_stats_cold_start_prior_and_recording():
    stats = routing.tool_history_stats(["never_called_tool_x"])
    s = stats["never_called_tool_x"]
    assert s["cold_start"] is True and s["calls"] == 0
    assert s["success_rate"] == pytest.approx(0.5)
    routing.record_tool_outcome("run-hist", "s1", "hist_tool", True,
                                schema_ok=True, args={"a": 1})
    routing.record_tool_outcome("run-hist", "s1", "hist_tool", False,
                                schema_ok=False, args={"a": 2})
    s2 = routing.tool_history_stats(["hist_tool"])["hist_tool"]
    assert s2["calls"] >= 2 and s2["cold_start"] is False
    assert 0 < s2["success_rate"] < 1


# ---------------------------------------------------------------- 参数

def test_prepare_args_deterministic_repair():
    prep = routing.prepare_args(
        "calc_profit", {"price_cny": "59.9元", "cost_cny": "21"})
    assert prep["first_try_ok"] is False
    assert prep["ok"] is True
    assert prep["args"]["price_cny"] == pytest.approx(59.9)
    assert prep["args"]["cost_cny"] == pytest.approx(21.0)
    assert 1 <= len(prep["repair_rounds"]) <= 2


def test_prepare_args_enum_case_repair():
    prep = routing.prepare_args(
        "analyze_selection", {"keyword": "宠物饮水机", "market": "BOTH"})
    assert prep["ok"] is True
    assert prep["args"]["market"] == "both"


def test_prepare_args_first_try_ok_untouched():
    prep = routing.prepare_args(
        "calc_profit", {"price_cny": 39.9, "cost_cny": 15.5})
    assert prep["first_try_ok"] is True and prep["ok"] is True
    assert prep["repair_rounds"] == []


def test_prepare_args_model_fixer_injection():
    def fixer(tool, args, errors):
        return {"name": "补齐品牌"}
    prep = routing.prepare_args("get_brand", {}, model_fixer=fixer)
    assert prep["ok"] is True
    assert prep["args"]["name"] == "补齐品牌"
    fixes = [f for r in prep["repair_rounds"] for f in r["fixes"]]
    assert any(f["fix"] == "model_repair" for f in fixes)


def test_fill_args_from_memory_with_source():
    import uuid
    from app import agent_memory
    owner = f"op-{uuid.uuid4().hex[:8]}"  # 唯一 owner 防同键去重跨轮污染
    w = agent_memory.write_memory(
        owner, "cost", "进价成本 18.5 元", value=18.5,
        source_kind="correction")
    assert w["written"], w
    out = routing.fill_args_from_memory(
        "calc_profit", {"price_cny": 59.9}, owner_id=owner,
        query="成本 进价")
    assert out["filled"], out
    f = out["filled"][0]
    assert f["source"] == "merchant_memory" and f["memory_id"]
    assert out["args"]["cost_cny"] == pytest.approx(18.5)


def test_validate_args_reports_missing_and_type():
    spec = routing._spec_of("calc_profit")
    errors = routing.validate_args(spec, {"price_cny": "x"})
    assert any("cost_cny" in e for e in errors)
    assert any("price_cny" in e for e in errors)


# ---------------------------------------------------------------- 并行

def test_parallel_groups_commit_never_grouped():
    register_tool(ToolSpec(name="t_read_a", fn=lambda: {"ok": 1},
                           description="只读A", side_effect="read"))
    register_tool(ToolSpec(name="t_write_b", fn=lambda: {"ok": 1},
                           description="写B", side_effect="commit",
                           idempotent=True))
    groups = routing.parallel_groups([
        {"tool": "t_read_a", "args": {}},
        {"tool": "t_write_b", "args": {}},
        {"tool": "t_read_a", "args": {"x": 1}}])
    assert [len(g) for g in groups] == [1, 1, 1]
    assert groups[1][0]["tool"] == "t_write_b"


def test_execute_parallel_single_flight_and_order():
    calls_count = {"n": 0}
    lock = threading.Lock()

    def runner(call):
        with lock:
            calls_count["n"] += 1
        time.sleep(0.02)
        return {"ok": True, "tool": call["tool"], "i": call["args"]["i"]}

    calls = [{"tool": "x", "args": {"i": 1}},
             {"tool": "y", "args": {"i": 2}},
             {"tool": "x", "args": {"i": 1}}]
    results = routing.execute_parallel(calls, runner)
    assert [r["i"] for r in results] == [1, 2, 1]
    assert calls_count["n"] == 2  # 单飞去重：重复调用只执行一次
    assert results[2].get("deduped") is True


def test_execute_parallel_error_isolated():
    def runner(call):
        if call["tool"] == "bad":
            raise RuntimeError("boom")
        return {"ok": True, "tool": call["tool"]}

    results = routing.execute_parallel(
        [{"tool": "good", "args": {}}, {"tool": "bad", "args": {}}], runner)
    assert results[0]["ok"] is True
    assert results[1]["ok"] is False and "boom" in results[1]["error"]


# ---------------------------------------------------------------- 压缩

def test_compress_result_provenance_and_roundtrip():
    value = {"source": "search_hotspots",
             "fetched_at": "2026-12-16T12:00:00+00:00",
             "content_hash": "deadbeef", "is_demo": False, "total": 300,
             "items": [{"id": i, "title": f"热点{i}", "score": i,
                        "url": f"https://example.com/{i}",
                        "summary": "长文本" * 50} for i in range(300)]}
    comp = routing.compress_result("search_hotspots", value, run_id="run-c")
    assert comp["compression_ratio"] < 0.5
    assert comp["key_retention"] == 1.0
    assert comp["provenance_retained"] is True
    assert comp["compressed"]["source"] == "search_hotspots"
    assert comp["compressed"]["content_hash"] == "deadbeef"
    assert comp["compressed"]["fetched_at"] == "2026-12-16T12:00:00+00:00"
    raw = routing.fetch_result_blob(comp["blob_id"])
    assert raw["total"] == 300 and len(raw["items"]) == 300


# ---------------------------------------------------------------- 预算

def test_allocate_budget_gap_weighted_and_capped():
    steps = [
        {"step_id": "s1", "allowed_tools": ["a"], "required_evidence": []},
        {"step_id": "s2", "allowed_tools": ["b", "c"],
         "required_evidence": ["b", "c"]},
    ]
    out = routing.allocate_budget(
        steps, total_tool_calls=10,
        evidence_gap={"missing_kinds": ["b", "c"]},
        history={"a": {"success_rate": 0.9}, "b": {"success_rate": 0.5},
                 "c": {"success_rate": 0.5}})
    alloc = {a["step_id"]: a["tool_calls"] for a in out["allocations"]}
    assert sum(alloc.values()) <= 10
    assert alloc["s1"] >= 1 and alloc["s2"] > alloc["s1"]
    assert out["method"]


def test_allocate_budget_scarce_total():
    steps = [{"step_id": f"s{i}", "allowed_tools": ["a"],
              "required_evidence": []} for i in range(5)]
    out = routing.allocate_budget(steps, total_tool_calls=2, history={})
    assert out["allocated"] == 2


# ---------------------------------------------------------------- 测量

def test_measure_tool_metrics_improvement():
    m = routing.measure_tool_metrics()
    assert m["task_set_size"] >= 8
    assert m["after"]["selection_hit_rate"] >= m["before"]["selection_hit_rate"]
    assert m["after"]["param_first_try_rate"] > m["before"]["param_first_try_rate"]
    assert m["after"]["avg_calls_per_task"] <= m["before"]["avg_calls_per_task"]
    assert m["compression"]["provenance_retained"] is True
    assert m["compression"]["key_retention"] == 1.0
    assert m["parallel"]["speedup"] > 1.0


# ---------------------------------------------------------------- 集成

class _FakeEvents:
    def __init__(self):
        self.events = []
        self._lock = threading.RLock()

    def emit(self, run_id, etype, payload=None, step_id=None, agent_role=None):
        with self._lock:
            self.events.append({"type": etype, "payload": payload or {},
                                "step_id": step_id, "agent_role": agent_role})
        return {"type": etype}


class _FakeStore:
    def __init__(self, run):
        self.runs = {run["id"]: run}
        self.evidence = []
        self.artifacts = []
        self.checkpoints = {}
        self._lock = threading.RLock()
        self._n = 0

    def get_run(self, run_id):
        r = self.runs.get(run_id)
        return dict(r) if r else None

    def is_cancel_requested(self, run_id):
        return False

    def is_pause_requested(self, run_id):
        return False

    def reserve_budget(self, run_id, credits=0.0, steps=0, tool_calls=0):
        return True

    def save_checkpoint(self, run_id, kind, payload):
        self.checkpoints[(run_id, kind)] = payload

    def load_checkpoint(self, run_id, kind):
        return {"payload": self.checkpoints.get((run_id, kind)) or {}}

    def add_evidence(self, run_id, ev, event_payload=None):
        with self._lock:
            self._n += 1
            ev_id = f"ev-{self._n}"
        self.evidence.append({"id": ev_id, "run_id": run_id, **ev})
        return ev_id

    def create_artifact(self, run_id, kind, content, evidence_ids,
                        business_ref=None, event_payload=None):
        art = {"id": f"art-{len(self.artifacts) + 1}", "kind": kind}
        self.artifacts.append(art)
        return art

    def list_evidence(self, run_id):
        return [e for e in self.evidence if e.get("run_id") == run_id]

    def get_tool_execution(self, key):
        return None

    def finish_tool_execution(self, key, status, result=None, external_ref=""):
        return None


def test_generic_execution_routing_parallel_budget_events(monkeypatch):
    register_tool(ToolSpec(
        name="t_hot", description="检索热点话题趋势证据",
        fn=lambda market="all", limit=5: {"items": [{"id": 1}],
                                          "source": "t_hot",
                                          "fetched_at": "2026-12-16T00:00:00+00:00"},
        side_effect="read",
        input_schema={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["all", "domestic"]},
            "limit": {"type": "integer"}}, "required": []}))
    register_tool(ToolSpec(
        name="t_src", description="盘点数据源连接状态",
        fn=lambda: {"sources": ["a"], "source": "t_src"},
        side_effect="read"))
    run = {"id": "run-route-1", "run_id": "run-route-1",
           "instruction": "看看热点和数据源", "goal": "看看热点和数据源",
           "status": "running", "run_status": "running",
           "context": {}, "constraints": {},
           "budget": {"max_steps": 12, "max_wall_seconds": 300,
                      "max_credits": 3.0, "max_tool_calls": 40},
           "authorized_tools": ["t_hot", "t_src"]}
    store, events = _FakeStore(run), _FakeEvents()
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    plan = Plan(goal="看看热点和数据源", scope={"domain": "general"},
                steps=[PlanStep(step_id="gather", title="取证",
                                agent_role="Supervisor",
                                allowed_tools=["t_src", "t_hot"],
                                expected_output="热点与数据源证据",
                                required_evidence=["t_hot"])])
    ctx = sup._Ctx(run, plan, {})
    result = sup._execute_generic(run, plan, ctx)
    types = [e["type"] for e in events.events]
    assert "tool.budget_allocated" in types
    assert "tool.routed" in types
    assert "tool.parallel_started" in types
    assert types.count("tool.completed") >= 2
    routed = next(e for e in events.events if e["type"] == "tool.routed")
    assert routed["payload"]["ranked"][0]["tool"] == "t_hot"
    # 证据硬门：两工具证据均落点且带哈希
    assert len(store.evidence) >= 2
    assert all(e.get("content_hash") for e in store.evidence
               if e.get("source") in ("t_hot", "t_src"))
    assert result["result_quality"] in ("verified", "insufficient_evidence")


def test_call_tool_args_repaired_event(monkeypatch):
    register_tool(ToolSpec(
        name="t_profit", description="利润测算毛利率",
        fn=lambda price_cny, cost_cny: {"profit": price_cny - cost_cny,
                                        "source": "t_profit"},
        side_effect="read",
        input_schema={"type": "object", "properties": {
            "price_cny": {"type": "number"},
            "cost_cny": {"type": "number"}},
            "required": ["price_cny", "cost_cny"]}))
    run = {"id": "run-route-2", "run_id": "run-route-2",
           "instruction": "测算利润", "goal": "测算利润",
           "status": "running", "run_status": "running",
           "context": {}, "constraints": {},
           "budget": {"max_tool_calls": 40},
           "authorized_tools": ["t_profit"]}
    store, events = _FakeStore(run), _FakeEvents()
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    plan = Plan(goal="测算利润", steps=[
        PlanStep(step_id="calc", agent_role="Supervisor",
                 allowed_tools=["t_profit"], expected_output="利润")])
    ctx = sup._Ctx(run, plan, {})
    ctx.begin_step("calc")
    res = ctx.call_tool("calc", "t_profit",
                        {"price_cny": "59.9元", "cost_cny": "21"})
    assert res.ok and res.value["profit"] == pytest.approx(38.9)
    types = [e["type"] for e in events.events]
    assert "tool.args_repaired" in types
    completed = next(e for e in events.events if e["type"] == "tool.completed")
    assert completed["payload"]["param_first_try_ok"] is False
    assert completed["payload"]["compression"]["provenance_retained"] is True
