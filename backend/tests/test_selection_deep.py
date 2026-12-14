"""选品深化测试：价格分布/空白带、多关键词对比、敏感度翻转点、历史联动、路由。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import selection_deep as deep
from app.services.selection_deep_router import router as deep_router


def _products(prices, shops=None):
    out = []
    for i, price in enumerate(prices):
        out.append({
            "product_id": f"p-{i}", "title": f"车载收纳盒款{i}",
            "price_cny": float(price), "platform": "taobao",
            "shop": (shops[i] if shops else f"店铺{i % 5}"),
            "sales": 100 * (i + 1), "is_demo": False,
        })
    return out


# ---------------------------------------------------------------- 价格分布

def test_distribution_buckets_sum_and_blank_band():
    # 低段 20-40 密集、高段 160-180 密集，中间 60-140 无样本 → 内部空白
    prices = [20, 22, 25, 28, 30, 32, 35, 38, 40, 42,
              160, 165, 170, 175, 180, 162, 168, 172, 178, 169]
    dist = deep.price_distribution(_products(prices), bucket_count=8)
    assert dist["status"] == "ok"
    assert sum(b["count"] for b in dist["buckets"]) == 20
    assert abs(sum(b["share"] for b in dist["buckets"]) - 1.0) < 0.01
    assert dist["basis"]["priced_count"] == 20
    assert dist["basis"]["price_band"]["count"] == 20
    interior = [b for b in dist["blank_bands"] if b["position"] == "interior"]
    assert interior, dist["blank_bands"]
    assert interior[0]["count"] == 0
    assert "样本内未观察到" in interior[0]["note"]
    assert any("内部空白段" in line for line in dist["summary_lines"])


def test_distribution_insufficient_refuses():
    dist = deep.price_distribution(_products([50, 60]), bucket_count=8)
    assert dist["status"] == "insufficient_data"
    assert dist["buckets"] == [] and dist["blank_bands"] == []
    assert "带价商品样本" in dist["missing_items"]


def test_distribution_single_price_no_blank():
    dist = deep.price_distribution(_products([99] * 6), bucket_count=8)
    assert dist["status"] == "ok"
    assert len(dist["buckets"]) == 1
    assert dist["buckets"][0]["count"] == 6
    assert dist["blank_bands"] == []
    assert dist["basis"]["price_band"]["min"] == dist["basis"]["price_band"]["max"]


def test_distribution_sparse_band():
    prices = [100] * 24 + [1000]  # 孤立样本占比 1/25=4% < 稀疏阈值 5%
    dist = deep.price_distribution(_products(prices), bucket_count=8)
    assert dist["status"] == "ok"
    assert dist["sparse_bands"], dist["buckets"]
    assert dist["sparse_bands"][0]["count"] == 1
    assert dist["sparse_bands"][0]["share"] < deep.SPARSE_SHARE_MAX


# ---------------------------------------------------------------- 多关键词对比

def _fake_analysis_factory(specs):
    """specs: {keyword: (verdict, total, margin, confidence, scores)}"""
    def fake(keyword, market, budget, weights, use_real=True):
        verdict, total, margin, conf, scores = specs[keyword]
        if verdict == "insufficient_data":
            return {"keyword": keyword, "selection_status": "insufficient_data",
                    "data_status": "unreachable_fallback", "candidates": [],
                    "missing_items": ["真实商品样本", "带价商品样本"]}
        return {
            "keyword": keyword, "selection_status": "ok", "data_status": "ok",
            "missing_items": [],
            "candidates": [{
                "id": f"cand-{keyword}", "name": f"{keyword}候选", "verdict": verdict,
                "scores": scores, "total_score": total, "confidence": conf,
                "price_cny": 150.0, "cost_cny": 60.0,
                "profit": {"unit_profit": 40.0, "margin_rate": margin, "breakeven_units": 250},
                "sample_count": 24, "priced_count": 24,
                "price_band": {"min": 99, "median": 150, "max": 199, "count": 24},
                "missing_signals": [],
            }],
        }
    return fake


_SCORES = {"demand": 80.0, "competition": 70.0, "margin": 90.0, "trend": 60.0, "risk": 75.0}


def test_compare_ranking_deterministic():
    fake = _fake_analysis_factory({
        "车载收纳": ("go", 82.0, 0.32, 0.8, _SCORES),
        "车载香薰": ("watch", 66.0, 0.28, 0.7, {**_SCORES, "demand": 95.0}),
        "后备箱收纳": ("go", 82.0, 0.35, 0.75, _SCORES),
    })
    out = deep.compare_keywords(["车载收纳", "车载香薰", "后备箱收纳"], analyze_fn=fake)
    assert out["status"] == "ok"
    # 同为 go、同总分 → 毛利率高者优先：后备箱收纳(0.35) > 车载收纳(0.32) > watch 的车载香薰
    assert out["ranking"] == ["后备箱收纳", "车载收纳", "车载香薰"]
    rows = {r["keyword"]: r for r in out["rows"]}
    assert rows["后备箱收纳"]["rank"] == 1
    assert "82" in rows["后备箱收纳"]["rank_reason"]
    assert out["recommendation"]["keyword"] == "后备箱收纳"
    assert out["recommendation"]["action"] == "优先推进"
    assert out["dimension_leaders"]["demand"]["keyword"] == "车载香薰"


def test_compare_insufficient_excluded_from_ranking():
    fake = _fake_analysis_factory({
        "车载收纳": ("go", 80.0, 0.3, 0.8, _SCORES),
        "量子收纳": ("insufficient_data", None, None, None, _SCORES),
    })
    out = deep.compare_keywords(["车载收纳", "量子收纳"], analyze_fn=fake)
    assert out["ranking"] == ["车载收纳"]
    row = next(r for r in out["rows"] if r["keyword"] == "量子收纳")
    assert row["rank"] is None
    assert "未参与排序" in row["rank_reason"]
    assert "带价商品样本" in row["missing_items"]


def test_compare_validation():
    with pytest.raises(ValueError):
        deep.compare_keywords(["只有一个"])
    with pytest.raises(ValueError):
        deep.compare_keywords(["词一", "词二", "词三", "词四", "词五"])
    with pytest.raises(ValueError):
        deep.compare_keywords(["车载收纳", "车载收纳"])  # 去重后只剩 1 个


# ---------------------------------------------------------------- 敏感度

_GO_PARAMS = dict(price=200.0, cost=80.0, shipping=6.0, fee_rate=0.05, ad_rate=0.08,
                  return_rate=0.05, return_loss_rate=0.5, fixed=10000.0,
                  scores={"demand": 80.0, "competition": 70.0, "margin": 90.0,
                          "trend": 60.0, "risk": 75.0},
                  confidence=0.8, go_eligible=True)


def test_sensitivity_return_rate_flip_matches_analytic():
    out = deep.sensitivity_analysis(**_GO_PARAMS)
    assert out["status"] == "ok"
    assert out["base"]["verdict"] == "go"
    assert out["base"]["profit"]["margin_rate"] >= 0.25
    flip = out["scans"]["return_rate"]["flip"]
    assert flip is not None
    assert flip["from_verdict"] == "go" and flip["to_verdict"] != "go"
    analytic = out["thresholds"]["return_rate_max_for_go"]
    assert analytic is not None
    # 保 go 解析阈值已含总分门槛折算，扫描翻转点应在其后一个步长(0.01)内
    assert 0 <= flip["value"] - analytic <= 0.01 + 1e-9
    # 毛利门槛翻转点与毛利解析阈值一致
    margin_flip = out["scans"]["return_rate"]["margin_gate_flip"]
    margin_analytic = out["thresholds"]["return_rate_max_for_go_margin"]
    assert margin_flip is not None and margin_analytic is not None
    assert 0 <= margin_flip["value"] - margin_analytic <= 0.01 + 1e-9
    assert any("退货率超" in line for line in out["summary_lines"])


def test_sensitivity_cost_ceiling_and_price_floor():
    out = deep.sensitivity_analysis(**_GO_PARAMS)
    cost_flip = out["scans"]["cost"]["flip"]
    assert cost_flip is not None and cost_flip["from_verdict"] == "go"
    ceiling = out["thresholds"]["cost_ceiling_for_go"]
    assert ceiling is not None and ceiling > _GO_PARAMS["cost"]
    # 翻转拿货价在解析上限之后一个步长内（步长 = cost*0.02=1.6）
    assert 0 <= cost_flip["value"] - ceiling <= 1.6 + 0.01
    price_flip = out["scans"]["price"]["flip"]
    assert price_flip is not None and price_flip["from_verdict"] == "go"
    floor = out["thresholds"]["price_floor_for_go"]
    assert floor is not None and floor < _GO_PARAMS["price"]
    # 价格扫描自高向低：翻转价在解析下限之下一个步长内（步长 = price*0.02=4）
    assert 0 <= floor - price_flip["value"] <= 4.0 + 0.01


def test_sensitivity_breakeven_return_rate():
    out = deep.sensitivity_analysis(**_GO_PARAMS)
    be = out["thresholds"]["return_rate_breakeven"]
    assert be is not None and be > out["thresholds"]["return_rate_max_for_go_margin"]
    loss_flip = out["scans"]["return_rate"]["loss_flip"]
    if be <= 0.60:
        assert loss_flip is not None
        assert abs(loss_flip["value"] - be) <= 0.02


def test_sensitivity_missing_cost_refuses():
    out = deep.sensitivity_analysis(price=200.0, cost=None)
    assert out["status"] == "insufficient_data"
    assert "拿货价" in out["missing_items"]
    assert out["scans"] is None


def test_sensitivity_go_ineligible_caps_watch():
    out = deep.sensitivity_analysis(**{**_GO_PARAMS, "go_eligible": False})
    assert out["base"]["verdict"] == "watch"


def test_sensitivity_candidate_insufficient():
    cand = {"id": "c1", "name": "缺价候选", "price_cny": None, "cost_cny": None,
            "priced_count": 1, "verdict": "insufficient_data"}
    out = deep.sensitivity_for_candidate(cand)
    assert out["status"] == "insufficient_data"
    assert "拿货价" in out["missing_items"] and "带价商品样本" in out["missing_items"]


# ---------------------------------------------------------------- 历史联动

def _case(cid, keyword, verdict, profit=None, created="2026-12-10T10:00:00+00:00"):
    outcome = None
    if profit is not None or verdict == "watch":
        outcome = {"listed": True, "listed_at": "2026-12-11", "product": "车载收纳盒",
                   "actual_units": 30.0, "actual_gross_profit": profit,
                   "note": "", "updated_at": "2026-12-12T10:00:00+00:00"}
    return {"id": cid, "analysis_id": f"a-{cid}", "question": f"{keyword}值得做吗",
            "keyword": keyword, "keywords": [keyword], "conclusion": f"{keyword}结论",
            "verdict": verdict, "confidence": 0.7, "created_at": created,
            "outcome": outcome}


def test_history_hit_miss_pending():
    cases = [
        _case("c1", "车载收纳", "go", profit=1200.0),
        _case("c2", "车载收纳", "go", profit=-300.0, created="2026-12-09T10:00:00+00:00"),
        _case("c3", "车载收纳", "go", profit=None, created="2026-12-13T10:00:00+00:00"),
        _case("c4", "宠物用品", "go", profit=500.0),
    ]
    # c3: go 未回填 → outcome 需为 None（_case 对 go+profit None 不生成 outcome）
    out = deep.history_linkage("车载收纳", cases=cases)
    assert out["matched_count"] == 3
    assert out["hit_count"] == 1 and out["miss_count"] == 1 and out["pending_count"] == 1
    assert out["hit_rate"] == 0.5 and out["hit_rate_sample"] == 2
    assert "50%" in out["badge"]["label"]
    statuses = {c["case_id"]: c["outcome_status"] for c in out["cases"]}
    assert statuses == {"c1": "hit", "c2": "miss", "c3": "pending_outcome"}


def test_history_no_cases():
    out = deep.history_linkage("车载收纳", cases=[])
    assert out["matched_count"] == 0
    assert out["hit_rate"] is None
    assert out["badge"]["label"] == "无历史结论"


def test_history_non_go_not_counted_in_hit_rate():
    cases = [_case("c1", "车载收纳", "watch", profit=800.0)]
    out = deep.history_linkage("车载收纳", cases=cases)
    assert out["matched_count"] == 1
    assert out["filled_count"] == 1
    assert out["hit_rate"] is None and out["hit_rate_sample"] == 0
    assert out["cases"][0]["outcome_status"] == "filled_non_go"


def test_history_substring_match_tier():
    cases = [_case("c1", "车载收纳盒", "go", profit=100.0)]
    out = deep.history_linkage("车载收纳", cases=cases)
    assert out["matched_count"] == 1
    assert out["cases"][0]["match_tier"] == 2


# ---------------------------------------------------------------- 路由

@pytest.fixture()
def deep_client():
    app = FastAPI()
    app.include_router(deep_router)
    with TestClient(app) as c:
        yield c


def test_router_distribution_with_products(deep_client):
    r = deep_client.post("/api/selection/deep/distribution",
                         json={"keyword": "车载收纳", "products": _products(
                             [20, 25, 30, 35, 40, 160, 165, 170, 175, 180])})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["source"] == "provided_products"
    assert sum(b["count"] for b in d["buckets"]) == 10


def test_router_distribution_insufficient(deep_client):
    r = deep_client.post("/api/selection/deep/distribution",
                         json={"keyword": "车载收纳", "products": _products([50])})
    assert r.status_code == 200
    assert r.json()["status"] == "insufficient_data"


def test_router_sensitivity_params(deep_client):
    r = deep_client.post("/api/selection/deep/sensitivity", json={
        "price_cny": 200, "cost_cny": 80, "shipping_cny": 6,
        "platform_fee_rate": 0.05, "ad_rate": 0.08, "return_rate": 0.05,
        "return_loss_rate": 0.5, "fixed_cost_cny": 10000,
        "scores": _SCORES, "confidence": 0.8})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["mode"] == "params"
    assert d["scans"]["return_rate"]["flip"] is not None


def test_router_compare_validation_422(deep_client):
    r = deep_client.post("/api/selection/deep/compare", json={"keywords": ["只有一个"]})
    assert r.status_code == 422


def test_router_history(deep_client, monkeypatch):
    monkeypatch.setattr(deep, "_load_cases",
                        lambda: [_case("c1", "车载收纳", "go", profit=100.0)])
    r = deep_client.get("/api/selection/deep/history", params={"keyword": "车载收纳"})
    assert r.status_code == 200
    d = r.json()
    assert d["matched_count"] == 1 and d["hit_count"] == 1
    r2 = deep_client.get("/api/selection/deep/history", params={"keyword": "车"})
    assert r2.status_code == 422


def test_bundle_insufficient_no_fabrication(monkeypatch):
    def fake_analyze(keyword, market, budget, weights, use_real=True):
        return {"keyword": keyword, "selection_status": "insufficient_data",
                "data_status": "unreachable_fallback", "candidates": [],
                "missing_items": ["真实商品样本"], "real_products": [],
                "data_notes": ["联盟无 key"], "real_error": "needs_key"}
    monkeypatch.setattr(deep, "analyze", fake_analyze)
    monkeypatch.setattr(deep, "_load_cases", lambda: [])
    out = deep.deep_bundle("车载收纳")
    assert out["selection_status"] == "insufficient_data"
    assert out["distribution"]["status"] == "insufficient_data"
    assert out["sensitivity"]["status"] == "insufficient_data"
    assert out["sensitivity"]["scans"] is None
    assert out["history"]["badge"]["label"] == "无历史结论"
