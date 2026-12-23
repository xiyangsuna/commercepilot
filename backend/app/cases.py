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


def _create_outcome_schema():
    c = db.conn()
    try:
        c.execute("""
        CREATE TABLE IF NOT EXISTS case_outcomes(
            case_id TEXT PRIMARY KEY,
            listed INTEGER, listed_at TEXT, product TEXT,
            actual_units REAL, actual_gross_profit REAL,
            note TEXT, updated_at TEXT)
        """)
        c.commit()
    except Exception as exc:  # PG 并发建表竞态：另一会话已建好（DuplicateObject）
        if "already exists" not in str(exc).lower():
            raise
        try:
            c.rollback()
        except Exception:
            pass
    finally:
        c.close()


def ensure_outcome_schema():
    """outcome 事后验证独立表（不改 cases 表结构，避免打坏既有
    db.save_case 无列名 INSERT 与其他调用方）。经 schema_once 每进程
    只建一次，避免并发请求重复 DDL 触发 PG DuplicateObject 竞态。"""
    from .services import perf_cache
    perf_cache.schema_once("cases_outcome", _create_outcome_schema)


def _outcome_of(row) -> dict:
    if row is None or row["o_updated_at"] is None:
        return None
    return {
        "listed": bool(row["o_listed"]) if row["o_listed"] is not None else None,
        "listed_at": row["o_listed_at"],
        "product": row["o_product"],
        "actual_units": row["o_units"],
        "actual_gross_profit": row["o_gross_profit"],
        "note": row["o_note"],
        "updated_at": row["o_updated_at"],
    }


_CASE_SELECT = (
    "SELECT c.*, o.listed AS o_listed, o.listed_at AS o_listed_at, "
    "o.product AS o_product, o.actual_units AS o_units, "
    "o.actual_gross_profit AS o_gross_profit, o.note AS o_note, "
    "o.updated_at AS o_updated_at "
    "FROM cases c LEFT JOIN case_outcomes o ON o.case_id=c.id")


def _case_row(row) -> dict:
    import json as _json
    return {"id": row["id"], "analysis_id": row["analysis_id"],
            "question": row["question"], "keyword": row["keyword"],
            "keywords": _json.loads(row["keywords_json"] or "[]"),
            "conclusion": row["conclusion"], "verdict": row["verdict"],
            "confidence": row["confidence"], "created_at": row["created_at"],
            "outcome": _outcome_of(row)}


def get_case(case_id: str):
    ensure_outcome_schema()
    c = db.conn()
    row = c.execute(_CASE_SELECT + " WHERE c.id=?", (case_id,)).fetchone()
    c.close()
    return _case_row(row) if row else None


def list_cases_with_outcomes(limit: int = 500) -> list:
    ensure_outcome_schema()
    c = db.conn()
    rows = c.execute(
        _CASE_SELECT + " ORDER BY c.created_at DESC LIMIT ?",
        (limit,)).fetchall()
    c.close()
    return [_case_row(r) for r in rows]


def record_outcome(case_id: str, listed: bool, listed_at: str = None,
                   product: str = None, actual_units: float = None,
                   actual_gross_profit: float = None,
                   note: str = "") -> dict:
    """回填结论事后结果。案例不存在抛 KeyError。

    返回更新后的案例；若给了关联商品，附带 sales_records 中该商品
    的汇总销量/金额供核对（sales_check）。
    """
    ensure_outcome_schema()
    if get_case(case_id) is None:
        raise KeyError(f"case not found: {case_id}")
    c = db.conn()
    c.execute(
        "INSERT INTO case_outcomes(case_id,listed,listed_at,product,"
        "actual_units,actual_gross_profit,note,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(case_id) DO UPDATE SET "
        "listed=excluded.listed,listed_at=excluded.listed_at,"
        "product=excluded.product,actual_units=excluded.actual_units,"
        "actual_gross_profit=excluded.actual_gross_profit,"
        "note=excluded.note,updated_at=excluded.updated_at",
        (case_id, 1 if listed else 0, listed_at, product, actual_units,
         actual_gross_profit, note, _now()))
    c.commit()
    c.close()
    updated = get_case(case_id)
    if product:
        from .services.sales import product_sales
        updated["sales_check"] = product_sales(product)
    return updated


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
    """分析完成沉淀：问题/关键词/结论/置信度 → cases 表。返回 case id。

    同一分析重跑会 REPLACE 案例行；outcome 存独立表，不受影响。
    """
    cid = f"case-{result['id']}" if result.get("id") else f"case-{uuid.uuid4().hex[:10]}"
    conf = (result.get("confidence") or {}).get("score")
    candidate = result.get("candidate") or {}
    # outcome 存独立表 case_outcomes，重跑沉淀 REPLACE cases 行不影响回填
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
    for case in list_cases_with_outcomes():
        if exclude_analysis_id and case.get("analysis_id") == exclude_analysis_id:
            continue
        s = _similarity(qkws, case)
        if s >= min_score:
            scored.append({**case, "similarity": s})
    scored.sort(key=lambda x: -x["similarity"])
    return [{"id": c["id"], "analysis_id": c["analysis_id"], "question": c["question"],
             "keyword": c["keyword"], "conclusion": c["conclusion"],
             "verdict": c["verdict"], "confidence": c["confidence"],
             "outcome": c.get("outcome"),
             "similarity": c["similarity"]} for c in scored[:limit]]


def save_case_from_run(run_id: str, question: str, keyword: str = "",
                       conclusion: str = "", verdict: str = None,
                       confidence: float = None, created_at: str = None) -> str:
    """Agent-first 运行沉淀案例（深度链/LoopEngine/统一运行共用入口）。

    只沉淀经 Critic 校验的结论（调用方负责门禁）；失败推测不入长期记忆。
    返回 case id；同 run 重跑 REPLACE 同一行。
    """
    cid = f"case-run-{run_id}" if run_id else f"case-{uuid.uuid4().hex[:10]}"
    db.save_case(cid, run_id, question or "", keyword or "",
                 extract_keywords(question or "", keyword or ""),
                 conclusion or "", verdict, confidence,
                 created_at or _now())
    # M2：新沉淀直填 run 链接（置信度 1.0，来源即本 run）
    if run_id:
        try:
            from . import decision_records
            decision_records.ensure_schema()
            c = db.conn()
            try:
                c.execute(
                    "UPDATE cases SET run_id=?, link_confidence=1.0,"
                    " link_basis='沉淀时直填来源 run' WHERE id=?",
                    (run_id, cid))
                c.commit()
            finally:
                c.close()
        except Exception:
            pass
    return cid


def precedent_evidence(question: str, keyword: str = "", limit: int = 3,
                       exclude_run_id: str = None) -> list:
    """规划时检索先例并转证据 dict（source=case_precedent）。

    命中先例作为带来源证据进入上下文（非事实断言本身：结论须与
    本次真实证据交叉验证，Critic 按普通证据质疑）。
    """
    out = []
    for i, c in enumerate(find_similar_cases(question, keyword, limit=limit,
                                             exclude_analysis_id=exclude_run_id)):
        out.append({
            "id": f"case-prec-{i + 1}", "kind": "case",
            "title": f"先例案例：{c.get('question', '')[:60]}",
            "value": (f"历史结论：{c.get('conclusion', '')}"
                      f"（verdict={c.get('verdict')}，相似度 {c.get('similarity')}）"),
            "source": "case_precedent", "platform": "",
            "is_demo": False, "case_id": c.get("id"),
            "key_numbers": {"similarity": c.get("similarity"),
                            "confidence": c.get("confidence")},
        })
    return out
