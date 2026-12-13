"""v0.2 测试用假数据源（全离线）。"""
from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable

def make_product(i, platform="taobao", price=None, shop=None, sales=None):
    prices = [99, 129, 159, 189, 229, 259, 299, 349]
    return {
        "product_id": f"p-{platform}-{i}",
        "title": f"宠物智能喂食器 自动定时大容量款{i}",
        "price_cny": float(price if price is not None else prices[i % len(prices)]),
        "currency": "CNY", "platform": platform,
        "url": f"https://example.com/{platform}/{i}",
        "sales": sales if sales is not None else 100 * (i + 1),
        "shop": shop or f"店铺{i % 6}",
        "fetched_at": "2026-12-13T10:00:00+00:00",
        "is_demo": False, "price_note": "终端零售价口径", "source": "fake",
    }

class FakeProvider(DomesticPriceProvider):
    """按 (platform, limit) 返回样本：首轮少样本触发 Critic 补查，补查轮次样本达标。"""
    name = "fake"
    supported_platforms = ["taobao", "tmall", "xhs"]

    def __init__(self, mode="replan", reviews=None):
        self.mode = mode
        self.reviews = reviews or []
        self.calls = []

    def _unpriced(self, n, platform="suning"):
        items = [make_product(i, platform) for i in range(n)]
        for it in items:
            it["price_cny"] = None
            it["price_note"] = "苏宁页价格异步加载未取到"
            it["source"] = "suning"
        return items

    def search(self, keyword, platform=None, limit=20):
        self.calls.append((keyword, platform, limit))
        if self.mode == "needs_key":
            raise ProviderUnavailable("needs_key", "假源：需要 API Key")
        if self.mode == "unreachable":
            raise ProviderUnavailable("unreachable", "假源：不可达")
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "假源不支持 1688")
        if self.mode == "rich":
            return [make_product(i, platform or "taobao") for i in range(24)]
        if self.mode == "suning_like":
            return self._unpriced(24)
        # replan 模式
        if limit <= 30:
            if (platform or "taobao") == "taobao":
                return [make_product(i, "taobao") for i in range(6)]
            return []
        counts = {"taobao": 24, "tmall": 10, "xhs": 4}
        n = counts.get(platform or "taobao", 0)
        return [make_product(100 + i, platform or "taobao") for i in range(n)]

    def detail(self, product_id=None, url=None, platform=None):
        item = make_product(0, platform or "taobao")
        item.update({"description": "假详情", "skus": [], "reviews": self.reviews,
                     "reviews_available": bool(self.reviews)})
        return item

    def health(self):
        return {"status": "ok", "detail": "fake"}

def install_fake(monkeypatch, provider):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [provider])
    return provider
