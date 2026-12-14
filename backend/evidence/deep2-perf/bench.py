"""deep2-perf 九域接口延迟测量（8001 临时实例专用）。

用法: python bench.py <label>   # label=baseline / optimized
冷: 每接口首请求（服务端点首次命中）；热: 随后 7 次取中位/p95。
输出 JSON 到同目录 latency-<label>.json 并打印表格。
"""
import json, math, statistics, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8001"
ENDPOINTS = [
    ("今日运营", "/api/overview/bootstrap"),
    ("今日运营", "/api/overview/status"),
    ("今日运营", "/api/dashboard/summary"),
    ("今日运营", "/api/reports/daily"),
    ("商品中心", "/api/products"),
    ("商品中心", "/api/products/adapters"),
    ("交易中心", "/api/orders"),
    ("交易中心", "/api/aftersale"),
    ("交易中心", "/api/orders/reason-stats"),
    ("库存履约", "/api/inventory"),
    ("库存履约", "/api/inventory/alerts"),
    ("库存履约", "/api/inventory/forecast"),
    ("客户中心", "/api/customers"),
    ("客户中心", "/api/support/tickets"),
    ("客户中心", "/api/support/deep/overview"),
    ("客户中心", "/api/support/deep/category-stats"),
    ("营销中心", "/api/marketing/campaigns"),
    ("营销中心", "/api/marketing/reference-calendar"),
    ("营销中心", "/api/marketing/ads/diagnosis"),
    ("市场洞察", "/api/hotspots"),
    ("市场洞察", "/api/brands"),
    ("市场洞察", "/api/hotspots/deep/explained"),
    ("数据分析", "/api/sales/summary"),
    ("数据分析", "/api/review/report"),
    ("数据分析", "/api/review/hit-rate"),
    ("数据分析", "/api/reviews"),
    ("数据分析", "/api/alerts"),
    ("数据分析", "/api/review/deep/weekly"),
    ("Agent团队", "/api/team/overview"),
    ("Agent团队", "/api/team/runs"),
    ("Agent团队", "/api/team/approvals"),
    ("Agent团队", "/api/team/running"),
    ("Agent团队", "/api/team/pipelines"),
    ("Agent团队", "/api/team/graph"),
    ("Agent团队", "/api/team/channels"),
]
CORE = ["/api/overview/bootstrap", "/api/products", "/api/orders", "/api/inventory",
        "/api/customers", "/api/marketing/campaigns", "/api/hotspots",
        "/api/team/overview", "/api/alerts", "/api/support/tickets"]


def p95(vals):
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, math.ceil(0.95 * len(v)) - 1))]


def timed(client, path):
    t0 = time.perf_counter()
    r = client.get(path)
    ms = (time.perf_counter() - t0) * 1000
    return ms, r.status_code, len(r.content)


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    out = Path(__file__).parent
    with httpx.Client(base_url=BASE, timeout=60, trust_env=False) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
        assert r.status_code == 200, r.text
        # 冷：每接口首请求
        cold = {}
        for domain, path in ENDPOINTS:
            ms, code, size = timed(c, path)
            cold[path] = {"domain": domain, "cold_ms": round(ms, 1), "status": code, "bytes": size}
        # 热：7 次
        rows = []
        for domain, path in ENDPOINTS:
            samples, codes = [], []
            for _ in range(7):
                ms, code, _ = timed(c, path)
                samples.append(ms); codes.append(code)
            rows.append({
                "domain": domain, "path": path, "status": codes[0],
                "cold_ms": cold[path]["cold_ms"], "bytes": cold[path]["bytes"],
                "hot_median_ms": round(statistics.median(samples), 1),
                "hot_p95_ms": round(p95(samples), 1),
                "hot_samples_ms": [round(s, 1) for s in samples],
            })
        # 并发压测：核心接口轮询，5/10 两档各 50 请求
        load = {}
        for conc in (5, 10):
            def one(i):
                p = CORE[i % len(CORE)]
                t0 = time.perf_counter()
                try:
                    rr = c.get(p)
                    ok = rr.status_code == 200
                except Exception:
                    ok = False
                return ok, (time.perf_counter() - t0) * 1000
            with ThreadPoolExecutor(max_workers=conc) as ex:
                res = list(ex.map(one, range(50)))
            load[str(conc)] = {
                "n": len(res),
                "success_rate": round(sum(1 for ok, _ in res if ok) / len(res), 3),
                "p50_ms": round(statistics.median([m for _, m in res]), 1),
                "p95_ms": round(p95([m for _, m in res]), 1),
                "max_ms": round(max(m for _, m in res), 1),
            }
    data = {"label": label, "base": BASE, "rows": rows, "load": load}
    (out / f"latency-{label}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'域':<10}{'接口':<42}{'状态':<6}{'冷ms':>9}{'热中位':>9}{'热p95':>9}{'字节':>9}")
    for row in rows:
        print(f"{row['domain']:<10}{row['path']:<42}{row['status']:<6}{row['cold_ms']:>9}{row['hot_median_ms']:>9}{row['hot_p95_ms']:>9}{row['bytes']:>9}")
    print(json.dumps(load, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
