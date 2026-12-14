"""deep2-gates 九域契约测试：空状态口径 / 错误形状 / 角色门控 / 未覆盖端点。

盘点背景（2026-12-14 实测）：九域 162 个端点中仅 4 个从未被既有测试引用
（products/export/history、exports/{id}/download、sales/records、
hotspots/deep/explained）；本文件补齐这 4 个并系统化钉住契约层：

- 空状态口径：空库下每域返回空集合 + 0 计数 + 诚实提示/口径字段，
  不编造数据（库存预测 ready=false 明示缺订单、命中率 null 明示样本不足）。
- 错误形状现状（重要）：域路由（products/orders/inventory/customers/
  marketing/p1）业务错误为 {"detail": str}；aftersale/team/auth 与
  请求校验错误为统一信封 {"error": {code, message}}。两种形状并存是
  已知不一致（见 deep2-gates 证据报告，待协调者派修统一）；本文件按域
  钉住现状，任一域形状漂移都会使测试失败并触发复核。
- 角色门控：九域运营端点 operator 放行；管理端门禁端点
  （eval run/release-check、结论沉淀审批、platform 管理）operator 403。
- 未登录：九域端点一律 401 unauthorized 信封。

全部经 conftest 的 client/operator_client/anon_client 夹具（主应用 +
鉴权中间件），不自建裸应用，避免绕过门控层。
"""
import pytest

# ---------- 空状态口径：商品中心 ----------

def test_products_empty_state_contract(client):
    body = client.get("/api/products").json()
    assert body["items"] == [] and body["total"] == 0 and body["total_all"] == 0
    assert {c["value"] for c in body["channels"]} == {
        "taobao", "pinduoduo", "douyin", "jd", "other"}
    assert all(c["count"] == 0 for c in body["channels"])
    views = {v["key"]: v["count"] for v in body["views"]}
    assert views["all"] == 0 and views["on_sale"] == 0


def test_products_export_history_empty_contract(client):
    """补未覆盖端点：导出历史空状态为 {items: [], total: 0}。"""
    r = client.get("/api/products/export/history")
    assert r.status_code == 200
    assert r.json() == {"items": [], "total": 0}


def test_products_adapters_needs_config_contract(client):
    body = client.get("/api/products/adapters").json()
    assert body["items"], "适配器清单不应为空"
    for item in body["items"]:
        # 未配置平台直连时必须明示 needs_config + 接入路径，不假装已同步
        assert item["status"] == "needs_config"
        assert item["access_path"] and item["sync_note"]


def test_products_pagination_contract(client):
    body = client.get("/api/products", params={"page": 1, "page_size": 5}).json()
    assert body["total"] == 0 and body["items"] == []
    # page=0 现状为钳制后 200（非 422）；钉住现状，改严时须同步更新本断言
    r = client.get("/api/products", params={"page": 0})
    assert r.status_code == 200 and r.json()["items"] == []


# ---------- 空状态口径：交易中心 ----------

def test_orders_empty_state_contract(client):
    body = client.get("/api/orders").json()
    assert body["items"] == [] and body["total"] == 0
    summary = body["summary"]
    assert summary["order_count"] == 0 and summary["total_amount"] == 0
    assert all(v == 0 for v in summary["by_status"].values())
    assert set(summary["by_status"]) == {
        "pending_pay", "pending_ship", "shipped", "completed",
        "refunding", "refunded", "cancelled"}
    assert "来源" in summary["basis"]  # 口径明示，不编造


def test_orders_aux_empty_contracts(client):
    assert client.get("/api/orders/shipments").json() == {"items": [], "total": 0}
    assert client.get("/api/orders/export/history").json() == {"items": [], "total": 0}
    stats = client.get("/api/orders/reason-stats").json()
    assert stats["total_refund_orders"] == 0 and stats["distribution"] == []
    assert stats["untagged"] == {"count": 0, "amount": 0.0}
    adapters = client.get("/api/orders/adapters").json()["items"]
    assert adapters and all(a["status"] == "needs_config" for a in adapters)
    assert all(a["current_source"] for a in adapters)


def test_orders_reason_dictionary_seeded_contract(client):
    items = client.get("/api/orders/reason-dictionary").json()["items"]
    assert items, "退款原因字典应有种子条目"
    assert all(i["is_seed"] is True and i["active"] is True for i in items)
    assert {"quality", "size", "mismatch"} <= {i["code"] for i in items}


# ---------- 空状态口径：库存履约 / 客户中心 ----------

def test_inventory_empty_state_contract(client):
    body = client.get("/api/inventory").json()
    assert body["items"] == [] and body["total"] == 0
    assert body["page"] == 1 and body["page_size"] == 20 and body["total_pages"] == 0
    assert body["low_stock_count"] == 0 and body["total_quantity"] == 0
    assert "可用" in body["layer_basis"]  # 数量口径明示


def test_inventory_aux_empty_contracts(client):
    alerts = client.get("/api/inventory/alerts").json()
    assert alerts["items"] == [] and alerts["total"] == 0 and "无低库存" in alerts["notice"]
    # 发货视图对订单表做防御式探测：订单域未被触碰前 ready=false 并明示
    # 未就绪原因（诚实降级）；触碰订单域后 ready=true 且空记录明示
    shipments = client.get("/api/inventory/shipments").json()
    assert shipments["items"] == [] and shipments["total"] == 0
    assert shipments["notice"]
    client.get("/api/orders")
    shipments = client.get("/api/inventory/shipments").json()
    assert shipments["ready"] is True and shipments["source"] == "shipments"
    assert shipments["items"] == [] and "暂无发货记录" in shipments["notice"]
    for path in ("/api/inventory/suppliers", "/api/inventory/stocktakes",
                 "/api/inventory/exports"):
        body = client.get(path).json()
        assert body["items"] == [] and body["total"] == 0, path
    purchases = client.get("/api/inventory/purchases").json()
    assert purchases["items"] == [] and all(
        v == 0 for v in purchases["status_counts"].values())
    transfers = client.get("/api/inventory/transfers").json()
    assert transfers["items"] == [] and "调拨" in transfers["notice"]


def test_inventory_forecast_refuses_without_data_contract(client):
    """无销量数据时预测必须拒绝编造：ready=false + missing 明示。"""
    body = client.get("/api/inventory/forecast").json()
    assert body["ready"] is False and body["items"] == []
    assert body["missing"] and "不编造" in body["notice"]
    assert body["params"] == {"days": 30, "lead_time_days": 7, "review_days": 7}


def test_customers_empty_state_contract(client):
    body = client.get("/api/customers").json()
    assert body["items"] == [] and body["total"] == 0 and body["total_pages"] == 0
    assert "暂无客户档案" in body["notice"]
    assert all(v == 0 for v in body["segment_counts"].values())
    assert "复购" in body["segment_rules"]  # 人群规则口径明示


def test_customers_unlinked_empty_contract(client):
    body = client.get("/api/customers/unlinked-consultations").json()
    assert body["items"] == [] and body["total"] == 0
    assert "关联规则" in body["link_rule"]
    # 订单表防御式探测：未触碰订单域时 orders_ready=false（明示未就绪），
    # 触碰后为 true；两种状态下 order_count 均为 0、不编造关联
    assert body["order_count"] == 0 and body["orders_ready"] in (True, False)
    client.get("/api/orders")
    body = client.get("/api/customers/unlinked-consultations").json()
    assert body["orders_ready"] is True and body["order_count"] == 0
    # 演示工单不计入客户聚合且明示排除数（种子工单 10 张）
    assert body["demo_tickets_excluded"] >= 1


# ---------- 空状态口径：营销中心 ----------

def test_marketing_empty_state_contract(client):
    body = client.get("/api/marketing/campaigns").json()
    assert body["items"] == [] and body["total"] == 0 and body["total_pages"] == 0
    assert all(v == 0 for v in body["status_counts"].values())
    assert "无订单显示无数据" in body["effect_basis"]
    assert client.get("/api/marketing/promo/plans").json() == {"items": [], "total": 0}
    assert client.get("/api/marketing/ads/rows").json() == {"items": [], "total": 0}


def test_marketing_ads_diagnosis_no_data_contract(client):
    body = client.get("/api/marketing/ads/diagnosis").json()
    assert body["status"] == "no_data" and body["has_data"] is False
    assert body["overall"] is None and body["plans"] == [] and body["actions"] == []
    assert "导入" in body["note"]


def test_marketing_reference_calendar_is_reference_only(client):
    items = client.get("/api/marketing/reference-calendar").json()["items"]
    assert items and all(i["is_reference"] is True for i in items)
    assert all(i["platforms"] and i["tip"] for i in items)


# ---------- 空状态口径：市场洞察（评价/告警） ----------

def test_reviews_empty_state_contract(client):
    body = client.get("/api/reviews").json()
    assert body["items"] == [] and body["total"] == 0
    dist = {d["code"]: d for d in body["sentiment_distribution"]}
    assert set(dist) == {"positive", "neutral", "negative"}
    assert all(d["count"] == 0 and d["share"] == 0.0 for d in dist.values())
    assert client.get("/api/reviews/improvements").json() == {"items": [], "total": 0}


def test_alerts_empty_state_contract(client):
    body = client.get("/api/alerts").json()
    assert body["items"] == []
    summary = body["summary"]
    assert summary["total"] == 0 and summary["open_high"] == 0
    assert all(v == 0 for v in summary["by_status"].values())
    assert all(v == 0 for v in summary["by_level"].values())
    rules = {r["code"]: r for r in body["rules"]}
    assert rules["low_stock"]["domain"] == "inventory"
    assert all(r["domain_label"] for r in rules.values())


def test_hotspots_deep_explained_contract(client):
    """补未覆盖端点：深度热点解释与日报同源，带 velocity/佐证分。"""
    body = client.get("/api/hotspots/deep/explained").json()
    assert body["items"], "深度热点解释不应为空"
    # matched_count = 命中关注清单的条数（items 含未命中项，逐项带
    # watchlist_match 结构：matched/matched_terms/relevance）
    assert body["matched_count"] == sum(
        1 for i in body["items"] if i["watchlist_match"]["matched"])
    assert 0 < body["matched_count"] <= len(body["items"])
    for i in body["items"]:
        wm = i["watchlist_match"]
        assert wm["matched"] is bool(wm["matched_terms"])
        assert wm["relevance"] >= 0
    item = body["items"][0]
    for key in ("id", "topic", "heat", "velocity", "corroboration_score",
                "source_count", "baseline_missing", "explanation", "evidence"):
        assert key in item
    assert client.get("/api/hotspots/deep/seed-events").json() == {"items": []}
    card = client.get("/api/hotspots/deep/card-payload").json()
    assert card["feishu"]["msg_type"] == "interactive"
    assert card["topic"] == item["topic"]


# ---------- 空状态口径：数据分析 ----------

def test_data_analysis_empty_contracts(client):
    summary = client.get("/api/sales/summary").json()
    assert summary["record_count"] == 0 and summary["refund_rate"] == 0.0
    assert summary["top_products"] == [] and summary["by_category"] == []
    # 补未覆盖端点：销售记录空状态
    assert client.get("/api/sales/records").json() == {"items": []}
    assert client.get("/api/review/cases").json() == {"items": []}
    assert client.get("/api/review/deep/predictions").json() == {"items": []}
    assert client.get("/api/review/deep/conclusions").json() == {"items": []}


def test_hit_rate_insufficient_sample_contract(client):
    """样本不足时命中率必须为 null 并明示，不给假数字。"""
    body = client.get("/api/review/hit-rate").json()
    assert body["hit_rate"] is None and body["sample_size"] == 0
    assert "样本不足" in body["note"]
    report = client.get("/api/review/report").json()
    assert report["hit_rate"]["hit_rate"] is None
    assert report["category_profit_ranking"] == []


def test_hypotheses_empty_state_contract(client):
    body = client.get("/api/hypotheses").json()
    assert body["items"] == [] and body["total"] == 0
    assert body["summary"]["pending"] == 0 and "暂无假设" in body["notice"]
    objects = client.get("/api/reports/objects").json()
    assert objects["items"] == [] and objects["total"] == 0
    sources = {s["source"]: s for s in objects["sources"]}
    assert sources["reports"]["available"] is True


def test_category_review_empty_contract(client):
    body = client.get("/api/review/deep/category-review").json()
    assert body["categories"] == [] and body["sampled_go_cases"] == 0
    assert "强类目" in body["strength_rule"]


def test_weekly_review_empty_contract(client):
    body = client.get("/api/review/deep/weekly").json()
    assert body["window_days"] == 7 and body["date_from"] < body["date_to"]
    assert "不可算" in body["markdown"]  # 空样本明示不可算


# ---------- 空状态口径：售后 / Agent 团队中心 ----------

def test_aftersale_list_contract(client):
    body = client.get("/api/aftersale").json()
    assert body["total"] == len(body["items"]) == body["views"]["all"]
    assert set(body["stage_labels"]) == {"refund", "return", "negotiating"}
    for stage in body["stage_labels"]:
        filtered = client.get("/api/aftersale", params={"stage": stage}).json()
        assert filtered["total"] == body["views"][stage]
        assert all(i["stage"] == stage for i in filtered["items"])
    # 排除演示件后只减不增（种子工单为演示数据）
    real = client.get("/api/aftersale", params={"include_demo": False}).json()
    assert real["total"] <= body["total"]
    assert all(i["is_demo"] is False for i in real["items"])


def test_team_overview_contract(client):
    body = client.get("/api/team/overview").json()
    assert body["date"] and "UTC" in body["date_basis"]
    agents = {a["id"]: a for a in body["agents"]}
    assert "Supervisor" in agents
    for a in body["agents"]:
        assert a["role"] and a["domain"] and a["domain_label"]
        assert a["today_runs"] == 0  # 空库无今日运行，不编造


def test_team_pipelines_idle_contract(client):
    items = client.get("/api/team/pipelines").json()["items"]
    assert items and items[0]["id"] == "selection_chain"
    known = {"idle", "running", "waiting_approval", "completed", "failed"}
    for pipe in items:
        for step in pipe["steps"]:
            assert step["status"] in known, (pipe["id"], step)
            if step["status"] == "idle":
                # idle 步骤无引用运行且给出人类可读原因（文案随步骤而异）
                assert step["ref_id"] is None and step["detail"]
    # 选品链空库全 idle；客服链因种子工单呈现真实进度（非编造 idle）
    by_id = {p["id"]: p for p in items}
    assert all(s["status"] == "idle" for s in by_id["selection_chain"]["steps"])
    support_steps = {s["key"]: s for s in by_id["support_chain"]["steps"]}
    assert support_steps["triage"]["status"] == "completed"
    assert support_steps["approval"]["status"] == "waiting_approval"


def test_team_approvals_groups_contract(client):
    groups = {g["class"]: g for g in client.get("/api/team/approvals").json()["groups"]}
    assert "price_watch" in groups and "support_drafts" in groups
    assert groups["price_watch"]["count"] == 0 and groups["price_watch"]["items"] == []
    for g in groups.values():
        assert g["count"] == len(g["items"])
        assert g["expired_count"] <= g["count"]
    assert client.get("/api/team/running").json() == {"tasks": [], "count": 0}
    todos = client.get("/api/team/supervisor/todos").json()
    assert todos["items"] == [] and todos["pending_total"] == 0


def test_team_channels_needs_config_contract(client):
    items = client.get("/api/team/channels").json()["items"]
    assert items
    for item in items:
        assert item["adapter_status"] == "needs_config"
        assert item["products"] == 0 and item["orders"] == 0
        assert item["data_source"] == "none"


def test_team_graph_contract(client):
    graphs = client.get("/api/team/graph").json()["graphs"]
    assert graphs and graphs[0]["id"] == "team_graph"
    node_ids = {n["id"] for n in graphs[0]["nodes"]}
    assert {"START", "Scout"} <= node_ids


# ---------- 错误契约：404 / 422 形状按域钉住 ----------

DETAIL_404 = [
    "/api/products/nope", "/api/inventory/nope/detail", "/api/customers/nope",
    "/api/marketing/campaigns/nope", "/api/marketing/promo/plans/nope",
    "/api/inventory/stocktakes/nope",
    "/api/products/export/nope/download", "/api/orders/export/nope/download",
    "/api/exports/nope/download",  # 补未覆盖端点：通用导出下载 404
]

ENVELOPE_404 = [
    "/api/aftersale/nope", "/api/team/agents/nope/workbench",
]


@pytest.mark.parametrize("path", DETAIL_404)
def test_domain_404_detail_shape(client, path):
    """域路由业务 404 现状为 {"detail": str}（与统一信封并存，见文件头）。"""
    r = client.get(path)
    assert r.status_code == 404, (path, r.text)
    body = r.json()
    assert set(body) == {"detail"} and isinstance(body["detail"], str) and body["detail"]


@pytest.mark.parametrize("path", ENVELOPE_404)
def test_envelope_404_shape(client, path):
    r = client.get(path)
    assert r.status_code == 404, (path, r.text)
    err = r.json()["error"]
    assert err["code"] == "not_found" and err["message"]


def test_validation_422_envelope_contract(client):
    """请求校验失败统一走信封 validation_error（路径/查询/体）。"""
    cases = [
        ("get", "/api/orders/nope", {}),  # order_id 须为整数
        ("get", "/api/review/deep/attribution", {}),  # product 必填查询参数
        ("post", "/api/orders", {"json": {}}),
        ("post", "/api/marketing/promo/calc", {"json": {}}),
        ("post", "/api/aftersale/nope/decide", {"json": {"action": "agree"}}),
    ]
    for method, path, kw in cases:
        r = getattr(client, method)(path, **kw)
        assert r.status_code == 422, (method, path, r.text)
        assert r.json()["error"]["code"] == "validation_error", (method, path)


def test_domain_422_detail_shape(client):
    """域内业务校验 422 现状为 {"detail": str}，且文案可读（中文原因）。"""
    cases = [
        ("post", "/api/products", {"json": {}}, "商品名"),
        ("post", "/api/marketing/campaigns", {"json": {}}, "活动名称"),
        ("post", "/api/hypotheses", {"json": {}}, "商品名"),
        ("get", "/api/inventory", {"params": {"sort": "bogus"}}, "排序"),
        ("get", "/api/marketing/campaigns", {"params": {"sort": "bogus"}}, "排序"),
    ]
    for method, path, kw, needle in cases:
        r = getattr(client, method)(path, **kw)
        assert r.status_code == 422, (method, path, r.text)
        assert needle in r.json()["detail"], (method, path, r.text)


def test_aftersale_invalid_stage_and_decision_contract(client):
    r = client.get("/api/aftersale", params={"stage": "bogus"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post("/api/aftersale/nope/decide", json={"decision": "bogus"})
    assert r.status_code == 422 and "decision" in r.json()["error"]["message"]


def test_alerts_ack_unknown_contract(client):
    r = client.put("/api/alerts/99999/ack", json={"action": "ack"})
    assert r.status_code == 404 and r.json()["detail"]
    r = client.put("/api/alerts/99999/ack", json={"action": "bogus"})
    assert r.status_code in (404, 422)  # 不存在优先或动作校验优先均可，但不得 200/500


# ---------- 角色门控：401 / 403 ----------

NINE_DOMAIN_GETS = [
    "/api/products", "/api/orders", "/api/inventory", "/api/customers",
    "/api/marketing/campaigns", "/api/reviews", "/api/alerts",
    "/api/aftersale", "/api/team/overview", "/api/team/approvals",
    "/api/hypotheses", "/api/reports/objects", "/api/sales/summary",
    "/api/review/hit-rate", "/api/hotspots/deep/explained",
]


@pytest.mark.parametrize("path", NINE_DOMAIN_GETS)
def test_anon_401_nine_domains(anon_client, path):
    r = anon_client.get(path)
    assert r.status_code == 401, (path, r.text)
    assert r.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("path", NINE_DOMAIN_GETS)
def test_operator_allowed_nine_domains(operator_client, path):
    r = operator_client.get(path)
    assert r.status_code == 200, (path, r.text)


def test_operator_blocked_admin_gates(operator_client):
    """管理端门禁：评估运行/发布检查/结论沉淀审批/平台管理 operator 403。"""
    cases = [
        ("post", "/api/eval/run", {"json": {}}),
        ("post", "/api/eval/release-check", {"json": {}}),
        ("post", "/api/review/deep/conclusions/approve", {"json": {}}),
        ("get", "/api/platform/skills", {}),
        ("get", "/api/platform/mcp/servers", {}),
        ("get", "/api/sources", {}),
    ]
    for method, path, kw in cases:
        r = getattr(operator_client, method)(path, **kw)
        assert r.status_code == 403, (method, path, r.text)
        assert r.json()["error"]["code"] == "forbidden", (method, path)
    # 评估报告只读对 operator 放行（复盘可见，门禁动作不可）
    assert operator_client.get("/api/eval/report").status_code == 200


def test_admin_allowed_admin_gates(client):
    assert client.get("/api/platform/skills").status_code == 200
    assert client.get("/api/sources").status_code == 200
