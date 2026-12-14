"""默认配置包：幂等播种、不覆盖用户改动、默认成本诚实标注。"""
from app.services import defaults, merchant_config, selection, watchlist


def test_seed_merchant_costs_idempotent(client):
    # client fixture 启动已播种（startup seed_all）：三类目默认成本可查
    items = merchant_config.list_configs()
    defaults_items = [i for i in items if i["source"] == "default"]
    assert len(defaults_items) == 3
    cats = {i["category"] for i in defaults_items}
    assert cats == {"汽车用品", "宠物用品", "家居日用"}
    # 再次播种不重复、不覆盖
    report = defaults.seed_merchant_costs()
    assert report["seeded"] == 0
    assert len(merchant_config.list_configs()) == 3


def test_user_edit_turns_source_user_and_survives_reseed(client):
    r = client.post("/api/merchant/costs", json={
        "platform": "taobao", "category": "汽车用品",
        "purchase_cost_cny": 22.5, "shipping_cny": 7,
        "platform_fee_rate": 0.05, "ad_rate": 0.08,
        "return_rate": 0.08, "return_loss_rate": 0.5,
    })
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "user"
    # 重播种不覆盖用户改动
    defaults.seed_all()
    cfg = [i for i in merchant_config.list_configs() if i["category"] == "汽车用品"][0]
    assert cfg["source"] == "user"
    assert cfg["purchase_cost_cny"] == 22.5


def test_seed_watchlist_and_policies(client):
    items = watchlist.list_items()
    flat = items["items"] if isinstance(items, dict) else items
    terms = {i["term"] for i in flat}
    assert {"车载收纳", "汽车香薰", "宠物智能喂食器", "后备箱收纳"} <= terms
    assert defaults.seed_watchlist()["seeded"] == 0  # 幂等

    from app.services import support_policy

    pols = {p["id"]: p for p in support_policy.list_policies(include_archived=True)}
    for pid in ("POL-RETURN-01", "POL-SHIP-01", "POL-WARRANTY-01", "POL-INVOICE-01"):
        assert pid in pols, f"缺少默认政策 {pid}"
        assert pols[pid]["created_by"] == "system_seed"
    assert defaults.seed_policies()["seeded"] == 0


def test_default_cost_marks_conclusion_and_lowers_confidence(client):
    # 默认成本路径
    cost, basis, detail, cfg, _ = selection._resolve_cost("车载收纳盒", "汽车用品", ["taobao"], None)
    assert basis == "merchant_default"
    assert cost == 18.0
    stats = {"priced_count": 10, "priced_ratio": 1.0}
    scores = {"demand": 80, "competition": 70, "margin": 70, "trend": 60, "risk": 70}
    conf_default = selection._confidence(stats, scores, "merchant_default", [])
    conf_user = selection._confidence(stats, scores, "merchant_manual", [])
    assert conf_default < conf_user


def test_selection_candidate_carries_default_note(client, monkeypatch):
    products = [
        {"title": f"车载收纳盒 款{i}", "price_cny": 39.9 + i * 3, "platform": "taobao",
         "shop": f"店{i}", "source": "test", "fetched_at": "2026-12-13T00:00:00+00:00"}
        for i in range(6)
    ]

    def fake_fetch(keyword, market, **kw):
        # _fetch_real 现返回 8 元组（perf 三路并行新增 source_status）
        return products, "ok", None, {"available": False}, [], None, "test", []

    monkeypatch.setattr(selection, "_fetch_real", fake_fetch)
    # force_refresh 绕过选品结果缓存，保证走 fake 拉源路径
    result = selection.analyze("车载收纳", "domestic", 10000, force_refresh=True)
    cands = [c for c in result["candidates"] if c.get("cost_note")]
    assert cands, "默认成本结论应带 cost_note 明示"
    assert cands[0]["cost_note"] == "使用默认成本参数（待确认）"
    assert "使用默认成本参数（待确认）" in cands[0]["verdict_reason"]
    assert cands[0]["provenance"]["cost_basis"] == "merchant_default"


def test_automation_default_on(client, monkeypatch):
    from app import automation

    monkeypatch.delenv("AUTOMATION_ENABLED", raising=False)
    assert automation.automation_enabled() is True
    monkeypatch.setenv("AUTOMATION_ENABLED", "0")
    assert automation.automation_enabled() is False
