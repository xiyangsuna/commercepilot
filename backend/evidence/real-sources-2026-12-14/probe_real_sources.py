"""C 线真实源探活：逐源真请求，记录连通性/延迟/样本 → evidence JSON。

隔离：COMMERCEPILOT_DB_PATH 指向 /tmp 临时库，不触试用栈数据。
"""
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

os.environ["COMMERCEPILOT_DB_PATH"] = "/tmp/cp-real-probe.db"
os.environ.pop("SHOPME_OFFLINE", None)
for k in ("TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID",
          "JD_APP_KEY", "JD_APP_SECRET", "PDD_CLIENT_ID", "PDD_CLIENT_SECRET",
          "PDD_PID", "SHOPME_API_KEY", "SORFTIME_KEY", "SORFTIME_ACCOUNT_SK"):
    os.environ.pop(k, None)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import db  # noqa: E402
db.init_db()

OUT = Path(__file__).resolve().parent
results = []


def record(source, kind, fn, sample_fn=None):
    t0 = time.monotonic()
    entry = {"source": source, "kind": kind,
             "checked_at": datetime.now(timezone.utc).isoformat()}
    try:
        out = fn()
        entry["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        entry["status"] = "connected"
        if sample_fn:
            entry.update(sample_fn(out))
        else:
            entry["count"] = len(out) if isinstance(out, list) else None
            if isinstance(out, list) and out:
                entry["sample"] = [
                    {k: it.get(k) for k in ("title", "price_cny", "platform", "url", "fetched_at")}
                    for it in out[:3]]
    except Exception as e:
        entry["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        reason = getattr(e, "reason_code", None)
        entry["status"] = reason or "failed"
        entry["error"] = f"{type(e).__name__}: {e}"[:400]
    results.append(entry)
    print(f"{entry['source']}: {entry['status']} {entry['latency_ms']}ms", flush=True)
    return entry


# ---- 热点公开源（FETCHERS 逐源真请求）----
from app.sources import public_sources as ps  # noqa: E402

for sid, fn, ttl in ps.FETCHERS:
    record(sid, "hotspot", fn,
           sample_fn=lambda items: {"count": len(items),
                                    "sample": [{"title": i.get("title"), "url": i.get("url")}
                                               for i in items[:3]]})

# ---- 价格源（回退链逐源真搜）----
from app.sources.domestic_price import get_providers  # noqa: E402

for p in get_providers():
    record(p.name, "price", lambda p=p: p.search("宠物喂食器", limit=5))

# ---- B站需求证据 ----
from app.sources import bilibili_demand  # noqa: E402

record("bilibili-demand", "demand",
       lambda: bilibili_demand.search_demand("宠物喂食器", limit=5),
       sample_fn=lambda out: {"count": len(out.get("videos") or []),
                              "num_results": out.get("num_results"),
                              "sample": [{"title": v.get("title"), "play": v.get("play")}
                                         for v in (out.get("videos") or [])[:3]]})

# ---- 天气（Open-Meteo）----
from app.connectors.weather import query_weather  # noqa: E402

record("open-meteo-weather", "weather", lambda: query_weather("杭州"),
       sample_fn=lambda out: {"count": 1 if out.get("ok") else 0,
                              "sample": [out.get("current") or {}],
                              "detail": out.get("detail")})

# ---- Sorftime MCP 握手 ----
from app.sources.sorftime import SorftimeClient  # noqa: E402


def _sorftime_health():
    h = SorftimeClient().health()
    if h.get("status") not in ("ok", "connected"):
        raise RuntimeError(f"health={h.get('status')}: {h.get('detail')}")
    return h


record("sorftime-mcp", "mcp", _sorftime_health,
       sample_fn=lambda out: {"count": None, "sample": [out]})

# ---- 联盟网关形状验证：假密钥签名请求，网关应回「密钥无效」类错误而非请求格式错误 ----
from app.sources.affiliate_common import md5_sign  # noqa: E402
from app.sources.public_sources import make_client  # noqa: E402
from datetime import timedelta  # noqa: E402


def _ts8():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def _post(url, params):
    with make_client(15) as c:
        r = c.post(url, data=params)
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:300]}
        return {"http_status": r.status_code, "body": body}


def tb_gateway():
    params = {"method": "taobao.tbk.dg.material.optional", "app_key": "00000000",
              "timestamp": _ts8(), "format": "json", "v": "2.0", "sign_method": "md5",
              "adzone_id": "000000000", "q": "宠物用品", "page_no": "1", "page_size": "5"}
    params["sign"] = md5_sign(params, "probe-secret")
    return _post("https://eco.taobao.com/router/rest", params)


def jd_gateway():
    params = {"app_key": "00000000000000000000000000000000",
              "method": "jd.union.open.goods.query", "timestamp": _ts8(),
              "format": "json", "v": "1.0", "sign_method": "md5",
              "param_json": json.dumps({"goodsReqDTO": {"keyword": "宠物用品", "pageIndex": 1, "pageSize": 5}}, ensure_ascii=False)}
    params["sign"] = md5_sign(params, "probe-secret")
    return _post("https://api.jd.com/routerjson", params)


def pdd_gateway():
    params = {"type": "pdd.ddk.goods.search", "client_id": "00000000000000000000000000000000",
              "timestamp": str(int(time.time())), "data_type": "JSON",
              "keyword": "宠物用品", "page": "1", "page_size": "5", "sort_type": "6"}
    params["sign"] = md5_sign(params, "probe-secret")
    return _post("https://gw-api.pinduoduo.com/api/router", params)


def gw_sample(out):
    body = out.get("body") or {}
    err = body.get("error_response") or body
    return {"count": None, "http_status": out.get("http_status"),
            "gateway_error": json.dumps(err, ensure_ascii=False)[:300],
            "note": "假密钥探活：网关回密钥/签名类错误即证明请求形状与签名算法被网关受理"}


record("taobao-affiliate-gateway", "gateway-shape", tb_gateway, sample_fn=gw_sample)
record("jd-union-gateway", "gateway-shape", jd_gateway, sample_fn=gw_sample)
record("pdd-ddk-gateway", "gateway-shape", pdd_gateway, sample_fn=gw_sample)

payload = {"probed_at": datetime.now(timezone.utc).isoformat(),
           "probe_keyword": "宠物喂食器", "results": results}
(OUT / "probe-results.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", OUT / "probe-results.json")
