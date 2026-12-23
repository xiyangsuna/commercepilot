"""商家成本配置（企业级选品可信化，单商家自用）。

商家自己的拿货价、运费模板、平台扣点、广告占比、退货率按
平台+类目（可细化到产品键）存储于 SQLite 表 merchant_cost_configs，
供选品利润测算使用，替代写死的演示参数。来源：手动录入（manual）
或供应商报价 CSV 导入（csv_import）。未配置即缺失，不给默认值。
"""
import csv
import io
import re
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache

RATE_FIELDS = ("platform_fee_rate", "ad_rate", "return_rate", "return_loss_rate")
COST_FIELDS = ("purchase_cost_cny", "shipping_cny", "shipping_rate") + RATE_FIELDS

FIELD_LABELS = {
    "purchase_cost_cny": "拿货价",
    "shipping_cny": "运费",
    "shipping_rate": "运费费率",
    "platform_fee_rate": "平台扣点",
    "ad_rate": "广告占比",
    "return_rate": "退货率",
    "return_loss_rate": "退货损耗率",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS merchant_cost_configs(
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    category TEXT NOT NULL,
    product_key TEXT NOT NULL DEFAULT '',
    purchase_cost_cny REAL,
    shipping_cny REAL,
    shipping_rate REAL,
    platform_fee_rate REAL,
    ad_rate REAL,
    return_rate REAL,
    return_loss_rate REAL,
    supplier TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(platform, category, product_key)
);
"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _create_schema():
    c = db.conn()
    c.executescript(_SCHEMA)
    c.commit()
    # M3 owner 键统一：补 owner_id 列（存量归默认商家由迁移回填）
    try:
        from .. import owner_keys
        owner_keys.ensure_owner_id_columns(c)
    except Exception:
        pass
    c.close()
    perf_cache.invalidate_table_set()


def ensure_schema():
    # deep2-perf：DDL 每库只跑一次（此前 resolve 每单调用都 executescript）
    perf_cache.schema_once("merchant_config", _create_schema)


def _row(r):
    if r is None:
        return None
    d = dict(r)
    return d


def _validate(cfg):
    errs = []
    if not (cfg.get("platform") or "").strip():
        errs.append("platform 不能为空")
    if not (cfg.get("category") or "").strip():
        errs.append("category 不能为空")
    pc = cfg.get("purchase_cost_cny")
    if pc is not None and pc <= 0:
        errs.append("purchase_cost_cny 必须 > 0")
    for f in ("shipping_cny",):
        v = cfg.get(f)
        if v is not None and v < 0:
            errs.append(f"{f} 不能为负")
    for f in RATE_FIELDS + ("shipping_rate",):
        v = cfg.get(f)
        if v is not None and not (0 <= v <= 1):
            errs.append(f"{f} 必须在 0-1 之间")
    return errs


def upsert_config(platform, category, product_key="", purchase_cost_cny=None,
                  shipping_cny=None, shipping_rate=None, platform_fee_rate=None,
                  ad_rate=None, return_rate=None, return_loss_rate=None,
                  supplier=None, source="manual", note=None):
    """新增或更新一条成本配置（同平台+类目+产品键覆盖）。返回配置 dict。"""
    cfg = {"platform": (platform or "").strip(), "category": (category or "").strip(),
           "product_key": (product_key or "").strip(),
           "purchase_cost_cny": purchase_cost_cny, "shipping_cny": shipping_cny,
           "shipping_rate": shipping_rate, "platform_fee_rate": platform_fee_rate,
           "ad_rate": ad_rate, "return_rate": return_rate,
           "return_loss_rate": return_loss_rate, "supplier": supplier,
           "source": source, "note": note}
    errs = _validate(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    ensure_schema()
    now = _now()
    c = db.conn()
    prev = c.execute(
        "SELECT * FROM merchant_cost_configs WHERE platform=? AND category=? AND product_key=?",
        (cfg["platform"], cfg["category"], cfg["product_key"])).fetchone()
    cid = prev["id"] if prev else f"mcfg-{uuid.uuid4().hex[:10]}"
    created = prev["created_at"] if prev else now
    # owner_id：更新保留原归属，新建归默认商家（M3 owner 键统一，
    # canonical=users.id；无用户时为空，迁移时回填）
    prev_owner = None
    if prev is not None:
        try:
            prev_owner = prev["owner_id"]
        except Exception:
            prev_owner = None
    if not prev_owner:
        try:
            from .. import owner_keys
            prev_owner = owner_keys.default_merchant_id(c)
        except Exception:
            prev_owner = None
    # 具名列插入：兼容 owner_id 新列（位置插入会因列数变化报错）
    cols = [r[1] for r in c.execute(
        "PRAGMA table_info(merchant_cost_configs)").fetchall()]
    values = {"id": cid, "platform": cfg["platform"],
              "category": cfg["category"], "product_key": cfg["product_key"],
              "purchase_cost_cny": cfg["purchase_cost_cny"],
              "shipping_cny": cfg["shipping_cny"],
              "shipping_rate": cfg["shipping_rate"],
              "platform_fee_rate": cfg["platform_fee_rate"],
              "ad_rate": cfg["ad_rate"], "return_rate": cfg["return_rate"],
              "return_loss_rate": cfg["return_loss_rate"],
              "supplier": cfg["supplier"], "source": cfg["source"],
              "note": cfg["note"], "created_at": created,
              "updated_at": now, "owner_id": prev_owner}
    use = [k for k in values if k in cols]
    c.execute(
        f"INSERT OR REPLACE INTO merchant_cost_configs({','.join(use)})"
        f" VALUES({','.join('?' for _ in use)})",
        tuple(values[k] for k in use))
    c.commit()
    r = c.execute("SELECT * FROM merchant_cost_configs WHERE id=?", (cid,)).fetchone()
    c.close()
    _configs_cache.invalidate("all")
    return _row(r)


_configs_cache = perf_cache.TTLCache(ttl=30.0)


def invalidate_configs_cache():
    """外部直写 merchant_cost_configs 表后须调用（绕过 upsert/delete 的
    失效路径时缓存会继续供旧配置，评测基线钉住即此场景）。"""
    _configs_cache.invalidate("all")


def _all_configs():
    """全量成本配置（TTL 缓存；upsert/delete 时失效）。resolve 高频调用走此路。"""
    hit = _configs_cache.get("all")
    if hit is not None:
        return hit
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT * FROM merchant_cost_configs ORDER BY platform, category, product_key").fetchall()
    return _configs_cache.set("all", [_row(r) for r in rows])


def list_configs(platform="", category=""):
    rows = _all_configs()
    if platform:
        rows = [r for r in rows if r["platform"] == platform]
    if category:
        rows = [r for r in rows if r["category"] == category]
    return list(rows)


def delete_config(config_id):
    ensure_schema()
    c = db.conn()
    cur = c.execute("DELETE FROM merchant_cost_configs WHERE id=?", (config_id,))
    c.commit()
    n = cur.rowcount
    c.close()
    _configs_cache.invalidate("all")
    return n > 0


def _match(product_key_cfg, product_name):
    if not product_key_cfg:
        return False
    if not product_name:
        return False
    return product_key_cfg in product_name or product_name in product_key_cfg


CATEGORY_ALIASES = {
    "汽车用品": ("车载", "汽车", "座椅", "后备箱", "车内", "车用"),
    "宠物用品": ("宠物", "猫", "狗", "喂食器", "猫砂", "狗粮", "猫粮"),
    "家居日用": ("家居", "厨房", "浴室", "卧室", "桌面收纳", "日用"),
}


def resolve(platform, category, product_name=""):
    """解析成本配置：产品键精确匹配 → 类目匹配 → 平台默认（类目 *）→ 缺失。

    返回 {config, matched_by, missing_fields}；config 为 None 表示完全缺失。
    missing_fields 列出配置中为空的成本字段（中文标签在 FIELD_LABELS）。
    """
    ensure_schema()
    rows = list_configs(platform=platform or "")
    if not rows and platform:
        rows = list_configs()  # 平台名口径不一致时退到全量按类目/产品键找
    chosen, matched_by = None, None
    for r in rows:
        if r["product_key"] and _match(r["product_key"], product_name):
            if not category or r["category"] in (category, "*"):
                chosen, matched_by = r, "product_key"
                break
    if chosen is None and category:
        # 类目匹配：精确优先，其次包含匹配（配置类目是查询词子串或反之），取最长配置类目
        exact = [r for r in rows if not r["product_key"] and r["category"] == category]
        if exact:
            chosen, matched_by = exact[0], "category"
        else:
            contains = [r for r in rows if not r["product_key"] and r["category"]
                        and r["category"] != "*" and (r["category"] in category or category in r["category"])]
            if contains:
                contains.sort(key=lambda r: len(r["category"]), reverse=True)
                chosen, matched_by = contains[0], "category_contains"
    if chosen is None and category:
        # 类目别名兜底：选品关键词（如「车载收纳」）映射到商家类目（「汽车用品」）。
        alias_target = None
        for alias_cat, keys in CATEGORY_ALIASES.items():
            if any(k in category or k in (product_name or "") for k in keys):
                alias_target = alias_cat
                break
        if alias_target:
            aliased = [r for r in rows if not r["product_key"] and r["category"] == alias_target]
            if aliased:
                chosen, matched_by = aliased[0], "category_alias"
    if chosen is None:
        for r in rows:
            if not r["product_key"] and r["category"] == "*":
                chosen, matched_by = r, "platform_default"
                break
    if chosen is None:
        # 运费二选一字段只报一次缺失（运费），避免清单重复
        return {"config": None, "matched_by": None,
                "missing_fields": [f for f in COST_FIELDS if f != "shipping_rate"]}
    missing = [f for f in COST_FIELDS if chosen.get(f) is None]
    # 运费二选一：固定价或费率任一有值即不算缺失
    if chosen.get("shipping_cny") is not None or chosen.get("shipping_rate") is not None:
        missing = [f for f in missing if f not in ("shipping_cny", "shipping_rate")]
    return {"config": chosen, "matched_by": matched_by, "missing_fields": missing}


def shipping_for(cfg, price):
    """按配置算单件运费：固定价优先，其次费率×售价；都缺失返回 None。"""
    if cfg is None:
        return None
    if cfg.get("shipping_cny") is not None:
        return float(cfg["shipping_cny"])
    if cfg.get("shipping_rate") is not None and price:
        return round(float(price) * float(cfg["shipping_rate"]), 2)
    return None


# ---- 供应商报价 CSV 导入 ----
_HEADER_ALIASES = {
    "product_key": ("产品", "品名", "商品", "产品键", "product", "product_key", "name", "sku"),
    "platform": ("平台", "platform"),
    "category": ("类目", "品类", "category"),
    "purchase_cost_cny": ("拿货价", "成本", "进货价", "供货价", "purchase_cost_cny", "cost", "price"),
    "shipping_cny": ("运费", "快递费", "shipping_cny", "shipping"),
    "shipping_rate": ("运费费率", "shipping_rate"),
    "platform_fee_rate": ("平台扣点", "扣点", "佣金率", "platform_fee_rate", "fee_rate", "fee"),
    "ad_rate": ("广告占比", "广告率", "ad_rate", "ad"),
    "return_rate": ("退货率", "return_rate"),
    "return_loss_rate": ("退货损耗率", "损耗率", "return_loss_rate"),
    "supplier": ("供应商", "厂家", "supplier"),
    "note": ("备注", "note"),
}


def _parse_rate(raw):
    s = str(raw).strip()
    if s.endswith("%"):
        return float(s[:-1]) / 100.0
    v = float(s)
    return v / 100.0 if v > 1 else v


def _parse_money(raw):
    s = re.sub(r"[¥￥,\s]", "", str(raw))
    return float(s)


def import_supplier_csv(csv_text, default_platform="", default_category=""):
    """导入供应商报价 CSV。返回 {imported, skipped, errors:[{row,error}], configs}。"""
    if not csv_text or not csv_text.strip():
        return {"imported": 0, "skipped": 0, "errors": [{"row": 0, "error": "CSV 为空"}], "configs": []}
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        return {"imported": 0, "skipped": 0, "errors": [{"row": 0, "error": "缺少表头"}], "configs": []}
    colmap = {}
    for fn in reader.fieldnames:
        key = (fn or "").strip().lower()
        for field, aliases in _HEADER_ALIASES.items():
            if key in [a.lower() for a in aliases] or (fn or "").strip() in aliases:
                colmap[fn] = field
                break
    if "purchase_cost_cny" not in colmap.values():
        return {"imported": 0, "skipped": 0,
                "errors": [{"row": 1, "error": "未识别到拿货价列（支持表头：拿货价/成本/purchase_cost_cny）"}],
                "configs": []}
    imported, skipped, errors, configs = 0, 0, [], []
    for i, raw_row in enumerate(reader, start=2):
        row = {}
        for fn, field in colmap.items():
            v = (raw_row.get(fn) or "").strip()
            if v != "":
                row[field] = v
        try:
            cfg = {"platform": row.get("platform") or default_platform,
                   "category": row.get("category") or default_category,
                   "product_key": row.get("product_key", ""),
                   "supplier": row.get("supplier"), "note": row.get("note"),
                   "source": "csv_import"}
            if "purchase_cost_cny" in row:
                cfg["purchase_cost_cny"] = _parse_money(row["purchase_cost_cny"])
            if "shipping_cny" in row:
                cfg["shipping_cny"] = _parse_money(row["shipping_cny"])
            for f in RATE_FIELDS + ("shipping_rate",):
                if f in row:
                    cfg[f] = _parse_rate(row[f])
            saved = upsert_config(**cfg)
            configs.append(saved)
            imported += 1
        except Exception as e:
            skipped += 1
            errors.append({"row": i, "error": str(e)})
    return {"imported": imported, "skipped": skipped, "errors": errors, "configs": configs}
