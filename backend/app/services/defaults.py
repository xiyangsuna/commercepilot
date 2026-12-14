"""默认配置包：启动幂等播种（仅当对应表为空时写入，永不覆盖用户改动）。

诚实口径：默认成本 source='default'，选品结论使用时明示
「使用默认成本参数（待确认）」并降置信度；用户编辑后 source 转 'user'。
"""
from __future__ import annotations

from . import merchant_config, watchlist

DEFAULT_COST_NOTE = "默认估算：拿货价按类目典型售价比例估算，运费/扣点/退货率取行业常见值，待商家确认"

DEFAULT_MERCHANT_COSTS = [
    {
        "platform": "taobao", "category": "汽车用品", "product_key": "",
        "purchase_cost_cny": 18.0, "shipping_cny": 6.0, "shipping_rate": None,
        "platform_fee_rate": 0.05, "ad_rate": 0.08,
        "return_rate": 0.08, "return_loss_rate": 0.5,
        "supplier": None, "source": "default", "note": DEFAULT_COST_NOTE,
    },
    {
        "platform": "taobao", "category": "宠物用品", "product_key": "",
        "purchase_cost_cny": 45.0, "shipping_cny": 8.0, "shipping_rate": None,
        "platform_fee_rate": 0.05, "ad_rate": 0.10,
        "return_rate": 0.06, "return_loss_rate": 0.5,
        "supplier": None, "source": "default", "note": DEFAULT_COST_NOTE,
    },
    {
        "platform": "taobao", "category": "家居日用", "product_key": "",
        "purchase_cost_cny": 12.0, "shipping_cny": 5.0, "shipping_rate": None,
        "platform_fee_rate": 0.05, "ad_rate": 0.06,
        "return_rate": 0.10, "return_loss_rate": 0.5,
        "supplier": None, "source": "default", "note": DEFAULT_COST_NOTE,
    },
]

DEFAULT_WATCHLIST = [
    ("category", "汽车用品"),
    ("category", "宠物用品"),
    ("category", "家居日用"),
    ("keyword", "车载收纳"),
    ("keyword", "汽车香薰"),
    ("keyword", "座椅缝隙收纳"),
    ("keyword", "后备箱收纳"),
    ("keyword", "宠物智能喂食器"),
]

DEFAULT_POLICIES = [
    ("POL-WARRANTY-01", "warranty", "一年质保",
     "产品自签收之日起一年内非人为损坏免费维修或换新，运费由商家承担"),
    ("POL-INVOICE-01", "invoice", "可开具发票",
     "支持开具电子普通发票，下单备注或联系客服提供抬头与税号，3 个工作日内开具"),
]


def seed_merchant_costs() -> dict:
    existing = merchant_config.list_configs()
    if existing:
        return {"seeded": 0, "skipped": len(existing), "reason": "已有商家成本配置，不覆盖"}
    for cfg in DEFAULT_MERCHANT_COSTS:
        merchant_config.upsert_config(**cfg)
    return {"seeded": len(DEFAULT_MERCHANT_COSTS), "skipped": 0}


def seed_watchlist() -> dict:
    items = watchlist.list_items()
    flat = items.get("items") if isinstance(items, dict) else items
    if flat:
        return {"seeded": 0, "skipped": len(flat), "reason": "已有关注项，不覆盖"}
    for kind, term in DEFAULT_WATCHLIST:
        watchlist.add_item(kind, term)
    return {"seeded": len(DEFAULT_WATCHLIST), "skipped": 0}


def seed_policies() -> dict:
    """政策默认条目：基础种子由 support_policy.ensure_schema 幂等落库；
    这里补保修/发票两条（不存在才建，存在不覆盖）。"""
    from . import support_policy

    support_policy.ensure_schema()
    seeded = 0
    for pid, cat, title, text in DEFAULT_POLICIES:
        if support_policy.get_policy(pid) is None:
            support_policy.create_policy(pid, cat, title, text, actor="system_seed",
                                         change_note="默认政策播种")
            seeded += 1
    total = len(support_policy.list_policies(include_archived=True))
    return {"seeded": seeded, "total": total}


def seed_all() -> dict:
    """启动播种总入口：逐域幂等，单域失败不阻塞其他域。"""
    report: dict = {}
    for name, fn in (
        ("merchant_costs", seed_merchant_costs),
        ("watchlist", seed_watchlist),
        ("policies", seed_policies),
    ):
        try:
            report[name] = fn()
        except Exception as e:  # noqa: BLE001 - 播种失败明示，不阻塞启动
            report[name] = {"error": f"{type(e).__name__}: {e}"}
    return report
