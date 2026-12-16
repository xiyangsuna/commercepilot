"""数据拉取集成与真实性硬门测试（crawl4ai 借用 + browser-use 模式）。

真实抓取路径：本机未装 crawl4ai 时标 needs_config（已由用例证明）；
逻辑层（抽取/robots/限流/缓存/硬门/浏览器规划）以 fake fetcher 与
FakeDriver 全覆盖。硬门回归：无证据不结论、单抽取源不 go、抽取+
直连交叉放行、数字可溯源。
"""
import hashlib
import inspect
import sys

import pytest

from app import browser_tools as bt
from app import config
from app.sources import crawl4ai_source as c4
from app.sources import evidence_truth as truth
from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable

PAGE_URL = "https://example.com/rank/pet"
SEARCH_TPL = "https://example.com/search?q={keyword}"


@pytest.fixture()
def c4_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "c4.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.setenv("CRAWL4AI_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.setenv("CRAWL4AI_SEARCH_URL_TEMPLATES", SEARCH_TPL)
    monkeypatch.delenv("CRAWL4AI_ENABLED", raising=False)
    from app import db
    db.init_db()
    return monkeypatch


def _payload(url=PAGE_URL, extracted=None, markdown=None):
    return {
        "html": "<html><body>榜单</body></html>",
        "markdown": markdown if markdown is not None else "# 宠物榜单\n宠物智能喂食器 ¥199\n",
        "extracted": extracted if extracted is not None else [
            {"title": "宠物智能喂食器 自动定时款", "price_text": "¥199.00",
             "url": "https://example.com/item/1?token=secret123&from=rank",
             "shop": "宠物旗舰店"},
            {"title": "宠物智能喂食器 大容量款", "price_text": "1,299元",
             "url": "https://example.com/item/2", "shop": "宠物旗舰店"},
        ],
        "final_url": url, "status_code": 200,
    }


class FakeFetcher:
    def __init__(self, payload=None, exc=None):
        self.payload = payload
        self.exc = exc
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if self.exc:
            raise self.exc
        p = dict(self.payload or _payload(url))
        p["final_url"] = url
        return p


def _provider(fetcher=None, robots="", **kw):
    return c4.Crawl4AIProvider(
        fetcher=fetcher or FakeFetcher(),
        robots_fetcher=lambda url: robots,
        sleeper=kw.pop("sleeper", lambda s: None),
        clock=kw.pop("clock", lambda: 1000.0), **kw)


# ---------------------------------------------------------------- 抽取纯函数

def test_structured_extraction_carries_provenance():
    payload = _payload()
    items = c4.extract_items_from_payload(payload, PAGE_URL,
                                          fetched_at="2026-12-16T10:00:00+00:00")
    assert len(items) == 2
    it = items[0]
    assert it["price_cny"] == 199.0
    assert items[1]["price_cny"] == 1299.0
    assert it["truth_tier"] == "web_extracted"
    assert it["truth_tier_label"] == "网页抽取·待核验"
    ext = it["extraction"]
    assert ext["source_url"] == PAGE_URL
    assert ext["fetched_at"] == "2026-12-16T10:00:00+00:00"
    assert ext["content_hash"] == hashlib.sha256(
        payload["markdown"].encode()).hexdigest()
    assert ext["extraction_confidence"] == 0.8
    assert ext["extraction_method"] == "网页抽取·待核验"
    assert ext["extractor"] == "crawl4ai:JsonCssExtractionStrategy"
    assert "token" not in it["url"]  # 敏感查询参数已脱敏
    assert "网页抽取·待核验" in it["price_note"]


def test_markdown_fallback_lower_confidence():
    payload = _payload(extracted=[], markdown=(
        "# 榜单\n[宠物智能喂食器 自动款](https://example.com/item/9) ¥259.00\n"))
    items = c4.extract_items_from_payload(payload, PAGE_URL)
    assert len(items) == 1
    assert items[0]["price_cny"] == 259.0
    assert items[0]["extraction"]["extraction_confidence"] == 0.45
    assert items[0]["extraction"]["extractor"] == "crawl4ai:markdown_fallback"


def test_parse_price_and_redaction():
    assert c4.parse_price("¥1,299.50") == 1299.5
    assert c4.parse_price("到手价 88元") == 88.0
    assert c4.parse_price("价格面议") is None
    assert c4.parse_price(None) is None
    assert "13812345678" not in c4.redact_text("客服电话 13812345678 咨询")
    assert "a@b.com" not in c4.redact_text("邮箱 a@b.com")
    assert c4.sanitize_url("https://example.com/x?token=t1&kw=pet") == \
        "https://example.com/x?kw=pet"


# ---------------------------------------------------------------- Provider 门

def test_extract_page_happy_and_cache(c4_env):
    fetcher = FakeFetcher()
    p = _provider(fetcher)
    out = p.extract_page(PAGE_URL)
    assert len(out["items"]) == 2
    assert out["from_cache"] is False
    assert out["content_hash"]
    out2 = p.extract_page(PAGE_URL)
    assert out2["from_cache"] is True
    assert out2["data_time"] == out["data_time"]
    assert len(fetcher.calls) == 1  # 第二次走落库缓存，未真抓
    assert out2["items"][0]["from_cache"] is True


def test_needs_config_without_allowlist(c4_env, monkeypatch):
    monkeypatch.delenv("CRAWL4AI_ALLOWLIST_DOMAINS", raising=False)
    p = _provider()
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page(PAGE_URL)
    assert ei.value.reason_code == "needs_config"
    st = config.crawl4ai_status()
    assert st["configured"] is False
    assert any("ALLOWLIST" in m for m in st["missing"])


def test_needs_config_package_missing(c4_env, monkeypatch):
    # 模拟真实 import 失败（与环境是否装包无关）：sys.modules 注入 None
    # 使 find_spec/import 均失败，包探测（config 与 provider 两处）须同报未就绪
    monkeypatch.setitem(sys.modules, "crawl4ai", None)
    assert c4.package_available() is False
    assert config.crawl4ai_status()["package_available"] is False
    p = c4.Crawl4AIProvider()  # 无 fake fetcher → 走真实包就绪门
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物喂食器")
    assert ei.value.reason_code == "needs_config"
    assert p.health()["status"] == "needs_config"


def test_allowlist_and_private_ip_blocked(c4_env):
    p = _provider()
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page("https://evil.com/rank")
    assert ei.value.reason_code == "blocked_url"
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page("https://127.0.0.1/admin")
    assert ei.value.reason_code == "blocked_url"
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page("ftp://example.com/x")
    assert ei.value.reason_code == "blocked_url"


def test_robots_disallow_blocks(c4_env):
    p = _provider(robots="User-agent: *\nDisallow: /\n")
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page(PAGE_URL)
    assert ei.value.reason_code == "robots_disallowed"


def test_robots_crawl_delay_rate_limit(c4_env):
    sleeps = []
    now = [1000.0]

    def sleeper(s):
        sleeps.append(s)
        now[0] += s

    p = _provider(robots="User-agent: *\nCrawl-delay: 5\n",
                  sleeper=sleeper, clock=lambda: now[0])
    p.extract_page(PAGE_URL)
    p.extract_page("https://example.com/rank/pet2")
    assert sleeps and max(sleeps) >= 4.9  # 第二页同域间隔按 Crawl-delay 5s


def test_login_and_captcha_wall_refused(c4_env):
    p = _provider(FakeFetcher(_payload(
        extracted=[], markdown="请登录后查看完整榜单")))
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page(PAGE_URL)
    assert ei.value.reason_code == "login_wall"

    p2 = _provider(FakeFetcher(_payload(
        extracted=[], markdown="请完成滑动验证后继续")))
    with pytest.raises(c4.Crawl4AIError) as ei:
        p2.extract_page(PAGE_URL)
    assert ei.value.reason_code == "captcha_wall"


def test_search_via_template_and_cache(c4_env):
    fetcher = FakeFetcher()
    p = _provider(fetcher)
    items = p.search("宠物喂食器")
    assert len(items) == 2
    assert fetcher.calls == ["https://example.com/search?q=%E5%AE%A0%E7%89%A9%E5%96%82%E9%A3%9F%E5%99%A8"]
    items2 = p.search("宠物喂食器")
    assert len(items2) == 2
    assert len(fetcher.calls) == 1  # 搜索级落库缓存命中
    assert items2[0]["from_cache"] is True


def test_search_needs_templates_and_platform(c4_env, monkeypatch):
    monkeypatch.delenv("CRAWL4AI_SEARCH_URL_TEMPLATES", raising=False)
    p = _provider()
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物喂食器")
    assert ei.value.reason_code == "needs_config"
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物喂食器", platform="taobao")
    assert ei.value.reason_code == "unsupported_platform"


def test_negcache_after_unreachable(c4_env):
    fetcher = FakeFetcher(exc=RuntimeError("boom"))
    p = _provider(fetcher)
    with pytest.raises(c4.Crawl4AIError) as ei:
        p.extract_page(PAGE_URL)
    assert ei.value.reason_code == "unreachable"
    calls_after_first = len(fetcher.calls)
    with pytest.raises(ProviderUnavailable) as ei:
        p.extract_page(PAGE_URL)
    assert "负缓存" in ei.value.message
    assert len(fetcher.calls) == calls_after_first  # 负缓存短路，未再真抓


def test_registry_lists_crawl4ai(c4_env, monkeypatch):
    from app.sources.registry import list_sources
    monkeypatch.delenv("CRAWL4AI_ALLOWLIST_DOMAINS", raising=False)
    items = {s["id"]: s for s in list_sources()["items"]}
    assert "crawl4ai-web" in items
    assert items["crawl4ai-web"]["status"] == "needs_config"
    assert items["crawl4ai-web"]["truth_tier"] == "web_extracted"
    assert items["crawl4ai-web"]["truth_tier_label"] == "网页抽取·待核验"


def test_real_crawl4ai_path_needs_config_skip():
    pytest.importorskip("crawl4ai",
                        reason="needs_config: 本机未装 crawl4ai，真实抓取路径跳过（联调需 crawl4ai-setup）")


# ---------------------------------------------------------------- 真实性硬门

def _web_ev(eid="ev-w1", source="crawl4ai-web", with_hash=True):
    return truth.annotate_evidence({
        "id": eid, "kind": "product", "title": "抽取商品", "source": source,
        "platform": "example.com", "url": "https://example.com/item/1",
        "fetched_at": "2026-12-16T10:00:00+00:00", "is_demo": False,
        "key_numbers": {"price_cny": 199.0}, "independent": True,
    }, truth_tier="web_extracted",
        provenance={"source_url": "https://example.com/item/1",
                    "content_hash": "abc123" if with_hash else "",
                    "extraction_method": "网页抽取·待核验"})


def _api_ev(eid="ev-a1", source="taobao-affiliate"):
    return truth.annotate_evidence({
        "id": eid, "kind": "product", "title": "直连商品", "source": source,
        "platform": "taobao", "url": "https://example.com/t/1",
        "fetched_at": "2026-12-16T10:00:00+00:00", "is_demo": False,
        "key_numbers": {"price_cny": 189.0}, "independent": True,
    })


def test_truth_gate_no_evidence_refuses():
    tg = truth.evaluate_truth_gate([], candidate_verdict="go")
    assert tg["passed"] is False
    assert tg["conclusion_grade"] == "insufficient_evidence"
    assert any("无真实证据" in r for r in tg["reasons"])
    assert tg["access_hints"]  # 缺失项 + 接入入口


def test_truth_gate_web_only_blocks_go():
    tg = truth.evaluate_truth_gate([_web_ev()], candidate_verdict="go")
    assert tg["passed"] is False
    assert tg["conclusion_grade"] == "pending_verification"
    assert tg["conclusion_grade_label"] == "待核验"
    assert any("交叉" in r for r in tg["reasons"])
    # 非 go 候选：不拦截但等级标注待核验
    tg2 = truth.evaluate_truth_gate([_web_ev()], candidate_verdict="watch")
    assert tg2["passed"] is True
    assert tg2["conclusion_grade"] == "pending_verification"


def test_truth_gate_cross_verified_passes_and_traces_numbers():
    tg = truth.evaluate_truth_gate([_web_ev(), _api_ev()], candidate_verdict="go")
    assert tg["passed"] is True
    assert tg["conclusion_grade"] == "cross_verified"
    web_nums = [n for n in tg["traceable_numbers"] if n["truth_tier"] == "web_extracted"]
    assert web_nums and web_nums[0]["content_hash"] == "abc123"
    assert web_nums[0]["source_url"] == "https://example.com/item/1"
    assert web_nums[0]["fetched_at"]
    assert "price_cny" in web_nums[0]["numbers"]


def test_truth_gate_untraceable_web_numbers_blocked():
    tg = truth.evaluate_truth_gate([_web_ev(with_hash=False), _api_ev()],
                                   candidate_verdict="go")
    assert tg["passed"] is False
    assert tg["untraceable_evidence_ids"] == ["ev-w1"]
    assert any("不可溯源" in r for r in tg["reasons"])


def test_truth_gate_api_only_verified():
    tg = truth.evaluate_truth_gate([_api_ev(), _api_ev("ev-a2", "jd-union")],
                                   candidate_verdict="go")
    assert tg["passed"] is True
    assert tg["conclusion_grade"] == "verified"


# ---------------------------------------------------------------- synthesize 硬门

def _ctx(candidate_verdict="go", independent=2):
    return {"keyword": "宠物喂食器", "independent_source_count": independent,
            "independent_sources": ["crawl4ai-web", "manual-import"],
            "priced_count": 10,
            "candidate": {"id": "cand-1", "name": "宠物喂食器", "total_score": 85,
                          "verdict": candidate_verdict, "price_cny": 199.0,
                          "cost_cny": 30.0, "profit": {"margin_rate": 0.7},
                          "provenance": {"source": "crawl4ai-web"}}}


def test_synthesize_no_evidence_no_conclusion():
    from app.agents.analysis_chain import synthesize
    out = synthesize(_ctx(), [], [], {"unresolved": []}, critic_completed=True)
    assert out["verdict"] == "insufficient_evidence"
    assert out["truth_gate"]["passed"] is False
    assert any("无真实证据" in r for r in out["gate"]["reasons"])
    assert any("接入入口" in a for a in out["next_actions"])


def test_synthesize_single_extraction_source_not_go():
    from app.agents.analysis_chain import synthesize
    out = synthesize(_ctx(independent=1), [_web_ev()], [],
                     {"unresolved": []}, critic_completed=True)
    assert out["verdict"] == "insufficient_evidence"
    assert out["conclusion_grade"] == "pending_verification"
    assert any("网页抽取" in r for r in out["gate"]["reasons"])


def test_synthesize_two_unverified_sources_still_not_go():
    from app.agents.analysis_chain import synthesize
    manual = truth.annotate_evidence({
        "id": "ev-m1", "kind": "product", "title": "导入商品",
        "source": "manual-import", "platform": "taobao",
        "url": "https://example.com/m/1",
        "fetched_at": "2026-12-16T10:00:00+00:00", "is_demo": False,
        "key_numbers": {"price_cny": 179.0}, "independent": True})
    out = synthesize(_ctx(independent=2), [_web_ev(), manual], [],
                     {"unresolved": []}, critic_completed=True)
    assert out["verdict"] == "insufficient_evidence"
    assert out["gate"]["truth_gate_passed"] is False


def test_synthesize_cross_verified_go():
    from app.agents.analysis_chain import synthesize
    ctx = _ctx(independent=2)
    ctx["independent_sources"] = ["crawl4ai-web", "taobao-affiliate"]
    out = synthesize(ctx, [_web_ev(), _api_ev()], [],
                     {"unresolved": []}, critic_completed=True)
    assert out["verdict"] == "go"
    assert out["conclusion_grade"] == "cross_verified"
    assert out["gate"]["truth_gate_passed"] is True
    assert out["truth_gate"]["traceable_numbers"]


# ---------------------------------------------------------------- 选品候选层硬门

def _web_items(n=24, source="crawl4ai-web", tier="web_extracted", title_tag=""):
    items = []
    for i in range(n):
        it = {
            "product_id": f"c4-{i}",
            "title": f"宠物智能喂食器 自动定时大容量{title_tag}款{i % 4}",
            "price_cny": 199.0 + (i % 5) * 10, "currency": "CNY",
            "platform": "example.com", "url": f"https://example.com/item/{i}",
            "sales": 500 * (i + 1), "shop": f"店铺{i % 6}",
            "fetched_at": "2026-12-16T10:00:00+00:00", "is_demo": False,
            "price_note": "网页抽取·待核验", "source": source,
        }
        if tier:
            it["truth_tier"] = tier
            it["extraction"] = {"source_url": "https://example.com/rank",
                                "content_hash": "hash-1",
                                "extraction_method": "网页抽取·待核验",
                                "extraction_confidence": 0.8}
        items.append(it)
    return items


class _ListProvider(DomesticPriceProvider):
    def __init__(self, items, name):
        self._items = items
        self.name = name

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "不支持 1688")
        return self._items[:limit]

    def detail(self, product_id=None, url=None, platform=None):
        return dict(self._items[0], reviews=[])

    def health(self):
        return {"status": "ok", "detail": "fake"}


def _seed_cost():
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="宠物喂食器", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")


def test_selection_web_only_candidate_capped_at_watch(c4_env, monkeypatch):
    from app.services.selection import analyze
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS",
                        [_ListProvider(_web_items(), "crawl4ai-web")])
    _seed_cost()
    out = analyze("宠物喂食器", market="domestic", use_real=True)
    cand = out["candidates"][0]
    assert cand["verdict"] == "watch"  # 单抽取源不 go
    assert cand["conclusion_grade"] == "pending_verification"
    assert "待核验" in cand["verdict_reason"]
    assert cand["provenance"]["web_extracted_priced"] > 0
    assert cand["provenance"]["verified_priced"] == 0


def test_selection_mixed_sources_can_go(c4_env, monkeypatch):
    from app.services.selection import analyze
    from app.sources import domestic_price
    api_items = _web_items(24, source="taobao-affiliate", tier=None)
    for it in api_items:
        it["platform"] = "taobao"
        it.pop("extraction", None)
    monkeypatch.setattr(domestic_price, "PROVIDERS", [
        _ListProvider(api_items, "taobao-affiliate"),
        # 标题带区分词避免同名去重把抽取样本整批吞掉（簇内仍同簇聚合）
        _ListProvider(_web_items(title_tag="升级"), "crawl4ai-web"),
    ])
    _seed_cost()
    out = analyze("宠物喂食器", market="domestic", use_real=True)
    cand = out["candidates"][0]
    assert cand["conclusion_grade"] == "cross_verified"
    assert cand["provenance"]["verified_priced"] > 0
    assert cand["verdict"] == "go"


# ---------------------------------------------------------------- 浏览器强化

PAGE = "https://seller.example.com/orders"
PAGES = {PAGE: {"title": "订单管理", "elements": [
    {"ref": "e0", "role": "button", "tag": "button", "name": "发货", "text": "发货"},
    {"ref": "e1", "role": "textbox", "tag": "input", "type": "password",
     "name": "密码", "text": "", "value": "secret123"},
    {"ref": "e2", "role": "link", "tag": "a", "name": "详情", "text": "详情",
     "href": "https://seller.example.com/orders/1?token=abc123"},
]}}


@pytest.fixture()
def fake_driver(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.setenv("BROWSER_EVIDENCE_DIR", str(tmp_path / "ev"))
    pages = {PAGE: {"title": PAGES[PAGE]["title"],
                    "elements": [dict(e) for e in PAGES[PAGE]["elements"]]}}
    drv = bt.FakeDriver(pages)
    bt.set_driver_factory(lambda: drv)
    bt.clear_interrupt("default")
    bt.close_session("default")
    bt._clear_snapshot_state("default")
    yield drv
    bt.set_driver_factory(None)
    bt.close_session("default")
    bt.clear_interrupt("default")
    bt._clear_snapshot_state("default")


def test_snapshot_enriched_index_signature_masking(fake_driver):
    bt.browser_open_page(PAGE)
    snap = bt.browser_snapshot()["snapshot"]
    els = {e["ref"]: e for e in snap["elements"]}
    assert els["e0"]["index"] == 0 and els["e0"]["signature"]
    assert els["e1"]["value"] == "•••" and els["e1"]["value_masked"] is True
    assert "secret123" not in str(snap)
    assert els["e2"]["href"] == "https://seller.example.com/orders/1"


def test_stale_ref_blocked_after_page_change(fake_driver):
    bt.browser_open_page(PAGE)
    bt.browser_snapshot()
    fake_driver.pages[PAGE]["elements"][0]["text"] = "批量发货"  # 页面已变化
    with pytest.raises(bt.BrowserBlocked) as ei:
        bt.browser_click("e0")
    assert "已失效" in str(ei.value)
    assert ("click", "e0") not in fake_driver.actions
    bt.browser_snapshot()  # 重新快照后可操作
    out = bt.browser_click("e0")
    assert out["result"]["clicked"] == "e0"


def test_browser_plan_validates_zero_side_effect(fake_driver):
    bt.browser_open_page(PAGE)
    bt.browser_snapshot()
    before = list(fake_driver.actions)
    out = bt.browser_plan([
        {"action": "browser.click", "ref": "e0"},
        {"action": "browser.fill", "ref": "e1", "value": "new-secret"},
        {"action": "browser.open_page", "url": PAGE},
    ])
    assert out["executed"] is False and out["dry_run"] is True
    assert out["step_count"] == 3
    assert out["commit_steps"] == [1, 2]
    assert out["plan"][0]["approval_required"] is True
    assert "new-secret" not in str(out)
    assert fake_driver.actions == before  # 规划零副作用


def test_browser_plan_rejects_bad_steps(fake_driver):
    bt.browser_open_page(PAGE)
    with pytest.raises(bt.BrowserBlocked):
        bt.browser_plan([{"action": "browser.click", "ref": "e99"}])
    with pytest.raises(bt.BrowserBlocked):
        bt.browser_plan([{"action": "browser.open_page",
                          "url": "https://evil.com/x"}])
    with pytest.raises(bt.BrowserBlocked):
        bt.browser_plan([])


def test_browser_plan_tool_registered_read():
    specs = {s.name: s for s in bt.build_browser_tool_specs()}
    assert specs["browser.plan"].side_effect == "read"
    assert specs["browser.plan"].approval_required is False
    desc = {d["name"]: d for d in bt.BROWSER_MCP_DESCRIPTORS}
    assert "browser.plan" in desc


def test_browser_plan_via_gateway_with_dry_run_injection(fake_driver, client):
    # 监督器对 browser.* 工具注入 dry_run 参数：plan/preview 须接受该参数
    from app.tools_robust import execute_tool
    bt.browser_open_page(PAGE)
    res = execute_tool("browser.plan", agent="Supervisor",
                       actions=[{"action": "browser.click", "ref": "e0"}],
                       dry_run=True)
    assert res.ok is True, res.error
    res2 = execute_tool("browser.preview", agent="Supervisor",
                        action="browser.click", ref="e0", dry_run=True)
    assert res2.ok is True, res2.error


def test_browser_policy_forbidden_capabilities():
    forbidden = set(bt.BROWSER_POLICY["forbidden_capabilities"])
    assert {"stealth_fingerprint_spoofing", "bot_wall_bypass",
            "captcha_solving", "proxy_rotation",
            "user_agent_spoofing", "login_wall_bypass"} <= forbidden
    src = inspect.getsource(bt.PlaywrightDriver)
    assert "AutomationControlled" not in src
    assert "add_init_script" not in src
    assert "stealth" not in src.lower()
