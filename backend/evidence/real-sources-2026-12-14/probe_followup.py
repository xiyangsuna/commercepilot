"""C 线探活补测：联盟网关 POST 形状（40s 超时）、天气重试、Open Prices 英文词。"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["COMMERCEPILOT_DB_PATH"] = "/tmp/cp-real-probe.db"
os.environ.pop("SHOPME_OFFLINE", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.sources.public_sources import make_client  # noqa: E402
from app.sources.affiliate_common import md5_sign  # noqa: E402

OUT = Path(__file__).resolve().parent
results = []


def ts8():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def record(source, fn):
    t0 = time.monotonic()
    entry = {"source": source, "checked_at": datetime.now(timezone.utc).isoformat()}
    try:
        out = fn()
        entry["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        entry.update(out)
    except Exception as e:
        entry["latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        entry["status"] = "failed"
        entry["error"] = f"{type(e).__name__}: {e}"[:300]
    results.append(entry)
    print(entry["source"], entry.get("status"), entry["latency_ms"], flush=True)


def post_case(url, params):
    def _fn():
        with make_client(40) as c:
            r = c.post(url, data=params)
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:300]}
        err = body.get("error_response") or body
        return {"status": "gateway_reached", "http_status": r.status_code,
                "gateway_error": json.dumps(err, ensure_ascii=False)[:400],
                "note": "假密钥签名 POST：网关回密钥/签名类错误即证明请求形状与签名算法被受理（填真 key 即通的路径证据）"}
    return _fn


p = {"method": "taobao.tbk.dg.material.optional", "app_key": "00000000",
     "timestamp": ts8(), "format": "json", "v": "2.0", "sign_method": "md5",
     "adzone_id": "000000000", "q": "宠物用品", "page_no": "1", "page_size": "5"}
p["sign"] = md5_sign(p, "probe-secret")
record("taobao-affiliate-gateway-post", post_case("https://eco.taobao.com/router/rest", p))

p = {"app_key": "00000000000000000000000000000000",
     "method": "jd.union.open.goods.query", "timestamp": ts8(),
     "format": "json", "v": "1.0", "sign_method": "md5",
     "param_json": json.dumps({"goodsReqDTO": {"keyword": "宠物用品", "pageIndex": 1, "pageSize": 5}}, ensure_ascii=False)}
p["sign"] = md5_sign(p, "probe-secret")
record("jd-union-gateway-post", post_case("https://api.jd.com/routerjson", p))

p = {"type": "pdd.ddk.goods.search", "client_id": "00000000000000000000000000000000",
     "timestamp": str(int(time.time())), "data_type": "JSON",
     "keyword": "宠物用品", "page": "1", "page_size": "5", "sort_type": "6"}
p["sign"] = md5_sign(p, "probe-secret")
record("pdd-ddk-gateway-post", post_case("https://gw-api.pinduoduo.com/api/router", p))


def weather_retry():
    from app.connectors.weather import query_weather
    out = query_weather("杭州", force_refresh=True)
    return {"status": "connected" if out.get("ok") else "failed",
            "sample": [out.get("current") or {}],
            "detail": out.get("detail"), "data_time": out.get("data_time")}


record("open-meteo-weather-retry", weather_retry)


def openprices_nutella():
    from app.sources.gh_openprices import GhOpenPricesProvider
    items = GhOpenPricesProvider().search("nutella", limit=5, force_refresh=True)
    return {"status": "connected", "count": len(items),
            "sample": [{"title": i.get("title"), "price_amount": i.get("price_amount"),
                        "currency": i.get("currency"), "price_note": i.get("price_note")}
                       for i in items[:3]]}


record("gh-openprices-nutella", openprices_nutella)

payload = {"probed_at": datetime.now(timezone.utc).isoformat(), "results": results}
(OUT / "probe-followup.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", OUT / "probe-followup.json")
