"""P0-7/P0-8：销售导入、outcome 复盘、watchlist 商家化、推送重试。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    from app import db
    db.init_db()
    app = FastAPI()
    from app.services.review_router import router
    app.include_router(router)
    with TestClient(app) as c:
        yield c


TAOBAO_CSV = """订单号,订单创建时间,宝贝标题,类目,购买数量,实付金额,退款金额,成本
T1001,2026-12-01 10:20:00,车载香氛固体香薰,汽车用品,3,¥129.90,0,60
T1002,2026-12-02,车载香氛固体香薰,汽车用品,2,"89.90",10,40
T1003,2026-12-03,宠物智能喂食器,宠物用品,1,299.00,0,180
T1004,2026-12-04,坏行商品,汽车用品,1,不是数字,0,10
"""

PDD_CSV = """订单编号,支付时间,商品名称,销售数量,成交金额
P2001,2026/12/05,座椅缝隙收纳盒,5,74.50
"""


def _mk_case(cid="case-ana-1", verdict="go", keyword="车载香氛"):
    from app import cases
    return cases.save_case_from_analysis({
        "id": cid.replace("case-", ""), "question": f"{keyword} 入场时机",
        "keyword": keyword, "conclusion": "建议入场",
        "candidate": {"verdict": verdict},
        "confidence": {"score": 0.72}})


# ---------------- 销售导入 ----------------

def test_sales_import_taobao_mapping_and_bad_row(env):
    r = env.post("/api/sales/import",
                 json={"csv_text": TAOBAO_CSV, "source": "taobao"})
    assert r.status_code == 200
    rep = r.json()
    assert rep["total_rows"] == 4
    assert rep["imported"] == 3
    assert rep["deduped"] == 0
    assert len(rep["failed"]) == 1 and rep["failed"][0]["line"] == 5
    assert rep["fields_mapped"]["product"] == "宝贝标题"
    s = env.get("/api/sales/summary").json()
    assert s["record_count"] == 3
    assert s["total_quantity"] == 6
    assert s["total_amount"] == pytest.approx(518.80)
    assert s["total_refund"] == 10


def test_sales_import_dedupe(env):
    env.post("/api/sales/import", json={"csv_text": TAOBAO_CSV})
    rep = env.post("/api/sales/import",
                   json={"csv_text": TAOBAO_CSV}).json()
    assert rep["imported"] == 0
    assert rep["deduped"] == 3
    assert env.get("/api/sales/summary").json()["record_count"] == 3


def test_sales_import_pdd_and_custom_mapping(env):
    rep = env.post("/api/sales/import", json={"csv_text": PDD_CSV}).json()
    assert rep["imported"] == 1
    custom = "日期,SKU名称,销量,金额\n2026-12-06,后备箱收纳箱,2,119.80\n"
    rep2 = env.post("/api/sales/import", json={
        "csv_text": custom, "mapping": {"product": "SKU名称"}}).json()
    assert rep2["imported"] == 1
    assert rep2["fields_mapped"]["product"] == "SKU名称"


def test_sales_import_missing_required_column(env):
    rep = env.post("/api/sales/import",
                   json={"csv_text": "a,b\n1,2\n"}).json()
    assert rep["imported"] == 0
    assert rep["failed"] and "缺少必填列映射" in rep["failed"][0]["reason"]


# ---------------- outcome 与命中率 ----------------

def test_outcome_backfill_and_hit_rate(env):
    for i, profit in enumerate([3200, 1500, -400, 800]):
        cid = _mk_case(f"case-ana-{i}", keyword=f"品类{i}")
        r = env.post(f"/api/cases/{cid}/outcome", json={
            "listed": True, "listed_at": "2026-12-05",
            "product": "车载香氛固体香薰", "actual_units": 10,
            "actual_gross_profit": profit})
        assert r.status_code == 200
    hr = env.get("/api/review/hit-rate").json()
    assert hr["sample_size"] == 4
    assert hr["hits"] == 3
    assert hr["hit_rate"] == 0.75


def test_hit_rate_no_sample(env):
    hr = env.get("/api/review/hit-rate").json()
    assert hr["hit_rate"] is None
    assert hr["sample_size"] == 0
    assert "样本不足" in hr["note"]


def test_outcome_unknown_case_404(env):
    r = env.post("/api/cases/case-nope/outcome", json={"listed": True})
    assert r.status_code == 404


def test_outcome_sales_check_and_preserved_on_resave(env):
    env.post("/api/sales/import", json={"csv_text": TAOBAO_CSV})
    cid = _mk_case()
    r = env.post(f"/api/cases/{cid}/outcome", json={
        "listed": True, "product": "车载香氛", "actual_gross_profit": 500})
    check = r.json()["sales_check"]
    assert check["matched_records"] == 2
    assert check["total_quantity"] == 5
    # 同一分析重跑沉淀不应清掉 outcome
    _mk_case()
    cases = env.get("/api/review/cases").json()["items"]
    saved = [c for c in cases if c["id"] == cid][0]
    assert saved["outcome"]["actual_gross_profit"] == 500


def test_review_report_category_profit_and_support(env):
    env.post("/api/sales/import", json={"csv_text": TAOBAO_CSV})
    from app import db
    # created_at 用相对时间：support_weekly 按 now-7days 窗口过滤，
    # 写死日期会随日历推移滑出窗口（2026-12-21 CI 实测时间炸弹）
    from datetime import datetime, timedelta, timezone
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    db.save_ticket({"id": "TKT-r1", "text": "物流到哪了",
                    "category": "order_status", "priority": "normal",
                    "status": "approved", "draft": "已查询",
                    "first_response_minutes": 12, "is_demo": False,
                    "created_at": recent})
    rep = env.get("/api/review/report").json()
    ranking = {g["category"]: g for g in rep["category_profit_ranking"]}
    car = ranking["汽车用品"]
    assert car["profit_computable"] is True
    # 129.90+89.90 - (60+40) - 10 = 109.80
    assert car["gross_profit"] == pytest.approx(109.80)
    assert car["refund_rate"] == pytest.approx(10 / 219.80, abs=1e-4)
    sw = rep["support_weekly"]
    assert sw["total_tickets"] >= 1
    assert sw["by_category"].get("order_status", 0) >= 1


# ---------------- watchlist 与热点商家化 ----------------

def test_watchlist_crud(env):
    r = env.post("/api/watchlist", json={"kind": "keyword", "term": "宠物"})
    assert r.status_code == 200 and r.json()["created"] is True
    dup = env.post("/api/watchlist",
                   json={"kind": "keyword", "term": "宠物"}).json()
    assert dup["created"] is False
    env.post("/api/watchlist", json={"kind": "category", "term": "汽车用品"})
    wl = env.get("/api/watchlist").json()
    assert wl["total"] == 2
    assert wl["keywords"] == ["宠物"] and wl["categories"] == ["汽车用品"]
    bad = env.post("/api/watchlist", json={"kind": "nope", "term": "x"})
    assert bad.status_code == 422
    item_id = wl["items"][0]["id"]
    assert env.delete(f"/api/watchlist/{item_id}").status_code == 200
    assert env.get("/api/watchlist").json()["total"] == 1


def test_rank_hotspots_watchlist_priority():
    from app.services.watchlist import rank_hotspots
    items = [
        {"id": "h1", "topic": "美妆新品发布", "category": "美妆",
         "heat": 99, "velocity": 2.0, "market": "domestic", "brands": []},
        {"id": "h2", "topic": "宠物喂食器销量暴涨", "category": "宠物用品",
         "heat": 50, "velocity": 3.0, "market": "domestic", "brands": []},
    ]
    ranked = rank_hotspots(items, watchlist={"keywords": ["宠物"]})
    assert ranked["watchlist_configured"] is True
    assert ranked["matched_count"] == 1
    first = ranked["items"][0]
    assert first["id"] == "h2"
    assert first["watchlist_match"]["matched_terms"][0]["term"] == "宠物"
    assert first["analysis_params"]["keyword"] == "宠物"
    assert first["analysis_params"]["market"] == "domestic"
    # 未命中条目保留在后
    assert ranked["items"][1]["id"] == "h1"


def test_rank_hotspots_no_watchlist(env):
    ranked = env.get("/api/review/hotspot-daily").json()
    assert ranked["watchlist_configured"] is False
    assert ranked["items"]
    assert all("analysis_params" in i for i in ranked["items"])


def test_hotspot_scan_uses_watchlist(env, monkeypatch):
    # 隔离 selection 依赖（reports 经 selection 生成选品清单；
    # 本测试只验证 watchlist 过滤与推送状态落库）
    import sys, types
    stub = types.ModuleType("app.services.selection")
    stub.analyze = lambda *a, **k: {"candidates": []}
    monkeypatch.setitem(sys.modules, "app.services.selection", stub)
    for mod in ("app.services.reports",):
        monkeypatch.delitem(sys.modules, mod, raising=False)
    env.post("/api/watchlist", json={"kind": "keyword", "term": "宠物"})
    monkeypatch.delenv("DINGTALK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("FEISHU_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("WECOM_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("GENERIC_WEBHOOK_URL", raising=False)
    from app.automation import _hotspot_scan, get_last_push_status
    status, detail = _hotspot_scan()
    assert status == "success"
    assert detail["watchlist_configured"] is True
    assert detail["push"]["status"] == "not_configured"
    assert get_last_push_status()["status"] == "not_configured"
    st = env.get("/api/automation/push-status").json()
    assert st["status"] == "not_configured"


# ---------------- 推送重试 ----------------

def test_push_retry_succeeds_third_attempt(env):
    from app.automation import push_with_retry, get_last_push_status
    calls, sleeps = [], []

    def flaky(payload):
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("boom")
        return {"mode": "direct", "any_sent": True}

    rec = push_with_retry(flaky, {}, sleep=sleeps.append)
    assert rec["status"] == "success"
    assert rec["attempts"] == 3
    assert sleeps == [1.0, 2.0]
    assert get_last_push_status()["status"] == "success"


def test_push_retry_exhausted_failed(env):
    from app.automation import push_with_retry, get_last_push_status

    def always_fail(payload):
        raise TimeoutError("slow")

    rec = push_with_retry(always_fail, {}, sleep=lambda s: None)
    assert rec["status"] == "failed"
    assert rec["attempts"] == 3
    assert "TimeoutError" in rec["error"]
    last = get_last_push_status()
    assert last["status"] == "failed" and last["attempts"] == 3


def test_push_retry_any_sent_false_counts_failure(env):
    from app.automation import push_with_retry
    rec = push_with_retry(
        lambda p: {"mode": "direct", "any_sent": False}, {},
        sleep=lambda s: None)
    assert rec["status"] == "failed"
