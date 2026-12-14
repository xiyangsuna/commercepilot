"""2026-12-14 系统化 bug 扫荡回归测试（线1 F1–F19 + 线3 H1 后端侧）。

每项对应扫荡报告中的独立问题：复现输入在修复前会 500/泄漏/越权，
修复后应返回结构化中文错误或正确结果。
"""
import pytest


# ---- F1 热点字符串热度不再崩溃 ----
def test_numeric_parses_chinese_heat_strings():
    from app.services.hotspots import _numeric

    assert _numeric("144 万热度") == 1_440_000
    assert _numeric("1,234") == 1234
    assert _numeric("3.2亿") == 320_000_000
    assert _numeric("abc") == 10.0
    assert _numeric(-5) == 10.0
    assert _numeric(None) == 10.0


def test_hotspots_pagination_bounds(client):
    assert client.get("/api/hotspots?page=0").status_code == 422
    assert client.get("/api/hotspots?page_size=10000").status_code == 422
    assert client.get("/api/hotspots?page=1&page_size=5").status_code == 200


# ---- F3/F12/F17/F18 写接口校验 ----
def test_deduct_items_string_element_422_no_echo(client):
    r = client.post("/api/inventory/deduct-by-order",
                    json={"order_id": "o1", "items": ["bad-item"]})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_error"
    # 不回显 pydantic 原始 repr / 输入值
    assert "Input should be" not in r.text
    assert "bad-item" not in body["error"]["message"]


def test_promo_calc_unknown_field_422(client):
    r = client.post("/api/marketing/promo/calc", json={
        "price_cny": 100, "cost_cny": 50, "discount_rate": 0.5})
    assert r.status_code == 422


def test_numeric_upper_bounds_422(client):
    r = client.post("/api/selection/profit", json={
        "price_cny": 1e12, "cost_cny": 50})
    assert r.status_code == 422
    r = client.post("/api/inventory/deduct-by-order", json={
        "order_id": "o1",
        "items": [{"sku_code": "S1", "quantity": 10 ** 15}]})
    assert r.status_code == 422


# ---- F4 eval 未知 suite ----
def test_eval_unknown_suite_422(client):
    r = client.post("/api/eval/run", json={"suites": ["no-such-suite"]})
    assert r.status_code == 422
    r = client.post("/api/eval/release-check",
                    json={"suites": ["no-such-suite"]})
    assert r.status_code == 422


# ---- F5 weather 上游异常结构化 502 ----
def test_weather_upstream_429_becomes_502(client, monkeypatch):
    import importlib

    conn_router = importlib.import_module("app.connectors.router")
    from app.connectors.weather import WeatherUpstreamError

    def boom(city="杭州", client=None):
        raise WeatherUpstreamError("天气服务请求过于频繁，请稍后重试", 429)

    monkeypatch.setattr(conn_router, "query_weather", boom)
    r = client.get("/api/connectors/weather?city=杭州")
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "connector_error"


def test_weather_empty_city_422(client):
    assert client.get("/api/connectors/weather?city=").status_code == 422


# ---- F7 gap tokens 限 admin ----
def test_gap_tokens_operator_forbidden(operator_client):
    assert operator_client.get("/api/gap/tokens").status_code == 403
    r = operator_client.post("/api/gap/tokens", json={"name": "x"})
    assert r.status_code == 403


def test_gap_tokens_admin_ok(client):
    assert client.get("/api/gap/tokens").status_code == 200


# ---- F8/F11 全局错误结构 ----
def test_unknown_route_structured_chinese(anon_client):
    r = anon_client.get("/api/definitely-not-a-route")
    assert r.status_code in (401, 404)
    body = r.json()
    assert "error" in body and body["error"]["message"]


def test_validation_error_chinese_no_input_echo(client):
    r = client.post("/api/selection/profit", json={"price_cny": "not-a-number"})
    assert r.status_code == 422
    assert "not-a-number" not in r.json()["error"]["message"]


# ---- F13/F14 不存在资源 404 ----
def test_published_missing_404(anon_client):
    r = anon_client.get("/api/governance/published/no-such-slug")
    assert r.status_code == 404


def test_llm_costs_missing_run_404(client):
    r = client.get("/api/llm/costs/no-such-run-id")
    assert r.status_code == 404


# ---- F2 异步分析失败落终态 ----
def test_analysis_failure_reconciles_to_failed(client, monkeypatch):
    from datetime import datetime, timezone

    from app import db

    aid = "ana-bugsweep-fail"
    now = datetime.now(timezone.utc).isoformat()
    db.save_analysis(aid, "会失败的问题", "domestic", "queued", None,
                     {"id": aid, "question": "会失败的问题",
                      "market": "domestic", "status": "queued",
                      "created_at": now}, now, now)
    # 模拟队列任务已失败但分析记录仍 queued（task_id 与 analysis_id 同键）
    db.save_task(aid, "run_analysis_job", "failed", {}, now)
    db.update_task(aid, status="failed", error="RuntimeError: boom",
                   finished_at=now)
    r = client.get(f"/api/analysis/{aid}")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "failed"
    assert data.get("terminal") is True
    assert "RuntimeError" not in r.text


# ---- F6 长任务软超时 202 + 轮询 ----
def test_long_job_returns_202_and_polls(client, monkeypatch):
    monkeypatch.setenv("SYNC_JOB_WAIT_SECONDS", "0")
    r = client.post("/api/selection/analyze", json={
        "keyword": "宠物智能喂食器", "market": "domestic",
        "budget_cny": 10000})
    assert r.status_code in (200, 202)
    if r.status_code == 202:
        task_id = r.json()["task_id"]
        poll = client.get(f"/api/jobs/{task_id}")
        assert poll.status_code == 200
        assert poll.json()["status"] in (
            "queued", "running", "completed", "failed")


def test_jobs_unknown_task_404(client):
    assert client.get("/api/jobs/no-such-task").status_code == 404


# ---- F16 治理写端点权限先于 body 校验 ----
def test_governance_write_operator_bad_body_403_first(operator_client):
    r = operator_client.put("/api/governance/brand",
                            json={"brand": {"bad": ["x"] * 3}})
    assert r.status_code in (403, 404)


# ---- F19 card-action 参数校验 ----
def test_card_action_invalid_action_422(client):
    r = client.post("/api/hotspots/deep/card-action", json={
        "action": "explode", "topic": "测试话题"})
    assert r.status_code == 422


# ---- H1 selection profit assumptions 透传 ----
def test_profit_assumptions_roundtrip(client):
    r = client.post("/api/selection/profit", json={
        "price_cny": 299, "cost_cny": 148, "shipping_cny": 6,
        "platform_fee_rate": 0.05, "ad_rate": 0.08, "return_rate": 0.07,
        "return_loss_rate": 0.3, "fixed_cost_cny": 10000})
    assert r.status_code == 200
    data = r.json()
    assert data["assumptions"]["shipping_cny"] == 6
    assert data["assumptions"]["ad_rate"] == 0.08
    assert data["unit_profit"] == pytest.approx(99.85, abs=0.2)


def test_selection_candidates_carry_assumptions(client):
    r = client.post("/api/selection/analyze", json={
        "keyword": "宠物智能喂食器", "market": "domestic",
        "budget_cny": 10000})
    assert r.status_code in (200, 202)
    if r.status_code == 200:
        candidates = r.json().get("candidates") or []
        for cand in candidates:
            assert "assumptions" in cand["profit"]


# ---- F10 规则模式上架物料不再全空 ----
def test_listing_rule_template_not_empty(client):
    r = client.post("/api/listing/materials", json={"params": {
        "product_name": "宠物智能喂食器", "category": "宠物用品",
        "core_selling_points": ["定时定量", "APP 远程控制"],
        "scenarios": ["上班族养猫"], "price_cny": 299}})
    assert r.status_code in (200, 201)
    data = r.json()
    material = data.get("material") or data
    assert material.get("generation_mode") in ("rule_template", "llm")
    text = str(material)
    assert "定时定量" in text


# ---- 分片复验发现的回归：批量改价部分成功 + 校验文案中文标签 ----
def test_batch_price_partial_success_keeps_valid_items(client):
    a = client.post("/api/products", json={
        "name": "扫荡批量甲", "platform": "taobao",
        "url": "https://item.taobao.com/item.htm?id=9101",
        "price_cny": 40, "cost_cny": 20}).json()["product"]
    b = client.post("/api/products", json={
        "name": "扫荡批量乙", "platform": "taobao",
        "url": "https://item.taobao.com/item.htm?id=9102",
        "price_cny": 40, "cost_cny": 20}).json()["product"]
    r = client.post("/api/products/batch-price", json={"items": [
        {"product_id": a["id"], "price_cny": 45},
        {"product_id": b["id"], "price_cny": 0},
        {"product_id": b["id"], "price_cny": 10 ** 12}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success_count"] == 1 and body["failed_count"] == 2
    assert client.get(f"/api/products/{a['id']}").json()["price_cny"] == 45


def test_validation_message_uses_chinese_field_labels(client):
    r = client.post("/api/products", json={
        "name": "扫荡校验", "platform": "taobao", "price_cny": 10,
        "cost_cny": -1})
    assert r.status_code == 422
    message = r.json()["error"]["message"]
    assert "拿货价" in message and "cost_cny" not in message


def test_import_invalidates_hotspots_cache(client):
    # 先填充热点缓存，再导入：导入条目须立即可见，不等 20s TTL 过期。
    assert client.get("/api/hotspots", params={"page_size": 50}).status_code == 200
    r = client.post("/api/sources/import", json={
        "source_name": "扫荡缓存失效", "records": [
            {"platform": "xiaohongshu", "title": "扫荡导入热点",
             "url": "https://example.com/sweep-cache", "likes": 88}]})
    assert r.status_code == 200 and r.json()["imported"] == 1
    items = client.get("/api/hotspots", params={"page_size": 50}).json()["items"]
    assert any(h["is_demo"] is False and "扫荡导入热点" in h["topic"]
               for h in items)


def test_same_second_logins_get_distinct_sessions(client):
    # 同一秒内两次登录须产生不同会话（jti 唯一化），且可逐个撤销。
    from fastapi.testclient import TestClient

    from app.main import app
    from tests.conftest import ADMIN_PASS, ADMIN_USER

    with TestClient(app) as c1, TestClient(app) as c2:
        assert c1.post("/api/auth/login", json={
            "username": ADMIN_USER, "password": ADMIN_PASS}).status_code == 200
        assert c2.post("/api/auth/login", json={
            "username": ADMIN_USER, "password": ADMIN_PASS}).status_code == 200
        data = c1.get("/api/accounts/sessions").json()
        current = [s for s in data["items"] if s["is_current"]]
        others = [s for s in data["items"] if not s["is_current"]]
        assert len(current) == 1 and others, data
        # c2 的会话是独立一条：逐个撤销后 c2 失效、c1 不受影响
        c2_id = c2.get("/api/accounts/sessions").json()["current_session_id"]
        assert c2_id != current[0]["session_id"]
        assert c1.delete(
            f"/api/accounts/sessions/{c2_id}").status_code == 200
        assert c2.get("/api/auth/me").status_code == 401
        assert c1.get("/api/auth/me").status_code == 200
