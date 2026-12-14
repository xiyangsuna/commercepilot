"""客服深化数据层（模块 C）：政策库存储/版本、相似检索、回填统计、升级事件。

存储口径（与 merchant_config 一致）：自建表经 db.conn() 幂等建表，
不改 db.py。表：
- support_policies：政策当前版（id/分类/标题/文本/版本/更新人/时间/状态）
- support_policy_versions：每次变更的版本历史
- support_category_corrections：人工改类/确认回填（original→corrected）
- support_escalations：SLA 超时升级事件（含连接器推送结果）

相似检索：字符 ngram（2/3 gram）+ 拉丁词 TF-IDF 余弦，纯标准库，
对中文短文本友好；候选为已批准（pending_send/approved）/已发送/
已解决工单的回复文本。
"""
import math
import re
import uuid
from collections import Counter
from datetime import datetime, timezone

from .. import db
from . import perf_cache

CATEGORIES = ("order_status", "return", "address_change", "complaint", "pre_sale", "warranty", "invoice")

CATEGORY_POLICY = {
    "order_status": "POL-SHIP-01",
    "return": "POL-RETURN-01",
    "address_change": "POL-ADDR-01",
    "complaint": "POL-COMP-01",
    "pre_sale": "POL-PRESALE-01",
    "warranty": "POL-WARRANTY-01",
    "invoice": "POL-INVOICE-01",
}

# 种子政策 v1：文本与既有模板草稿 DRAFTS 的政策引述逐字一致，
# 保证 v1 渲染的草稿与历史模板相同（既有测试口径不变）。
POLICY_SEED = [
    ("POL-SHIP-01", "order_status", "物流时效 48h",
     "下单后 48 小时内发货，物流轨迹实时更新"),
    ("POL-RETURN-01", "return", "七天无理由退货",
     "签收后 7 天内可申请无理由退货，退款原路返回"),
    ("POL-ADDR-01", "address_change", "发货前可改地址",
     "订单未发货时可修改收货地址"),
    ("POL-COMP-01", "complaint", "投诉 24h 回访",
     "投诉 24 小时内专人回访处理"),
    ("POL-PRESALE-01", "pre_sale", "售前咨询口径",
     "规格、库存与活动以详情页为准"),
]

DEFAULT_SIMILARITY_THRESHOLD = 0.35

_SCHEMA = """
CREATE TABLE IF NOT EXISTS support_policies(
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    created_by TEXT,
    updated_by TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS support_policy_versions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    category TEXT,
    title TEXT,
    text TEXT,
    changed_by TEXT,
    change_note TEXT,
    created_at TEXT,
    UNIQUE(policy_id, version)
);
CREATE TABLE IF NOT EXISTS support_category_corrections(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    original_category TEXT NOT NULL,
    corrected_category TEXT NOT NULL,
    is_correction INTEGER NOT NULL DEFAULT 0,
    corrected_by TEXT,
    reason TEXT,
    text_snapshot TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS support_escalations(
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    age_minutes REAL,
    threshold_minutes REAL,
    ticket_status TEXT,
    notify_json TEXT,
    created_at TEXT,
    UNIQUE(ticket_id, level)
);
"""


class PolicyNotFound(Exception):
    """政策不存在。"""


class PolicyConflict(Exception):
    """政策 id 已存在等冲突。"""


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc).isoformat()
    return now.isoformat() if isinstance(now, datetime) else str(now)


def ensure_schema():
    # deep2-perf：DDL+种子每库只跑一次（seed_policies 本身幂等）
    perf_cache.schema_once("support_policy", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript(_SCHEMA)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()
    seed_policies()


def seed_policies():
    """种子政策 v1 落库（幂等：已存在不覆盖，保留商家修改）。"""
    c = db.conn()
    c.executescript(_SCHEMA)
    now = _now()
    for pid, cat, title, text in POLICY_SEED:
        row = c.execute("SELECT id FROM support_policies WHERE id=?", (pid,)).fetchone()
        if row:
            continue
        c.execute(
            "INSERT INTO support_policies VALUES(?,?,?,?,?, 'active', 'system_seed', 'system_seed', ?, ?)",
            (pid, cat, title, text, 1, now, now))
        c.execute(
            "INSERT OR IGNORE INTO support_policy_versions(policy_id,version,category,title,text,changed_by,change_note,created_at) VALUES(?,1,?,?,?,'system_seed','种子政策 v1',?)",
            (pid, cat, title, text, now))
    c.commit()
    c.close()


# ---------------------------------------------------------------- 政策 CRUD

def _policy_row(r):
    if r is None:
        return None
    return dict(r)


def _validate_policy(category, title, text):
    errs = []
    if category not in CATEGORIES:
        errs.append(f"category 必须是 {list(CATEGORIES)} 之一")
    if not (title or "").strip():
        errs.append("title 不能为空")
    if not (text or "").strip():
        errs.append("text 不能为空")
    if len(text or "") > 1000:
        errs.append("text 不能超过 1000 字")
    return errs


def list_policies(category="", include_archived=False):
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM support_policies WHERE (?='' OR category=?) "
        "AND (?=1 OR status='active') ORDER BY category, id",
        (category, category, 1 if include_archived else 0)).fetchall()
    c.close()
    return [_policy_row(r) for r in rows]


def get_policy(policy_id, include_archived=True):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM support_policies WHERE id=?", (policy_id,)).fetchone()
    c.close()
    p = _policy_row(r)
    if p is None:
        return None
    if not include_archived and p["status"] != "active":
        return None
    return p


def get_policy_for_category(category):
    """取某分类当前生效政策（优先分类默认 id，其次该分类最新 active）。"""
    ensure_schema()
    pid = CATEGORY_POLICY.get(category)
    if pid:
        p = get_policy(pid, include_archived=False)
        if p:
            return p
    items = list_policies(category=category)
    return items[0] if items else None


def create_policy(policy_id, category, title, text, actor, change_note="", now=None):
    errs = _validate_policy(category, title, text)
    if errs:
        raise ValueError("; ".join(errs))
    pid = (policy_id or "").strip() or f"POL-CUSTOM-{uuid.uuid4().hex[:6].upper()}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_]{1,63}", pid):
        raise ValueError("政策 id 只能含字母/数字/连字符/下划线，长度 2-64")
    ensure_schema()
    at = _now(now)
    c = db.conn()
    exists = c.execute("SELECT id FROM support_policies WHERE id=?", (pid,)).fetchone()
    if exists:
        c.close()
        raise PolicyConflict(f"政策 id 已存在: {pid}")
    c.execute(
        "INSERT INTO support_policies VALUES(?,?,?,?,?, 'active', ?, ?, ?, ?)",
        (pid, category, title.strip(), text.strip(), 1, actor, actor, at, at))
    c.execute(
        "INSERT INTO support_policy_versions(policy_id,version,category,title,text,changed_by,change_note,created_at) VALUES(?,1,?,?,?,?,?,?)",
        (pid, category, title.strip(), text.strip(), actor, change_note or "新增政策", at))
    c.commit()
    r = c.execute("SELECT * FROM support_policies WHERE id=?", (pid,)).fetchone()
    c.close()
    return _policy_row(r)


def update_policy(policy_id, actor, category=None, title=None, text=None,
                  change_note="", now=None):
    """修改政策：版本号 +1 并写版本历史；文本/标题/分类至少一项变化。"""
    ensure_schema()
    cur = get_policy(policy_id)
    if cur is None:
        raise PolicyNotFound(f"政策不存在: {policy_id}")
    new_cat = category if category is not None else cur["category"]
    new_title = title if title is not None else cur["title"]
    new_text = text if text is not None else cur["text"]
    errs = _validate_policy(new_cat, new_title, new_text)
    if errs:
        raise ValueError("; ".join(errs))
    if (new_cat, new_title.strip(), new_text.strip()) == (
            cur["category"], cur["title"], cur["text"]):
        raise ValueError("政策内容无变化，未生成新版本")
    at = _now(now)
    version = int(cur["version"]) + 1
    c = db.conn()
    c.execute(
        "UPDATE support_policies SET category=?, title=?, text=?, version=?, "
        "status='active', updated_by=?, updated_at=? WHERE id=?",
        (new_cat, new_title.strip(), new_text.strip(), version, actor, at, policy_id))
    c.execute(
        "INSERT INTO support_policy_versions(policy_id,version,category,title,text,changed_by,change_note,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (policy_id, version, new_cat, new_title.strip(), new_text.strip(),
         actor, change_note or "修改政策", at))
    c.commit()
    r = c.execute("SELECT * FROM support_policies WHERE id=?", (policy_id,)).fetchone()
    c.close()
    return _policy_row(r)


def delete_policy(policy_id, actor, now=None):
    """删除政策 = 停用（status=archived），版本历史保留可追溯。"""
    ensure_schema()
    cur = get_policy(policy_id)
    if cur is None or cur["status"] != "active":
        raise PolicyNotFound(f"政策不存在或已停用: {policy_id}")
    at = _now(now)
    c = db.conn()
    c.execute(
        "UPDATE support_policies SET status='archived', updated_by=?, updated_at=? WHERE id=?",
        (actor, at, policy_id))
    c.commit()
    c.close()
    return {"deleted": True, "id": policy_id, "status": "archived",
            "version": cur["version"]}


def list_policy_versions(policy_id):
    ensure_schema()
    if get_policy(policy_id) is None:
        raise PolicyNotFound(f"政策不存在: {policy_id}")
    c = db.conn()
    rows = c.execute(
        "SELECT policy_id, version, category, title, text, changed_by, change_note, created_at "
        "FROM support_policy_versions WHERE policy_id=? ORDER BY version DESC",
        (policy_id,)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def policy_refs_for(policy_ids):
    """为工单生成政策引用快照：[{id, version, category, title, text}]。"""
    refs = []
    for pid in policy_ids or []:
        p = get_policy(pid, include_archived=False)
        if p:
            refs.append({"id": p["id"], "version": p["version"],
                         "category": p["category"], "title": p["title"],
                         "text": p["text"]})
        else:
            refs.append({"id": pid, "version": None, "category": None,
                         "title": None, "text": None})
    return refs


# ---------------------------------------------------------------- 相似检索

_PUNCT_RE = re.compile(r"[\s，。！？、；：「」『』（）()【】\[\]\"'’‘“”·…—\-~～,.!?;:]+")

REUSABLE_STATUSES = ("pending_send", "approved", "sent", "resolved")


def _ngrams(text):
    """字符 2/3-gram（中文连续串）+ 拉丁词 unigram/bigram 特征。"""
    t = _PUNCT_RE.sub("", (text or "").lower())
    feats = []
    for seg in re.findall(r"[一-鿿]+", t):
        for n in (2, 3):
            feats.extend(seg[i:i + n] for i in range(len(seg) - n + 1))
        if len(seg) == 1:
            feats.append(seg)
    words = re.findall(r"[a-z0-9]+", t)
    feats.extend(words)
    feats.extend(f"{a} {b}" for a, b in zip(words, words[1:]))
    return feats


def _tfidf_vectors(docs):
    """docs: list[list[str]] → L2 归一化 TF-IDF 向量 list[dict]。"""
    n = len(docs)
    df = Counter()
    for d in docs:
        df.update(set(d))
    idf = {term: math.log((n + 1) / (c + 1)) + 1.0 for term, c in df.items()}
    vecs = []
    for d in docs:
        tf = Counter(d)
        vec = {term: (1 + math.log(c)) * idf[term] for term, c in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vecs.append({term: v / norm for term, v in vec.items()})
    return vecs


def _cosine(a, b):
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(term, 0.0) for term, v in a.items())


def _effective_status(ticket):
    s = (ticket or {}).get("status")
    return "pending_send" if s == "approved" else s


def _reply_of(ticket):
    return (ticket.get("final_reply") or ticket.get("draft") or "").strip()


def similar_replies(text, *, exclude_ticket_id=None, threshold=DEFAULT_SIMILARITY_THRESHOLD,
                    top_k=3, tickets=None):
    """检索与 text 相似的历史已批准/已发送回复。

    返回 {recommendations, threshold, best_similarity, candidate_count}；
    recommendations 仅含 similarity >= threshold 者（引用原工单 id）。
    """
    threshold = float(threshold)
    top_k = max(1, min(int(top_k), 10))
    pool = tickets if tickets is not None else db.list_tickets()
    candidates = []
    for t in pool:
        if exclude_ticket_id and t.get("id") == exclude_ticket_id:
            continue
        if _effective_status(t) not in REUSABLE_STATUSES:
            continue
        reply = _reply_of(t)
        if not reply or not (t.get("text") or "").strip():
            continue
        candidates.append(t)
    if not candidates or not (text or "").strip():
        return {"recommendations": [], "threshold": threshold,
                "best_similarity": 0.0, "candidate_count": len(candidates)}
    docs = [_ngrams(text)] + [_ngrams(t["text"]) for t in candidates]
    vecs = _tfidf_vectors(docs)
    scored = []
    for t, vec in zip(candidates, vecs[1:]):
        sim = round(_cosine(vecs[0], vec), 4)
        scored.append((sim, t))
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0] if scored else 0.0
    recs = []
    for sim, t in scored:
        if sim < threshold:
            continue
        recs.append({
            "ticket_id": t["id"], "similarity": sim,
            "category": t.get("category"), "status": _effective_status(t),
            "source_text": t.get("text"), "reply_text": _reply_of(t),
            "policy_ids": t.get("policy_ids") or [],
            "policy_version": t.get("policy_version"),
            "created_at": t.get("created_at"),
            "is_demo": bool(t.get("is_demo")),
        })
        if len(recs) >= top_k:
            break
    return {"recommendations": recs, "threshold": threshold,
            "best_similarity": best, "candidate_count": len(candidates)}


# ---------------------------------------------------------------- 回填统计

def record_correction(ticket_id, original_category, corrected_category,
                      actor, reason="", text_snapshot="", now=None):
    ensure_schema()
    at = _now(now)
    is_corr = 1 if original_category != corrected_category else 0
    c = db.conn()
    cur = c.execute(
        "INSERT INTO support_category_corrections(ticket_id,original_category,corrected_category,is_correction,corrected_by,reason,text_snapshot,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (ticket_id, original_category, corrected_category, is_corr, actor,
         reason or "", (text_snapshot or "")[:500], at))
    c.commit()
    rid = cur.lastrowid
    c.close()
    return {"id": rid, "ticket_id": ticket_id,
            "original_category": original_category,
            "corrected_category": corrected_category,
            "is_correction": bool(is_corr), "corrected_by": actor,
            "reason": reason or "", "created_at": at}


def list_corrections(limit=200):
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM support_category_corrections ORDER BY id DESC LIMIT ?",
        (max(1, min(int(limit), 1000)),)).fetchall()
    c.close()
    out = []
    for r in rows:
        d = dict(r)
        d["is_correction"] = bool(d["is_correction"])
        out.append(d)
    return out


def category_stats(limit_recent=20):
    """分类回填统计：按每张工单最新一次回填计准确率与混淆对。"""
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT * FROM support_category_corrections ORDER BY id ASC").fetchall()
    latest = {}
    for r in rows:
        latest[r["ticket_id"]] = dict(r)
    reviewed = list(latest.values())
    total = len(reviewed)
    corrections = [r for r in reviewed if r["original_category"] != r["corrected_category"]]
    correct = total - len(corrections)
    confusion = Counter((r["original_category"], r["corrected_category"])
                         for r in corrections)
    per_category = {}
    for cat in CATEGORIES:
        predicted = [r for r in reviewed if r["original_category"] == cat]
        away = [r for r in predicted if r["corrected_category"] != cat]
        into = [r for r in reviewed
                if r["corrected_category"] == cat and r["original_category"] != cat]
        per_category[cat] = {
            "predicted_reviewed": len(predicted),
            "corrected_away": len(away),
            "corrected_to": len(into),
            "precision": round((len(predicted) - len(away)) / len(predicted), 4)
            if predicted else None,
        }
    return {
        "total_reviewed": total,
        "correction_count": len(corrections),
        "correct_count": correct,
        "accuracy": round(correct / total, 4) if total else None,
        "confusion_pairs": [
            {"original": o, "corrected": ctd, "count": n}
            for (o, ctd), n in sorted(confusion.items(), key=lambda x: -x[1])],
        "per_category": per_category,
        "total_records": len(rows),
        # deep2-perf：recent 由已加载行尾部构造（原 list_corrections 再查一遍）
        "recent": [{**dict(r), "is_correction": bool(r["is_correction"])}
                   for r in list(rows)[-max(1, min(int(limit_recent), 1000)):][::-1]],
    }


# ---------------------------------------------------------------- 升级事件

def record_escalation(ticket_id, level, age_minutes, threshold_minutes,
                      ticket_status, notify_result, now=None):
    """落库升级事件；同工单同级别已存在返回 None（去重）。"""
    import json as _json
    ensure_schema()
    at = _now(now)
    eid = f"ESC-{uuid.uuid4().hex[:8]}"
    c = db.conn()
    cur = c.execute(
        "INSERT OR IGNORE INTO support_escalations VALUES(?,?,?,?,?,?,?,?)",
        (eid, ticket_id, int(level), age_minutes, threshold_minutes,
         ticket_status, _json.dumps(notify_result or {}, ensure_ascii=False,
                                     default=str), at))
    c.commit()
    inserted = cur.rowcount > 0
    c.close()
    if not inserted:
        return None
    return {"id": eid, "ticket_id": ticket_id, "level": int(level),
            "age_minutes": age_minutes, "threshold_minutes": threshold_minutes,
            "ticket_status": ticket_status, "notify": notify_result,
            "created_at": at}


def escalated_levels(ticket_id):
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT level FROM support_escalations WHERE ticket_id=?",
        (ticket_id,)).fetchall()
    return {r[0] for r in rows}


def escalated_levels_map(ticket_ids=None):
    """批量升级等级：{ticket_id: {levels}}（deep2-perf，替代逐工单查询）。"""
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT ticket_id, level FROM support_escalations").fetchall()
    out = {}
    wanted = set(ticket_ids) if ticket_ids is not None else None
    for r in rows:
        if wanted is not None and r[0] not in wanted:
            continue
        out.setdefault(r[0], set()).add(r[1])
    return out


def list_escalations(limit=100):
    import json as _json
    ensure_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM support_escalations ORDER BY created_at DESC, id DESC LIMIT ?",
        (max(1, min(int(limit), 500)),)).fetchall()
    c.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["notify"] = _json.loads(d.pop("notify_json") or "{}")
        except Exception:
            d["notify"] = {}
        out.append(d)
    return out
