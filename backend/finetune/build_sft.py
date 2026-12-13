"""SFT 数据管线：客服意图分类 + 结构化回复。

数据来源（诚实标注）：由现有种子工单（app.seed.SEED_TICKETS）与政策库
（app.seed.POLICIES）构造扩增，source=constructed_from_seed，不是真实用户数据。

构造方式：
- 每类意图有「易」模板（含规则关键词）与「难」改写模板（不含规则关键词，
  测泛化）；槽位（商品/天数/语气词）确定性组合扩增（随机种子固定）。
- 助手目标为结构化 JSON：category、policy_ids、draft_points（回复要点），
  要点由政策原文与规则草稿（services.support.DRAFTS）拆分生成。
- 候选池混入少量噪声样本（错误政策引用/超政策承诺词/重复文本/非法类别），
  用于验证质量门确实能拦截；质量门统计收/拒与原因写入 data_report.json。
- 质量门（人工校验规则）：类别合法、政策引用存在且与类别映射一致、
  无违规承诺词/敏感词、无编造订单号、要点非空、JSON 可解析、文本去重。
- 按类别分层切分 train/eval，用户文本互不重叠；eval 中「难」改写占比更高。
"""
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.seed import POLICIES, SEED_TICKETS  # noqa: E402
from app.services.support import DRAFTS  # noqa: E402
from app.agents.guardrails import OVERPROMISE, SENSITIVE, ORDER_RE  # noqa: E402

CATEGORIES = ["order_status", "return", "address_change", "complaint", "pre_sale"]
CAT_POLICY = {
    "order_status": "POL-SHIP-01",
    "return": "POL-RETURN-01",
    "address_change": "POL-ADDR-01",
    "complaint": "POL-COMP-01",
    "pre_sale": "POL-PRESALE-01",
}

SYSTEM_PROMPT = (
    "你是电商客服分流助手。根据用户消息判断意图类别，引用对应政策，"
    "只输出 JSON，格式：{\"category\": \"<类别>\", \"policy_ids\": [\"<政策ID>\"], "
    "\"draft_points\": [\"<回复要点1>\", \"<回复要点2>\"]}。"
    "类别只能是 order_status、return、address_change、complaint、pre_sale 之一。"
    "不得做出政策之外的承诺，不得编造订单号。"
)

# 回复要点：由政策原文与规则草稿拆分，逐类人工核对过
DRAFT_POINTS = {
    "order_status": ["致歉并说明已查询物流进度", "引用 POL-SHIP-01：下单后 48 小时内发货，轨迹实时更新", "告知可在物流页凭订单号查看，预计 48 小时内更新轨迹"],
    "return": ["确认符合退货条件", "引用 POL-RETURN-01：签收后 7 天内可无理由退货，退款原路返回", "引导在订单页提交退货申请，寄回后及时处理退款"],
    "address_change": ["确认已收到改地址请求", "引用 POL-ADDR-01：未发货可修改地址，已发货协助联系快递转寄", "说明将立即更新或协助转寄"],
    "complaint": ["致歉并承认体验不佳", "引用 POL-COMP-01：投诉 24 小时内专人回访", "说明已升级处理，专员 24 小时内联系核实"],
    "pre_sale": ["感谢咨询", "引用 POL-PRESALE-01：规格、库存与活动以详情页为准", "确认有货并指引查看详情页，邀请继续提问"],
}

PRODUCTS = ["自动喂食器", "宠物饮水机", "车载吸尘器", "桌面加湿器", "感应小夜灯", "露营灯", "电动牙刷", "折叠收纳箱"]
DAYS = ["两天", "三天", "四天", "五天", "一周"]
OPENERS = ["你好，", "您好，", "在吗，", "客服你好，", ""]

# 易模板：含规则关键词；难模板：改写表达，不含 support.RULES 关键词
TEMPLATES = {
    "order_status": {
        "easy": [
            "我的包裹到哪了？下单{days}了还没动静",
            "帮我查一下物流，快递一直没更新",
            "包裹显示已签收，但我没收到快递",
            "where is my tracking? package not moving for days",
            "快递到哪了，能帮我看看物流吗",
            "买的{product}包裹还没到，物流卡住了",
        ],
        "hard": [
            "东西买了{days}了，怎么还没送到我手里",
            "订单页面一直显示运输中，是不是丢了",
            "我这边迟迟没收到货，能确认一下送到哪一步了吗",
            "发货之后就没消息了，帮我确认一下进度",
            "it has been days since I ordered, nothing arrived yet",
        ],
    },
    "return": {
        "easy": [
            "收到货不合适，想退货退款",
            "{product}用不惯，申请退货",
            "I want a refund and return this item",
            "质量有问题，帮我办退款退货",
            "不想要了，退货流程怎么走",
        ],
        "hard": [
            "这件东西我不打算留了，怎么寄回去把钱拿回来",
            "买回来发现不合适，想把货退回去",
            "收到之后后悔了，能不要了吗，钱怎么退",
            "东西和描述不一样，我想把款退回来",
            "this does not fit my needs, I would like to send it back and get my money back",
        ],
    },
    "address_change": {
        "easy": [
            "地址写错了，能帮我改地址吗",
            "收货地址填错了，改一下地址",
            "please change my shipping address",
            "地址写的是旧小区，帮我改成新地址",
            "下单时地址少写了门牌号，能改地址吗",
        ],
        "hard": [
            "我搬家了，东西别寄到原来的地方了",
            "收件信息填错了，收货的地方要换一个",
            "寄送地点写错了，麻烦换到我现在住的地方",
            "the delivery location I entered is wrong, please send it to my new place",
        ],
    },
    "complaint": {
        "easy": [
            "我要投诉，客服态度太差了",
            "你们这服务太差劲了，投诉！",
            "骗子商家，投诉到底",
            "this is a complaint, the service is terrible",
            "太差了，东西是垃圾，我要投诉",
        ],
        "hard": [
            "这次购物体验非常糟糕，我很不满意，要求你们给个说法",
            "等了这么久还出问题，我对你们的处理非常失望",
            "已经联系过两次都没解决，我要正式表达不满",
            "I am extremely unhappy with this experience and want this escalated",
        ],
    },
    "pre_sale": {
        "easy": [
            "这个多少钱？还有货吗，想咨询一下",
            "{product}有货吗，规格是怎样的",
            "what is the price? is it in stock?",
            "现在有优惠吗，多少钱能拿下",
            "咨询一下，{product}适合多大的宠物用",
        ],
        "hard": [
            "想了解一下这款{product}，适合我家用吗",
            "下单前想确认一下，这款还有库存吗",
            "请问这款的尺寸和适用场景是怎样的",
            "I am considering buying this, could you tell me more about it?",
        ],
    },
}


def _fill(tpl: str, rng: random.Random) -> str:
    return tpl.format(product=rng.choice(PRODUCTS), days=rng.choice(DAYS))


def assistant_payload(category: str) -> dict:
    return {
        "category": category,
        "policy_ids": [CAT_POLICY[category]],
        "draft_points": list(DRAFT_POINTS[category]),
    }


def make_sample(user_text: str, category: str, difficulty: str, origin: str) -> dict:
    payload = assistant_payload(category)
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "category": category,
        "policy_ids": payload["policy_ids"],
        "difficulty": difficulty,
        "source": "constructed_from_seed",
        "origin": origin,
    }


def generate_candidates(seed: int = 42) -> list:
    rng = random.Random(seed)
    candidates = []
    # 1) 种子工单原样纳入（origin=seed_ticket）
    for text, cat in SEED_TICKETS:
        candidates.append(make_sample(text, cat, "easy", "seed_ticket"))
    # 2) 模板扩增：每类易 20 条、难 10 条（槽位组合 + 开场白变化）
    for cat in CATEGORIES:
        seen_local = set()
        for difficulty, target in (("easy", 20), ("hard", 10)):
            made, guard = 0, 0
            while made < target and guard < 500:
                guard += 1
                text = rng.choice(OPENERS) + _fill(rng.choice(TEMPLATES[cat][difficulty]), rng)
                if text in seen_local:
                    continue
                seen_local.add(text)
                candidates.append(make_sample(text, cat, difficulty, f"template_{difficulty}"))
                made += 1
    # 3) 噪声候选：验证质量门拦截（在报告中如实统计）
    noise = []
    s = make_sample("我的包裹到哪了", "order_status", "easy", "noise_bad_policy")
    s["policy_ids"] = ["POL-NOPE-99"]
    s["messages"][2]["content"] = json.dumps(
        {"category": "order_status", "policy_ids": ["POL-NOPE-99"], "draft_points": ["查询物流"]}, ensure_ascii=False)
    noise.append(s)
    s = make_sample("想退货", "return", "easy", "noise_overpromise")
    s["messages"][2]["content"] = json.dumps(
        {"category": "return", "policy_ids": ["POL-RETURN-01"], "draft_points": ["保证退款并双倍赔偿"]}, ensure_ascii=False)
    noise.append(s)
    s = make_sample("多少钱", "pre_sale", "easy", "noise_wrong_policy_for_category")
    s["policy_ids"] = ["POL-SHIP-01"]
    s["messages"][2]["content"] = json.dumps(
        {"category": "pre_sale", "policy_ids": ["POL-SHIP-01"], "draft_points": ["介绍价格"]}, ensure_ascii=False)
    noise.append(s)
    s = make_sample("地址写错了帮我改地址", "address_change", "easy", "noise_fabricated_order")
    s["messages"][2]["content"] = json.dumps(
        {"category": "address_change", "policy_ids": ["POL-ADDR-01"], "draft_points": ["订单 ORD-FAKE123 已修改"]}, ensure_ascii=False)
    noise.append(s)
    s = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": json.dumps(
                {"category": "unknown_cat", "policy_ids": [], "draft_points": ["你好"]}, ensure_ascii=False)},
        ],
        "category": "unknown_cat", "policy_ids": [], "difficulty": "easy",
        "source": "constructed_from_seed", "origin": "noise_illegal_category",
    }
    noise.append(s)
    s = make_sample("我的包裹到哪了？下单三天了还没动静", "order_status", "easy", "noise_duplicate")
    noise.append(s)
    candidates.extend(noise)
    return candidates


def quality_gate(sample: dict, seen_texts: set) -> list:
    """返回拒绝原因列表，空列表 = 通过。"""
    reasons = []
    msgs = sample.get("messages") or []
    user_text = next((m["content"] for m in msgs if m.get("role") == "user"), "")
    assistant_text = next((m["content"] for m in msgs if m.get("role") == "assistant"), "")
    if not user_text.strip():
        reasons.append("empty_user_text")
    if user_text in seen_texts:
        reasons.append("duplicate_user_text")
    try:
        payload = json.loads(assistant_text)
    except Exception:
        return reasons + ["assistant_not_json"]
    cat = payload.get("category")
    if cat not in CATEGORIES:
        reasons.append("illegal_category")
    pids = payload.get("policy_ids") or []
    if not pids:
        reasons.append("missing_policy_ids")
    for pid in pids:
        if pid not in POLICIES:
            reasons.append(f"policy_not_exist:{pid}")
    if cat in CAT_POLICY and pids and CAT_POLICY[cat] not in pids:
        reasons.append("policy_category_mismatch")
    points = payload.get("draft_points") or []
    if not points or not all(isinstance(p, str) and p.strip() for p in points):
        reasons.append("empty_draft_points")
    blob = assistant_text
    for w in OVERPROMISE:
        if w in blob:
            reasons.append(f"overpromise:{w}")
    for w in SENSITIVE:
        if w in blob:
            reasons.append(f"sensitive:{w}")
    if ORDER_RE.search(blob):
        reasons.append("fabricated_order_id")
    if sample.get("category") != cat:
        reasons.append("label_payload_category_mismatch")
    return reasons


def split_train_eval(accepted: list, seed: int = 42):
    """分层切分：每类 eval 7 条（难改写优先占 4 条），其余进 train。"""
    rng = random.Random(seed)
    train, evals = [], []
    for cat in CATEGORIES:
        items = [s for s in accepted if s["category"] == cat]
        hard = [s for s in items if s["difficulty"] == "hard"]
        easy = [s for s in items if s["difficulty"] != "hard"]
        rng.shuffle(hard)
        rng.shuffle(easy)
        ev = hard[:4] + easy[:3]
        ev_ids = {id(s) for s in ev}
        evals.extend(ev)
        train.extend([s for s in items if id(s) not in ev_ids])
    rng.shuffle(train)
    rng.shuffle(evals)
    return train, evals


def build(out_dir: Path, seed: int = 42) -> dict:
    candidates = generate_candidates(seed)
    seen = set()
    accepted, rejected = [], []
    reject_reasons = Counter()
    for s in candidates:
        reasons = quality_gate(s, seen)
        user_text = next(m["content"] for m in s["messages"] if m["role"] == "user")
        if reasons:
            rejected.append({"origin": s["origin"], "user_text": user_text, "reasons": reasons})
            for r in reasons:
                reject_reasons[r.split(":")[0]] += 1
        else:
            seen.add(user_text)
            accepted.append(s)
    train, evals = split_train_eval(accepted, seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in (("sft_train.jsonl", train), ("sft_eval.jsonl", evals)):
        with open(out_dir / name, "w", encoding="utf-8") as f:
            for s in rows:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
    report = {
        "data_version": "sft-v1",
        "source": "constructed_from_seed",
        "construction": "种子工单原样 + 每类易/难模板槽位扩增（商品/天数/开场白，固定随机种子 42）；"
                        "助手 JSON 要点由政策原文与规则草稿拆分；候选池含 6 条噪声样本验证质量门。",
        "candidates": len(candidates),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "reject_reasons": dict(reject_reasons),
        "rejected_detail": rejected,
        "train_count": len(train),
        "eval_count": len(evals),
        "train_by_category": dict(Counter(s["category"] for s in train)),
        "eval_by_category": dict(Counter(s["category"] for s in evals)),
        "train_by_difficulty": dict(Counter(s["difficulty"] for s in train)),
        "eval_by_difficulty": dict(Counter(s["difficulty"] for s in evals)),
        "train_eval_text_overlap": len(
            {next(m["content"] for m in s["messages"] if m["role"] == "user") for s in train}
            & {next(m["content"] for m in s["messages"] if m["role"] == "user") for s in evals}),
        "quality_gate_rules": ["类别合法", "政策引用存在", "政策与类别映射一致", "无超政策承诺词",
                               "无敏感词", "无编造订单号", "draft_points 非空", "JSON 可解析", "用户文本去重"],
    }
    with open(out_dir / "data_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return report


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    rep = build(here / "data")
    print(json.dumps({k: rep[k] for k in ("candidates", "accepted", "rejected", "reject_reasons",
                                           "train_count", "eval_count", "train_eval_text_overlap")},
                     ensure_ascii=False, indent=2))
