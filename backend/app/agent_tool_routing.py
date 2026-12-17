"""工具调用优化（Agent 韧性轮·线3）：选择更准、参数一次成功、并行取证、
结果压缩、预算动态分配。

借用决策（铁律，详见 docs/borrow-list.md 本轮条目）：
- Semantic Router（aurelio-labs/semantic-router，MIT，活跃）：借其
  「Route=目标+示例话术、编码→余弦→阈值、混合稀疏+稠密」模式；不引入
  其运行时依赖——本项目已有 fastembed+bge-small-zh-v1.5（512 维）与
  pgvector 设施，重复引入编码栈即重复造轮子，故薄适配：工具描述+能力
  标签即 route 话术，编码复用 knowledge 的 fastembed 单例（不可用时
  确定性哈希 n-gram 兜底并诚实标注 method）。
- ToolBench/ToolLLM（OpenBMB/ToolBench，Apache-2.0）：借其评测模式
  （工具检索命中率/参数正确率/平均调用数，单工具与多工具场景分开
  测），不复制其代码与数据；本线任务集为 CommercePilot 真实工具面
  的标注任务（见 measure_tool_metrics）。

纪律：
- 证据硬门不变：结果压缩只生成「上下文摘要」，原文经证据落库可回查；
  压缩强制保留来源/时间/哈希字段（PROVENANCE_KEYS），丢弃即自检失败。
- 写工具审批不变：本模块不执行任何工具、不绕网关；并行组只含
  read/draft 且无依赖工具，commit 永不入并行组。
- 历史成功率落库统计（tool_call_history），冷启动用贝叶斯先验
  （Beta(2,2)≈0.5）并明示样本量，不假装有历史。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

# ---------------------------------------------------------------- 基础

_DIM = 512
_PRIOR_ALPHA = 2.0   # Beta 先验成功伪计数（冷启动成功率 0.5）
_PRIOR_BETA = 2.0
# 证据溯源关键字段：压缩时强制保留（硬门：来源/时间/哈希不得丢）
PROVENANCE_KEYS = (
    "source", "sources", "fetched_at", "created_at", "updated_at",
    "content_hash", "sha256", "hash", "evidence_id", "evidence_ids",
    "is_demo", "quality_scope", "external_ref", "url", "resource_ref",
)
# 数值/结论关键字段：压缩优先保留
KEY_VALUE_KEYS = (
    "id", "name", "title", "price_cny", "cost_cny", "price", "score",
    "verdict", "go_no_go", "margin", "profit", "count", "total",
    "status", "keyword", "category", "market", "days", "limit",
)

ENCODER_OVERRIDE = None  # 测试可注入编码器 callable(text)->list[float]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _content_hash(obj) -> str:
    try:
        from .agent_dto import content_hash_of
        return content_hash_of(obj)
    except Exception:
        return hashlib.sha256(_dumps(obj).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 文本编码

_WORD_RE = re.compile(r"[a-z0-9_]+|[一-鿿]")


def _tokens(text: str) -> list:
    """中英混合分词：英文词 + 中文单字与相邻双字（与记忆召回同口径）。"""
    text = str(text or "").lower()
    toks = _WORD_RE.findall(text)
    cjk = [t for t in toks if len(t) == 1 and "一" <= t <= "鿿"]
    bigrams = [a + b for a, b in zip(cjk, cjk[1:])]
    return toks + bigrams


def _hash_embed(text: str) -> list:
    """确定性哈希 n-gram 向量（512 维，带符号哈希），fastembed 不可用兜底。"""
    vec = [0.0] * _DIM
    for tok in _tokens(text):
        h = hashlib.md5(tok.encode("utf-8")).digest()
        idx = int.from_bytes(h[:2], "little") % _DIM
        sign = 1.0 if h[2] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def embed_text(text: str):
    """编码文本 → (向量, method)。优先复用 fastembed 单例，失败诚实兜底。"""
    if ENCODER_OVERRIDE is not None:
        try:
            v = [float(x) for x in ENCODER_OVERRIDE(text)]
            if v:
                return v, "injected_encoder"
        except Exception:
            pass
    try:
        from .services import knowledge
        model = knowledge._load_embedding_model()
        if model is not None:
            vecs = list(model.embed([str(text or "")]))
            if vecs:
                v = [float(x) for x in vecs[0]]
                norm = math.sqrt(sum(x * x for x in v)) or 1.0
                return [x / norm for x in v], "fastembed_bge_small_zh_512"
    except Exception:
        pass
    return _hash_embed(text), "hashing_ngram_512_fallback"


def _cosine(a: list, b: list) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    dot = sum(a[i] * b[i] for i in range(n))
    na = math.sqrt(sum(x * x for x in a[:n])) or 1.0
    nb = math.sqrt(sum(x * x for x in b[:n])) or 1.0
    return dot / (na * nb)


# ---------------------------------------------------------------- 能力标签

# 能力标签词表：工具名/描述关键词 → 能力标签（Semantic Router 的
# route 话术等价物：标签参与语义文本与词面匹配双路）。
_CAPABILITY_RULES = [
    ("hotspot", ("hotspot", "热点", "趋势", "话题")),
    ("selection", ("selection", "选品", "评分", "go/no-go", "候选")),
    ("pricing", ("price", "价格", "售价", "比价", "定价")),
    ("profit", ("profit", "利润", "毛利", "测算", "回本")),
    ("brand", ("brand", "品牌", "竞品", "sov")),
    ("orders", ("order", "订单", "异常", "anomaly")),
    ("support", ("ticket", "客服", "工单", "分流", "triage")),
    ("inventory", ("inventory", "库存", "stock")),
    ("listing", ("listing", "上架", "物料", "文案")),
    ("data_source", ("data_source", "数据源", "连接状态", "sources")),
    ("browser", ("browser", "浏览器", "页面", "截图")),
    ("cross_border", ("sorftime", "跨境", "亚马逊", "amazon")),
    ("marketing", ("marketing", "营销", "推广", "广告")),
    ("customer", ("customer", "客户", "用户")),
]


def capability_tags(spec) -> list:
    """从工具规格派生能力标签：类别/副作用 + 关键词规则命中。"""
    name = getattr(spec, "name", "") or ""
    desc = getattr(spec, "description", "") or ""
    text = f"{name} {desc}".lower()
    tags = [f"category:{getattr(spec, 'category', 'perception')}",
            f"side_effect:{getattr(spec, 'side_effect', 'read')}"]
    for tag, words in _CAPABILITY_RULES:
        if any(w in text for w in words):
            tags.append(tag)
    return tags


def _route_text(spec) -> str:
    """route 话术：工具名+描述+能力标签+参数名（Semantic Router 模式）。"""
    schema = getattr(spec, "input_schema", None) or {}
    params = " ".join((schema.get("properties") or {}).keys())
    tags = " ".join(t.split(":")[-1] for t in capability_tags(spec))
    return f"{spec.name} {spec.description or ''} {tags} {params}"


# ---------------------------------------------------------------- 历史统计

def _create_schema():
    from . import db
    c = db.conn()
    try:
        c.execute(
            "CREATE TABLE IF NOT EXISTS tool_call_history("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, step_id TEXT,"
            " tool TEXT, ok INTEGER, schema_ok INTEGER, args_hash TEXT,"
            " duration_ms INTEGER, degraded INTEGER, created_at TEXT)")
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_call_history_tool"
            " ON tool_call_history(tool)")
        c.execute(
            "CREATE TABLE IF NOT EXISTS tool_result_blobs("
            " blob_id TEXT PRIMARY KEY, run_id TEXT, tool TEXT,"
            " content_hash TEXT, raw_json TEXT, created_at TEXT)")
        c.commit()
    finally:
        c.close()


def ensure_schema():
    # 经 perf_cache.schema_once 按 schema 代次失效重建（PG 测试隔离
    # 每测 DROP 懒表并 bump 代次；SQLite 换库同理），与 agent_memory
    # 同口径，避免进程级布尔缓存导致表被删后静默写入失败。
    from .services import perf_cache
    perf_cache.schema_once("agent_tool_routing", _create_schema)


def record_tool_outcome(run_id, step_id, tool, ok, *, schema_ok=True,
                        args=None, duration_ms=0, degraded=False):
    """工具调用历史落库（成功率加权的真源）。失败不阻断主流程。"""
    try:
        ensure_schema()
        from . import db
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO tool_call_history(run_id, step_id, tool, ok,"
                " schema_ok, args_hash, duration_ms, degraded, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id or "", step_id or "", tool, 1 if ok else 0,
                 1 if schema_ok else 0,
                 _content_hash(args or {})[:32],
                 int(duration_ms or 0), 1 if degraded else 0, _now()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def tool_history_stats(tools=None) -> dict:
    """每工具历史统计：调用数/成功数/贝叶斯平滑成功率/参数一次成功率。"""
    out = {}
    try:
        ensure_schema()
        from . import db
        c = db.conn()
        try:
            rows = c.execute(
                "SELECT tool, COUNT(*), SUM(ok), SUM(schema_ok),"
                " AVG(duration_ms) FROM tool_call_history GROUP BY tool"
            ).fetchall()
        finally:
            c.close()
        for r in rows:
            tool, n, ok_n, schema_n, avg_ms = r[0], int(r[1]), int(r[2] or 0), int(r[3] or 0), float(r[4] or 0)
            out[tool] = {
                "calls": n, "successes": ok_n,
                "success_rate": round((ok_n + _PRIOR_ALPHA) / (n + _PRIOR_ALPHA + _PRIOR_BETA), 4),
                "param_first_try_rate": round((schema_n + _PRIOR_ALPHA) / (n + _PRIOR_ALPHA + _PRIOR_BETA), 4),
                "avg_duration_ms": round(avg_ms, 1),
                "cold_start": False,
            }
    except Exception:
        pass
    for t in tools or []:
        out.setdefault(t, {
            "calls": 0, "successes": 0,
            "success_rate": round(_PRIOR_ALPHA / (_PRIOR_ALPHA + _PRIOR_BETA), 4),
            "param_first_try_rate": round(_PRIOR_ALPHA / (_PRIOR_ALPHA + _PRIOR_BETA), 4),
            "avg_duration_ms": 0.0, "cold_start": True,
        })
    return out


# ---------------------------------------------------------------- 语义路由

# 权重：语义 0.45 + 词面/标签 0.25 + 历史成功率 0.20 + 必需证据命中 0.10
_W_SEMANTIC, _W_LEXICAL, _W_HISTORY, _W_REQUIRED = 0.45, 0.25, 0.20, 0.10
_ROUTE_CACHE: dict = {}


def _spec_of(tool: str):
    try:
        from .tools_robust import get_spec
        return get_spec(tool)
    except Exception:
        return None


def _route_vector(spec):
    key = (spec.name, _content_hash(_route_text(spec))[:16])
    if key not in _ROUTE_CACHE:
        _ROUTE_CACHE[key] = embed_text(_route_text(spec))
    return _ROUTE_CACHE[key]


def _lexical_score(query_tokens: set, spec) -> float:
    """词面+标签匹配分（混合路由的稀疏路）：Jaccard 近似，标签命中加权。"""
    route_toks = set(_tokens(_route_text(spec)))
    if not query_tokens or not route_toks:
        return 0.0
    inter = query_tokens & route_toks
    jaccard = len(inter) / max(1, len(query_tokens | route_toks))
    tag_hits = sum(1 for t in capability_tags(spec)
                   if t.split(":")[-1] in query_tokens)
    return min(1.0, jaccard * 3.0 + 0.15 * tag_hits)


def rank_tools(query: str, candidates: list, *, required_evidence=None,
               history=None) -> dict:
    """语义路由排序：候选工具按综合分降序（平局保序）。

    返回 {ranked: [{tool, score, semantic, lexical, history_rate,
    required_hit, tags, cold_start}], method, query}。method 诚实标注
    实际编码路径（fastembed / 哈希兜底）。
    """
    candidates = list(candidates or [])
    if not candidates:
        return {"ranked": [], "method": "none", "query": query}
    history = history if history is not None else tool_history_stats(candidates)
    q_vec, method = embed_text(query)
    q_toks = set(_tokens(query))
    required = set(required_evidence or [])
    scored = []
    for idx, tool in enumerate(candidates):
        spec = _spec_of(tool)
        if spec is None:
            scored.append({"tool": tool, "score": 0.0, "semantic": 0.0,
                           "lexical": 0.0, "history_rate": 0.5,
                           "required_hit": tool in required, "tags": [],
                           "cold_start": True, "order": idx,
                           "note": "工具未注册，路由分 0"})
            continue
        r_vec, _m = _route_vector(spec)
        semantic = max(0.0, _cosine(q_vec, r_vec))
        lexical = _lexical_score(q_toks, spec)
        hist = history.get(tool) or {}
        h_rate = float(hist.get("success_rate", 0.5))
        req_hit = tool in required
        score = (_W_SEMANTIC * semantic + _W_LEXICAL * lexical
                 + _W_HISTORY * h_rate + (_W_REQUIRED if req_hit else 0.0))
        scored.append({"tool": tool, "score": round(score, 4),
                       "semantic": round(semantic, 4),
                       "lexical": round(lexical, 4),
                       "history_rate": h_rate,
                       "required_hit": req_hit,
                       "tags": capability_tags(spec),
                       "cold_start": bool(hist.get("cold_start", True)),
                       "history_calls": int(hist.get("calls", 0)),
                       "order": idx})
    scored.sort(key=lambda x: (-x["score"], x["order"]))
    return {"ranked": scored, "method": f"semantic_router_pattern:{method}+lexical_tags+history_bayes",
            "query": query}


def pick_tool(query: str, candidates: list, **kw) -> str:
    """路由首选工具（无候选返回空串）。"""
    ranked = rank_tools(query, candidates, **kw)["ranked"]
    return ranked[0]["tool"] if ranked else ""


# ---------------------------------------------------------------- 参数生成

# 记忆参数映射：商家记忆类别/关键词 → 工具参数名（填参须明示来源）
_MEMORY_PARAM_MAP = [
    (("cost_cny",), ("成本", "进价", "采购价", "cost")),
    (("price_cny",), ("售价", "定价", "价格", "price")),
    (("keyword", "category"), ("类目", "品类", "主营", "关键词", "keyword", "category")),
    (("market",), ("市场", "market", "跨境", "国内")),
]
_PARAM_DEFAULTS = {"market": "both", "limit": 5, "days": 7}
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")


_SCHEMA_ALIASES = {"selection.analyze": "analyze_selection",
                   "selection.calc_profit": "calc_profit"}


def _schema_of(spec) -> dict:
    """工具参数 schema：规格自带优先，缺失时回退注册表 TOOL_PARAM_SCHEMAS。

    LOCAL_TOOLS 的 ToolSpec 未携带 input_schema（网关口径不变），
    前置校验/修复以注册表 schema 为准，避免「无 schema 即放行」
    让参数修复在真实工具面上落空。
    """
    schema = getattr(spec, "input_schema", None) or {}
    if schema:
        return schema
    name = getattr(spec, "name", "") or ""
    try:
        from .agents.tools_registry import TOOL_PARAM_SCHEMAS
        return (TOOL_PARAM_SCHEMAS.get(name)
                or TOOL_PARAM_SCHEMAS.get(_SCHEMA_ALIASES.get(name, ""))
                or {})
    except Exception:
        return {}


def validate_args(spec, args: dict) -> list:
    """schema 前置校验（比网关更细）：返回错误列表（空=通过）。

    覆盖 required/类型/enum/数值下限/未知参数提示；网关仍做最终校验，
    本校验用于执行前修复回路，避免注定失败的调用进网关。
    """
    errors = []
    schema = _schema_of(spec) if spec is not None else {}
    if not schema:
        # 无 schema 时退回网关同口径轻校验
        try:
            from .tools_robust import _validate_args_schema
            err = _validate_args_schema(spec, args or {})
            return [err] if err else []
        except Exception:
            return []
    props = schema.get("properties") or {}
    args = args or {}
    for req in schema.get("required") or []:
        if req not in args or args[req] is None or args[req] == "":
            errors.append(f"缺少必填参数 {req}")
    type_map = {"string": str, "number": (int, float), "integer": int,
                "boolean": bool, "object": dict, "array": list}
    for k, v in args.items():
        pspec = props.get(k) or {}
        want = pspec.get("type")
        if want in type_map and v is not None:
            if want == "integer" and isinstance(v, bool):
                errors.append(f"参数 {k} 类型应为 integer")
            elif not isinstance(v, type_map[want]):
                errors.append(f"参数 {k} 类型应为 {want}（当前 {type(v).__name__}）")
                continue
        enum = pspec.get("enum")
        if enum and v not in enum:
            errors.append(f"参数 {k} 应为 {enum} 之一（当前 {v!r}）")
        if want in ("number", "integer") and isinstance(v, (int, float)) and not isinstance(v, bool):
            if pspec.get("minimum") is not None and v < pspec["minimum"]:
                errors.append(f"参数 {k} 小于最小值 {pspec['minimum']}")
            if pspec.get("exclusiveMinimum") is not None and v <= pspec["exclusiveMinimum"]:
                errors.append(f"参数 {k} 须大于 {pspec['exclusiveMinimum']}")
    return errors


def _coerce_value(pspec: dict, value):
    """确定性类型修复：字符串数字→数值、数值字符串枚举归一等。"""
    want = (pspec or {}).get("type")
    enum = (pspec or {}).get("enum")
    if enum and value not in enum:
        low = str(value).lower()
        for e in enum:
            if str(e).lower() == low:
                return e, True
        return value, False
    if want == "number" and isinstance(value, str):
        m = _NUMBER_RE.search(value)
        return (float(m.group(1)), True) if m else (value, False)
    if want == "integer" and isinstance(value, (str, float)) and not isinstance(value, bool):
        m = _NUMBER_RE.search(str(value))
        return (int(float(m.group(1))), True) if m else (value, False)
    if want == "string" and value is not None and not isinstance(value, str):
        return str(value), True
    if want == "boolean" and isinstance(value, str):
        if value.lower() in ("true", "1", "yes", "是"):
            return True, True
        if value.lower() in ("false", "0", "no", "否"):
            return False, True
    return value, False


def fill_args_from_memory(tool: str, args: dict, *, owner_id: str = "operator",
                          run_id: str = None, query: str = "") -> dict:
    """记忆参数复用：缺失参数从商家记忆填（类目/成本/售价等），明示来源。

    返回 {args, filled: [{param, value, source, memory_id}]}；填不出
    的参数不编造（留待修复回路/澄清）。记忆为上下文引用非证据。
    """
    args = dict(args or {})
    spec = _spec_of(tool)
    schema = _schema_of(spec) if spec is not None else {}
    props = schema.get("properties") or {}
    required = list(schema.get("required") or [])
    missing = [p for p in required if args.get(p) in (None, "")]
    # 有 schema 时只补 schema 内参数；无 schema 时按映射表全量尝试
    targets = [p for p in (missing or list(props.keys())) if p in props] if props else missing
    if not targets:
        return {"args": args, "filled": []}
    filled = []
    try:
        from . import agent_memory
        result = agent_memory.recall(owner_id, query or tool, k=8, run_id=run_id)
        citations = result.get("citations") or []
    except Exception:
        citations = []
    for param in targets:
        if args.get(param) not in (None, ""):
            continue
        words = next((w for names, w in _MEMORY_PARAM_MAP if param in names), ())
        for cit in citations:
            text = f"{cit.get('content') or ''} {cit.get('value') or ''}"
            if words and not any(w in text for w in words):
                continue
            pspec = props.get(param) or {}
            want = pspec.get("type")
            value = None
            if want in ("number", "integer") or param in ("cost_cny", "price_cny"):
                m = _NUMBER_RE.search(str(cit.get("value") or cit.get("content") or ""))
                if m:
                    value = float(m.group(1)) if want != "integer" else int(float(m.group(1)))
            elif param in ("keyword", "category"):
                v = cit.get("value")
                value = str(v) if v not in (None, "") else None
                if not value:
                    m = re.search(r"(?:类目|品类|主营|经营)\s*(?:为|是|:|：)?\s*([^\s，。；,;]{2,20})",
                                  str(cit.get("content") or ""))
                    value = m.group(1) if m else None
            elif param == "market":
                text_low = text.lower()
                if "跨境" in text or "cross" in text_low:
                    value = "cross_border"
                elif "国内" in text or "domestic" in text_low:
                    value = "domestic"
                elif "both" in text_low or "双" in text:
                    value = "both"
            if value is not None:
                args[param] = value
                filled.append({"param": param, "value": value,
                               "source": "merchant_memory",
                               "memory_id": cit.get("memory_id"),
                               "note": "商家记忆填参（上下文引用，非业务证据）"})
                break
    return {"args": args, "filled": filled}


def repair_args(tool: str, args: dict, errors: list, *, model_fixer=None) -> dict:
    """参数失败修复一轮：确定性类型/枚举修复 → 模型修复（可选）。

    model_fixer(tool, args, errors) -> dict|None：校验错误回喂模型
    修复的注入点（Supervisor 以 decider/LLM 客户端实现）；未注入时
    只做确定性修复并诚实标注。返回 {args, fixes: [...], repaired: bool}。
    """
    spec = _spec_of(tool)
    schema = _schema_of(spec) if spec is not None else {}
    props = schema.get("properties") or {}
    out = dict(args or {})
    fixes = []
    for k in list(out.keys()):
        pspec = props.get(k) or {}
        new_v, changed = _coerce_value(pspec, out[k])
        if changed:
            fixes.append({"param": k, "from": out[k], "to": new_v,
                          "fix": "deterministic_coerce"})
            out[k] = new_v
    for k, v in _PARAM_DEFAULTS.items():
        if k in props and out.get(k) in (None, "") and k not in (schema.get("required") or []):
            out[k] = v
            fixes.append({"param": k, "from": None, "to": v, "fix": "schema_default"})
    if validate_args(spec, out) and callable(model_fixer):
        try:
            fixed = model_fixer(tool, dict(out), list(errors))
            if isinstance(fixed, dict) and fixed:
                for k, v in fixed.items():
                    if out.get(k) != v:
                        fixes.append({"param": k, "from": out.get(k), "to": v,
                                      "fix": "model_repair"})
                        out[k] = v
        except Exception:
            pass
    return {"args": out, "fixes": fixes,
            "repaired": not validate_args(spec, out)}


def prepare_args(tool: str, args: dict, *, owner_id: str = "operator",
                 run_id: str = None, query: str = "", model_fixer=None,
                 max_repair_rounds: int = 2) -> dict:
    """参数生成全流程：记忆填参 → schema 前置校验 → 失败修复 1-2 轮。

    返回 {args, ok, errors, filled, repair_rounds, first_try_ok}。
    first_try_ok=原始参数一次通过校验（参数一次成功率口径）。
    """
    spec = _spec_of(tool)
    original = dict(args or {})
    first_errors = validate_args(spec, original) if spec else []
    first_try_ok = not first_errors
    mem = fill_args_from_memory(tool, original, owner_id=owner_id,
                                run_id=run_id, query=query)
    current = mem["args"]
    errors = validate_args(spec, current) if spec else []
    rounds = []
    for rnd in range(1, max_repair_rounds + 1):
        if not errors:
            break
        rep = repair_args(tool, current, errors, model_fixer=model_fixer)
        current = rep["args"]
        errors = validate_args(spec, current) if spec else []
        rounds.append({"round": rnd, "fixes": rep["fixes"],
                       "errors_after": list(errors),
                       "model_used": bool(callable(model_fixer))})
    return {"args": current, "ok": not errors, "errors": list(errors),
            "filled": mem["filled"], "repair_rounds": rounds,
            "first_try_ok": first_try_ok,
            "first_try_errors": list(first_errors)}


# ---------------------------------------------------------------- 并行调用

def parallel_groups(calls: list) -> list:
    """把一步内工具调用分组：无依赖 read/draft 并行，commit 串行单组。

    calls: [{tool, args, depends_on_tools?: [tool...]}]。依赖声明或
    commit 工具切组（保序：组间顺序=原顺序，组内并发、结果按原序回）。
    """
    groups, current = [], []
    seen = set()
    for call in calls or []:
        tool = call.get("tool") or ""
        spec = _spec_of(tool)
        side = getattr(spec, "side_effect", "read") if spec else "read"
        deps = set(call.get("depends_on_tools") or [])
        if side == "commit" or (deps & seen) or tool in seen:
            if current:
                groups.append(current)
                current = []
            groups.append([call])
        else:
            current.append(call)
        seen.add(tool)
    if current:
        groups.append(current)
    return groups


def execute_parallel(calls: list, runner, *, max_workers: int = 4) -> list:
    """并发执行无依赖调用（单飞去重：同 tool+args 只执行一次）。

    runner(call) -> result。返回与 calls 同序的结果列表；重复调用
    返回同一结果对象并标记 deduped（结果为 dict 时）。异常不拖垮
    整组：单调用异常以 {"ok": False, "error": ...} 占位。
    """
    calls = list(calls or [])
    results: list = [None] * len(calls)
    unique: dict = {}
    order: list = []
    for i, call in enumerate(calls):
        key = _content_hash({"tool": call.get("tool"), "args": call.get("args") or {}})
        if key in unique:
            results[i] = ("__dedup__", unique[key])
        else:
            unique[key] = i
            order.append(i)

    def _run_one(i):
        try:
            return runner(calls[i])
        except Exception as e:
            return {"ok": False, "tool": calls[i].get("tool"),
                    "error": f"{type(e).__name__}: {e}"}

    if len(order) <= 1:
        for i in order:
            results[i] = _run_one(i)
    else:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(order))) as ex:
            futs = {ex.submit(_run_one, i): i for i in order}
            for fut, i in futs.items():
                results[i] = fut.result()
    for i, r in enumerate(results):
        if isinstance(r, tuple) and r and r[0] == "__dedup__":
            base = results[r[1]]
            if isinstance(base, dict):
                results[i] = {**base, "deduped": True, "single_flight": True}
            else:
                results[i] = base
    return results


async def execute_parallel_async(calls: list, runner, *, max_workers: int = 4) -> list:
    """asyncio 版并行（线程池隔离同步工具），结果保序。"""
    return await asyncio.to_thread(execute_parallel, calls, runner,
                                   max_workers=max_workers)


# ---------------------------------------------------------------- 结果压缩

def _truncate_text(s: str, limit: int) -> str:
    s = str(s)
    return s if len(s) <= limit else s[:limit] + f"…[截断,原文{len(s)}字]"


def _compress_value(value, depth: int, budget: dict):
    """递归压缩：保关键字段+溯源字段，长列表抽样+计数，长文本截断。"""
    if depth > 3:
        return _truncate_text(_dumps(value), 120)
    if isinstance(value, dict):
        out = {}
        # 溯源与关键字段全保留
        for k in PROVENANCE_KEYS + KEY_VALUE_KEYS:
            if k in value:
                out[k] = _compress_value(value[k], depth + 1, budget)
        for k, v in value.items():
            if k in out:
                continue
            if isinstance(v, (list, tuple)):
                out[k] = _compress_value(list(v), depth + 1, budget)
            elif isinstance(v, dict):
                out[k] = _compress_value(v, depth + 1, budget)
            elif isinstance(v, str):
                out[k] = _truncate_text(v, 160)
            else:
                out[k] = v
        return out
    if isinstance(value, (list, tuple)):
        items = list(value)
        keep = items[: budget.get("list_keep", 5)]
        compressed = [_compress_value(x, depth + 1, budget) for x in keep]
        if len(items) > len(keep):
            compressed.append({"_truncated": True, "total": len(items),
                               "kept": len(keep),
                               "note": "长列表抽样保留，原文落库可回查"})
        return compressed
    if isinstance(value, str):
        return _truncate_text(value, 240)
    return value


def _collect_keys(value, acc=None) -> set:
    acc = acc if acc is not None else set()
    if isinstance(value, dict):
        for k, v in value.items():
            acc.add(str(k))
            _collect_keys(v, acc)
    elif isinstance(value, (list, tuple)):
        for v in value[:20]:
            _collect_keys(v, acc)
    return acc


def compress_result(tool: str, value, *, run_id: str = None,
                    evidence_id: str = None, list_keep: int = 5) -> dict:
    """长工具结果压缩进上下文：摘要+关键字段+证据引用，原文落库回查。

    返回 {summary, compressed, blob_id, content_hash, evidence_id,
    raw_chars, compressed_chars, compression_ratio, key_retention,
    provenance_retained}。溯源字段（来源/时间/哈希）自检：原文有而
    压缩后缺失 → provenance_retained=False 并回填（硬门不丢）。
    """
    raw = _dumps(value)
    raw_hash = _content_hash(value)
    compressed = _compress_value(value, 0, {"list_keep": list_keep})
    # 溯源硬门自检与回填
    raw_keys = _collect_keys(value)
    comp_keys = _collect_keys(compressed)
    missing_prov = [k for k in PROVENANCE_KEYS if k in raw_keys and k not in comp_keys]
    if missing_prov and isinstance(compressed, dict) and isinstance(value, dict):
        for k in missing_prov:
            if k in value:
                compressed[k] = value[k]
        comp_keys = _collect_keys(compressed)
        missing_prov = [k for k in PROVENANCE_KEYS if k in raw_keys and k not in comp_keys]
    key_total = [k for k in (PROVENANCE_KEYS + KEY_VALUE_KEYS) if k in raw_keys]
    key_kept = [k for k in key_total if k in comp_keys]
    comp_text = _dumps(compressed)
    blob_id = f"blob:{raw_hash[:24]}"
    try:
        ensure_schema()
        from . import db
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO tool_result_blobs(blob_id, run_id, tool,"
                " content_hash, raw_json, created_at) VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(blob_id) DO NOTHING",
                (blob_id, run_id or "", tool, raw_hash, raw, _now()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass
    summary = _truncate_text(comp_text, 600)
    return {
        "tool": tool, "summary": summary, "compressed": compressed,
        "blob_id": blob_id, "content_hash": raw_hash,
        "evidence_id": evidence_id,
        "raw_chars": len(raw), "compressed_chars": len(comp_text),
        "compression_ratio": round(len(comp_text) / max(1, len(raw)), 4),
        "key_retention": round(len(key_kept) / max(1, len(key_total)), 4) if key_total else 1.0,
        "provenance_retained": not missing_prov,
        "missing_provenance": missing_prov,
        "note": "压缩摘要进上下文；原文经 blob_id/证据落库可回查，结论引用证据 id",
    }


def fetch_result_blob(blob_id: str):
    """按 blob_id 回查工具结果原文（压缩可逆）。"""
    try:
        ensure_schema()
        from . import db
        c = db.conn()
        try:
            r = c.execute("SELECT raw_json FROM tool_result_blobs WHERE blob_id=?",
                          (blob_id,)).fetchone()
            return json.loads(r[0]) if r else None
        finally:
            c.close()
    except Exception:
        return None


# ---------------------------------------------------------------- 预算分配

def allocate_budget(steps: list, *, total_tool_calls: int,
                    evidence_gap: dict = None, history=None) -> dict:
    """按步骤价值动态分配工具调用预算（证据缺口越大分得越多）。

    steps: [{step_id, allowed_tools, required_evidence, side_effect}]。
    价值分 = 必需证据数×2 + 工具数 + 历史失败加成（成功率低需更多
    补查预算）；每步保底 1 次（有工具时），余量按价值比例分配，
    总量不超 total_tool_calls。返回 {allocations, total, method}。
    """
    steps = list(steps or [])
    total = max(0, int(total_tool_calls or 0))
    gap = evidence_gap or {}
    history = history if history is not None else tool_history_stats(
        [t for s in steps for t in (s.get("allowed_tools") or [])])
    values = []
    for s in steps:
        tools = list(s.get("allowed_tools") or [])
        req = list(s.get("required_evidence") or [])
        missing = [t for t in req if t in (gap.get("missing_kinds") or [])]
        fail_bonus = 0.0
        for t in tools:
            rate = float((history.get(t) or {}).get("success_rate", 0.5))
            fail_bonus += max(0.0, 0.7 - rate)
        value = 2.0 * len(req) + 1.0 * len(tools) + 1.5 * len(missing) + fail_bonus
        values.append({"step_id": s.get("step_id"), "tools": tools,
                       "required": req, "missing": missing,
                       "value": round(value, 3)})
    alloc = {v["step_id"]: (1 if v["tools"] else 0) for v in values}
    remaining = total - sum(alloc.values())
    if remaining < 0:
        # 总量不足保底：按价值降序给 1，其余 0（诚实标注不足）
        order = sorted(values, key=lambda v: -v["value"])
        alloc = {v["step_id"]: 0 for v in values}
        for v in order[:total]:
            if v["tools"]:
                alloc[v["step_id"]] = 1
        remaining = 0
    total_value = sum(v["value"] for v in values) or 1.0
    if remaining > 0:
        raw = {v["step_id"]: remaining * v["value"] / total_value for v in values}
        extra = {k: int(x) for k, x in raw.items()}
        leftover = remaining - sum(extra.values())
        for v in sorted(values, key=lambda v: -(raw[v["step_id"]] - int(raw[v["step_id"]]))):
            if leftover <= 0:
                break
            extra[v["step_id"]] += 1
            leftover -= 1
        for k in alloc:
            alloc[k] += extra.get(k, 0)
    allocations = []
    for v in values:
        allocations.append({
            "step_id": v["step_id"], "tool_calls": alloc[v["step_id"]],
            "value_score": v["value"], "tools": v["tools"],
            "required_evidence": v["required"],
            "missing_evidence": v["missing"],
            "reason": (f"必需证据 {len(v['required'])} 项、候选工具 {len(v['tools'])} 个"
                       + (f"、缺口 {len(v['missing'])} 项加权" if v["missing"] else ""))})
    return {"allocations": allocations, "total_tool_calls": total,
            "allocated": sum(alloc.values()),
            "method": "value_weighted:required_evidence×2+tools+gap×1.5+history_fail_bonus, floor=1"}


# ---------------------------------------------------------------- 测量（ToolBench 模式）

# 真实任务集：CommercePilot 工具面标注任务（query → 期望工具 + 参数样本）。
# 单工具/多工具场景分开（ToolBench G1/G2 口径映射）；参数样本含
# 一次成功与需修复两类（字符串数字/枚举大小写/缺参记忆填）。
TASK_SET = [
    {"id": "t01", "query": "看看最近有什么热点话题趋势", "expected": "search_hotspots",
     "candidates": ["analyze_selection", "search_hotspots", "list_data_sources", "calc_profit"],
     "args": {"market": "all", "limit": 5}},
    {"id": "t02", "query": "帮我测算这个品的利润和毛利率", "expected": "calc_profit",
     "candidates": ["search_hotspots", "calc_profit", "analyze_selection", "get_brand"],
     "args": {"price_cny": "59.9元", "cost_cny": "21"}},
    {"id": "t03", "query": "选品评分看看这个品类能不能做 Go No-Go", "expected": "analyze_selection",
     "candidates": ["list_brands", "calc_profit", "analyze_selection", "search_hotspots"],
     "args": {"keyword": "宠物饮水机", "market": "BOTH"}},
    {"id": "t04", "query": "查一下这个品牌的竞品情况", "expected": "get_brand",
     "candidates": ["list_brands", "search_hotspots", "analyze_selection", "get_brand"],
     "args": {"name": "示例品牌"}},
    {"id": "t05", "query": "盘点一下现在有哪些数据源连通", "expected": "list_data_sources",
     "candidates": ["list_data_sources", "calc_profit", "search_hotspots", "analyze_selection"],
     "args": {}},
    {"id": "t06", "query": "客服消息来了帮我分流一下工单", "expected": "triage_ticket",
     "candidates": ["calc_profit", "triage_ticket", "search_hotspots", "get_brand"],
     "args": {"text": "包裹还没到，帮我查一下"}},
    {"id": "t07", "query": "按市场列一下品牌排行 SOV", "expected": "list_brands",
     "candidates": ["list_brands", "list_data_sources", "get_brand", "search_hotspots"],
     "args": {"market": "domestic"}},
    {"id": "t08", "query": "用 Sorftime 查跨境亚马逊数据", "expected": "sorftime_call",
     "candidates": ["analyze_selection", "sorftime_call", "search_hotspots", "list_data_sources"],
     "args": {"tool_name": "amazon_search"}},
    {"id": "t09", "query": "热点趋势和选品评分一起看", "expected": "search_hotspots",
     "expected_any": ["search_hotspots", "analyze_selection"],
     "candidates": ["analyze_selection", "calc_profit", "list_brands", "search_hotspots"],
     "args": {"market": "cross_border", "limit": "8"}},
    {"id": "t10", "query": "利润测算回本单量算一下", "expected": "calc_profit",
     "candidates": ["triage_ticket", "calc_profit", "list_data_sources", "get_brand"],
     "args": {"price_cny": 39.9, "cost_cny": 15.5}},
]


def _baseline_pick(query: str, candidates: list) -> str:
    """优化前基线：候选首个（旧确定性顺序/decider 不可用回退口径）。"""
    return candidates[0] if candidates else ""


def measure_tool_metrics(task_set=None, *, history=None) -> dict:
    """真实任务集测量：选择命中率/参数一次成功率/平均调用数（前后对比）。

    优化前：首个候选 + 原始参数直送网关校验（失败需整轮重来，调用数
    按「失败重试至多 3 次」计）。优化后：语义路由首选 + 记忆填参/
    修复回路（修复在网关外完成，不计工具调用）。压缩指标用合成长
    结果样本实测（结构与真实工具结果同形：items 列表+溯源字段）。
    """
    tasks = list(task_set or TASK_SET)
    history = history if history is not None else tool_history_stats(
        [t for task in tasks for t in task["candidates"]])
    rows = []
    base_hits = opt_hits = 0
    base_param_ok = opt_param_ok = 0
    base_calls = opt_calls = 0
    for task in tasks:
        expected = task["expected"]
        base_pick = _baseline_pick(task["query"], task["candidates"])
        ranked = rank_tools(task["query"], task["candidates"], history=history)
        opt_pick = ranked["ranked"][0]["tool"] if ranked["ranked"] else ""
        acceptable = set(task.get("expected_any") or [expected])
        base_hit = base_pick in acceptable
        opt_hit = opt_pick in acceptable
        base_hits += int(base_hit)
        opt_hits += int(opt_hit)
        # 参数口径：期望工具的 schema 校验（基线直送 vs 优化后修复）
        prep = prepare_args(expected, task.get("args") or {}, query=task["query"])
        base_ok = prep["first_try_ok"]
        opt_ok = prep["ok"]
        base_param_ok += int(base_ok)
        opt_param_ok += int(opt_ok)
        # 调用数：选错工具=多一次无效调用+补查；参数失败=重试
        b_calls = 1 + (0 if base_hit else 1) + (0 if base_ok else 1)
        o_calls = 1 + (0 if opt_hit else 1) + (0 if opt_ok else 1)
        base_calls += b_calls
        opt_calls += o_calls
        rows.append({"id": task["id"], "expected": expected,
                     "baseline_pick": base_pick, "optimized_pick": opt_pick,
                     "baseline_hit": base_hit, "optimized_hit": opt_hit,
                     "param_first_try_ok": base_ok,
                     "param_after_repair_ok": opt_ok,
                     "repair_rounds": len(prep["repair_rounds"]),
                     "baseline_calls": b_calls, "optimized_calls": o_calls,
                     "routing_method": ranked["method"]})
    n = max(1, len(tasks))
    # 压缩实测：长结果样本（200 条 items + 溯源字段）
    sample = {"source": "search_hotspots", "fetched_at": _now(),
              "content_hash": "abc123", "is_demo": False,
              "items": [{"id": i, "title": f"热点{i}", "score": i / 10,
                         "summary": "长文本" * 40, "url": f"https://example.com/{i}"}
                        for i in range(200)],
              "total": 200}
    comp = compress_result("search_hotspots", sample)
    # 并行实测：4 个无依赖调用串行 vs 并行墙钟
    def _slow(call):
        time.sleep(0.05)
        return {"ok": True, "tool": call["tool"]}
    calls = [{"tool": f"tool_{i}", "args": {"i": i}} for i in range(4)]
    t0 = time.time()
    [_slow(c) for c in calls]
    serial_ms = (time.time() - t0) * 1000
    t0 = time.time()
    execute_parallel(calls, _slow)
    parallel_ms = (time.time() - t0) * 1000
    return {
        "task_set_size": len(tasks),
        "method": {
            "baseline": "first_candidate + raw_args_to_gateway",
            "optimized": "semantic_router_pattern(embed+lexical_tags+history_bayes) + memory_fill + schema_repair≤2",
            "eval_pattern": "ToolBench 模式：工具检索命中率/参数正确率/平均调用数（Apache-2.0，仅借评测模式）",
        },
        "before": {
            "selection_hit_rate": round(base_hits / n, 4),
            "param_first_try_rate": round(base_param_ok / n, 4),
            "avg_calls_per_task": round(base_calls / n, 3),
        },
        "after": {
            "selection_hit_rate": round(opt_hits / n, 4),
            "param_first_try_rate": round(opt_param_ok / n, 4),
            "avg_calls_per_task": round(opt_calls / n, 3),
        },
        "compression": {
            "raw_chars": comp["raw_chars"],
            "compressed_chars": comp["compressed_chars"],
            "compression_ratio": comp["compression_ratio"],
            "key_retention": comp["key_retention"],
            "provenance_retained": comp["provenance_retained"],
        },
        "parallel": {
            "calls": len(calls),
            "serial_ms": round(serial_ms, 1),
            "parallel_ms": round(parallel_ms, 1),
            "speedup": round(serial_ms / max(1.0, parallel_ms), 2),
        },
        "history_snapshot": {k: v for k, v in history.items()},
        "tasks": rows,
        "measured_at": _now(),
    }
