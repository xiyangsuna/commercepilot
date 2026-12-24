"""PG 模式端点级 P95 实测（enterprise-pg-demock 快拉预算验收）。

用法：先起独立 PG 实例后端（DATABASE_URL 指向独立 schema，端口 18099），
再运行本脚本：登录 owner/admin，逐端点采样，输出 P50/P95 与预算判定。
预算：核心读端点 P95 ≤200ms；选品首屏（候选列表）≤1s。
"""
import json
import os
import statistics
import sys
import time

import httpx

BASE = os.environ.get("CP_MEASURE_BASE", "http://127.0.0.1:18099")
USER = os.environ.get("CP_MEASURE_USER", "admin")
PASS = os.environ.get("CP_MEASURE_PASS", "test-admin-password")

ENDPOINTS = [
    ("今日运营 bootstrap", "GET", "/api/overview/bootstrap", None, 200),
    ("热点列表", "GET", "/api/hotspots", None, 200),
    ("选品首屏（缓存路径）", "POST", "/api/selection/analyze", {"keyword": "车载收纳", "market": "both", "budget_cny": 10000}, 1000),
    ("商品列表", "GET", "/api/products", None, 200),
    ("订单列表", "GET", "/api/orders", None, 200),
    ("客服工单", "GET", "/api/support/tickets", None, 200),
    ("运行列表", "GET", "/api/loop/runs", None, 200),
    ("知识检索", "GET", "/api/knowledge/search?q=选品", None, 200),
    ("数据源状态", "GET", "/api/sources", None, 200),
]


def pct(samples, p):
    if not samples:
        return None
    s = sorted(samples)
    k = max(0, min(len(s) - 1, int(round(p / 100 * len(s) + 0.5)) - 1))
    return s[k]


def main():
    # trust_env=False：本机压测不走环境代理（httpx 解析 NO_PROXY
    # 中的 [::1] 条目会崩溃，2026-12-24 性能基线重测实锤）
    with httpx.Client(base_url=BASE, timeout=30, trust_env=False) as c:
        r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
        if r.status_code != 200:
            print(f"登录失败 {r.status_code}: {r.text[:200]}", file=sys.stderr)
            return 2
        results = {}
        all_ok = True
        for name, method, path, body, budget in ENDPOINTS:
            samples, codes = [], []
            for _i in range(8):  # 首样预热不计
                t0 = time.perf_counter()
                resp = c.request(method, path, json=body)
                if _i > 0:
                    samples.append((time.perf_counter() - t0) * 1000)
                codes.append(resp.status_code)
            p50, p95 = pct(samples, 50), pct(samples, 95)
            ok = p95 is not None and p95 <= budget and all(x == 200 for x in codes)
            all_ok = all_ok and ok
            results[name] = {"path": path, "codes": codes,
                             "p50_ms": round(p50, 1), "p95_ms": round(p95, 1),
                             "budget_ms": budget, "ok": ok,
                             "samples_ms": [round(x, 1) for x in samples]}
            print(f"{name}: P50 {p50:.0f}ms P95 {p95:.0f}ms 预算 {budget}ms "
                  f"{'OK' if ok else 'OVER'} codes={codes}")
        out = os.environ.get("CP_MEASURE_OUT", "/tmp/pg-p95.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"base": BASE, "results": results,
                       "all_within_budget": all_ok}, f, ensure_ascii=False, indent=1)
        print("全部达标" if all_ok else "存在超预算端点（见上）")
        return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
