"""办公问答助手（deep2-office）：知识库多路检索 + 站内数据快照，引用来源。

检索式问答：答案由命中 playbook 的步骤原文与站内数据口径拼装，
每条事实带引用；无命中时明示无依据，不编造。与 Agent 团队中心
打通方式：问答可转办公任务（office_tasks）进入循环引擎与待批准集合。
"""
from __future__ import annotations

from .office_core import data_snapshot

_DATA_INTENTS = {
    "sales": ("销售", "销量", "销售额", "退款", "gmv"),
    "orders": ("订单", "下单", "发货"),
    "inventory": ("库存", "低库存", "补货", "sku"),
    "products": ("商品", "在售", "上架"),
    "customers": ("客户", "买家", "复购"),
    "review": ("命中率", "复盘", "客服", "工单"),
}


def _data_facts(question: str) -> list:
    q = (question or "").lower()
    wanted = [k for k, words in _DATA_INTENTS.items() if any(w in q for w in words)]
    if not wanted:
        return []
    snap = data_snapshot(7)
    facts = []
    for key in wanted:
        dom = snap["domains"].get(key) or {}
        data = dom.get("data") or {}
        source = f"站内数据：{dom.get('source')}（窗口 {snap['date_from']} ~ {snap['date_to']}）"
        if key == "sales" and data:
            facts.append({"text": f"近 7 天销售记录 {data.get('record_count')} 条，金额 ¥{data.get('total_amount')}，退款率 {data.get('refund_rate')}",
                          "source": source})
        elif key == "orders" and data:
            facts.append({"text": f"近 7 天订单 {data.get('order_count')} 单，订单金额 ¥{data.get('total_amount')}",
                          "source": source})
        elif key == "inventory" and data:
            facts.append({"text": f"库存 SKU {data.get('total_skus')} 个，低库存预警 {data.get('low_stock_count')} 个",
                          "source": source})
        elif key == "products" and data:
            facts.append({"text": f"在册商品 {data.get('total')} 个（全部档案 {data.get('total_all')} 个）",
                          "source": source})
        elif key == "customers" and data:
            facts.append({"text": f"已识别客户 {data.get('total')} 位", "source": source})
        elif key == "review" and data:
            hr = data.get("hit_rate") or {}
            facts.append({"text": f"选品结论命中率 {hr.get('hit_rate')}（样本 {hr.get('sample_size')}）",
                          "source": source})
    return facts


def office_qa(question: str) -> dict:
    q = str(question or "").strip()
    if not q:
        raise ValueError("问题为空，请先输入要问的办公问题。")
    from . import knowledge
    raw_hits = knowledge.search(q=q, limit=5)
    # 相关性门槛：向量路弱命中不算依据，要求查询词与条目文本有真实重叠
    stopwords = {"怎么", "什么", "如何", "怎样", "请问", "帮我", "一下", "可以", "需要", "么回", "后怎", "地怎", "么建"}
    terms = [t for t in knowledge.rewrite_query(q)["base_terms"]
             if len(t) >= 2 and t not in stopwords and len(t) <= 6]
    hits = []
    for pb in raw_hits:
        text = (str(pb.get("title") or "") + " " + " ".join(pb.get("steps") or [])
                + " " + " ".join(pb.get("keywords") or []))
        overlap = sum(1 for t in terms if t in text)
        if overlap >= 1 and (pb.get("_score") or 0) > 0:
            hits.append(pb)
    citations = []
    answer_parts = []
    for pb in hits[:3]:
        steps = pb.get("steps") or []
        citations.append({"playbook_id": pb.get("id"), "title": pb.get("title"),
                          "source_url": pb.get("source_url") or "",
                          "origin": pb.get("origin"), "scene": pb.get("scene"),
                          "score": pb.get("_score")})
        if steps:
            answer_parts.append(f"参考《{pb.get('title')}》：" + "；".join(steps[:3]))
    facts = _data_facts(q)
    for f in facts:
        answer_parts.append(f["text"] + f"（{f['source']}）")
        citations.append({"title": "站内数据快照", "source_url": "", "origin": "site_data",
                          "scene": "data", "detail": f["source"]})
    if not answer_parts:
        return {"question": q, "answer": "站内知识库与数据中未找到与该问题相关的依据，"
                                         "无法给出有出处的回答。建议换个说法重试，或先到知识库补充相关经验条目。",
                "citations": [], "grounded": False, "mode": "rule_retrieval",
                "mode_label": "检索式问答（无依据时明示，不编造）"}
    return {"question": q, "answer": "\n".join(answer_parts), "citations": citations,
            "grounded": True, "mode": "rule_retrieval",
            "mode_label": "检索式问答（引用知识库原文步骤与站内数据口径，未调用大模型生成）"}
