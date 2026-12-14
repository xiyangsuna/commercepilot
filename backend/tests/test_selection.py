"""选品可信化测试：真实聚合、信号评分、拒绝逻辑、商家成本驱动。"""
from app.services import merchant_config
from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable
from tests.fakes import FakeProvider, install_fake, make_product


def _rich_with_cost(client, monkeypatch, cost=60):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    merchant_config.upsert_config(
        platform="taobao", category="宠物用品", purchase_cost_cny=cost,
        shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.05, return_loss_rate=0.5, supplier="测试供应商")


def test_sorted_desc(client, monkeypatch):
    _rich_with_cost(client, monkeypatch)
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    assert r.status_code == 200
    cands = r.json()["candidates"]
    assert cands
    scores = [c["total_score"] for c in cands]
    assert scores == sorted(scores, reverse=True)
    for c in cands:
        for v in c["scores"].values():
            assert v is None or 0 <= v <= 100
        assert c["is_demo"] is False
        assert c["provenance"]["price_basis"] == "real_median"
        assert c["sample_count"] >= 20


def test_go_requires_cost_and_confidence(client, monkeypatch):
    _rich_with_cost(client, monkeypatch)
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["selection_status"] == "ok" and d["fallback_demo"] is False
    for c in d["candidates"]:
        if c["verdict"] == "go":
            assert c["total_score"] >= 70 and c["profit"]["margin_rate"] >= 0.25
            assert c["confidence"] >= 0.5
            assert c["approval_status"] == "pending_approval"
            assert c["provenance"]["cost_basis"] == "merchant_manual"
        elif c["verdict"] == "watch":
            assert c["total_score"] >= 55
        elif c["verdict"] == "no_go":
            assert c["total_score"] < 55
    assert any(c["verdict"] == "go" for c in d["candidates"])


def test_no_cost_refuses_go(client, monkeypatch):
    # 默认配置包会播种默认成本；本用例验证「完全无成本」口径，先清空成本配置。
    for cfg in merchant_config.list_configs():
        merchant_config.delete_config(cfg["id"])
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["candidates"]
    assert all(c["verdict"] == "insufficient_data" for c in d["candidates"])
    assert d["selection_status"] == "insufficient_data"
    assert "拿货价" in d["missing_items"]
    assert all(c["profit"]["margin_rate"] is None for c in d["candidates"])
    assert all(c["provenance"]["cost_basis"] == "missing" for c in d["candidates"])


def test_no_real_results_no_seed_fallback(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="needs_key"))
    r = client.post("/api/selection/analyze", json={"keyword": "量子计算", "market": "both", "budget_cny": 10000})
    d = r.json()
    assert d["candidates"] == []
    assert d["selection_status"] == "insufficient_data"
    assert d["fallback_demo"] is False
    assert "真实商品样本" in d["missing_items"]


def test_unpriced_refuses_conclusion(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="suning_like"))
    merchant_config.upsert_config(platform="suning", category="宠物用品", purchase_cost_cny=60,
                                  shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
                                  return_rate=0.05, return_loss_rate=0.5)
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["price_band"] is None
    assert all(c["verdict"] == "insufficient_data" for c in d["candidates"])
    assert "带价商品样本" in d["missing_items"]


def test_partial_rates_cap_watch(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    merchant_config.upsert_config(platform="taobao", category="宠物用品", purchase_cost_cny=60,
                                  shipping_cny=6, platform_fee_rate=0.05)  # 广告/退货未配置
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert all(c["verdict"] != "go" for c in d["candidates"])
    top = d["candidates"][0]
    assert top["profit"]["margin_rate"] is not None
    assert "广告占比" in top["profit"]["assumptions_missing"]


def test_verdict_reason_has_numbers(client, monkeypatch):
    _rich_with_cost(client, monkeypatch)
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 5000})
    for c in r.json()["candidates"]:
        assert any(ch.isdigit() for ch in c["verdict_reason"])
        assert "%" in c["verdict_reason"]


class TwoClusterProvider(DomesticPriceProvider):
    name = "fake2"
    supported_platforms = ["taobao"]

    def search(self, keyword, platform=None, limit=20):
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "不支持 1688")
        items = []
        for i in range(12):
            p = make_product(i, "taobao", price=300, shop=f"甲店{i % 4}", sales=500)
            p["title"] = f"宠物智能喂食器 自动定时大容量款{i}"
            items.append(p)
        for i in range(12):
            p = make_product(100 + i, "taobao", price=120, shop=f"乙店{i % 4}", sales=5000)
            p["title"] = f"猫咪饮水机 静音循环过滤款{i}"
            items.append(p)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        return make_product(0, "taobao")

    def health(self):
        return {"status": "ok", "detail": "fake2"}


def test_aggregation_two_clusters_and_weights(client, monkeypatch):
    install_fake(monkeypatch, TwoClusterProvider())
    merchant_config.upsert_config(platform="taobao", category="宠物用品", purchase_cost_cny=60,
                                  shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
                                  return_rate=0.05, return_loss_rate=0.5)
    r1 = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d1 = r1.json()
    assert len(d1["candidates"]) == 2
    assert all(c["sample_count"] == 12 for c in d1["candidates"])
    r2 = client.post("/api/selection/analyze", json={
        "keyword": "宠物用品", "market": "domestic", "budget_cny": 10000,
        "weights": {"demand": 0.05, "competition": 0.05, "margin": 0.8, "trend": 0.05, "risk": 0.05}})
    d2 = r2.json()
    assert abs(sum(d2["weights_used"].values()) - 1) < 0.01
    top2 = d2["candidates"][0]
    assert top2["scores"]["margin"] == max(c["scores"]["margin"] for c in d2["candidates"])


def test_offline_seed_mode_labeled(client):
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "both",
                                                     "budget_cny": 10000, "use_real": False})
    d = r.json()
    assert d["data_status"] == "demo_only" and d["selection_status"] == "offline_seed"
    assert d["candidates"] and all(c["is_demo"] for c in d["candidates"])
    assert "演示品类库" in d["candidates"][0]["verdict_reason"]
