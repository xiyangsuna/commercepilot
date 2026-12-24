"""商家长期记忆 + 线程记忆（Agent 体验重做 · 线6）。

借用决策（详见 docs/borrow-list.md「Agent 记忆系统借用决策」）：
- mem0ai/mem0（Apache-2.0）：借「提取→更新决策（ADD/UPDATE/DELETE/NOOP）」
  与按 user 作用域 + 元数据过滤的形态；不引入其运行时（其默认管线强依赖
  LLM 提取与自有向量存储配置，与本项目「无 LLM 也须工作 + 既有 PG/pgvector
  + 证据硬门」不契合）。
- letta-ai/letta（Apache-2.0）：借 core memory（常驻画像块）/ archival
  （可检索归档）分层——本项目映射为：商家画像类记忆（类目/成本/偏好）
  计划阶段常驻注入，结论/决策/否决类按语义召回。
- LangGraph Store（MIT）：借 namespace/key/value + 语义检索的存储契约形态，
  映射为 (owner_id, category, mem_key) 三元组与冲突以最新为准。
- getzep/zep（Apache-2.0）：时序知识图谱过重（需图数据库），不引入；
  仅借「事实带有效期/被新事实取代」的 superseded 语义。

落地：复用既有 db.conn 双模式（PG/SQLite）与 pgvector 模式
（knowledge_vectors 同款 vector(512)+HNSW，merchant_memory_vectors）；
无 pgvector/无 embedding 模型时走确定性关键词+2-gram 召回并诚实标注
recall_method。写入门槛复用 agent_memory_rules.should_write_memory
（verified/receipt/correction），叠加敏感字段拦截（密钥/令牌/身份证号）。

红线：记忆是上下文不是证据——召回引用带来源线程与时间，结论的证据
仍须来自真实数据源；敏感内容绝不入记忆（拦截并记审计）。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from . import db
from .config import is_postgres

CATEGORIES = ("category", "cost", "preference", "decision", "rejected", "conclusion")
CATEGORY_LABELS = {"category": "类目", "cost": "成本", "preference": "偏好",
                   "decision": "决策", "rejected": "否决", "conclusion": "结论"}
CORE_CATEGORIES = ("category", "cost", "preference")
SUMMARY_TURN_THRESHOLD = 3
SUMMARY_EVENT_THRESHOLD = 60

_SENSITIVE_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "疑似 API 密钥（sk- 前缀）"),
    (re.compile(r"(?i)(api[_-]?key|access[_-]?token|secret|password|passwd|private[_-]?key|bearer)\s*[:=]\s*\S+"), "疑似密钥/令牌/密码赋值"),
    (re.compile(r"\b\d{17}[\dXx]\b"), "疑似身份证号"),
    (re.compile(r"\b\d{16,19}\b"), "疑似银行卡号"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "私钥内容"),
    (re.compile(r"(?i)\b[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\b"), "疑似 JWT 令牌"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "疑似手机号"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "疑似邮箱地址"),
]

# 单条记忆长度上限：提取路径本就 ≤300，手工/API 直写无界会挤爆注入预算
MAX_CONTENT_CHARS = 2000
# 新鲜度半衰期（天）：结论时效最短，画像最长；过期只降权+标注 stale，
# 不自动删除（商家可纠正/删除），与 decision_records 过期零注入不同——
# 记忆是画像上下文，降权保留但明示年龄，防陈旧参数被当现行事实。
FRESHNESS_HALF_LIFE_DAYS = {"conclusion": 90, "decision": 180,
                            "rejected": 180, "cost": 180,
                            "preference": 365, "category": 365}
# 召回停用词：通用 bigram 命中不构成相关性（防无关记忆污染注入）
_STOP_TERMS = frozenset(
    "商家 分析 帮我 一下 这个 那个 怎么 什么 请问 能否 可以 是否 进行 "
    "相关 情况 问题 建议 看看 帮忙 我想 我们 你们 他们 现在 今天 一次".split())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _create_schema():
    c = db.conn()
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS merchant_memories(
            id TEXT PRIMARY KEY, owner_id TEXT, category TEXT, mem_key TEXT,
            content TEXT, value_json TEXT, source_kind TEXT,
            source_run_id TEXT, source_thread_id TEXT, confidence REAL,
            basis TEXT, status TEXT DEFAULT 'active', actor TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS memory_audit(
            id TEXT PRIMARY KEY, memory_id TEXT, owner_id TEXT, action TEXT,
            actor TEXT, detail_json TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS thread_summaries(
            thread_id TEXT PRIMARY KEY, summary_json TEXT,
            covered_turns INTEGER DEFAULT 0, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS run_memory_citations(
            run_id TEXT PRIMARY KEY, citations_json TEXT, conflicts_json TEXT,
            created_at TEXT);
        """)
        for stmt in (
            "CREATE INDEX IF NOT EXISTS idx_mem_owner_cat ON merchant_memories(owner_id, category, status)",
            "CREATE INDEX IF NOT EXISTS idx_mem_owner_key ON merchant_memories(owner_id, category, mem_key, status)",
            "CREATE INDEX IF NOT EXISTS idx_mem_audit_owner ON memory_audit(owner_id, created_at)",
        ):
            try:
                c.execute(stmt)
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
        c.commit()
        if is_postgres():
            try:
                c.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
                c.execute(
                    "CREATE TABLE IF NOT EXISTS merchant_memory_vectors("
                    "memory_id TEXT PRIMARY KEY, content_hash TEXT,"
                    " embedding vector(512), updated_at TEXT)")
                c.execute(
                    "CREATE INDEX IF NOT EXISTS idx_mem_vectors_hnsw "
                    "ON merchant_memory_vectors USING hnsw (embedding vector_cosine_ops)")
                c.commit()
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
    finally:
        c.close()


def ensure_schema():
    from .services import perf_cache
    perf_cache.schema_once("agent_memory", _create_schema)


def _audit(memory_id, owner_id, action, actor, detail=None):
    try:
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO memory_audit(id, memory_id, owner_id, action,"
                " actor, detail_json, created_at) VALUES(?,?,?,?,?,?,?)",
                (f"maud_{uuid.uuid4().hex[:16]}", memory_id, owner_id,
                 action, str(actor or ""), _dumps(detail or {}), _now()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def _canon(owner_id) -> str:
    """owner canonical 化（M3 owner 键统一：users.id 文本）。"""
    from . import owner_keys
    return owner_keys.canonical_owner_id(owner_id)


def _owner_frag(c, owner_id, column="owner_id"):
    """双读 SQL 片段：canonical+username+operator 变体兼容存量。"""
    from . import owner_keys
    return owner_keys.owner_in_sql(column, owner_id, c)


def detect_sensitive(text: str):
    t = str(text or "")
    for pat, label in _SENSITIVE_PATTERNS:
        if pat.search(t):
            return label
    return None


def _norm_key(category: str, content: str, value) -> str:
    if isinstance(value, dict):
        for k in ("key", "param", "name", "field"):
            if value.get(k):
                return f"{category}:{str(value[k]).strip().lower()}"
    text = re.sub(r"[\d\.\%¥￥元]+", "", str(content or ""))
    text = re.sub(r"\s+", "", text)[:40]
    return f"{category}:{text}"


def write_memory(owner_id: str, category: str, content: str, *,
                 value=None, source_kind: str = "correction",
                 source_run_id: str = None, source_thread_id: str = None,
                 confidence: float = None, basis: str = "",
                 actor: str = "agent", evidence_ids=None) -> dict:
    ensure_schema()
    owner_id = _canon(owner_id)
    category = str(category or "").strip().lower()
    content = str(content or "").strip()
    if category not in CATEGORIES:
        reason = (f"记忆类别 {category or '（缺失）'} 不在门槛内：只记事实与决策"
                  f"（{'/'.join(CATEGORY_LABELS.values())}），闲聊噪声与推测不记")
        _audit(None, owner_id, "blocked_gate", actor,
               {"category": category, "reason": reason, "content": content[:120]})
        return {"ok": False, "written": False, "reason": reason, "op": "NOOP"}
    if not content:
        return {"ok": False, "written": False, "reason": "记忆内容为空，拒绝写入", "op": "NOOP"}
    if len(content) > MAX_CONTENT_CHARS:
        return {"ok": False, "written": False, "op": "NOOP",
                "reason": f"记忆内容过长（{len(content)} 字，上限"
                          f"{MAX_CONTENT_CHARS}），请拆分或精简后写入"}
    sensitive = detect_sensitive(
        content + " " + _dumps(value or {}) + " " + str(basis or ""))
    if sensitive:
        reason = f"敏感字段拦截：{sensitive}，禁止写入记忆"
        _audit(None, owner_id, "blocked_sensitive", actor,
               {"category": category, "reason": reason, "source_run_id": source_run_id})
        return {"ok": False, "written": False, "reason": reason, "op": "NOOP", "blocked_sensitive": True}
    from .agent_memory_rules import should_write_memory
    kind = source_kind if source_kind in ("verified", "receipt", "correction") else "correction"
    entry = {"kind": kind, "content": content,
             "source": source_run_id or source_thread_id or "manual",
             "verified": kind == "verified",
             "review_status": "verified" if kind == "verified" else "",
             "evidence_ids": evidence_ids or (["memory:manual"] if kind != "verified" else []),
             "actor_type": "user" if kind == "correction" else "agent",
             "execution_status": "succeeded" if kind == "receipt" else ""}
    allowed, gate_reason = should_write_memory(entry)
    if not allowed:
        _audit(None, owner_id, "blocked_gate", actor, {"category": category, "reason": gate_reason})
        return {"ok": False, "written": False, "reason": gate_reason, "op": "NOOP"}
    mem_key = _norm_key(category, content, value)
    c = db.conn()
    conflicts = []
    try:
        frag, vals = _owner_frag(c, owner_id)
        rows = c.execute(
            "SELECT id, content, value_json, created_at FROM merchant_memories"
            f" WHERE {frag} AND category=? AND mem_key=? AND status='active'"
            " ORDER BY created_at DESC",
            vals + [category, mem_key]).fetchall()
        for r in rows:
            old_value = _loads(r["value_json"], None)
            if r["content"] == content and old_value == value:
                return {"ok": True, "written": False, "op": "NOOP",
                        "reason": "同键同值记忆已存在，不重复写入",
                        "memory_id": r["id"], "conflicts": []}
            conflicts.append({"memory_id": r["id"], "old_content": r["content"],
                              "old_value": old_value, "old_created_at": r["created_at"],
                              "new_content": content, "new_value": value,
                              "resolution": "以最新为准，旧记忆已标记 superseded"})
            c.execute("UPDATE merchant_memories SET status='superseded', updated_at=? WHERE id=?",
                      (_now(), r["id"]))
        memory_id = f"mmem_{uuid.uuid4().hex[:16]}"
        c.execute(
            "INSERT INTO merchant_memories(id, owner_id, category, mem_key,"
            " content, value_json, source_kind, source_run_id,"
            " source_thread_id, confidence, basis, status, actor,"
            " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?)",
            (memory_id, owner_id, category, mem_key, content, _dumps(value),
             kind, source_run_id, source_thread_id, confidence, basis,
             str(actor or ""), _now(), _now()))
        c.commit()
    finally:
        c.close()
    op = "UPDATE" if conflicts else "ADD"
    _audit(memory_id, owner_id, "write" if not conflicts else "conflict_update",
           actor, {"category": category, "mem_key": mem_key, "op": op,
                   "source_run_id": source_run_id, "source_thread_id": source_thread_id,
                   "conflicts": conflicts})
    _index_vector(memory_id, content)
    return {"ok": True, "written": True, "op": op, "memory_id": memory_id,
            "reason": gate_reason, "conflicts": conflicts,
            "category": category, "mem_key": mem_key}


def _index_vector(memory_id: str, content: str) -> bool:
    """记忆向量索引（M1 真启用）：knowledge.embed_text 复用 fastembed
    bge-small-zh-v1.5；非 PG / embedding 不可用返回 False（诚实降级，
    召回走关键词并如实标注 recall_method）。"""
    if not is_postgres():
        return False
    try:
        from .services import knowledge
        vec = knowledge.embed_text(content)
        if not vec:
            return False
        literal = "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO merchant_memory_vectors(memory_id, content_hash,"
                " embedding, updated_at) VALUES(?,?,?::vector,?)"
                " ON CONFLICT(memory_id) DO UPDATE SET content_hash=excluded.content_hash,"
                " embedding=excluded.embedding, updated_at=excluded.updated_at",
                (memory_id, hashlib.sha256(content.encode()).hexdigest(), literal, _now()))
            c.commit()
        finally:
            c.close()
        return True
    except Exception:
        return False


def backfill_memory_vectors(owner_id: str, limit: int = 200) -> dict:
    """存量 active 记忆向量惰性回填：缺向量或内容哈希漂移的逐条补索引。
    返回 {checked, indexed, vector_status}，不可用时明示原因不伪造。"""
    ensure_schema()
    if not is_postgres():
        return {"checked": 0, "indexed": 0, "vector_status": "not_postgres"}
    mems = list_memories(owner_id, status="active", limit=500)
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT memory_id, content_hash FROM merchant_memory_vectors").fetchall()
        have = {r[0]: r[1] for r in rows}
    except Exception:
        have = {}
    finally:
        c.close()
    todo = [m for m in mems
            if have.get(m["id"]) != hashlib.sha256(
                m["content"].encode()).hexdigest()][:max(1, int(limit))]
    indexed = 0
    for m in todo:
        if _index_vector(m["id"], m["content"]):
            indexed += 1
        else:
            return {"checked": len(todo), "indexed": indexed,
                    "vector_status": "embedding_unavailable"}
    return {"checked": len(todo), "indexed": indexed,
            "vector_status": "used" if mems else "no_memories"}


# 向量路单独召回下限：bge-small-zh 余弦基线偏高。2026-12-22 实测
# 「便宜货走量行不行」vs 否决低毛利记忆 0.615、vs 客服话术 0.467、
# vs 成本参数 0.535；0.55 起才算语义相关单独入选，低于此只作融合加分。
VECTOR_MIN_COS = 0.55
VECTOR_FUSION_WEIGHT = 0.6


def _vector_scores(owner_id: str, query: str, mems: list):
    """pgvector 余弦分 {memory_id: cos} + 状态。先回填缺失向量再查，
    任一步不可用返回 ({}, 原因)，绝不冒充向量召回。"""
    if not is_postgres():
        return {}, "not_postgres"
    if not query or not mems:
        return {}, "no_query" if not query else "no_memories"
    try:
        from .services import knowledge
        qvec = knowledge.embed_text(query, is_query=True)
        if not qvec:
            return {}, "embedding_unavailable"
        backfill_memory_vectors(owner_id)
        literal = "[" + ",".join(f"{float(x):.6f}" for x in qvec) + "]"
        ids = [m["id"] for m in mems]
        marks = ",".join("?" for _ in ids)
        c = db.conn()
        try:
            rows = c.execute(
                "SELECT memory_id, 1 - (embedding <=> ?::vector) AS cos"
                f" FROM merchant_memory_vectors WHERE memory_id IN ({marks})",
                [literal] + ids).fetchall()
        finally:
            c.close()
        scores = {r[0]: round(float(r[1]), 4) for r in rows}
        return scores, ("used" if scores else "no_vectors")
    except Exception:
        return {}, "vector_query_failed"


def _row(r) -> dict:
    return {"id": r["id"], "memory_id": r["id"], "owner_id": r["owner_id"],
            "category": r["category"],
            "category_label": CATEGORY_LABELS.get(r["category"], r["category"]),
            "mem_key": r["mem_key"], "content": r["content"],
            "value": _loads(r["value_json"], None),
            "source_kind": r["source_kind"],
            "source_run_id": r["source_run_id"],
            "source_thread_id": r["source_thread_id"],
            "confidence": r["confidence"], "basis": r["basis"],
            "status": r["status"], "actor": r["actor"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def list_memories(owner_id: str, category: str = None, status: str = None, limit: int = 200) -> list:
    ensure_schema()
    c = db.conn()
    try:
        frag, vals = _owner_frag(c, owner_id)
        sql = f"SELECT * FROM merchant_memories WHERE {frag}"
        params = list(vals)
        if category:
            sql += " AND category=?"
            params.append(category)
        if status:
            sql += " AND status=?"
            params.append(status)
        else:
            sql += " AND status != 'deleted'"
        sql += " ORDER BY category, created_at DESC LIMIT ?"
        params.append(int(limit))
        return [_row(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def get_memory(owner_id: str, memory_id: str):
    ensure_schema()
    c = db.conn()
    try:
        frag, vals = _owner_frag(c, owner_id)
        r = c.execute(
            f"SELECT * FROM merchant_memories WHERE id=? AND {frag}",
            [memory_id] + vals).fetchone()
        return _row(r) if r else None
    finally:
        c.close()


def _supersede_same_key(c, owner_id, category, mem_key, exclude_id):
    """同键其他 active 记忆标记 superseded（纠正/复活后同键唯一
    active 不变量，与 write_memory 冲突处理同口径）。返回被取代 id。"""
    frag, vals = _owner_frag(c, owner_id)
    rows = c.execute(
        "SELECT id FROM merchant_memories"
        f" WHERE {frag} AND category=? AND mem_key=?"
        " AND status='active' AND id<>?",
        vals + [category, mem_key, exclude_id]).fetchall()
    for r in rows:
        c.execute("UPDATE merchant_memories SET status='superseded',"
                  " updated_at=? WHERE id=?", (_now(), r[0]))
    return [r[0] for r in rows]


def update_memory(owner_id: str, memory_id: str, *, content: str = None,
                  value=None, category: str = None, actor: str = "user") -> dict:
    ensure_schema()
    cur = get_memory(owner_id, memory_id)
    if not cur:
        return {"ok": False, "reason": "记忆不存在"}
    if cur["status"] == "deleted":
        return {"ok": False,
                "reason": "记忆已删除，不能通过编辑复活；如需恢复请重新录入"}
    new_content = content if content is not None else cur["content"]
    if len(str(new_content)) > MAX_CONTENT_CHARS:
        return {"ok": False,
                "reason": f"记忆内容过长（上限{MAX_CONTENT_CHARS}字）"}
    new_value = value if value is not None else cur["value"]
    sensitive = detect_sensitive(new_content + " " + _dumps(new_value or {}))
    if sensitive:
        _audit(memory_id, owner_id, "blocked_sensitive", actor, {"reason": sensitive, "phase": "update"})
        return {"ok": False, "reason": f"敏感字段拦截：{sensitive}，禁止写入记忆", "blocked_sensitive": True}
    new_category = category or cur["category"]
    if new_category not in CATEGORIES:
        return {"ok": False, "reason": "记忆类别不在门槛内"}
    new_key = _norm_key(new_category, new_content, new_value)
    c = db.conn()
    try:
        superseded = _supersede_same_key(c, owner_id, new_category,
                                         new_key, memory_id)
        c.execute(
            "UPDATE merchant_memories SET content=?, value_json=?, category=?,"
            " mem_key=?, status='active', owner_id=?, updated_at=? WHERE id=?",
            (new_content, _dumps(new_value), new_category, new_key,
             _canon(owner_id), _now(), memory_id))
        c.commit()
    finally:
        c.close()
    _audit(memory_id, owner_id, "update", actor,
           {"content": new_content[:200],
            "old_content": str(cur["content"])[:200],
            "superseded": superseded})
    _index_vector(memory_id, new_content)
    return {"ok": True, "memory": get_memory(_canon(owner_id), memory_id)}


def set_status(owner_id: str, memory_id: str, status: str, actor: str = "user") -> dict:
    ensure_schema()
    if status not in ("active", "disabled", "deleted"):
        return {"ok": False, "reason": f"不支持的状态 {status}"}
    cur = get_memory(owner_id, memory_id)
    if not cur:
        return {"ok": False, "reason": "记忆不存在"}
    c = db.conn()
    superseded = []
    try:
        if status == "active":
            # 复活（disabled/superseded→active）即最新纠正：同键现行
            # active 让位，防同键双 active 召回自相矛盾
            superseded = _supersede_same_key(
                c, owner_id, cur["category"], cur["mem_key"], memory_id)
        c.execute("UPDATE merchant_memories SET status=?, owner_id=?, updated_at=? WHERE id=?",
                  (status, _canon(owner_id), _now(), memory_id))
        c.commit()
    finally:
        c.close()
    _audit(memory_id, _canon(owner_id), status, actor,
           {"superseded": superseded} if superseded else {})
    return {"ok": True, "memory_id": memory_id, "status": status}


def clear_memories(owner_id: str, actor: str = "user") -> dict:
    ensure_schema()
    c = db.conn()
    try:
        frag, vals = _owner_frag(c, owner_id)
        n = c.execute(
            f"SELECT COUNT(*) FROM merchant_memories WHERE {frag} AND status != 'deleted'",
            vals).fetchone()[0]
        c.execute(
            f"UPDATE merchant_memories SET status='deleted', updated_at=? WHERE {frag} AND status != 'deleted'",
            [_now()] + vals)
        c.commit()
    finally:
        c.close()
    _audit(None, _canon(owner_id), "clear", actor, {"cleared": int(n)})
    return {"ok": True, "cleared": int(n)}


def _terms(text: str) -> list:
    terms = [t for t in re.split(r"[\s，,、；;：:（）()【】\[\]\"'“”]+", str(text or "")) if t]
    out = list(terms)
    for t in terms:
        if len(t) >= 2:
            out += [t[i:i + 2] for i in range(len(t) - 1)]
    return out


def _score(query_terms: list, mem: dict) -> float:
    hay = mem["content"] + " " + _dumps(mem.get("value") or {})
    hay_terms = set(_terms(hay))
    if not query_terms:
        return 0.0
    hits = sum(1 for t in query_terms if t in hay_terms or t in hay)
    if not hits:
        return 0.0  # core 加成只放大真实命中，零命中不得凭类目入选
    score = hits / max(1, len(query_terms))
    if mem["category"] in CORE_CATEGORIES:
        score += 0.05
    return round(score, 4)


def _freshness(mem: dict, now=None):
    """(age_days, freshness 0..1, stale)：以 updated_at（纠正时点）
    为准，半衰期按类目；解析失败按新鲜处理不误伤。"""
    now = now or datetime.now(timezone.utc)
    raw = mem.get("updated_at") or mem.get("created_at") or ""
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = max(0.0, (now - ts).total_seconds() / 86400)
    except Exception:
        return 0.0, 1.0, False
    half = FRESHNESS_HALF_LIFE_DAYS.get(mem.get("category"), 180)
    return age, max(0.05, 0.5 ** (age / half)), age > half


def recall(owner_id: str, query: str, k: int = 5, *, categories=None, run_id: str = None) -> dict:
    ensure_schema()
    mems = list_memories(owner_id, status="active", limit=500)
    if categories:
        mems = [m for m in mems if m["category"] in categories]
    q_terms = [t for t in dict.fromkeys(_terms(query))
               if t not in _STOP_TERMS]
    # M1 向量路真启用：PG+embedding 可用时 pgvector 余弦与关键词
    # 2-gram 融合（score = kw + 0.6*max(0, cos-0.30)），向量单独
    # 入选下限 VECTOR_MIN_COS；不可用诚实降级，recall_method 按
    # 实测路径标注（旧口径 "+pgvector_indexed" 名不副实，已修正）。
    vec_scores, vector_status = _vector_scores(owner_id, query, mems)
    scored = []
    for m in mems:
        kw = _score(q_terms, m)
        cos = vec_scores.get(m["id"])
        base = kw + (VECTOR_FUSION_WEIGHT * max(0.0, cos - 0.30)
                     if cos is not None else 0.0)
        age_days, fresh, stale = _freshness(m)
        conf = m.get("confidence")
        conf = 0.7 if conf is None else max(0.0, min(1.0, float(conf)))
        # 相关性 × 新鲜度 × 置信度：陈旧/低置信记忆降权但不消失，
        # stale 在 citation 明示供注入段标注（防当现行事实）
        fused = (base if query else 1.0) * (0.65 + 0.35 * fresh) * (0.75 + 0.25 * conf)
        if not query or kw > 0 or (cos is not None and cos >= VECTOR_MIN_COS):
            scored.append((m, round(fused, 4), kw, cos,
                           round(age_days, 1), stale))
    scored.sort(key=lambda x: x[1], reverse=True)
    top = scored[:max(1, int(k))]
    citations = []
    for m, s, kw, cos, age_days, stale in top:
        matched_by = ("vector+keyword" if cos is not None and kw > 0
                      else "vector" if cos is not None and cos >= VECTOR_MIN_COS
                      else "keyword")
        citations.append({
            "memory_id": m["id"], "category": m["category"],
            "category_label": m["category_label"], "content": m["content"],
            "value": m["value"], "score": s,
            "keyword_score": kw, "vector_score": cos,
            "matched_by": matched_by,
            "confidence": m.get("confidence"),
            "age_days": age_days, "stale": stale,
            "source_run_id": m["source_run_id"],
            "source_thread_id": m["source_thread_id"],
            "source_kind": m["source_kind"], "created_at": m["created_at"],
            "basis": m["basis"],
            "note": "记忆为上下文引用（非业务证据），结论证据仍需真实数据源"})
    conflicts = []
    c = db.conn()
    try:
        for cit in citations:
            m = next((x for x in mems if x["id"] == cit["memory_id"]), None)
            if not m:
                continue
            frag, vals = _owner_frag(c, owner_id)
            olds = c.execute(
                "SELECT id, content, created_at FROM merchant_memories"
                f" WHERE {frag} AND category=? AND mem_key=? AND status='superseded'"
                " ORDER BY created_at DESC LIMIT 3",
                vals + [m["category"], m["mem_key"]]).fetchall()
            for o in olds:
                conflicts.append({
                    "memory_id": m["id"], "superseded_memory_id": o["id"],
                    "old_content": o["content"], "old_created_at": o["created_at"],
                    "new_content": m["content"], "new_created_at": m["created_at"],
                    "resolution": "冲突以最新记忆为准"})
    finally:
        c.close()
    if run_id:
        _audit(None, _canon(owner_id), "recall", "agent",
               {"run_id": run_id, "query": str(query)[:200],
                "memory_ids": [x["memory_id"] for x in citations], "conflicts": len(conflicts)})
        save_run_citations(run_id, citations, conflicts)
    recall_method = ("vector_hybrid+core_boost" if vector_status == "used"
                     else "keyword_bigram+core_boost")
    return {"citations": citations, "conflicts": conflicts,
            "recall_method": recall_method,
            "vector_status": vector_status,
            "query": query}


def core_memories(owner_id: str, limit: int = 8) -> list:
    """core 画像常驻集（类目/成本/偏好 active，按类目+新近排序截断）：
    Codex 注入段常驻部分，不依赖与本轮目标的关键词命中。"""
    ensure_schema()
    mems = [m for m in list_memories(owner_id, status="active", limit=500)
            if m["category"] in CORE_CATEGORIES]
    # 类目轮转防饿死：单类目条目再多也不能挤掉成本/偏好常驻位；
    # 同类目内保持 list_memories 的 created_at DESC（新近优先）
    by_cat = {c: [m for m in mems if m["category"] == c]
              for c in CORE_CATEGORIES}
    out, i = [], 0
    while len(out) < max(1, int(limit)):
        progressed = False
        for c in CORE_CATEGORIES:
            if i < len(by_cat[c]) and len(out) < max(1, int(limit)):
                out.append(by_cat[c][i])
                progressed = True
        if not progressed:
            break
        i += 1
    return out


def save_run_citations(run_id: str, citations: list, conflicts: list) -> None:
    """run 记忆引用落库（Codex 适配层合并 core 常驻+场景召回后调用）。"""
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO run_memory_citations(run_id, citations_json, conflicts_json, created_at)"
            " VALUES(?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET"
            " citations_json=excluded.citations_json, conflicts_json=excluded.conflicts_json,"
            " created_at=excluded.created_at",
            (run_id, _dumps(citations), _dumps(conflicts), _now()))
        c.commit()
    finally:
        c.close()


def citations_for_run(run_id: str) -> dict:
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute("SELECT citations_json, conflicts_json FROM run_memory_citations WHERE run_id=?",
                      (run_id,)).fetchone()
        if not r:
            return {"citations": [], "conflicts": []}
        return {"citations": _loads(r[0], []), "conflicts": _loads(r[1], [])}
    finally:
        c.close()


def attach_recall_to_run(run: dict) -> dict:
    try:
        run_id = run.get("run_id") or run.get("id")
        owner_id = str(run.get("owner_id") or "operator")
        goal = str(run.get("goal") or "")
        result = recall(owner_id, goal, k=5, run_id=run_id)
        # M3 反哺注入（旧路径同口径）：已验证决策经验，失败隔离
        decision_items, decision_segment = [], ""
        try:
            from . import decision_records as dr
            decision_items = dr.recall_experiences_for_injection(
                owner_id, goal)
            if decision_items:
                decision_segment = dr.format_experience_segment(
                    decision_items)
                dr.record_injection(owner_id, run_id, goal, decision_items)
        except Exception:
            decision_items, decision_segment = [], ""
        result["decision_citations"] = decision_items
        result["decision_segment"] = decision_segment
        result["decision_count"] = len(decision_items)
        from . import agent_events
        if result["citations"] or decision_items:
            agent_events.emit(run_id, "memory.recalled",
                              {"memory_citations": result["citations"],
                               "count": len(result["citations"]),
                               "decision_citations": decision_items,
                               "decision_count": len(decision_items),
                               "summary": "；".join(
                                   f"[{c['category_label']}] {c['content'][:40]}"
                                   for c in result["citations"][:5]),
                               "recall_method": result["recall_method"],
                               "vector_status": result.get("vector_status"),
                               "quality_scope": "context_not_evidence",
                               "note": "已引用商家长期记忆与历史决策参考"
                                       "（上下文，非证据）"},
                              agent_role="Memory")
        if result["conflicts"]:
            agent_events.emit(run_id, "memory.conflict",
                              {"conflicts": result["conflicts"], "resolution": "冲突以最新记忆为准"},
                              agent_role="Memory")
        return result
    except Exception:
        return {"citations": [], "conflicts": []}


_COST_RE = re.compile(
    r"(进价|成本|采购价|出厂价|物流费|运费|平台佣金|佣金率|毛利率|毛利|退货率|广告费率|包装费|人工成本)"
    r"\s*(?:为|是|:|：|=)?\s*(\d+(?:\.\d+)?)\s*(元|%|％)?")
_PREF_RE = re.compile(r"(偏好|优先|不要|避免|只做|只卖|不做|倾向于|希望|要求)")
# verified 结论提取用强偏好标记：结论里的「优先处理…」是行动建议，
# 不是商家偏好（2026-12-22 M1 真跑实测污染，收紧口径）
_PREF_STRONG_RE = re.compile(r"(偏好|不要|避免|只做|只卖|倾向于)")
_REJECT_RE = re.compile(r"(否决|不做|放弃|排除|不考虑|淘汰)")
_DECISION_RE = re.compile(r"(决定|选定|采用|定为|确定为|最终选择)")
_CATEGORY_RE = re.compile(r"(类目|品类|主营|经营)\s*(?:为|是|:|：)?\s*([^\s，。；,;]{2,20})")
_EV_REF_RE = re.compile(r"\[ev_[0-9a-fA-F]+\]")
_HEADING_RE = re.compile(
    r"^(结论|缺口与风险|缺口|风险|依据|草稿全文|改进动作|三条改进动作)\s*[:：]")


def clean_memory_text(text: str) -> str:
    """记忆文本清洗：去证据引用标记与 markdown 强调，防上轮 ev_ref
    被当作本轮账本引用（Critic 打回链）与裸标记污染记忆。"""
    t = _EV_REF_RE.sub("", str(text or ""))
    t = t.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", t).strip()


def extract_candidates(text: str, *, source_kind: str = "verified", evidence_ids=None) -> list:
    text = clean_memory_text(text)
    out = []
    for m in _COST_RE.finditer(text):
        param, num, unit = m.group(1), m.group(2), m.group(3) or ""
        out.append({"category": "cost", "content": f"{param}为 {num}{unit}",
                    "value": {"key": param, "amount": float(num), "unit": unit},
                    "source_kind": source_kind, "evidence_ids": evidence_ids,
                    "basis": "结论/纠正文本规则提取（成本参数）"})
    pref_re = _PREF_STRONG_RE if source_kind == "verified" else _PREF_RE
    for sentence in re.split(r"[。；;\n]", text):
        s = sentence.strip(" -*#0123456789.、")
        if len(s) < 4 or _HEADING_RE.match(s):
            continue
        # 「再决定/待决定」是未决事项，不是已做决策
        if _REJECT_RE.search(s) and len(s) >= 8:
            out.append({"category": "rejected", "content": s[:200], "value": {"key": s[:30]},
                        "source_kind": source_kind, "evidence_ids": evidence_ids,
                        "basis": "规则提取（否决方案及原因）"})
        elif _DECISION_RE.search(s) and not re.search(
                r"(再决定|待决定|尚未决定|需要决定|需确认.*再)", s):
            out.append({"category": "decision", "content": s[:200], "value": {"key": s[:30]},
                        "source_kind": source_kind, "evidence_ids": evidence_ids,
                        "basis": "规则提取（历史决策）"})
        elif pref_re.search(s):
            out.append({"category": "preference", "content": s[:200], "value": {"key": s[:30]},
                        "source_kind": source_kind, "evidence_ids": evidence_ids,
                        "basis": "规则提取（商家偏好）"})
    # 类目是画像字段：只从商家纠正/录入提取，结论提及类目不得覆盖画像
    # （真跑实测「主营类目：宠物用品的记忆存在差异」污染）
    cm = _CATEGORY_RE.search(text) if source_kind != "verified" else None
    if cm and len(cm.group(2)) >= 2 and not re.search(
            r"(的|存在|差异|记忆|冲突)", cm.group(2)):
        out.append({"category": "category", "content": f"主营类目：{cm.group(2)}",
                    "value": {"key": "主营类目", "category_name": cm.group(2)},
                    "source_kind": source_kind, "evidence_ids": evidence_ids,
                    "basis": "规则提取（商家类目）"})
    return out


def extract_from_run(run_id: str) -> dict:
    ensure_schema()
    try:
        from . import agent_run_store as store
        run = store.get_run(run_id)
        if not run:
            return {"written": [], "blocked": [], "reason": "运行不存在"}
        owner_id = str(run.get("owner_id") or "operator")
        thread_id = run.get("thread_id") or run.get("task_id")
        written, blocked = [], []
        c = db.conn()
        try:
            steers = c.execute("SELECT message FROM agent_steer_messages WHERE run_id=? ORDER BY received_at",
                               (run_id,)).fetchall()
        except Exception:
            steers = []
        finally:
            c.close()
        for s in steers:
            for cand in extract_candidates(s[0], source_kind="correction"):
                r = write_memory(owner_id, cand["category"], cand["content"],
                                 value=cand.get("value"), source_kind="correction",
                                 source_run_id=run_id, source_thread_id=thread_id,
                                 basis="用户纠正（steer）提取", actor="agent")
                (written if r.get("written") else blocked).append(r)
        from . import agent_events
        events = agent_events.list_events(run_id, limit=500)
        evidence_ids = []
        conclusion_texts = []
        for e in events:
            p = e.get("payload") or {}
            if e.get("type") == "conclusion.emitted" and p.get("status") == "concluded":
                evidence_ids += list(p.get("evidence_ids") or [])
                for claim in p.get("claims") or []:
                    if claim.get("text"):
                        conclusion_texts.append(str(claim["text"]))
            if e.get("type") == "agent.completed" and p.get("summary"):
                conclusion_texts.append(str(p["summary"]))
        if conclusion_texts and evidence_ids:
            for text in conclusion_texts:
                for cand in extract_candidates(text, source_kind="verified", evidence_ids=evidence_ids):
                    r = write_memory(owner_id, cand["category"], cand["content"],
                                     value=cand.get("value"), source_kind="verified",
                                     source_run_id=run_id, source_thread_id=thread_id,
                                     evidence_ids=evidence_ids, basis=cand.get("basis", ""), actor="agent")
                    (written if r.get("written") else blocked).append(r)
            joined = "；".join(conclusion_texts)[:300]
            r = write_memory(owner_id, "conclusion", joined,
                             value={"key": (run.get("goal") or "")[:40]},
                             source_kind="verified", source_run_id=run_id,
                             source_thread_id=thread_id, evidence_ids=evidence_ids,
                             basis="任务结论沉淀（证据见来源运行）", actor="agent")
            (written if r.get("written") else blocked).append(r)
        summary = maybe_summarize_thread(thread_id)
        return {"written": written, "blocked": blocked, "thread_summary_updated": bool(summary)}
    except Exception as exc:
        return {"written": [], "blocked": [], "reason": f"记忆提取失败（不阻断任务）: {type(exc).__name__}"}


_NUM_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|元|万|件|单|天|分)?")


def summarize_thread(thread_id: str) -> dict:
    ensure_schema()
    from . import agent_events
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT run_id, goal, run_status, turn_index FROM runs"
            " WHERE thread_id=? OR task_id=? ORDER BY turn_index, created_at",
            (thread_id, thread_id)).fetchall()
        runs = [{"run_id": r[0], "goal": r[1], "status": r[2], "turn_index": r[3]} for r in rows]
        steers = c.execute(
            "SELECT message, run_id FROM agent_steer_messages WHERE thread_id=? ORDER BY received_at",
            (thread_id,)).fetchall()
    finally:
        c.close()
    conclusions, numbers, decisions, corrections, open_items = [], [], [], [], []
    for run in runs:
        for e in agent_events.list_events(run["run_id"], limit=500):
            p = e.get("payload") or {}
            if e.get("type") == "conclusion.emitted":
                for claim in p.get("claims") or []:
                    t = str(claim.get("text") or "")
                    if t:
                        conclusions.append({"turn": run["turn_index"], "run_id": run["run_id"], "text": t})
                        numbers += [{"turn": run["turn_index"], "value": n, "context": t[:60]}
                                    for n in _NUM_RE.findall(t) if len(n.strip()) > 1]
                for miss in p.get("missing") or []:
                    open_items.append({"turn": run["turn_index"], "item": str(miss)})
            if e.get("type") == "plan.created" and p.get("rationale"):
                decisions.append({"turn": run["turn_index"], "run_id": run["run_id"],
                                  "text": str(p["rationale"])[:200]})
    for msg, rid in steers:
        corrections.append({"run_id": rid, "text": str(msg)[:200]})
    summary = {"thread_id": thread_id, "turns": len(runs), "conclusions": conclusions,
               "key_numbers": numbers[:50], "decisions": decisions,
               "corrections": corrections, "open_items": open_items,
               "generated_at": _now(),
               "note": "结构化摘要保留结论/数字/决策/纠正/未决项，后续轮次以摘要+最近轮次为上下文"}
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO thread_summaries(thread_id, summary_json, covered_turns, updated_at)"
            " VALUES(?,?,?,?) ON CONFLICT(thread_id) DO UPDATE SET"
            " summary_json=excluded.summary_json, covered_turns=excluded.covered_turns,"
            " updated_at=excluded.updated_at",
            (thread_id, _dumps(summary), len(runs), _now()))
        c.commit()
    finally:
        c.close()
    return summary


def maybe_summarize_thread(thread_id: str):
    if not thread_id:
        return None
    ensure_schema()
    c = db.conn()
    try:
        turns = c.execute("SELECT COUNT(*) FROM runs WHERE thread_id=? OR task_id=?",
                          (thread_id, thread_id)).fetchone()[0]
        events = c.execute(
            "SELECT COUNT(*) FROM agent_run_events WHERE run_id IN"
            " (SELECT run_id FROM runs WHERE thread_id=? OR task_id=?)",
            (thread_id, thread_id)).fetchone()[0]
    except Exception:
        return None
    finally:
        c.close()
    if turns >= SUMMARY_TURN_THRESHOLD or events >= SUMMARY_EVENT_THRESHOLD:
        return summarize_thread(thread_id)
    return None


def thread_context(thread_id: str, recent_turns: int = 2) -> dict:
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute("SELECT summary_json FROM thread_summaries WHERE thread_id=?", (thread_id,)).fetchone()
        summary = _loads(r[0], None) if r else None
        rows = c.execute(
            "SELECT run_id, goal, turn_index FROM runs WHERE thread_id=? OR task_id=?"
            " ORDER BY turn_index DESC, created_at DESC LIMIT ?",
            (thread_id, thread_id, int(recent_turns))).fetchall()
    finally:
        c.close()
    recent = []
    from . import agent_events
    for run_id, goal, turn in reversed(rows):
        claims = []
        for e in agent_events.list_events(run_id, limit=300):
            if e.get("type") == "conclusion.emitted":
                claims = [str(x.get("text")) for x in (e.get("payload") or {}).get("claims") or [] if x.get("text")]
        recent.append({"run_id": run_id, "goal": goal, "turn_index": turn, "conclusions": claims})
    return {"thread_id": thread_id, "summary": summary, "recent_turns": recent}


def list_audit(owner_id: str = None, limit: int = 200) -> list:
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM memory_audit"
        params = []
        if owner_id:
            frag, vals = _owner_frag(c, owner_id)
            sql += f" WHERE {frag}"
            params += vals
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [{"id": r["id"], "memory_id": r["memory_id"], "owner_id": r["owner_id"],
                 "action": r["action"], "actor": r["actor"],
                 "detail": _loads(r["detail_json"], {}), "created_at": r["created_at"]}
                for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()
