"""案例记忆（v0.3，书 Ch3 记忆）：分析完成沉淀案例，后续分析检索引用先例。

相似度：关键词重叠（问题分词 + 品类词）+ 关键词字段精确命中加权；
确定性离线，不用向量（评估证明收益前不引入，与 design 决策 9 一致）。
"""
import re
import uuid
from datetime import datetime, timezone

from . import db


def _now():
    return datetime.now(timezone.utc).isoformat()


def extract_keywords(question: str, keyword: str = "") -> list:
    kws = []
    if keyword:
        kws.append(keyword)
    for t in re.split(r"[\s，,、？?！!：:；;]+", question or ""):
        t = t.strip()
        if len(t) >= 2 and t not in kws:
            kws.append(t)
    # 中文 2-gram 补充（短问题也能匹配）
    q = re.sub(r"\s+", "", question or "")
    for i in range(len(q) - 1):
        g = q[i:i+2]
        if g not in kws:
            kws.append(g)
    return kws[:30]


def save_case_from_analysis(result: dict) -> str:
    """分析完成沉淀：问题/关键词/结论/置信度 → cases 表。返回 case id。"""
    cid = f"case-{result['id']}" if result.get("id") else f"case-{uuid.uuid4().hex[:10]}"
    conf = (result.get("confidence") or {}).get("score")
    candidate = result.get("candidate") or {}
    db.save_case(cid, result.get("id"), result.get("question", ""),
                 result.get("keyword", ""),
                 extract_keywords(result.get("question", ""), result.get("keyword", "")),
                 result.get("conclusion", ""), candidate.get("verdict"),
                 conf, result.get("created_at") or _now())
    return cid


def _similarity(query_kws: list, case: dict) -> float:
    case_kws = set(case.get("keywords", []))
    if case.get("keyword"):
        case_kws.add(case["keyword"])
    if not case_kws or not query_kws:
        return 0.0
    qset = set(query_kws)
    overlap = len(qset & case_kws)
    jaccard = overlap / len(qset | case_kws)
    exact_kw = 1.0 if case.get("keyword") and case["keyword"] in qset else 0.0
    # 子串命中：查询词是案例关键词子串或反之
    substr = 0.0
    for q in qset:
        for c in case_kws:
            if len(q) >= 2 and len(c) >= 2 and (q in c or c in q):
                substr += 0.1
                break
    return round(jaccard + exact_kw * 0.5 + min(substr, 0.3), 4)


def find_similar_cases(question: str, keyword: str = "", limit: int = 3,
                       exclude_analysis_id: str = None, min_score: float = 0.05) -> list:
    """检索相似先例：返回 [{id, analysis_id, question, conclusion, verdict,
    confidence, similarity}]，按相似度降序。"""
    qkws = extract_keywords(question, keyword)
    scored = []
    for case in db.list_cases():
        if exclude_analysis_id and case.get("analysis_id") == exclude_analysis_id:
            continue
        s = _similarity(qkws, case)
        if s >= min_score:
            scored.append({**case, "similarity": s})
    scored.sort(key=lambda x: -x["similarity"])
    return [{"id": c["id"], "analysis_id": c["analysis_id"], "question": c["question"],
             "keyword": c["keyword"], "conclusion": c["conclusion"],
             "verdict": c["verdict"], "confidence": c["confidence"],
             "similarity": c["similarity"]} for c in scored[:limit]]
