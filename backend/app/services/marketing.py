"""营销中心-活动策划域：活动日历/大促计划、优惠方案测算、方案保存、活动复盘。

诚实口径：
- 参考日历为行业常见大促节点（典型档期窗口），明示「非商家数据」，
  不混入商家活动列表。
- 优惠测算为确定性纯计算（不进 LLM）：拿货价显式传入优先，否则经
  merchant_config.resolve 按平台+类目解析；命中默认成本（source=default）
  明示「使用默认成本参数（待确认）」；拿货价完全缺失时拒绝毛利结论。
- 复盘聚合防御式读订单表：表不存在/关键列缺失/窗口无订单时明示无订单
  数据，不编造数字。
"""
import json
import math
import uuid
from datetime import date, datetime, timezone

from .. import db
from . import merchant_config, perf_cache

CAMPAIGN_TYPES = {
    "major_sale": "大促",
    "regular": "日常促销",
    "clearance": "清仓",
    "new_launch": "新品首发",
}
CAMPAIGN_STATUSES = {
    "preparing": "筹备中",
    "ongoing": "进行中",
    "ended": "已结束",
    "cancelled": "已取消",
}
DEFAULT_MARGIN_FLOOR = 0.15
DEFAULT_COST_NOTE = "使用默认成本参数（待确认）"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS marketing_campaigns(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    platform TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    campaign_type TEXT NOT NULL DEFAULT 'regular',
    target_gmv_cny REAL,
    target_orders INTEGER,
    status TEXT NOT NULL DEFAULT 'preparing',
    note TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS marketing_promo_plans(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    campaign_id TEXT,
    input_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT,
    updated_at TEXT
);
"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _create_schema():
    c = db.conn()
    c.executescript(_SCHEMA)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def ensure_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("marketing", _create_schema)


# ---------------------------------------------------------------- 参考日历
REFERENCE_CALENDAR = [
    {"key": "new_year_festival", "name": "年货节", "window": "1月上旬-1月下旬",
     "start_md": "01-01", "end_md": "01-28", "platforms": ["taobao", "jd", "pinduoduo", "douyin"],
     "tip": "春节前囤货需求，适合食品、家居、礼盒；提前 2-3 周备货与排期"},
    {"key": "womens_day", "name": "38焕新周", "window": "3月1日-3月8日",
     "start_md": "03-01", "end_md": "03-08", "platforms": ["taobao", "jd", "douyin"],
     "tip": "女性消费与换季品类节点，适合美妆、服饰、个护"},
    {"key": "sale_618", "name": "618", "window": "5月下旬-6月20日",
     "start_md": "05-20", "end_md": "06-20", "platforms": ["taobao", "jd", "pinduoduo", "douyin"],
     "tip": "年中大促，预售与现货双波次；提前 1 个月定价与备货，注意价格保护期"},
    {"key": "sale_99", "name": "99划算节", "window": "9月1日-9月9日",
     "start_md": "09-01", "end_md": "09-09", "platforms": ["taobao", "pinduoduo"],
     "tip": "秋季换季节点，适合服饰、家居、开学季用品"},
    {"key": "sale_1111", "name": "双11", "window": "10月下旬-11月11日",
     "start_md": "10-20", "end_md": "11-11", "platforms": ["taobao", "jd", "pinduoduo", "douyin"],
     "tip": "全年最大促，预售+现货多波次；提前 1-2 个月完成选品、定价、素材与库存计划"},
    {"key": "sale_1212", "name": "双12", "window": "12月1日-12月12日",
     "start_md": "12-01", "end_md": "12-12", "platforms": ["taobao", "jd", "pinduoduo", "douyin"],
     "tip": "年末清仓与返场节点，适合库存清理与冬季品类"},
]


def reference_calendar():
    return {
        "items": [dict(x, is_reference=True) for x in REFERENCE_CALENDAR],
        "total": len(REFERENCE_CALENDAR),
        "is_reference": True,
        "note": "行业参考日历（非商家数据）：档期为行业常见窗口，具体以平台当年公告为准；排期请结合自身库存与成本确认。",
    }


# ---------------------------------------------------------------- 活动 CRUD
def _parse_date(value, field):
    s = str(value or "").strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError(f"{field} 必须是 YYYY-MM-DD 日期")


def _validate_campaign(data, partial=False):
    errs = []
    name = data.get("name")
    if not partial or name is not None:
        if not (name or "").strip():
            errs.append("name（活动名称）不能为空")
    platform = data.get("platform")
    if not partial or platform is not None:
        if not (platform or "").strip():
            errs.append("platform（平台）不能为空")
    start = end = None
    if data.get("start_date") is not None or not partial:
        try:
            start = _parse_date(data.get("start_date"), "start_date")
        except ValueError as e:
            errs.append(str(e))
    if data.get("end_date") is not None or not partial:
        try:
            end = _parse_date(data.get("end_date"), "end_date")
        except ValueError as e:
            errs.append(str(e))
    if start and end and end < start:
        errs.append("end_date 不能早于 start_date")
    ctype = data.get("campaign_type")
    if ctype is not None and ctype not in CAMPAIGN_TYPES:
        errs.append(f"campaign_type 必须是 {list(CAMPAIGN_TYPES)} 之一")
    status = data.get("status")
    if status is not None and status not in CAMPAIGN_STATUSES:
        errs.append(f"status 必须是 {list(CAMPAIGN_STATUSES)} 之一")
    for f in ("target_gmv_cny", "target_orders"):
        v = data.get(f)
        if v is not None and v < 0:
            errs.append(f"{f} 不能为负")
    return errs


def _campaign_row(r):
    if r is None:
        return None
    d = dict(r)
    d["campaign_type_label"] = CAMPAIGN_TYPES.get(d.get("campaign_type"), d.get("campaign_type"))
    d["status_label"] = CAMPAIGN_STATUSES.get(d.get("status"), d.get("status"))
    return d


def create_campaign(name, platform, start_date, end_date, campaign_type="regular",
                    target_gmv_cny=None, target_orders=None, status="preparing", note=None):
    data = {"name": name, "platform": platform, "start_date": start_date,
            "end_date": end_date, "campaign_type": campaign_type,
            "target_gmv_cny": target_gmv_cny, "target_orders": target_orders,
            "status": status, "note": note}
    errs = _validate_campaign(data)
    if errs:
        raise ValueError("; ".join(errs))
    ensure_schema()
    now = _now()
    cid = f"camp-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute(
        "INSERT INTO marketing_campaigns VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, name.strip(), platform.strip(), str(start_date)[:10], str(end_date)[:10],
         campaign_type, target_gmv_cny, target_orders, status, note, now, now))
    c.commit()
    r = c.execute("SELECT * FROM marketing_campaigns WHERE id=?", (cid,)).fetchone()
    c.close()
    return _campaign_row(r)


def list_campaigns(status="", platform="", campaign_type="", q="", sort="start"):
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM marketing_campaigns WHERE (?='' OR status=?) AND (?='' OR platform=?) "
        "AND (?='' OR campaign_type=?) AND (?='' OR name LIKE '%' || ? || '%')",
        (status, status, platform, platform, campaign_type, campaign_type,
         q, q)).fetchall()
    c.close()
    items = [_campaign_row(r) for r in rows]
    if sort == "created":
        items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    elif sort == "end":
        items.sort(key=lambda x: (x.get("end_date") or "", x.get("created_at") or ""))
    else:
        items.sort(key=lambda x: (x.get("start_date") or "", x.get("created_at") or ""))
    return items


def campaign_status_counts() -> dict:
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT status, COUNT(*) AS n FROM marketing_campaigns GROUP BY status").fetchall()
    c.close()
    counts = {s: 0 for s in CAMPAIGN_STATUSES}
    for r in rows:
        counts[r["status"]] = int(r["n"] or 0)
    counts["all"] = sum(counts[s] for s in CAMPAIGN_STATUSES)
    return counts


def get_campaign(campaign_id, with_plans=False):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM marketing_campaigns WHERE id=?", (campaign_id,)).fetchone()
    c.close()
    if r is None:
        return None
    d = _campaign_row(r)
    if with_plans:
        d["plans"] = list_plans(campaign_id=campaign_id)
    return d


def update_campaign(campaign_id, **fields):
    current = get_campaign(campaign_id)
    if current is None:
        return None
    merged = {k: current.get(k) for k in
              ("name", "platform", "start_date", "end_date", "campaign_type",
               "target_gmv_cny", "target_orders", "status", "note")}
    for k, v in fields.items():
        if k in merged:
            merged[k] = v
    errs = _validate_campaign(merged)
    if errs:
        raise ValueError("; ".join(errs))
    c = db.conn()
    c.execute(
        "UPDATE marketing_campaigns SET name=?, platform=?, start_date=?, end_date=?, "
        "campaign_type=?, target_gmv_cny=?, target_orders=?, status=?, note=?, updated_at=? "
        "WHERE id=?",
        (merged["name"].strip(), merged["platform"].strip(), str(merged["start_date"])[:10],
         str(merged["end_date"])[:10], merged["campaign_type"], merged["target_gmv_cny"],
         merged["target_orders"], merged["status"], merged["note"], _now(), campaign_id))
    c.commit()
    c.close()
    return get_campaign(campaign_id)


def delete_campaign(campaign_id):
    """删除活动；其优惠方案保留但解除关联（测算快照不连带删除）。"""
    ensure_schema()
    c = db.conn()
    cur = c.execute("DELETE FROM marketing_campaigns WHERE id=?", (campaign_id,))
    n = cur.rowcount
    if n:
        c.execute("UPDATE marketing_promo_plans SET campaign_id=NULL, updated_at=? WHERE campaign_id=?",
                  (_now(), campaign_id))
    c.commit()
    c.close()
    return n > 0


# ---------------------------------------------------------------- 优惠测算
def _resolve_costs(price, purchase_cost_cny, platform, category, product_name,
                   shipping_cny, rates_in):
    """解析拿货价/运费/费率。返回 (costs, basis, cost_note, assumptions_missing, missing_items)。

    costs: {purchase_cost_cny, shipping_cny, platform_fee_rate, ad_rate,
            return_rate, return_loss_rate}；拿货价缺失时 purchase_cost_cny=None。
    """
    cfg, matched_by = None, None
    if purchase_cost_cny is None or shipping_cny is None or any(
            rates_in.get(f) is None for f in merchant_config.RATE_FIELDS):
        res = merchant_config.resolve(platform or "", category or "", product_name or "")
        cfg, matched_by = res["config"], res["matched_by"]

    assumptions_missing, missing_items = [], []
    cost_note, basis = None, "explicit"
    if purchase_cost_cny is not None:
        cost = float(purchase_cost_cny)
    elif cfg is not None and cfg.get("purchase_cost_cny") is not None:
        cost = float(cfg["purchase_cost_cny"])
        src = cfg.get("source")
        basis = ("merchant_default" if src == "default"
                 else "merchant_csv" if src == "csv_import" else "merchant_manual")
        if src == "default":
            cost_note = DEFAULT_COST_NOTE
    else:
        cost = None
        basis = "missing"
        missing_items.append("拿货价")

    if shipping_cny is not None:
        shipping = float(shipping_cny)
    else:
        shipping = merchant_config.shipping_for(cfg, price)
        if shipping is None:
            shipping = 0.0
            assumptions_missing.append("运费")

    rates = {}
    for f in merchant_config.RATE_FIELDS:
        v = rates_in.get(f)
        if v is None and cfg is not None:
            v = cfg.get(f)
        if v is None:
            rates[f] = 0.0
            assumptions_missing.append(merchant_config.FIELD_LABELS[f])
        else:
            rates[f] = float(v)

    costs = {"purchase_cost_cny": cost, "shipping_cny": round(shipping, 2), **rates}
    detail = {"basis": basis, "matched_by": matched_by,
              "config_id": cfg.get("id") if cfg else None,
              "config_source": cfg.get("source") if cfg else None,
              "config_platform": cfg.get("platform") if cfg else None,
              "config_category": cfg.get("category") if cfg else None}
    return costs, detail, cost_note, assumptions_missing, missing_items


def _scheme_label(scheme):
    t = scheme.get("type")
    if t == "full_reduction":
        return f"满{scheme['threshold_cny']:g}减{scheme['amount_cny']:g}"
    if t == "discount":
        return f"{scheme['rate'] * 10:g}折"
    if t == "coupon":
        return f"满{scheme['threshold_cny']:g}减{scheme['face_cny']:g}券"
    return str(t)


def _validate_scheme(scheme):
    t = scheme.get("type")
    if t == "full_reduction":
        if not scheme.get("threshold_cny") or float(scheme["threshold_cny"]) <= 0:
            raise ValueError("满减方案 threshold_cny（门槛）必须 > 0")
        if scheme.get("amount_cny") is None or float(scheme["amount_cny"]) < 0:
            raise ValueError("满减方案 amount_cny（减额）不能为负")
        if float(scheme["amount_cny"]) > float(scheme["threshold_cny"]):
            raise ValueError("满减方案减额不能大于门槛")
    elif t == "discount":
        r = scheme.get("rate")
        if r is None or not (0 < float(r) <= 1):
            raise ValueError("折扣方案 rate 必须在 (0,1] 之间（0.8 表示 8 折）")
    elif t == "coupon":
        if scheme.get("face_cny") is None or float(scheme["face_cny"]) < 0:
            raise ValueError("优惠券方案 face_cny（面额）不能为负")
        if scheme.get("threshold_cny") is not None and float(scheme["threshold_cny"]) < 0:
            raise ValueError("优惠券方案 threshold_cny（门槛）不能为负")
    else:
        raise ValueError("方案 type 必须是 full_reduction / discount / coupon")


def _apply_scheme(order_total, scheme):
    """对订单总额应用单个方案。返回 (new_total, triggered, note)。"""
    t = scheme["type"]
    if t == "discount":
        return round(order_total * float(scheme["rate"]), 2), True, None
    if t == "full_reduction":
        threshold = float(scheme["threshold_cny"])
        amount = float(scheme["amount_cny"])
        if order_total < threshold:
            return order_total, False, f"未达满减门槛（订单 ¥{order_total:.2f} < 满 ¥{threshold:g}），本方案未触发"
        times = int(order_total // threshold) if scheme.get("repeatable") else 1
        return round(max(0.0, order_total - amount * times), 2), True, (
            f"每满叠加 {times} 次" if times > 1 else None)
    if t == "coupon":
        threshold = float(scheme.get("threshold_cny") or 0)
        face = float(scheme["face_cny"])
        if order_total < threshold:
            return order_total, False, f"未达优惠券使用门槛（订单 ¥{order_total:.2f} < 满 ¥{threshold:g}），本方案未触发"
        return round(max(0.0, order_total - face), 2), True, None
    return order_total, False, None


def _unit_economics(received_unit, costs, fixed_cost_cny):
    """让利后单件经济性：口径与选品 calc_profit 一致（费率按实收计提）。"""
    fee = received_unit * costs["platform_fee_rate"]
    ad = received_unit * costs["ad_rate"]
    ret_loss = received_unit * costs["return_rate"] * costs["return_loss_rate"]
    unit = received_unit - costs["purchase_cost_cny"] - costs["shipping_cny"] - fee - ad - ret_loss
    margin = unit / received_unit if received_unit else 0.0
    breakeven = int(math.ceil(fixed_cost_cny / unit)) if (unit > 0 and fixed_cost_cny) else None
    return {
        "received_cny": round(received_unit, 2),
        "unit_profit": round(unit, 2),
        "margin_rate": round(margin, 4),
        "breakeven_units": breakeven,
        "breakdown": {
            "received": round(received_unit, 2),
            "purchase_cost": round(costs["purchase_cost_cny"], 2),
            "shipping": round(costs["shipping_cny"], 2),
            "platform_fee": round(fee, 2),
            "ad_cost": round(ad, 2),
            "return_loss": round(ret_loss, 2),
        },
    }


def _compare(econ, baseline, margin_floor):
    """与不促销基线对比 + 保本销量变化 + 风险提示。"""
    warnings = []
    unit, base_unit = econ["unit_profit"], baseline["unit_profit"]
    if unit <= 0:
        warnings.append("单件亏损：让利后单件毛利 ≤ 0，卖得越多亏得越多，请下调让利或提价")
    elif econ["margin_rate"] < margin_floor:
        warnings.append(f"毛利率 {econ['margin_rate']:.1%} 低于警戒阈值 {margin_floor:.0%}，促销空间过薄")
    uplift = None
    if unit > 0 and base_unit > 0:
        uplift = round(base_unit / unit - 1, 4)
        if uplift > 0:
            warnings.append(f"保总毛利需销量提升 {uplift:.1%}，请确认活动流量能覆盖")
    return {
        "unit_profit_delta": round(unit - base_unit, 2),
        "margin_rate_delta": round(econ["margin_rate"] - baseline["margin_rate"], 4),
        "received_delta": round(econ["received_cny"] - baseline["received_cny"], 2),
        "breakeven_units": econ["breakeven_units"],
        "breakeven_units_delta": (
            econ["breakeven_units"] - baseline["breakeven_units"]
            if econ["breakeven_units"] is not None and baseline["breakeven_units"] is not None else None),
        "sales_uplift_to_hold_profit": uplift,
        "warnings": warnings,
    }


def calc_promo(price_cny, schemes=None, quantity=1, purchase_cost_cny=None,
               platform="", category="", product_name="", shipping_cny=None,
               platform_fee_rate=None, ad_rate=None, return_rate=None,
               return_loss_rate=None, fixed_cost_cny=None,
               margin_floor_rate=DEFAULT_MARGIN_FLOOR):
    """优惠方案测算（确定性）。schemes: [{type, ..., stackable, repeatable}]。"""
    if price_cny is None or float(price_cny) <= 0:
        raise ValueError("price_cny（商品售价）必须 > 0")
    price = float(price_cny)
    qty = int(quantity or 1)
    if qty < 1:
        raise ValueError("quantity（购买件数）必须 ≥ 1")
    schemes = schemes or []
    for s in schemes:
        _validate_scheme(s)
    rates_in = {"platform_fee_rate": platform_fee_rate, "ad_rate": ad_rate,
                "return_rate": return_rate, "return_loss_rate": return_loss_rate}
    for f, v in rates_in.items():
        if v is not None and not (0 <= float(v) <= 1):
            raise ValueError(f"{f} 必须在 0-1 之间")
    if purchase_cost_cny is not None and float(purchase_cost_cny) <= 0:
        raise ValueError("purchase_cost_cny（拿货价）必须 > 0")
    if shipping_cny is not None and float(shipping_cny) < 0:
        raise ValueError("shipping_cny（运费）不能为负")
    floor = DEFAULT_MARGIN_FLOOR if margin_floor_rate is None else float(margin_floor_rate)
    if not (0 <= floor <= 1):
        raise ValueError("margin_floor_rate 必须在 0-1 之间")
    fixed = float(fixed_cost_cny) if fixed_cost_cny else None

    costs, cost_detail, cost_note, assumptions_missing, missing_items = _resolve_costs(
        price, purchase_cost_cny, platform, category, product_name, shipping_cny, rates_in)

    base = {
        "price_cny": price, "quantity": qty,
        "order_total_cny": round(price * qty, 2),
        "costs_used": costs, "cost_detail": cost_detail, "cost_note": cost_note,
        "assumptions_missing": assumptions_missing,
        "margin_floor_rate": floor, "fixed_cost_cny": fixed,
        "engine": "deterministic",
    }
    if costs["purchase_cost_cny"] is None:
        return {**base, "status": "insufficient_data", "missing_items": missing_items,
                "baseline": None, "schemes": [], "combined": None,
                "note": "拿货价缺失，拒绝给出毛利结论：请在测算中填写拿货价，或先在管理后台配置商家成本（平台+类目）后重算。"}

    order_total = round(price * qty, 2)
    baseline = _unit_economics(price, costs, fixed)
    baseline.update({"key": "baseline", "label": "不促销", "triggered": True, "notes": []})
    baseline["warnings"] = (["不促销基线单件已亏损，请先核对售价与拿货价"]
                            if baseline["unit_profit"] <= 0 else [])

    scheme_results = []
    for i, s in enumerate(schemes):
        new_total, triggered, note = _apply_scheme(order_total, s)
        econ = _unit_economics(new_total / qty, costs, fixed)
        cmp_ = _compare(econ, baseline, floor)
        scheme_results.append({
            "key": f"scheme-{i + 1}", "label": _scheme_label(s), "scheme": s,
            "stackable": bool(s.get("stackable", True)),
            "triggered": triggered,
            "order_received_cny": round(new_total, 2),
            "discount_depth": round(1 - new_total / order_total, 4) if order_total else 0.0,
            **econ, **cmp_,
            "notes": [note] if note else [],
        })

    combined = None
    stackable = [(i, s) for i, s in enumerate(schemes) if s.get("stackable", True)]
    excluded = [_scheme_label(s) for s in schemes if not s.get("stackable", True)]
    if len(schemes) >= 2 and stackable:
        running = order_total
        notes = []
        order = {"discount": 0, "full_reduction": 1, "coupon": 2}
        for _, s in sorted(stackable, key=lambda x: order.get(x[1]["type"], 9)):
            running, triggered, note = _apply_scheme(running, s)
            notes.append(f"{_scheme_label(s)}：{'已触发' if triggered else '未触发'}"
                         + (f"（{note}）" if note else ""))
        econ = _unit_economics(running / qty, costs, fixed)
        cmp_ = _compare(econ, baseline, floor)
        if excluded:
            notes.append("非叠加方案不进入组合：" + "、".join(excluded))
        combined = {
            "key": "combined", "label": "叠加组合", "triggered": True,
            "order_received_cny": round(running, 2),
            "discount_depth": round(1 - running / order_total, 4) if order_total else 0.0,
            "applied_schemes": [_scheme_label(s) for _, s in stackable],
            **econ, **cmp_, "notes": notes,
        }

    warnings_all = []
    for r in scheme_results + ([combined] if combined else []):
        for w in r["warnings"]:
            warnings_all.append(f"{r['label']}：{w}")
    result = {**base, "status": "ok", "missing_items": [],
              "baseline": baseline, "schemes": scheme_results,
              "combined": combined, "warnings": warnings_all,
              "note": "测算口径：平台扣点/广告/退货损耗按让利后实收价计提；满减与优惠券按订单总额判门槛；叠加顺序为折扣→满减→优惠券。"}
    result["agent_advice"] = campaign_agent_advice(result)
    return result


# ---------------------------------------------------------------- 方案保存
def save_plan(name, input_data, result, campaign_id=None):
    if not (name or "").strip():
        raise ValueError("name（方案名称）不能为空")
    if campaign_id and get_campaign(campaign_id) is None:
        raise ValueError("关联活动不存在")
    ensure_schema()
    now = _now()
    pid = f"plan-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO marketing_promo_plans VALUES(?,?,?,?,?,?,?)",
              (pid, name.strip(), campaign_id or None,
               json.dumps(input_data or {}, ensure_ascii=False),
               json.dumps(result or {}, ensure_ascii=False), now, now))
    c.commit()
    c.close()
    return get_plan(pid)


def _plan_row(r, full=True):
    if r is None:
        return None
    d = dict(r)
    result = json.loads(d.pop("result_json") or "{}")
    inp = json.loads(d.pop("input_json") or "{}")
    d["status"] = result.get("status")
    d["cost_note"] = result.get("cost_note")
    if full:
        d["input"] = inp
        d["result"] = result
    else:
        d["summary"] = {
            "baseline_margin_rate": (result.get("baseline") or {}).get("margin_rate"),
            "schemes": [{"label": s.get("label"), "margin_rate": s.get("margin_rate"),
                         "unit_profit": s.get("unit_profit")} for s in result.get("schemes", [])],
            "combined_margin_rate": (result.get("combined") or {}).get("margin_rate"),
        }
    if d.get("campaign_id"):
        camp = get_campaign(d["campaign_id"])
        d["campaign_name"] = camp["name"] if camp else None
    else:
        d["campaign_name"] = None
    return d


def list_plans(campaign_id=""):
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM marketing_promo_plans WHERE (?='' OR campaign_id=?) ORDER BY created_at DESC",
        (campaign_id, campaign_id)).fetchall()
    c.close()
    return [_plan_row(r, full=False) for r in rows]


def get_plan(plan_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM marketing_promo_plans WHERE id=?", (plan_id,)).fetchone()
    c.close()
    return _plan_row(r, full=True)


def delete_plan(plan_id):
    ensure_schema()
    c = db.conn()
    cur = c.execute("DELETE FROM marketing_promo_plans WHERE id=?", (plan_id,))
    c.commit()
    n = cur.rowcount
    c.close()
    return n > 0


# ---------------------------------------------------------------- 活动复盘
_ORDER_TABLE_CANDIDATES = ("orders", "order_records", "sales_orders", "merchant_orders", "trade_orders")
_AMOUNT_COLS = ("amount_cny", "total_cny", "pay_amount_cny", "amount", "total_amount", "gmv_cny", "paid_cny")
_DATE_COLS = ("paid_at", "order_date", "created_at", "order_time", "pay_time")
_PLATFORM_COLS = ("platform", "channel", "shop_platform")
_QTY_COLS = ("quantity", "qty", "item_count", "units")


def _probe_order_table(c):
    tables = {r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for t in _ORDER_TABLE_CANDIDATES:
        if t in tables:
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({t})").fetchall()}
            amount = next((x for x in _AMOUNT_COLS if x in cols), None)
            dcol = next((x for x in _DATE_COLS if x in cols), None)
            if amount and dcol:
                return t, amount, dcol, next((x for x in _PLATFORM_COLS if x in cols), None), \
                    next((x for x in _QTY_COLS if x in cols), None)
            return t, None, None, None, None
    return None, None, None, None, None


def campaign_review_data(campaign_id):
    camp = get_campaign(campaign_id)
    if camp is None:
        return None
    out = {
        "campaign_id": camp["id"], "campaign_name": camp["name"],
        "platform": camp["platform"], "start_date": camp["start_date"],
        "end_date": camp["end_date"], "status": camp["status"],
        "target_gmv_cny": camp["target_gmv_cny"], "target_orders": camp["target_orders"],
        "has_order_data": False, "aggregates": None, "attainment": None,
    }
    ensure_schema()
    c = perf_cache.thread_conn()
    table, amount_col, date_col, platform_col, qty_col = _probe_order_table(c)
    if table is None:
        out["note"] = "暂无订单数据：订单域尚未接入（未发现订单表），复盘结论不可得；接入订单数据后本接口将自动聚合活动期间订单。"
        return out
    if not amount_col or not date_col:
        out["note"] = f"暂无可用订单数据：订单表 {table} 缺少金额/日期列，无法聚合复盘。"
        return out
    qty_expr = f", COALESCE(SUM({qty_col}),0) AS units" if qty_col else ""
    bounds = _window_bounds(camp["start_date"], camp["end_date"])
    if bounds:
        sql = (f"SELECT COUNT(*) AS n, COALESCE(SUM({amount_col}),0) AS gmv{qty_expr} FROM {table} "
               f"WHERE {date_col} >= ? AND {date_col} < ?")
        params = [bounds[0], bounds[1]]
    else:
        sql = (f"SELECT COUNT(*) AS n, COALESCE(SUM({amount_col}),0) AS gmv{qty_expr} FROM {table} "
               f"WHERE substr({date_col},1,10) >= ? AND substr({date_col},1,10) <= ?")
        params = [camp["start_date"], camp["end_date"]]
    if platform_col:
        sql += f" AND {platform_col} = ?"
        params.append(camp["platform"])
    row = c.execute(sql, params).fetchone()
    n, gmv = int(row["n"] or 0), float(row["gmv"] or 0)
    if n == 0:
        out["note"] = "活动期间无订单记录（订单表存在但窗口内为空），复盘结论不可得。"
        return out
    units = int(row["units"]) if qty_col else None
    out["has_order_data"] = True
    out["aggregates"] = {
        "order_count": n, "gmv_cny": round(gmv, 2),
        "avg_order_value_cny": round(gmv / n, 2) if n else None,
        "units": units, "source_table": table,
    }
    out["attainment"] = {
        "gmv_rate": round(gmv / camp["target_gmv_cny"], 4) if camp["target_gmv_cny"] else None,
        "orders_rate": round(n / camp["target_orders"], 4) if camp["target_orders"] else None,
    }
    out["note"] = "聚合口径：活动日期窗口内订单（按订单日期列），平台列存在时按活动平台过滤。"
    return out


# ---------------------------------------------------------------- 效果回看

_EFFECT_DATE_COLS = ("ordered_at", "paid_at", "order_date", "created_at",
                     "order_time", "pay_time")
_EFFECT_PRODUCT_COLS = ("product_name", "product", "title", "item_title",
                        "goods_name", "product_title", "item_name")
_EFFECT_SKU_COLS = ("sku", "sku_code", "sku_id")


def _estimate_discount(received: float, scheme: dict) -> float:
    """按方案规则反推让利：received 为订单实收（优惠后）金额。

    口径：折扣按实收/(1-折扣率)-实收反推；满减/券在实收+减额达门槛时计减额
    （每满叠加按优惠前金额估算次数）。仅为估算，响应中标注口径。
    """
    t = scheme.get("type")
    try:
        if t == "discount":
            rate = float(scheme.get("rate") or 1)
            if 0 < rate < 1:
                return round(received / rate - received, 2)
            return 0.0
        if t == "full_reduction":
            threshold = float(scheme.get("threshold_cny") or 0)
            amount = float(scheme.get("amount_cny") or 0)
            if threshold <= 0 or received + amount < threshold:
                return 0.0
            times = int((received + amount) // threshold) if scheme.get("repeatable") else 1
            return round(amount * max(1, times), 2)
        if t == "coupon":
            threshold = float(scheme.get("threshold_cny") or 0)
            face = float(scheme.get("face_cny") or 0)
            return round(face, 2) if received + face >= threshold else 0.0
    except (TypeError, ValueError):
        return 0.0
    return 0.0


def _window_bounds(start_date, end_date):
    """活动窗口 [start, end] → 半开区间 (start, end+1天)，可用索引的范围谓词。

    日期列为 ISO 日期/时间字符串时字典序与时间序一致；解析失败回退 None
    （调用方退回 substr 谓词）。"""
    try:
        end = date.fromisoformat(str(end_date)[:10])
    except (ValueError, TypeError):
        return None
    from datetime import timedelta
    return str(start_date)[:10], (end + timedelta(days=1)).isoformat()


def _effect_orders(camp: dict, window=None):
    """读取活动窗口订单行。返回 (rows, source_table, missing_reason)。

    window 可传 (start, end_exclusive) 覆盖活动窗口（批量汇总时一次拉
    并集窗口再按活动过滤）；行内含 odate/platform 供过滤。"""
    ensure_schema()
    c = perf_cache.thread_conn()
    table, amount_col, _dc, platform_col, qty_col = _probe_order_table(c)
    if table is None:
        return None, None, "暂无订单数据：订单域尚未接入（未发现订单表），效果回看不可得；导入订单后将自动聚合。"
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    amount_col = amount_col or next((x for x in _AMOUNT_COLS if x in cols), None)
    date_col = next((x for x in _EFFECT_DATE_COLS if x in cols), None)
    if not amount_col or not date_col:
        return None, table, f"暂无可用订单数据：订单表 {table} 缺少金额/日期列，无法聚合效果。"
    product_col = next((x for x in _EFFECT_PRODUCT_COLS if x in cols), None)
    sku_col = next((x for x in _EFFECT_SKU_COLS if x in cols), None)
    status_col = "status" if "status" in cols else None
    select = [f"{amount_col} AS amount", f"{date_col} AS odate"]
    select.append(f"{qty_col} AS qty" if qty_col else "1 AS qty")
    select.append(f"{product_col} AS product" if product_col else "'' AS product")
    select.append(f"{sku_col} AS sku" if sku_col else "'' AS sku")
    select.append(f"{status_col} AS status" if status_col else "'' AS status")
    select.append(f"{platform_col} AS platform" if platform_col else "'' AS platform")
    bounds = window or _window_bounds(camp["start_date"], camp["end_date"])
    if bounds:
        sql = (f"SELECT {', '.join(select)} FROM {table} "
               f"WHERE {date_col} >= ? AND {date_col} < ?")
        params = [bounds[0], bounds[1]]
    else:
        sql = (f"SELECT {', '.join(select)} FROM {table} "
               f"WHERE substr({date_col},1,10) >= ? AND substr({date_col},1,10) <= ?")
        params = [camp["start_date"], camp["end_date"]]
    if platform_col and window is None:
        sql += f" AND {platform_col} = ?"
        params.append(camp["platform"])
    rows = [dict(r) for r in c.execute(sql, params).fetchall()]
    rows = [r for r in rows
            if (r.get("status") or "") not in ("cancelled", "refunded")]
    return rows, table, None


def _campaign_schemes(campaign_id):
    """活动关联方案的优惠规则（单查询解析 input_json，替代逐方案 get_plan）。"""
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT input_json FROM marketing_promo_plans WHERE campaign_id=?"
        " ORDER BY created_at DESC", (campaign_id,)).fetchall()
    schemes = []
    for r in rows:
        try:
            inp = json.loads(r[0] or "{}")
        except (ValueError, TypeError):
            continue
        for s in (inp.get("schemes") or []):
            if isinstance(s, dict) and s.get("type"):
                schemes.append(s)
    return schemes


def campaign_effect_review(campaign_id):
    """活动效果回看：真实订单聚合 + 让利估算 + 毛利影响，缺数据明示。"""
    camp = get_campaign(campaign_id)
    if camp is None:
        return None
    rows, table, missing_reason = _effect_orders(camp)
    return _effect_review_core(camp, rows, table, missing_reason)


def _effect_review_core(camp, rows, table, missing_reason, cfg_memo=None):
    out = {
        "campaign_id": camp["id"], "campaign_name": camp["name"],
        "platform": camp["platform"], "start_date": camp["start_date"],
        "end_date": camp["end_date"], "status": camp["status"],
        "status_label": camp.get("status_label"),
        "target_gmv_cny": camp["target_gmv_cny"],
        "target_orders": camp["target_orders"],
        "has_order_data": False, "aggregates": None, "discount": None,
        "gross": None, "attainment": None, "data_as_of": _now(),
        "window": f"{camp['start_date']} 至 {camp['end_date']}",
    }
    if rows is None:
        out["note"] = missing_reason
        out["next_action"] = "在交易中心导入订单数据后，效果回看将自动聚合活动期订单。"
        return out
    if not rows:
        out["note"] = "活动期间无订单记录（订单表存在但窗口内为空），效果回看不可得。"
        out["next_action"] = "确认活动日期与平台口径，或在交易中心导入活动期订单后回看。"
        return out

    def _f(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    sales = round(sum(_f(r["amount"]) for r in rows), 2)
    units = sum(_f(r["qty"]) for r in rows)
    n = len(rows)
    out["has_order_data"] = True
    out["aggregates"] = {
        "order_count": n, "sales_cny": sales,
        "units": int(units) if float(units).is_integer() else units,
        "avg_order_value_cny": round(sales / n, 2) if n else None,
        "source_table": table,
        "basis": "口径：活动日期窗口内订单（排除已取消/已退款），平台列存在时按活动平台过滤；销售额为订单实收合计。",
    }
    out["attainment"] = {
        "gmv_rate": round(sales / camp["target_gmv_cny"], 4) if camp["target_gmv_cny"] else None,
        "orders_rate": round(n / camp["target_orders"], 4) if camp["target_orders"] else None,
    }

    # 让利成本估算：关联方案快照规则逐单反推
    schemes = _campaign_schemes(camp["id"])
    if schemes:
        total_discount = 0.0
        triggered = 0
        for r in rows:
            best = max((_estimate_discount(_f(r["amount"]), s) for s in schemes),
                       default=0.0)
            total_discount += best
            if best > 0:
                triggered += 1
        out["discount"] = {
            "estimable": True, "discount_cost_cny": round(total_discount, 2),
            "triggered_orders": triggered, "scheme_labels": [_scheme_label(s) for s in schemes],
            "basis": ("估算口径：按关联优惠方案规则对活动期订单逐单反推让利（实收视为优惠后金额；"
                      "多方案取单笔最大让利）。实际让利以平台结算为准。"),
        }
    else:
        out["discount"] = {
            "estimable": False, "discount_cost_cny": None, "triggered_orders": None,
            "basis": "无关联优惠方案快照，无法估算让利成本；在优惠向导中保存方案并挂到本活动后可估算。",
        }

    # 毛利：商家成本配置逐单计算商品成本
    # deep2-perf：resolve 按商品记忆化（原逐单开连接查配置，活动列表秒级主因）
    covered_sales, covered_cost, missing_products = 0.0, 0.0, {}
    _cfg_memo = cfg_memo if cfg_memo is not None else {}
    _ship_memo = {}
    for r in rows:
        amount = _f(r["amount"])
        qty = _f(r["qty"]) or 1
        product = (r.get("product") or "").strip()
        cfg_key = (camp["platform"], product)
        if cfg_key not in _cfg_memo:
            _cfg_memo[cfg_key] = merchant_config.resolve(
                camp["platform"], "", product).get("config")
        cfg = _cfg_memo[cfg_key]
        purchase = cfg.get("purchase_cost_cny") if cfg else None
        if purchase is None:
            key = product or (r.get("sku") or "未知商品")
            missing_products[key] = missing_products.get(key, 0) + 1
            continue
        unit_price = amount / qty if qty else amount
        ship_key = (product, round(unit_price, 2))
        if ship_key not in _ship_memo:
            _ship_memo[ship_key] = merchant_config.shipping_for(cfg, unit_price) or 0.0
        shipping = _ship_memo[ship_key]
        covered_sales += amount
        covered_cost += (float(purchase) + float(shipping)) * qty
    coverage = round(covered_sales / sales, 4) if sales else 0
    if covered_sales > 0:
        gross_profit = round(covered_sales - covered_cost, 2)
        out["gross"] = {
            "available": coverage >= 1.0, "partial": coverage < 1.0,
            "gross_profit_cny": gross_profit,
            "gross_margin_rate": round(gross_profit / covered_sales, 4) if covered_sales else None,
            "product_cost_cny": round(covered_cost, 2),
            "cost_coverage_rate": coverage,
            "missing_products": [{"product": k, "orders": v}
                                 for k, v in sorted(missing_products.items())],
            "margin_impact_cny": (round(-out["discount"]["discount_cost_cny"], 2)
                                  if out["discount"]["estimable"] else None),
            "basis": ("毛利口径：销售额（实收）−商品成本（拿货价+运费，按商家成本配置逐单解析）；"
                      "毛利影响=相对不促销的让利成本（负值）。未计平台佣金/广告/退货损耗，"
                      "完整利润请看经营复盘。"),
            "next_action": ("为缺成本商品补商家成本配置后，毛利覆盖将完整。"
                            if missing_products else None),
        }
    else:
        out["gross"] = {
            "available": False, "partial": False, "gross_profit_cny": None,
            "gross_margin_rate": None, "product_cost_cny": None,
            "cost_coverage_rate": 0,
            "missing_products": [{"product": k, "orders": v}
                                 for k, v in sorted(missing_products.items())],
            "margin_impact_cny": (round(-out["discount"]["discount_cost_cny"], 2)
                                  if out["discount"]["estimable"] else None),
            "basis": "活动期订单商品均无商家成本配置，毛利不可得，不以默认成本冒充真实毛利。",
            "next_action": "在管理后台商家成本配置中为上述商品补拿货价与运费后回看毛利。",
        }
    out["note"] = "效果回看基于真实订单聚合；让利为方案规则估算，毛利为成本配置口径，口径见各区 basis。"
    return out


def _summary_from_review(eff) -> dict:
    agg = eff.get("aggregates") or {}
    return {
        "has_order_data": eff["has_order_data"],
        "order_count": agg.get("order_count"),
        "sales_cny": agg.get("sales_cny"),
        "discount_cost_cny": (eff.get("discount") or {}).get("discount_cost_cny"),
        "gross_profit_cny": (eff.get("gross") or {}).get("gross_profit_cny"),
        "gross_partial": (eff.get("gross") or {}).get("partial"),
        "note": eff.get("note"),
    }


def campaign_effect_summaries(campaigns) -> dict:
    """列表页批量效果摘要：同窗口+平台活动共享一次订单拉取与成本解析缓存。

    返回 {campaign_id: summary}。口径与逐个 campaign_effect_summary 一致。"""
    out = {}
    groups = {}
    for camp in campaigns:
        key = (camp.get("start_date"), camp.get("end_date"), camp.get("platform"))
        groups.setdefault(key, []).append(camp)
    cfg_memo = {}
    for group in groups.values():
        rows, table, missing_reason = _effect_orders(group[0])
        for camp in group:
            eff = _effect_review_core(camp, rows, table, missing_reason,
                                      cfg_memo=cfg_memo)
            out[camp["id"]] = _summary_from_review(eff)
    return out


def campaign_effect_summary(campaign_id) -> dict:
    """列表效果回收列的轻量摘要。"""
    eff = campaign_effect_review(campaign_id)
    if eff is None:
        return {"has_order_data": False, "order_count": None, "sales_cny": None,
                "discount_cost_cny": None, "gross_profit_cny": None,
                "note": "活动不存在"}
    agg = eff.get("aggregates") or {}
    return {
        "has_order_data": eff["has_order_data"],
        "order_count": agg.get("order_count"),
        "sales_cny": agg.get("sales_cny"),
        "discount_cost_cny": (eff.get("discount") or {}).get("discount_cost_cny"),
        "gross_profit_cny": (eff.get("gross") or {}).get("gross_profit_cny"),
        "gross_partial": (eff.get("gross") or {}).get("partial"),
        "note": eff.get("note"),
    }


# ---------------------------------------------------------------- Campaign Agent 建议
def _llm_advice_text(facts):
    """可选 LLM 建议文案（桥接）：仅当 LLM 已启用且显式开启时尝试，失败返回 None 不阻塞。

    数字结论永远来自规则计算；LLM 只润色解读文案。默认关闭以保证测算确定性。
    """
    import os
    if os.environ.get("MARKETING_AGENT_LLM") != "1":
        return None
    try:
        from ..config import llm_status
        if not llm_status().get("enabled"):
            return None
        from ..agents.llm_client import chat_text  # 桥接客户端（存在才用）
        text = chat_text(
            "你是电商活动策划顾问。基于以下确定性测算事实，用中文写 2-3 句活动建议，"
            "只引用给定数字，不得编造新数字：\n" + json.dumps(facts, ensure_ascii=False),
            timeout=20)
        return (text or "").strip() or None
    except Exception:
        return None


def campaign_agent_advice(calc_result):
    """Campaign Agent 规则建议：毛利影响解读 + 风险提示 + 方案排序 + 推荐。

    标注规则口径；数字全部来自测算结果本身，不引入外部假设。
    """
    baseline = calc_result.get("baseline") or {}
    floor = calc_result.get("margin_floor_rate", DEFAULT_MARGIN_FLOOR)
    candidates = list(calc_result.get("schemes") or [])
    if calc_result.get("combined"):
        candidates.append(calc_result["combined"])

    def verdict_of(r):
        if not r.get("triggered", True):
            return "未触发"
        if r["unit_profit"] <= 0:
            return "亏损，禁用"
        if r["margin_rate"] < floor:
            return "毛利过薄，慎用"
        return "可执行"

    ranked = sorted(candidates, key=lambda r: (r.get("triggered", True), r["margin_rate"]), reverse=True)
    ranking = [{
        "label": r["label"], "margin_rate": r["margin_rate"],
        "unit_profit": r["unit_profit"], "received_cny": r["received_cny"],
        "triggered": r.get("triggered", True), "verdict": verdict_of(r),
        "sales_uplift_to_hold_profit": r.get("sales_uplift_to_hold_profit"),
    } for r in ranked]

    impact, risks, actions = [], [], []
    for r in candidates:
        if not r.get("triggered", True):
            impact.append(f"{r['label']}：未达门槛未触发，毛利与不促销一致（{baseline.get('margin_rate', 0):.1%}），等于没有促销")
            actions.append(f"{r['label']}：下调门槛或引导凑单（组合装/加购），否则该方案无实际让利效果")
            continue
        impact.append(
            f"{r['label']}：单件实收 ¥{r['received_cny']:.2f}，毛利率 {baseline.get('margin_rate', 0):.1%} → "
            f"{r['margin_rate']:.1%}（{r['margin_rate_delta']:+.1%}），单件毛利变化 ¥{r['unit_profit_delta']:+.2f}")
        if r["unit_profit"] <= 0:
            risks.append(f"{r['label']}：单件亏损 ¥{r['unit_profit']:.2f}，活动量越大亏损越大")
            actions.append(f"{r['label']}：立即停用或大幅下调让利；如为清仓目的须单独核算库存回收价值")
        elif r["margin_rate"] < floor:
            risks.append(f"{r['label']}：毛利率 {r['margin_rate']:.1%} 低于警戒线 {floor:.0%}，退货/广告波动即可能转亏")
            actions.append(f"{r['label']}：收紧让利（如减额下调或门槛上调）至毛利率 ≥ {floor:.0%} 后再执行")
        uplift = r.get("sales_uplift_to_hold_profit")
        if uplift and uplift > 0.5 and r["unit_profit"] > 0:
            risks.append(f"{r['label']}：保总毛利需销量提升 {uplift:.0%}，对活动流量要求高")
            actions.append(f"{r['label']}：确认活动流量位与推广预算能支撑 {uplift:.0%} 销量增幅，否则缩小让利")

    executable = [r for r in ranked if r.get("triggered", True) and r["unit_profit"] > 0 and r["margin_rate"] >= floor]
    if executable:
        best = executable[0]
        recommended = best["label"]
        summary = (f"推荐执行「{best['label']}」：毛利率 {best['margin_rate']:.1%}、单件毛利 ¥{best['unit_profit']:.2f}，"
                   f"为可执行方案中毛利最优；其余方案见排序。")
        if best.get("sales_uplift_to_hold_profit"):
            actions.insert(0, f"按「{best['label']}」执行时，活动销量目标至少按保毛利增幅 {best['sales_uplift_to_hold_profit']:.0%} 设定并监控")
    elif candidates:
        recommended = None
        summary = "当前方案均不可直接执行（未触发/亏损/毛利过薄），建议调整让利后重算，或维持不促销。"
        actions.insert(0, "先修正方案（降让利或调门槛）后重新测算，再决定是否上活动")
    else:
        recommended = None
        summary = "未提供优惠方案：当前为不促销基线，毛利率见基线指标。"

    if calc_result.get("cost_note"):
        risks.append("成本口径为默认参数（待确认）：建议结论仅供参考，确认真实拿货价后须重算")
        actions.append("在管理后台确认真实拿货价/运费/扣点后重新测算，再锁定活动方案")

    advice = {
        "basis": "rule",
        "basis_label": "规则生成（Campaign Agent，数字来自确定性测算）",
        "summary": summary,
        "recommended": recommended,
        "margin_impact": impact,
        "risks": risks,
        "ranking": ranking,
        "actions": actions,
    }
    llm_text = _llm_advice_text({"summary": summary, "ranking": ranking, "risks": risks})
    if llm_text:
        advice["basis"] = "llm+rule"
        advice["basis_label"] = "LLM 解读 + 规则数字（数字来自确定性测算）"
        advice["llm_summary"] = llm_text
    return advice


# ---------------------------------------------------------------- 定价引擎
def _price_band_position(suggested, band):
    if not band or suggested is None:
        return None
    median = band.get("median")
    if suggested < band["p25"]:
        pos, label = "below_p25", "低价带（低于真实样本 P25）"
    elif suggested < median:
        pos, label = "p25_median", "中低价带（真实样本 P25-中位）"
    elif suggested <= band["p75"]:
        pos, label = "median_p75", "中高价带（真实样本中位-P75）"
    else:
        pos, label = "above_p75", "高价带（高于真实样本 P75）"
    return {"position": pos, "label": label,
            "vs_median_pct": round(suggested / median - 1, 4) if median else None,
            "band": band}


def _fetch_price_band(keyword, products, market="both"):
    """取真实价格带：优先给定真实样本，其次关键词真实分布；无样本明示。"""
    try:
        from . import selection_deep as deep
        if products:
            dist = deep.price_distribution(products)
            dist["source"] = "provided_products"
        elif keyword:
            dist = deep.distribution_for_keyword(keyword, market=market)
            dist["source"] = "analyze_real_products"
        else:
            return None, "未提供关键词或真实商品样本，无价格带定位（定价仅按成本与目标毛利率计算）"
        band = (dist.get("basis") or {}).get("price_band")
        if dist.get("status") != "ok" or not band:
            return None, f"真实带价样本不足（{dist.get('basis', {}).get('priced_count', 0)} 个），无价格带定位，不编造价格带"
        return band, None
    except Exception as e:  # 价格带不可得不阻塞定价
        return None, f"价格带获取失败（{type(e).__name__}），无价格带定位"


def suggest_pricing(target_margin_rate, purchase_cost_cny=None, platform="",
                    category="", product_name="", shipping_cny=None,
                    platform_fee_rate=None, ad_rate=None, return_rate=None,
                    return_loss_rate=None, channels=None, keyword="",
                    products=None, market="both"):
    """定价引擎：成本 + 目标毛利率 → 建议售价（与促销测算分离：管日常价）。

    P = (拿货价+运费) / (1 - 扣点 - 广告 - 退货损耗率 - 目标毛利率)。
    渠道价差：逐渠道按其扣点重算建议价并给出相对基准渠道的价差建议。
    """
    if target_margin_rate is None or not (0 <= float(target_margin_rate) < 1):
        raise ValueError("target_margin_rate（目标毛利率）必须在 [0,1) 之间")
    target = float(target_margin_rate)
    rates_in = {"platform_fee_rate": platform_fee_rate, "ad_rate": ad_rate,
                "return_rate": return_rate, "return_loss_rate": return_loss_rate}
    for f, v in rates_in.items():
        if v is not None and not (0 <= float(v) <= 1):
            raise ValueError(f"{f} 必须在 0-1 之间")
    if purchase_cost_cny is not None and float(purchase_cost_cny) <= 0:
        raise ValueError("purchase_cost_cny（拿货价）必须 > 0")
    # 运费按费率计提时依赖售价：定价时用固定运费口径；配置为费率运费则并入费率项
    costs, cost_detail, cost_note, assumptions_missing, missing_items = _resolve_costs(
        0, purchase_cost_cny, platform, category, product_name, shipping_cny, rates_in)
    base = {"target_margin_rate": target, "costs_used": costs,
            "cost_detail": cost_detail, "cost_note": cost_note,
            "assumptions_missing": assumptions_missing, "engine": "deterministic",
            "scope_note": "定价引擎管日常售价；活动让利请用优惠测算（promo/calc）在建议价基础上叠加。"}
    if costs["purchase_cost_cny"] is None:
        return {**base, "status": "insufficient_data", "missing_items": missing_items,
                "suggested_price_cny": None, "price_band_position": None,
                "note": "拿货价缺失，拒绝给出定价建议：请填写拿货价，或先在管理后台配置商家成本后重算。"}

    # 配置为费率运费（按售价比例）时并入费率项，而非按固定运费/缺失处理。
    shipping_rate = 0.0
    if shipping_cny is None and costs["shipping_cny"] == 0 and "运费" in assumptions_missing:
        res = merchant_config.resolve(platform or "", category or "", product_name or "")
        cfg = res["config"]
        if cfg is not None and cfg.get("shipping_rate") is not None:
            shipping_rate = float(cfg["shipping_rate"])
            assumptions_missing = [x for x in assumptions_missing if x != "运费"]
            base["assumptions_missing"] = assumptions_missing
            base["shipping_rate_applied"] = shipping_rate

    def price_for(margin, fee_rate):
        denom = 1 - fee_rate - shipping_rate - costs["ad_rate"] - costs["return_rate"] * costs["return_loss_rate"] - margin
        if denom <= 0:
            return None
        return round((costs["purchase_cost_cny"] + costs["shipping_cny"]) / denom, 2)

    fee = costs["platform_fee_rate"]
    suggested = price_for(target, fee)
    if suggested is None:
        return {**base, "status": "infeasible", "missing_items": [],
                "suggested_price_cny": None, "price_band_position": None,
                "note": "目标毛利率不可达：扣点+广告+退货损耗+目标毛利率 ≥ 100%，任何售价都达不到该毛利率；请下调目标或压缩费率。"}
    tiers = []
    for label, m in (("保本价（毛利率 0%）", 0.0), ("目标-5pp", max(0.0, target - 0.05)),
                     ("目标价", target), ("目标+5pp", min(0.95, target + 0.05))):
        p = price_for(m, fee)
        tiers.append({"label": label, "margin_rate": round(m, 4), "price_cny": p})

    band, band_note = _fetch_price_band(keyword, products, market=market)
    position = _price_band_position(suggested, band)

    channel_rows = []
    for ch in (channels or []):
        ch_platform = (ch.get("platform") or "").strip()
        ch_fee = ch.get("platform_fee_rate")
        ch_note = None
        if ch_fee is None:
            res = merchant_config.resolve(ch_platform, category or "", product_name or "")
            cfg = res["config"]
            if cfg is not None and cfg.get("platform_fee_rate") is not None:
                ch_fee = float(cfg["platform_fee_rate"])
                if cfg.get("source") == "default":
                    ch_note = DEFAULT_COST_NOTE
            else:
                ch_fee = fee
                ch_note = "该渠道无扣点配置，按基准渠道扣点估算（待确认）"
        p = price_for(target, float(ch_fee))
        channel_rows.append({
            "platform": ch_platform or "未命名渠道",
            "platform_fee_rate": float(ch_fee),
            "suggested_price_cny": p,
            "spread_vs_base_cny": round(p - suggested, 2) if p is not None else None,
            "spread_vs_base_pct": round(p / suggested - 1, 4) if p else None,
            "note": ch_note,
        })

    advice_bits = []
    if position:
        advice_bits.append(f"建议价 ¥{suggested:.2f} 位于{position['label']}，相对真实样本中位价 {position['vs_median_pct']:+.1%}")
        if position["position"] == "above_p75":
            advice_bits.append("定价高于 75% 真实样本：需有明确差异化（品牌/功能/服务）支撑，否则转化风险高")
        elif position["position"] == "below_p25":
            advice_bits.append("定价低于 75% 真实样本：有价格竞争力，但注意低价心智与利润空间，后续提价成本高")
    elif band_note:
        advice_bits.append(band_note)
    spread_max = max((abs(r["spread_vs_base_pct"] or 0) for r in channel_rows), default=0)
    if spread_max > 0.05:
        advice_bits.append("渠道间建议价差超过 5%：建议按渠道分别定价，或用渠道专属规格/赠品隔离价差，避免串价投诉")

    return {**base, "status": "ok", "missing_items": [],
            "suggested_price_cny": suggested,
            "breakeven_price_cny": tiers[0]["price_cny"],
            "tiers": tiers,
            "price_band": band, "price_band_position": position,
            "price_band_note": band_note,
            "channels": channel_rows,
            "agent_advice": {"basis": "rule",
                             "basis_label": "规则生成（定价引擎，数字来自确定性计算）",
                             "summary": "；".join(advice_bits) if advice_bits else "建议价已按目标毛利率算出；补真实价格带样本后可做带内定位。",
                             "actions": ([ "确认真实成本后锁定日常价，再用优惠测算评估活动让利空间"] if cost_note
                                         else ["锁定日常价后，用优惠测算评估大促让利空间"])},
            "note": "定价公式：售价=(拿货价+运费)/(1-平台扣点-广告占比-退货率×损耗率-目标毛利率)。"}


# ---------------------------------------------------------------- 广告诊断
_ADS_SCHEMA = """
CREATE TABLE IF NOT EXISTS marketing_ads_rows(
    id TEXT PRIMARY KEY,
    batch_id TEXT,
    plan_name TEXT NOT NULL,
    platform TEXT,
    category TEXT,
    impressions INTEGER NOT NULL DEFAULT 0,
    clicks INTEGER NOT NULL DEFAULT 0,
    spend_cny REAL NOT NULL DEFAULT 0,
    conversion_amount_cny REAL NOT NULL DEFAULT 0,
    orders INTEGER NOT NULL DEFAULT 0,
    row_date TEXT,
    created_at TEXT
);
"""

# 类目参考区间（经验参考，非平台真实基准；仅供方向判断，无类目时明示无基准）
ADS_REFERENCE = {
    "汽车用品": {"ctr": (0.01, 0.03), "cvr": (0.02, 0.06), "roi": (2.0, 4.0)},
    "宠物用品": {"ctr": (0.015, 0.04), "cvr": (0.03, 0.08), "roi": (2.5, 5.0)},
    "家居日用": {"ctr": (0.01, 0.035), "cvr": (0.03, 0.07), "roi": (2.0, 4.5)},
}

_ADS_HEADER_ALIASES = {
    "plan_name": ("计划", "计划名称", "推广计划", "campaign", "plan", "plan_name", "name"),
    "platform": ("平台", "渠道", "platform", "channel"),
    "category": ("类目", "品类", "category"),
    "impressions": ("展现", "曝光", "展现量", "曝光量", "impressions", "views"),
    "clicks": ("点击", "点击量", "clicks"),
    "spend_cny": ("花费", "消耗", "广告花费", "spend", "cost", "spend_cny"),
    "conversion_amount_cny": ("成交金额", "成交额", "gmv", "conversion_amount", "revenue", "sales_amount"),
    "orders": ("成交单数", "订单数", "成交订单", "orders", "conversions"),
    "row_date": ("日期", "date", "day"),
}


def ensure_ads_schema():
    c = db.conn()
    c.executescript(_ADS_SCHEMA)
    c.commit()
    c.close()


def _parse_number(raw, integer=False):
    import re as _re
    s = _re.sub(r"[¥￥,\s%]", "", str(raw or ""))
    if s == "":
        return 0
    v = float(s)
    return int(round(v)) if integer else v


def import_ads_csv(csv_text, default_platform="", default_category=""):
    """导入投放数据 CSV（列名映射：计划/展现/点击/花费/成交金额/成交单数等）。"""
    import csv as _csv
    import io as _io
    if not csv_text or not csv_text.strip():
        return {"imported": 0, "skipped": 0, "errors": [{"row": 0, "error": "CSV 为空"}], "batch_id": None}
    reader = _csv.DictReader(_io.StringIO(csv_text))
    if not reader.fieldnames:
        return {"imported": 0, "skipped": 0, "errors": [{"row": 0, "error": "缺少表头"}], "batch_id": None}
    colmap = {}
    for fn in reader.fieldnames:
        key = (fn or "").strip().lower()
        for field, aliases in _ADS_HEADER_ALIASES.items():
            if key in [a.lower() for a in aliases] or (fn or "").strip() in aliases:
                colmap[fn] = field
                break
    required = ("impressions", "clicks", "spend_cny")
    missing_cols = [f for f in required if f not in colmap.values()]
    if missing_cols:
        labels = {"impressions": "展现", "clicks": "点击", "spend_cny": "花费"}
        return {"imported": 0, "skipped": 0, "batch_id": None,
                "errors": [{"row": 1, "error": "未识别到列：" + "、".join(labels[f] for f in missing_cols)
                            + "（支持表头如 计划/展现/点击/花费/成交金额/成交单数）"}]}
    ensure_ads_schema()
    batch_id = f"ads-{uuid.uuid4().hex[:10]}"
    now = _now()
    imported, skipped, errors = 0, 0, []
    c = db.conn()
    for i, raw_row in enumerate(reader, start=2):
        row = {}
        for fn, field in colmap.items():
            v = (raw_row.get(fn) or "").strip()
            if v != "":
                row[field] = v
        try:
            plan = (row.get("plan_name") or "").strip() or "未命名计划"
            c.execute(
                "INSERT INTO marketing_ads_rows VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"adsrow-{uuid.uuid4().hex[:10]}", batch_id, plan,
                 row.get("platform") or default_platform or None,
                 row.get("category") or default_category or None,
                 _parse_number(row.get("impressions"), integer=True),
                 _parse_number(row.get("clicks"), integer=True),
                 _parse_number(row.get("spend_cny")),
                 _parse_number(row.get("conversion_amount_cny")),
                 _parse_number(row.get("orders"), integer=True),
                 row.get("row_date"), now))
            imported += 1
        except Exception as e:
            skipped += 1
            errors.append({"row": i, "error": str(e)})
    c.commit()
    c.close()
    return {"imported": imported, "skipped": skipped, "errors": errors, "batch_id": batch_id}


def list_ads_rows(platform="", category="", limit=500):
    ensure_ads_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM marketing_ads_rows WHERE (?='' OR platform=?) AND (?='' OR category=?) "
        "ORDER BY created_at DESC, plan_name LIMIT ?",
        (platform, platform, category, category, limit)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def _funnel(impressions, clicks, spend, conv_amount, orders):
    return {
        "impressions": impressions, "clicks": clicks,
        "spend_cny": round(spend, 2), "conversion_amount_cny": round(conv_amount, 2),
        "orders": orders,
        "ctr": round(clicks / impressions, 4) if impressions else None,
        "cpc_cny": round(spend / clicks, 2) if clicks else None,
        "cvr": round(orders / clicks, 4) if clicks else None,
        "roi": round(conv_amount / spend, 2) if spend else None,
        "cpa_cny": round(spend / orders, 2) if orders else None,
        "avg_order_value_cny": round(conv_amount / orders, 2) if orders else None,
    }


def _ads_actions(plan_label, f, ref):
    """P0/P1/P2 动作建议（规则生成，附指标证据）。"""
    actions = []

    def add(level, issue, suggestion):
        actions.append({"level": level, "plan": plan_label, "issue": issue, "suggestion": suggestion})

    if f["spend_cny"] > 0 and f["clicks"] == 0:
        add("P0", "有花费但零点击", "立即检查定向与出价：展现无点击说明人群/创意严重错配，先停投排查再重启")
    if f["roi"] is not None and f["roi"] < 1:
        add("P0", f"ROI {f['roi']:.2f} < 1（投放亏损）", "立即降预算或停投该计划；先修转化（价格/评价/落地页）再恢复投放")
    if f["impressions"] > 0 and f["clicks"] == 0:
        add("P0", "有展现但零点击", "更换主图与标题前 10 字，检查是否被限流或类目错放")
    if f["ctr"] is not None and ref and f["ctr"] < ref["ctr"][0]:
        add("P1", f"CTR {f['ctr']:.2%} 低于类目参考下限 {ref['ctr'][0]:.1%}",
            "优化创意：主图卖点前置、标题加核心关键词，做 2-3 版素材 A/B")
    if f["cvr"] is not None and ref and f["cvr"] < ref["cvr"][0] and f["clicks"] >= 50:
        add("P1", f"转化率 {f['cvr']:.2%} 低于类目参考下限 {ref['cvr'][0]:.1%}",
            "优化承接：价格竞争力、评价与问大家、详情页首屏卖点与优惠信息")
    if f["roi"] is not None and 1 <= f["roi"] < 2:
        add("P1", f"ROI {f['roi']:.2f} 偏薄（1-2）", "收缩低效定向与时段，把预算挪到高 ROI 计划；同步提升客单价（组合装）")
    if f["cpc_cny"] is not None and f["cvr"] is not None and f["cpa_cny"] is not None and f["avg_order_value_cny"]:
        if f["cpa_cny"] > f["avg_order_value_cny"] * 0.5:
            add("P1", f"单均获客成本 ¥{f['cpa_cny']:.2f} 超过客单价一半",
                "获客成本过高：降出价、收窄高意向人群，或用组合装抬客单价摊薄 CPA")
    if f["roi"] is not None and f["roi"] >= 3 and f["ctr"] is not None and (not ref or f["ctr"] >= ref["ctr"][0]):
        add("P2", f"ROI {f['roi']:.2f} 健康且点击效率达标", "可小步扩量（预算 +20% 观察 2-3 天），沉淀当前素材为模板")
    if not actions:
        add("P2", "核心指标无明显异常", "维持投放，持续监控 CTR/转化率周变化")
    return actions


def ads_diagnosis(platform="", category=""):
    rows = list_ads_rows(platform=platform, category=category)
    if not rows:
        return {"status": "no_data", "has_data": False,
                "note": "暂无投放数据：请先导入投放 CSV（计划/展现/点击/花费/成交金额/成交单数）后诊断。",
                "overall": None, "plans": [], "actions": []}
    cats = {r.get("category") for r in rows if r.get("category")}
    ref_category = category or (next(iter(cats)) if len(cats) == 1 else "")
    ref = ADS_REFERENCE.get(ref_category)
    benchmark = {
        "category": ref_category or None,
        "reference": ({k: {"low": v[0], "high": v[1]} for k, v in ref.items()} if ref else None),
        "note": ("类目参考区间为经验参考（非平台真实基准），仅供方向判断" if ref
                 else "无该类目基准：未提供类目或类目不在参考表内，指标仅做计划间相对比较"),
    }
    by_plan = {}
    for r in rows:
        key = r["plan_name"]
        agg = by_plan.setdefault(key, {"plan_name": key, "platform": r.get("platform"),
                                       "category": r.get("category"),
                                       "impressions": 0, "clicks": 0, "spend_cny": 0.0,
                                       "conversion_amount_cny": 0.0, "orders": 0})
        agg["impressions"] += r["impressions"] or 0
        agg["clicks"] += r["clicks"] or 0
        agg["spend_cny"] += r["spend_cny"] or 0
        agg["conversion_amount_cny"] += r["conversion_amount_cny"] or 0
        agg["orders"] += r["orders"] or 0
    plans, actions = [], []
    for agg in by_plan.values():
        f = _funnel(agg["impressions"], agg["clicks"], agg["spend_cny"],
                    agg["conversion_amount_cny"], agg["orders"])
        plan_ref = ADS_REFERENCE.get(agg.get("category") or ref_category)
        plan_actions = _ads_actions(agg["plan_name"], f, plan_ref)
        actions.extend(plan_actions)
        plans.append({**agg, "funnel": f,
                      "benchmark_compare": ({
                          "ctr_vs_ref": ("低于参考" if f["ctr"] is not None and f["ctr"] < plan_ref["ctr"][0]
                                         else "参考区间内" if f["ctr"] is not None and f["ctr"] <= plan_ref["ctr"][1]
                                         else "高于参考" if f["ctr"] is not None else None),
                          "cvr_vs_ref": ("低于参考" if f["cvr"] is not None and f["cvr"] < plan_ref["cvr"][0]
                                         else "参考区间内" if f["cvr"] is not None and f["cvr"] <= plan_ref["cvr"][1]
                                         else "高于参考" if f["cvr"] is not None else None),
                          "roi_vs_ref": ("低于参考" if f["roi"] is not None and f["roi"] < plan_ref["roi"][0]
                                         else "参考区间内" if f["roi"] is not None and f["roi"] <= plan_ref["roi"][1]
                                         else "高于参考" if f["roi"] is not None else None),
                      } if plan_ref else None),
                      "actions": plan_actions})
    plans.sort(key=lambda p: (p["funnel"]["roi"] is None, -(p["funnel"]["roi"] or 0)))
    overall = _funnel(sum(p["impressions"] for p in plans), sum(p["clicks"] for p in plans),
                      sum(p["spend_cny"] for p in plans),
                      sum(p["conversion_amount_cny"] for p in plans),
                      sum(p["orders"] for p in plans))
    level_order = {"P0": 0, "P1": 1, "P2": 2}
    actions.sort(key=lambda a: level_order.get(a["level"], 9))
    return {"status": "ok", "has_data": True, "row_count": len(rows),
            "benchmark": benchmark, "overall": overall, "plans": plans,
            "actions": actions,
            "action_counts": {lv: sum(1 for a in actions if a["level"] == lv) for lv in ("P0", "P1", "P2")},
            "note": "漏斗口径：CTR=点击/展现，CPC=花费/点击，转化率=成交单数/点击，ROI=成交金额/花费；动作建议为规则生成（附指标证据）。"}
