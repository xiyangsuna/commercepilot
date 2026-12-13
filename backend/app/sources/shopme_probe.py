"""Shopme 中国电商搜索直连探针。

协议来源：shopmeskills/mcp 仓库 packages/cn-ecommerce-search-mcp v2.0.0
源码审查 + api.shopmeagent.com/openapi.json 实测（2026-12-13）。
审查报告见 docs/shopme-review.md。

⚠️ 2026-12-13 实测状态：免 Key 访问已被 Shopme 关闭。合法请求返回
HTTP 401「Shopme 商品接口需要 API key…For official API / MCP access,
contact navi@shopmeagent.com」；且服务端仅支持 xhs/taobao/tmall 三个
平台（1688/jd/pdd/douyin/aliexpress 返回 422）。npm 包
@shopmeagent/cn-ecommerce-search-mcp 在 registry 上不存在（404）。
本探针保留完整协议实现，待取得官方 API Key 后经 extra_headers 注入
（Key 的 header 名/格式须以 Shopme 官方回复为准，此处不臆测）。

端点：
  POST {base}/mcp/goods/search   {keyword, platform?, sort_by?, page?, limit?}
  POST {base}/mcp/goods/detail   {product_id? | url?, platform?}
  GET  {base}/health

仅用标准库 urllib，无第三方依赖。运行：python3 shopme_probe.py
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

DEFAULT_BASE = "https://api.shopmeagent.com"
CALLER_ID = "cn-ecommerce-search-mcp"
TIMEOUT_S = 60

# 服务端实测仅支持 xhs/taobao/tmall（422: 不支持的平台…目前支持:
# xhs, taobao, tmall）；其余平台保留在速测列表中用于复验覆盖变化。
PLATFORMS = ["taobao", "tmall", "xhs", "1688", "jd", "pdd", "douyin", "aliexpress"]
SUPPORTED_PLATFORMS = ["xhs", "taobao", "tmall"]
SORTS = ["relevance", "price_asc", "price_desc", "sales_desc", "created_at"]


@dataclass
class ShopmeResult:
    status: int
    elapsed_s: float
    payload: dict = field(default_factory=dict)
    error: str | None = None


class ShopmeClient:
    """Shopme 直连客户端：免 Key，唯一特殊 header 为 x-mcp-caller。"""

    def __init__(self, base: str | None = None, timeout_s: float = TIMEOUT_S,
                 extra_headers: dict | None = None):
        self.base = (base or os.environ.get("SHOPME_API_BASE") or DEFAULT_BASE).rstrip("/")
        self.timeout_s = timeout_s
        # 取得官方 API Key 后在此注入（如 {"Authorization": "Bearer ..."}），
        # 具体格式以 Shopme 官方确认为准。
        self.extra_headers = extra_headers or {}

    def _post(self, path: str, body: dict) -> ShopmeResult:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-mcp-caller": CALLER_ID,
                # Cloudflare 对 Python-urllib UA 返回 403/1010；官方 Node fetch
                # (undici) 默认 UA 为 "node"，与官方客户端保持一致即可通过。
                "User-Agent": "node",
                **self.extra_headers,
            },
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                return ShopmeResult(resp.status, time.monotonic() - t0, payload)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")[:500]
            return ShopmeResult(e.code, time.monotonic() - t0, {}, f"HTTP {e.code}: {raw}")
        except Exception as e:  # 网络层错误如实上报，不编造
            return ShopmeResult(0, time.monotonic() - t0, {}, f"{type(e).__name__}: {e}")

    def health(self) -> ShopmeResult:
        req = urllib.request.Request(f"{self.base}/health", method="GET",
                                     headers={"User-Agent": "node"})
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return ShopmeResult(resp.status, time.monotonic() - t0,
                                    json.loads(resp.read().decode("utf-8")))
        except Exception as e:
            return ShopmeResult(0, time.monotonic() - t0, {}, f"{type(e).__name__}: {e}")

    def search_products(self, keyword: str, platform: str | None = None,
                        sort_by: str = "relevance", page: int = 1,
                        limit: int = 10) -> ShopmeResult:
        body: dict = {"keyword": keyword, "sort_by": sort_by,
                      "page": page, "limit": min(limit, 50)}
        if platform:
            body["platform"] = platform
        return self._post("/mcp/goods/search", body)

    def get_product_detail(self, product_id: str | None = None,
                           url: str | None = None,
                           platform: str | None = None) -> ShopmeResult:
        body = {k: v for k, v in
                (("product_id", product_id), ("url", url), ("platform", platform)) if v}
        return self._post("/mcp/goods/detail", body)


def _show(label: str, r: ShopmeResult, sample: int = 3) -> dict | None:
    print(f"\n[{label}] HTTP {r.status}  {r.elapsed_s:.2f}s", end="")
    if r.error:
        print(f"  ERROR {r.error}")
        return None
    p = r.payload
    prods = p.get("products", [])
    print(f"  success={p.get('success')} total={p.get('total')} "
          f"returned={len(prods)} has_more={p.get('has_more')} error={p.get('error')}")
    for it in prods[:sample]:
        print(f"   - [{it.get('platform')}] ¥{it.get('price')} {it.get('currency')} "
              f"sales={it.get('sales') or '-'} shop={it.get('shop_name') or '-'}")
        print(f"     {(it.get('original_name') or it.get('name') or '')[:60]}")
        print(f"     {it.get('url')}")
    return prods[0] if prods else None


def main() -> None:
    c = ShopmeClient()
    print(f"base={c.base}  time={time.strftime('%Y-%m-%d %H:%M:%S %Z')}")
    h = c.health()
    print(f"[health] HTTP {h.status} {h.elapsed_s:.2f}s {h.payload or h.error}")

    first = _show("宠物喂食器/taobao", c.search_products("宠物喂食器", platform="taobao", limit=5))
    _show("宠物喂食器/1688", c.search_products("宠物喂食器", platform="1688", limit=5))
    _show("宠物喂食器/全平台", c.search_products("宠物喂食器", limit=10))
    _show("车载收纳盒/taobao", c.search_products("车载收纳盒", platform="taobao", limit=5))
    _show("车载收纳盒/1688", c.search_products("车载收纳盒", platform="1688", limit=5))

    print("\n--- 平台覆盖速测（宠物喂食器, limit=3）---")
    for pf in PLATFORMS:
        r = c.search_products("宠物喂食器", platform=pf, limit=3)
        p = r.payload
        print(f" {pf:11s} HTTP {r.status} total={p.get('total')} "
              f"returned={len(p.get('products', []))} err={r.error or p.get('error')}")

    if first:
        d = c.get_product_detail(product_id=first["product_id"], platform=first["platform"])
        p = d.payload
        print(f"\n[detail {first['product_id']}] HTTP {d.status} {d.elapsed_s:.2f}s "
              f"success={p.get('success')} price={p.get('price')} "
              f"skus={len(p.get('skus', []))} images={len(p.get('images', []))} "
              f"weight_g={p.get('weight_grams')} err={d.error or p.get('error')}")


if __name__ == "__main__":
    main()
