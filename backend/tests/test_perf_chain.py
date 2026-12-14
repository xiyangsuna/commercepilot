"""perf-2026-12-14 性能与链路保运转回归测试。

覆盖：
1. 价格源并行拉取（多源耗时 ≈ 最慢单源而非串行累加）+ 单源超时降级。
2. 选品结果缓存：新鲜命中不重算、过期先出旧数据后台刷新、force_refresh 重算。
3. 热点列表缓存：TTL 内复用、invalidate 后重算。
4. 自主循环墙钟上限：触发 wall_clock_timeout 诚实停。
5. 链路自检端点：admin 可用且结构完整、operator 403。
6. 桥接源头回退：源头不可达时 submit_preferred 回退文件队列。
"""
import time

import pytest

from app.sources import domestic_price
from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
              "LLM_API_KEY", "MUSE_BRIDGE", "SHOPME_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()


class _FakeProvider(DomesticPriceProvider):
    def __init__(self, name, delay=0.0, items=None, exc=None):
        self.name = name
        self.delay = delay
        self.items = items or []
        self.exc = exc

    def search(self, keyword, platform=None, limit=20):
        if self.delay:
            time.sleep(self.delay)
        if self.exc:
            raise self.exc
        return list(self.items)

    def detail(self, product_id=None, url=None, platform=None):
        return {}

    def health(self):
        return {"status": "ok"}


def _item(pid, title="测试商品", price=99.0):
    return {"product_id": pid, "title": title, "price_cny": price,
            "currency": "CNY", "platform": "taobao", "url": f"https://x/{pid}",
            "sales": None, "shop": "s1", "fetched_at": "2026-12-14T00:00:00Z",
            "is_demo": False, "price_note": "", "source": "fake"}


# --------------------------------------------------------------- 1. 并行拉源
def test_providers_fetch_in_parallel(monkeypatch):
    providers = [_FakeProvider(f"p{i}", delay=0.4, items=[_item(f"id{i}", f"商品{i}")])
                 for i in range(3)]
    monkeypatch.setattr(domestic_price, "PROVIDERS", providers)
    t0 = time.perf_counter()
    res = domestic_price.search_with_fallback("测试", limit=20)
    elapsed = time.perf_counter() - t0
    assert len(res["items"]) == 3
    assert elapsed < 1.0, f"并行应接近单源耗时 0.4s，实际 {elapsed:.2f}s（串行需 1.2s）"
    assert {s["source"] for s in res["source_status"]} == {"p0", "p1", "p2"}
    assert all(s["status"] == "ok" for s in res["source_status"])


def test_slow_provider_times_out_and_degrades(monkeypatch):
    monkeypatch.setenv("CP_PROVIDER_TIMEOUT_S", "1")
    providers = [
        _FakeProvider("fast", delay=0.05, items=[_item("a", "快商品")]),
        _FakeProvider("slow", delay=5.0, items=[_item("b", "慢商品")]),
        _FakeProvider("slow2", delay=5.0, items=[_item("c", "慢商品2")]),
        _FakeProvider("nokey", exc=ProviderUnavailable("needs_key", "需配置")),
    ]
    monkeypatch.setattr(domestic_price, "PROVIDERS", providers)
    t0 = time.perf_counter()
    res = domestic_price.search_with_fallback("测试", limit=20)
    elapsed = time.perf_counter() - t0
    # 全局截止 1s：两个慢源的超时不得串行叠加成 2s+
    assert elapsed < 2.0, f"慢源应按全局截止超时降级，实际 {elapsed:.2f}s"
    assert [i["product_id"] for i in res["items"]] == ["a"]
    by_source = {s["source"]: s for s in res["source_status"]}
    assert by_source["fast"]["status"] == "ok"
    assert by_source["slow"]["status"] == "unreachable"
    assert by_source["slow2"]["status"] == "unreachable"
    assert by_source["nokey"]["status"] == "needs_key"


# --------------------------------------------------------------- 2. 选品缓存
def test_selection_cache_hit_stale_and_force(monkeypatch):
    from app.services import selection

    calls = {"n": 0}

    def fake_real(keyword, market, budget_cny, w, **kw):
        calls["n"] += 1
        return {"keyword": keyword, "candidates": [], "n": calls["n"]}

    monkeypatch.setattr(selection, "_analyze_real", fake_real)
    selection._result_cache.clear()

    r1 = selection.analyze("缓存测试词", "both", 10000)
    assert r1["cache"]["hit"] is False and calls["n"] == 1

    r2 = selection.analyze("缓存测试词", "both", 10000)
    assert r2["cache"]["hit"] is True and r2["cache"]["stale"] is False
    assert calls["n"] == 1, "新鲜期内不应重算"
    assert r2["n"] == 1

    # 把缓存时间拨到过期但未超陈旧上限：先出旧数据 + 后台刷新
    key = selection._cache_key("缓存测试词", "both", 10000,
                               selection.normalize_weights(dict(selection.DEFAULT_WEIGHTS)))
    computed_at, result = selection._result_cache[key]
    selection._result_cache[key] = (computed_at - 300, result)
    r3 = selection.analyze("缓存测试词", "both", 10000)
    assert r3["cache"]["stale"] is True and r3["cache"]["refreshing"] is True
    assert r3["n"] == 1, "过期应先出旧结果"
    deadline = time.time() + 5
    while time.time() < deadline and calls["n"] < 2:
        time.sleep(0.05)
    assert calls["n"] == 2, "后台刷新应完成重算"
    r4 = selection.analyze("缓存测试词", "both", 10000)
    assert r4["cache"]["stale"] is False and r4["n"] == 2

    r5 = selection.analyze("缓存测试词", "both", 10000, force_refresh=True)
    assert r5["cache"]["hit"] is False and calls["n"] == 3


def test_selection_cold_compute_single_flight(monkeypatch):
    """并发同词冷查只拉源一次，其余等待复用（防首屏重复查询叠加）。"""
    import threading

    from app.services import selection

    calls = {"n": 0}

    def slow_real(keyword, market, budget_cny, w, **kw):
        calls["n"] += 1
        time.sleep(0.6)
        return {"keyword": keyword, "candidates": [], "n": calls["n"]}

    monkeypatch.setattr(selection, "_analyze_real", slow_real)
    selection._result_cache.clear()
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(selection.analyze("单飞测试词", "both", 10000)))
        for _ in range(4)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    elapsed = time.perf_counter() - t0
    assert calls["n"] == 1, f"并发冷查应单飞，实际计算 {calls['n']} 次"
    assert len(results) == 4 and all(r["n"] == 1 for r in results)
    assert elapsed < 2.0


# --------------------------------------------------------------- 3. 热点缓存
def test_hotspots_cache_reuse_and_invalidate():
    from app.services import hotspots

    hotspots.invalidate_hotspots_cache()
    a = hotspots.list_hotspots("all", 1, 5)
    b = hotspots.list_hotspots("all", 1, 5)
    assert a["data_time"] == b["data_time"], "TTL 内应复用同一全量结果"
    assert a["total"] == b["total"] and a["total"] > 0
    hotspots.invalidate_hotspots_cache()
    c = hotspots.list_hotspots("all", 1, 5)
    assert c["data_time"] >= a["data_time"]


# --------------------------------------------------------------- 4. 墙钟上限
def test_loop_wall_clock_cap_stops():
    from app.agents.loop_engine import (LoopConfig, LoopTool, ToolOutcome,
                                        make_evidence, make_reflect_fn,
                                        run_loop_custom)

    def slow_fn(state, **_args):
        time.sleep(0.3)
        ev = make_evidence(state.next_ev_seq(), "product", "慢证据", "src-x",
                           key_numbers={"n": state.steps}, tool="slow")
        return ToolOutcome(ok=True, evidence=[ev], summary="慢")

    class Stubborn:
        mode = "rule"

        def cost_cny(self):
            return 0.0

        def plan(self, state, reflection):
            from app.agents.loop_engine import PlanAction
            return PlanAction(finish=False, tool_calls=[("slow", {})],
                              rationale="测试")

    def conclude_ok(state):
        return ({"verdict": "done"}, {"passed": True, "reasons": []}, "completed")

    tools = [LoopTool("slow", "慢工具", ("product", "price"), slow_fn)]
    reflect = make_reflect_fn(["product", "price"], tools)
    t0 = time.perf_counter()
    run = run_loop_custom(tools, Stubborn(), reflect, conclude_ok,
                          config=LoopConfig(max_steps=12, mode="rule",
                                            max_wall_seconds=0.5),
                          question="墙钟上限测试")
    elapsed = time.perf_counter() - t0
    assert run["stop_reason"] == "wall_clock_timeout"
    assert run["steps"] < 12
    assert elapsed < 5, "墙钟上限应及时停，不跑满步数预算"


# --------------------------------------------------------------- 5. 链路自检端点
def test_chain_health_endpoint_admin(client):
    r = client.get("/api/observability/chain-health")
    assert r.status_code == 200, r.text[:300]
    data = r.json()
    assert "checked_at" in data and "ok" in data
    for name in ("bridge", "tools", "last_run", "llm"):
        assert name in data["checks"], f"缺自检项 {name}"
    assert data["checks"]["tools"]["registered"] > 0

    r2 = client.post("/api/observability/chain-health/run")
    assert r2.status_code == 200
    assert r2.json()["checked_at"] >= data["checked_at"]


def test_chain_health_endpoint_operator_forbidden(operator_client):
    r = operator_client.get("/api/observability/chain-health")
    assert r.status_code == 403


# --------------------------------------------------------------- 5b. 关键词提取
def test_extract_keyword_ignores_instruction_phrases():
    """规则模式链路修复：指令套话不得被误当品类词（曾致零证据）。"""
    from app.services.analysis import extract_keyword

    assert extract_keyword(
        "车载收纳用品现在值得入场吗？请基于真实竞品价格与需求证据给出结论") == "车载收纳用品"
    assert extract_keyword("宠物智能喂食器现在入场晚不晚") == "宠物智能喂食器"
    assert extract_keyword("防晒衣值得做吗") == "防晒衣"
    assert extract_keyword("帮我看看露营折叠椅有没有市场") == "露营折叠椅"
    assert extract_keyword("智能手表定价多少合适") == "智能手表"


# --------------------------------------------------------------- 6. 源头回退
def test_bridge_falls_back_to_file_queue(monkeypatch):
    from app.agents import muse_bridge

    monkeypatch.setenv("MUSE_BRIDGE", "1")
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_TOKEN", "test-token")
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(muse_bridge, "source_status",
                        lambda force=False, transport=None: {
                            "configured": True, "healthy": False,
                            "base_url": "http://127.0.0.1:9/v1",
                            "latency_ms": None, "error": "unreachable"})
    called = {}

    def fake_submit(messages, tools=None, max_tokens=None, model=None,
                    timeout_s=None, poll_s=2.0):
        called["file_queue"] = True
        return {"content": "ok", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(muse_bridge, "submit", fake_submit)
    raw, transport_used = muse_bridge.submit_preferred(
        [{"role": "user", "content": "hi"}])
    assert called.get("file_queue") is True
    assert transport_used == "file-queue"
    assert raw["content"] == "ok"
