"""知识库：playbook 种子加载、检索、手动导入抽取。Agent 的经验记忆。"""
import hashlib, json, os, re, time
from datetime import datetime, timezone
from pathlib import Path

from .. import db

SEED_PATH = Path(__file__).resolve().parent.parent / "seed_playbooks.json"

class KnowledgeImportError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message

def _now(): return datetime.now(timezone.utc).isoformat()

SCENE_KEYWORDS = {
    "selection": ["选品", "品类", "蓝海", "红海", "需求", "竞品"],
    "pricing": ["定价", "价格", "毛利", "利润", "锚点价", "优惠券"],
    "listing": ["标题", "卖点", "详情页", "文案", "主图", "关键词"],
    "launch": ["开店", "上架", "店铺", "SKU", "运营", "冷启动"],
    "compliance": ["合规", "广告法", "侵权", "商标", "资质", "违禁"],
    "support": ["客服", "退货", "售后", "投诉", "话术"],
    "ads": ["广告", "投放", "直通车", "ROI", "转化率"],
}

def tag_keywords(text: str) -> list:
    kws = []
    for scene, words in SCENE_KEYWORDS.items():
        for w in words:
            if w in text and w not in kws:
                kws.append(w)
    return kws[:12]

def infer_scene(text: str, default="general") -> str:
    best, best_hits = default, 0
    for scene, words in SCENE_KEYWORDS.items():
        hits = sum(text.count(w) for w in words)
        if hits > best_hits:
            best, best_hits = scene, hits
    return best

def load_seed_playbooks(path=None) -> dict:
    from .. import db as _db
    _db.init_db()  # 防御：表未建时先建表（CI 偶发 no such table: playbooks）
    p = Path(path) if path else SEED_PATH
    if not p.exists():
        return {"present": False, "loaded": 0, "skipped": 0,
                "detail": "seed_playbooks.json 不存在，跳过种子加载"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {"present": True, "loaded": 0, "skipped": 0, "detail": f"种子文件解析失败: {e}"}
    items = data if isinstance(data, list) else data.get("playbooks", [])
    loaded = skipped = 0
    valid = []
    for pb in items:
        if not isinstance(pb, dict) or not pb.get("title") or not pb.get("source_url") or not pb.get("steps"):
            skipped += 1
            continue
        pb.setdefault("keywords", tag_keywords(pb["title"] + " " + " ".join(pb["steps"])))
        valid.append(pb)
    if valid:
        loaded = db.upsert_playbooks_bulk(valid, _now())
    return {"present": True, "loaded": loaded, "skipped": skipped,
            "detail": f"种子加载 {loaded} 条，跳过 {skipped} 条（缺 source_url/steps）"}

SCENE_ALIASES = {
    "selection": {"selection", "选品"}, "选品": {"selection", "选品"},
    "pricing": {"pricing", "定价"}, "定价": {"pricing", "定价"},
    "listing": {"listing", "Listing"}, "Listing": {"listing", "Listing"},
    "support": {"support", "客服"}, "客服": {"support", "客服"},
    "launch": {"launch", "开店"}, "开店": {"launch", "开店"},
    "ops": {"ops", "运营"}, "运营": {"ops", "运营"},
    "compliance": {"compliance", "合规", "风险"}, "合规": {"compliance", "合规", "风险"},
    "general": {"general", "通用"},
}
MARKET_ALIASES = {"domestic": {"domestic", "国内", "both", "通用"},
                  "cross_border": {"cross_border", "跨境", "both", "通用"}}

# ---- v0.3 RAG 升级：多路检索（关键词 BM25-ish + 场景/市场 + 同义词 Rewrite）+ 重排序 ----
SYNONYMS = {
    "选品": ["品类", "蓝海", "需求", "选店"], "品类": ["选品"],
    "供应商": ["货源", "工厂", "1688"], "货源": ["供应商", "1688"],
    "定价": ["价格", "售价", "毛利", "锚点价"], "价格": ["定价", "售价"],
    "退货": ["退款", "售后", "退换"], "退款": ["退货", "售后"],
    "售后": ["退货", "客服"], "客服": ["话术", "售后"],
    "竞品": ["对手", "价格监控", "竞品价格"], "监控": ["报警", "巡检"],
    "标题": ["Listing", "文案", "埋词"], "文案": ["标题", "卖点"],
    "开店": ["入驻", "店铺", "上架"], "店铺": ["开店"],
    "评论": ["评价", "情感", "口碑"], "评价": ["评论", "情感"],
    "热点": ["趋势", "热度"], "趋势": ["热点"],
    "利润": ["毛利", "毛利率"], "广告": ["投放", "转化率"],
    "需求": ["选品", "痛点"], "痛点": ["需求", "情感"],
    "回复": ["话术", "客服"], "话术": ["回复", "客服"],
}

def _terms(q: str) -> list:
    terms = [t for t in re.split(r"[\s，,、]+", q or "") if t]
    # 中文无空格长串补 2-gram，提高召回
    for t in list(terms):
        if len(t) >= 4 and not re.search(r"[A-Za-z0-9]", t):
            terms += [t[i:i+2] for i in range(len(t) - 1)]
    return terms

def rewrite_query(q: str) -> dict:
    """Query Rewrite：原词 + 同义词扩展（词表 SYNONYMS）。"""
    base = _terms(q)
    expanded = list(base)
    for t in base:
        for syn in SYNONYMS.get(t, []):
            if syn not in expanded:
                expanded.append(syn)
        # 长串内含同义词键时也扩展（如「退款售后怎么回复」含「退款」）
        for key, syns in SYNONYMS.items():
            if key in t and key != t:
                for syn in syns:
                    if syn not in expanded:
                        expanded.append(syn)
    return {"original": q, "base_terms": base, "expanded_terms": expanded}

def _doc_text(p):
    return p["title"], " ".join(p.get("steps", [])), " ".join(p.get("keywords", []))

TITLE_PHRASE_BOOST = 0.15  # 标题 2-gram 命中加权（deep2-rag A/B 保留：R@3 0.9884→1.0）


def _keyword_score(p, terms, base_terms):
    """BM25-ish：标题×3 / 关键词×2 / 步骤×1 词频，文档长度归一；原词权重高于扩展词。

    标题短语加权（deep2-rag）：查询原词中的 2-gram 在标题连续命中时
    每命中 +TITLE_PHRASE_BOOST，强化标题级相关性（43 条扩充集 A/B：
    Recall@3 两路 0.9884→1.0，其余指标无下降）。
    """
    title, steps, kws = _doc_text(p)
    doc_len = max(1.0, (len(title) + len(steps)) ** 0.5)
    score = 0.0
    routes = []
    for t in terms:
        w = 1.0 if t in base_terms else 0.5
        hits = title.count(t) * 3 + kws.count(t) * 2 + steps.count(t)
        if hits:
            score += w * hits / doc_len
            routes.append("keyword" if t in base_terms else "rewrite")
    phrase_hits = sum(1 for g in base_terms if len(g) == 2 and g in title)
    if phrase_hits:
        score = round(score + TITLE_PHRASE_BOOST * phrase_hits, 4)
        routes.append("title_phrase")
    return score, sorted(set(routes))

def _freshness_score(created_at: str) -> float:
    try:
        ts = datetime.fromisoformat((created_at or "").replace("Z", "+00:00"))
        days = max(0.0, (datetime.now(timezone.utc) - ts).total_seconds() / 86400)
        return round(0.2 / (1 + days / 30), 4)
    except Exception:
        return 0.0

def _rerank_score(p, kw_score, scene, market, scene_hint=""):
    """重排序：证据强度 + 新鲜度 + 场景匹配 + 市场匹配加权。"""
    ev = (p.get("evidence") or "").lower()
    ev_w = 0.5 if ev.startswith("medium") else (0.15 if ev.startswith("weak") else 0.3)
    scene_w = 0.0
    if scene and p["scene"] in SCENE_ALIASES.get(scene, {scene}):
        scene_w = 0.5
    elif scene_hint and scene_hint != "general" and p["scene"] in SCENE_ALIASES.get(scene_hint, {scene_hint}):
        scene_w = 0.4  # 查询推断场景命中（多路检索的场景路软加权）
    market_w = 0.0
    if market and market not in ("all", "both"):
        if p["market"] == market:
            market_w = 0.3
        elif p["market"] in ("both", "通用"):
            market_w = 0.15
    return round(kw_score + ev_w + _freshness_score(p.get("created_at")) + scene_w + market_w, 4)

# ---- 向量路：TF-IDF 轻量向量 + embedding 模型向量（deep-rag-eval）----
# TF-IDF 口径：对 playbook title+steps 建词表，中文字符 bigram 分词，
# TF-IDF 加权，余弦相似度。无外部依赖、离线确定性。
# embedding 口径：fastembed + bge-small-zh-v1.5（512 维，ONNX CPU 推理），
# 文档向量持久化 numpy 索引并按内容哈希增量更新。两路融合接口不变
# （doc_id -> 余弦相似度），以 vector_kind 切换（tfidf/embedding/auto）。
# 默认种类由同一 golden 集 A/B 达标门决定（docs/eval/rag-ab-report.md）：
# embedding 的 Recall@5 不低于 TF-IDF 且引用精度不降才切默认。
VECTOR_WEIGHT = 2.0  # 向量路融合权重（可配：multi_route_search(vector_weight=...)）
VECTOR_MIN_COS = 0.03  # TF-IDF 路单独召回的余弦下限（低于此视为无关）
EMBEDDING_MIN_COS = 0.03  # embedding 路单独召回下限（与 TF-IDF 同口径起步，A/B 后按报告定版）
EMBEDDING_MODEL_NAME = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
# 默认向量种类：A/B 达标门结论定版。
# 首轮（2026-12-13，14 条，docs/eval/rag-ab-report.md）：embedding
# Recall@5/MRR 与 TF-IDF 持平（1.0/0.9643），引用精度主口径 0.2 < 0.2095
# 未达标 → 保留 TF-IDF。
# 第二轮复测（2026-12-14，43 条扩充集，docs/eval/rag-deep2-report.md）：
# 两路 Recall@5 同 1.0、MRR 同 0.9884；引用精度主口径 embedding 0.2376
# < TF-IDF 0.4058（相对分数截断后 TF-IDF 弱尾修剪更多；固定分母口径
# 两路持平，差距为返回条数口径效应）→ 仍未达标，继续保留 TF-IDF 默认，
# embedding 路保留可切换（EMBEDDING_ENABLED=1）。
DEFAULT_VECTOR_KIND = "tfidf"
SCORE_CUTOFF_RATIO = 0.35  # 相对分数截断（deep2-rag A/B 保留，见 multi_route_search）


def _embedding_index_dir() -> Path:
    env = os.environ.get("EMBEDDING_INDEX_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent.parent / "data" / "models"


def _embedding_enabled_env():
    """EMBEDDING_ENABLED 开关：'1' 请求 embedding，'0' 强制 TF-IDF，未设返回 None。"""
    v = os.environ.get("EMBEDDING_ENABLED", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return None


def resolve_vector_kind(vector_kind: str = "auto") -> str:
    """解析请求的向量种类：显式 tfidf/embedding 优先；auto 按开关→默认定版。"""
    if vector_kind in ("tfidf", "embedding"):
        return vector_kind
    enabled = _embedding_enabled_env()
    if enabled is True:
        return "embedding"
    if enabled is False:
        return "tfidf"
    return DEFAULT_VECTOR_KIND


def _vector_tokens(text: str) -> list:
    """向量分词：拉丁/数字词小写整词；中文连续串取字符 bigram（单字串取单字）。"""
    text = (text or "").lower()
    tokens = re.findall(r"[a-z0-9]+", text)
    for seq in re.findall(r"[一-鿿]+", text):
        if len(seq) == 1:
            tokens.append(seq)
        else:
            tokens += [seq[i:i + 2] for i in range(len(seq) - 1)]
    return tokens


def _tfidf_vectors(docs_tokens: list):
    """docs_tokens: [tokens...] → (idf, [归一化稀疏向量 dict...])。"""
    import math
    n = len(docs_tokens)
    df = {}
    for toks in docs_tokens:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}
    vecs = []
    for toks in docs_tokens:
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        vec = {t: (1 + math.log(c)) * idf[t] for t, c in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vecs.append({t: v / norm for t, v in vec.items()})
    return idf, vecs


def _tfidf_scores(items, q: str) -> dict:
    """TF-IDF 向量路：{playbook_id: 余弦相似度}（轻量向量，离线确定性）。"""
    if not items or not q:
        return {}
    import math
    docs_tokens = [_vector_tokens(p.get("title", "") + " " + " ".join(p.get("steps", [])))
                   for p in items]
    idf, vecs = _tfidf_vectors(docs_tokens)
    q_tf = {}
    for t in _vector_tokens(q):
        if t in idf:
            q_tf[t] = q_tf.get(t, 0) + 1
    if not q_tf:
        return {}
    q_vec = {t: (1 + math.log(c)) * idf[t] for t, c in q_tf.items()}
    q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
    q_vec = {t: v / q_norm for t, v in q_vec.items()}
    scores = {}
    for p, vec in zip(items, vecs):
        cos = sum(q_vec[t] * vec.get(t, 0.0) for t in q_vec)
        if cos > 0:
            scores[p["id"]] = round(cos, 4)
    return scores


# ---- embedding 向量路：fastembed 编码 + numpy 持久化增量索引 ----
_embedding_model = None
_embedding_model_error = None
# 测试注入点：callable(texts, is_query) -> [向量(list[float])...]；非 None 时优先于真实模型
_embedding_encoder_override = None


def _sanitize_no_proxy_for_hf():
    """httpx 无法解析带方括号的 IPv6 NO_PROXY 条目（模型下载时报错）；
    进程内剔除此类条目，仅影响本进程后续 HTTP 客户端的代理绕过判断。"""
    for key in ("no_proxy", "NO_PROXY"):
        v = os.environ.get(key)
        if v and "[" in v:
            os.environ[key] = ",".join(
                p for p in v.split(",") if "[" not in p and "]" not in p)


def _load_embedding_model():
    """惰性加载 fastembed 模型（单例）。失败记录原因并返回 None，不抛异常。"""
    global _embedding_model, _embedding_model_error
    if _embedding_model is not None:
        return _embedding_model
    if _embedding_model_error is not None:
        return None
    try:
        _sanitize_no_proxy_for_hf()
        from fastembed import TextEmbedding
        cache_dir = _embedding_index_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        _embedding_model = TextEmbedding(
            model_name=EMBEDDING_MODEL_NAME, cache_dir=str(cache_dir))
        return _embedding_model
    except Exception as e:  # ImportError / 下载失败 / ONNX 加载失败等
        _embedding_model_error = f"{type(e).__name__}: {str(e)[:200]}"
        return None


def _encode_texts(texts: list, is_query: bool = False):
    """编码文本 → [list[float]...]；不可用返回 (None, 原因)。"""
    if _embedding_encoder_override is not None:
        try:
            return [list(v) for v in _embedding_encoder_override(texts, is_query)], None
        except Exception as e:
            return None, f"注入编码器失败: {type(e).__name__}: {str(e)[:160]}"
    model = _load_embedding_model()
    if model is None:
        return None, _embedding_model_error or "embedding 模型不可用"
    try:
        if is_query:
            vecs = list(model.query_embed(texts))
        else:
            vecs = list(model.embed(texts))
        return [[float(x) for x in v] for v in vecs], None
    except Exception as e:
        return None, f"embedding 编码失败: {type(e).__name__}: {str(e)[:160]}"


EMBEDDING_DIM = 512


def embed_text(text: str, *, is_query: bool = False):
    """单条文本 embedding（M1 记忆向量路）：复用 fastembed
    bge-small-zh-v1.5 单例与缓存，返回 512 维 list[float]；
    模型不可用/编码失败/维度不符返回 None（不抛异常，调用方
    诚实降级并标注）。is_query=True 走 query_embed（bge 查询
    指令前缀），文档侧用默认 embed。"""
    t = str(text or "").strip()
    if not t:
        return None
    vecs, _err = _encode_texts([t], is_query=is_query)
    if not vecs or len(vecs[0]) != EMBEDDING_DIM:
        return None
    return [float(x) for x in vecs[0]]


def embedding_status() -> dict:
    """embedding 路可用性状态（不触发重编码；模型已加载或注入编码器时报可用）。"""
    if _embedding_encoder_override is not None:
        return {"available": True, "model": "injected-encoder(测试)",
                "reason": None, "index_dir": str(_embedding_index_dir())}
    model = _load_embedding_model()
    if model is None:
        return {"available": False, "model": EMBEDDING_MODEL_NAME,
                "reason": _embedding_model_error or "模型加载失败",
                "index_dir": str(_embedding_index_dir())}
    return {"available": True, "model": EMBEDDING_MODEL_NAME,
            "reason": None, "index_dir": str(_embedding_index_dir())}


def _doc_text_for_embedding(p) -> str:
    return (p.get("title", "") + " " + " ".join(p.get("steps", []))
            + " " + " ".join(p.get("keywords", [])))


def _doc_content_hash(p) -> str:
    return hashlib.sha256(_doc_text_for_embedding(p).encode("utf-8")).hexdigest()[:16]


_index_cache = {"key": None, "meta": None, "vecs": {}}


def _load_embedding_index():
    """读持久化索引 → (meta, {doc_id: 向量list})；缺失/损坏返回 (None, {})。

    进程内缓存：以索引文件 (mtime_ns, size) 为键，文件未变时复用内存副本，
    避免每次检索重读 npz（实测可把 embedding 路单查询延迟降一个数量级）。
    """
    idx_dir = _embedding_index_dir()
    meta_path = idx_dir / "embedding_index.json"
    vec_path = idx_dir / "embedding_index.npz"
    if not meta_path.exists() or not vec_path.exists():
        return None, {}
    try:
        st = vec_path.stat()
        key = (str(idx_dir), st.st_mtime_ns, st.st_size)
        if _index_cache["key"] == key and _index_cache["meta"] is not None:
            return _index_cache["meta"], _index_cache["vecs"]
        import numpy as np
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        data = np.load(vec_path)
        ids = [int(x) for x in data["ids"].tolist()]
        mat = data["vectors"]
        vecs = {doc_id: [float(x) for x in mat[i]] for i, doc_id in enumerate(ids)}
        _index_cache.update({"key": key, "meta": meta, "vecs": vecs})
        return meta, vecs
    except Exception:
        return None, {}


def _save_embedding_index(meta: dict, vecs: dict):
    import numpy as np
    idx_dir = _embedding_index_dir()
    idx_dir.mkdir(parents=True, exist_ok=True)
    ids = sorted(vecs)
    mat = np.array([vecs[i] for i in ids], dtype=np.float32) if ids else \
        np.zeros((0, meta.get("dim", 0)), dtype=np.float32)
    tmp = idx_dir / "embedding_index.tmp.npz"
    np.savez_compressed(tmp, ids=np.array(ids, dtype=np.int64), vectors=mat)
    os.replace(tmp, idx_dir / "embedding_index.npz")
    (idx_dir / "embedding_index.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def _embedding_doc_vectors(items):
    """文档向量（增量）：比对内容哈希，仅编码新增/变更文档，剔除已删文档。

    返回 ({doc_id: 归一化向量}, stats)；编码不可用返回 (None, {error})。
    """
    meta, stored = _load_embedding_index()
    rebuilt_reason = None
    if meta is None:
        meta = {"model": EMBEDDING_MODEL_NAME, "dim": None, "docs": {}}
        rebuilt_reason = "索引缺失或损坏，全量重建"
        stored = {}
    elif meta.get("model") != EMBEDDING_MODEL_NAME and _embedding_encoder_override is None:
        rebuilt_reason = f"索引模型 {meta.get('model')} 与当前 {EMBEDDING_MODEL_NAME} 不一致，全量重建"
        meta = {"model": EMBEDDING_MODEL_NAME, "dim": None, "docs": {}}
        stored = {}
    docs_meta = meta.get("docs", {})
    current = {p["id"]: _doc_content_hash(p) for p in items}
    to_encode = [p for p in items
                 if docs_meta.get(str(p["id"]), {}).get("hash") != current[p["id"]]
                 or p["id"] not in stored]
    removed = [doc_id for doc_id in stored if doc_id not in current]
    vecs = {doc_id: v for doc_id, v in stored.items() if doc_id in current}
    encoded = 0
    if to_encode:
        new_vecs, err = _encode_texts([_doc_text_for_embedding(p) for p in to_encode])
        if new_vecs is None:
            return None, {"error": err}
        import math as _math
        for p, v in zip(to_encode, new_vecs):
            norm = _math.sqrt(sum(x * x for x in v)) or 1.0
            vecs[p["id"]] = [x / norm for x in v]
            encoded += 1
    if encoded or removed or rebuilt_reason:
        dim = len(next(iter(vecs.values()))) if vecs else meta.get("dim")
        new_meta = {
            "model": EMBEDDING_MODEL_NAME if _embedding_encoder_override is None
                     else "injected-encoder(测试)",
            "dim": dim,
            "updated_at": _now(),
            "docs": {str(p["id"]): {"hash": current[p["id"]]} for p in items},
        }
        try:
            _save_embedding_index(new_meta, vecs)
        except Exception as e:
            return None, {"error": f"索引持久化失败: {type(e).__name__}: {str(e)[:160]}"}
    stats = {"encoded": encoded, "reused": len(vecs) - encoded,
             "removed": len(removed), "rebuilt_reason": rebuilt_reason,
             "index_docs": len(vecs)}
    return vecs, stats


def _pgvector_scores(items, qv, vecs):
    """pgvector 路：文档向量同步进 PG knowledge_vectors，余弦走向量索引。

    返回 scores dict；PG/pgvector 不可用或维度不符返回 None（调用方走 numpy）。
    """
    try:
        from .. import db as _db
        if not _db.pgvector_available():
            return None
        dim = len(qv)
        if dim != 512:
            return None
        c = _db.conn()
        try:
            now = _now()
            for p in items:
                v = vecs.get(p["id"])
                if not v or len(v) != dim:
                    continue
                lit = "[" + ",".join(f"{x:.6f}" for x in v) + "]"
                c.execute(
                    "INSERT INTO knowledge_vectors(doc_id, content_hash, embedding, updated_at) "
                    "VALUES(?,?,?::vector,?) ON CONFLICT (doc_id) DO UPDATE SET "
                    "content_hash=EXCLUDED.content_hash, embedding=EXCLUDED.embedding, "
                    "updated_at=EXCLUDED.updated_at",
                    (p["id"], _doc_content_hash(p), lit, now))
            c.commit()
            qlit = "[" + ",".join(f"{x:.6f}" for x in qv) + "]"
            ids = [p["id"] for p in items]
            marks = ",".join(["?"] * len(ids))
            rows = c.execute(
                f"SELECT doc_id, 1 - (embedding <=> ?::vector) AS cos "
                f"FROM knowledge_vectors WHERE doc_id IN ({marks}) "
                f"ORDER BY cos DESC, doc_id ASC",
                (qlit, *ids)).fetchall()
            scores = {}
            for r in rows:
                cos = float(r[1])
                if cos > 0:
                    scores[int(r[0])] = round(cos, 4)
            return scores
        finally:
            c.close()
    except Exception:
        return None


def _embedding_scores(items, q: str):
    """embedding 向量路：({playbook_id: 余弦}, meta)；不可用返回 (None, {error})。"""
    if not items or not q:
        return {}, {"kind": "embedding", "index": {"encoded": 0, "reused": 0}}
    vecs, stats = _embedding_doc_vectors(items)
    if vecs is None:
        return None, {"kind": "embedding", "error": stats.get("error")}
    q_vecs, err = _encode_texts([q], is_query=True)
    if q_vecs is None:
        return None, {"kind": "embedding", "error": err}
    import math
    qv = q_vecs[0]
    q_norm = math.sqrt(sum(x * x for x in qv)) or 1.0
    qv = [x / q_norm for x in qv]
    pg_scores = _pgvector_scores(items, qv, vecs)
    if pg_scores is not None:
        return pg_scores, {"kind": "embedding", "model": EMBEDDING_MODEL_NAME,
                           "index": stats, "vector_store": "pgvector"}
    scores = {}
    for p in items:
        v = vecs.get(p["id"])
        if not v:
            continue
        cos = sum(a * b for a, b in zip(qv, v))
        if cos > 0:
            scores[p["id"]] = round(cos, 4)
    return scores, {"kind": "embedding", "model": EMBEDDING_MODEL_NAME,
                    "index": stats, "vector_store": "numpy"}


def _vector_scores_with_meta(items, q: str, vector_kind: str = "auto"):
    """向量路分发：返回 (scores, meta)。embedding 请求但不可用时降级 TF-IDF 并明示。

    meta: {requested_kind, actual_kind, degraded_reason?, index?...}
    """
    requested = resolve_vector_kind(vector_kind)
    if requested == "embedding":
        scores, meta = _embedding_scores(items, q)
        if scores is not None:
            return scores, {"requested_kind": "embedding",
                            "actual_kind": "embedding", **meta}
        return _tfidf_scores(items, q), {
            "requested_kind": "embedding", "actual_kind": "tfidf",
            "degraded_reason": meta.get("error") or "embedding 不可用"}
    return _tfidf_scores(items, q), {"requested_kind": "tfidf",
                                     "actual_kind": "tfidf"}


def _vector_scores(items, q: str, vector_kind: str = "auto") -> dict:
    """向量路：{playbook_id: 余弦相似度}。vector_kind=tfidf/embedding/auto。

    auto 按 EMBEDDING_ENABLED 开关与 DEFAULT_VECTOR_KIND（A/B 定版）解析；
    embedding 不可用时降级 TF-IDF（种类明示见 _vector_scores_with_meta）。
    """
    scores, _meta = _vector_scores_with_meta(items, q, vector_kind)
    return scores


def multi_route_search(q="", scene="", market="", limit=20,
                       use_rewrite=True, use_rerank=True,
                       use_vector=True, vector_weight=VECTOR_WEIGHT,
                       vector_kind="auto", score_cutoff_ratio=SCORE_CUTOFF_RATIO):
    """多路检索：关键词路 + Rewrite 路 + 向量路融合，场景/市场硬过滤，重排序输出。

    返回条目附 _score/_routes/_rewrite/_vector_cos/_vector_kind 供评估与
    可观测使用。融合：_score = (重排序分 或 纯关键词分) + vector_weight ×
    余弦相似度；向量路可单独召回关键词未命中的条目（余弦 ≥ 对应种类下限）。
    use_rewrite/use_rerank/use_vector 供 A/B 同口径对比注入（默认全开）：
    三者全关 = v0.2 仅关键词基线。vector_kind=tfidf/embedding/auto：
    auto 按开关与 A/B 定版默认解析，embedding 不可用时降级 TF-IDF，
    实际种类经 _vector_kind 明示（不静默冒充）。

    相对分数截断（deep2-rag，score_cutoff_ratio 默认 0.35）：查询路径
    丢弃融合分 < ratio×最高分 的弱尾结果，减少无关 playbook 注入
    上下文（43 条扩充集 A/B：引用精度 TF-IDF 0.231→0.4058、上下文
    token −26%，Recall@1/3/5 与探针 hit@5 无下降；固定分母精度不变，
    收益为弱尾噪声修剪而非排序提升）。设 0 关闭；空查询浏览路径不截断。
    """
    items = db.list_playbooks(limit=500)
    if scene:
        allowed = SCENE_ALIASES.get(scene, {scene})
        items = [p for p in items if p["scene"] in allowed]
    if market and market not in ("all", "both"):
        allowed_m = MARKET_ALIASES.get(market, {market, "both", "通用"})
        items = [p for p in items if p["market"] in allowed_m]
    if not q:
        scored = [{**p, "_score": _rerank_score(p, 0.0, scene, market),
                   "_routes": ["scene_market"], "_rewrite": None} for p in items]
        scored.sort(key=lambda x: -x["_score"])
        return scored[:limit]
    rw = rewrite_query(q)
    terms = rw["expanded_terms"] if use_rewrite else rw["base_terms"]
    scene_hint = infer_scene(q + " " + " ".join(terms))
    if use_vector:
        vec_scores, vec_meta = _vector_scores_with_meta(items, q, vector_kind)
    else:
        vec_scores, vec_meta = {}, {"actual_kind": "none"}
    actual_kind = vec_meta.get("actual_kind", "tfidf")
    min_cos = EMBEDDING_MIN_COS if actual_kind == "embedding" else VECTOR_MIN_COS
    scored = []
    for p in items:
        kw, routes = _keyword_score(p, terms, rw["base_terms"])
        cos = vec_scores.get(p["id"], 0.0)
        if kw <= 0 and cos < min_cos:
            continue
        score = _rerank_score(p, kw, scene, market, scene_hint) if use_rerank else round(kw, 4)
        if use_vector and cos > 0:
            score = round(score + vector_weight * cos, 4)
            if "vector" not in routes:
                routes = routes + ["vector"]
        scored.append({**p, "_score": score, "_routes": routes, "_rewrite": rw,
                       "_vector_cos": cos, "_vector_kind": actual_kind})
    scored.sort(key=lambda x: -x["_score"])
    if score_cutoff_ratio and scored:
        top = scored[0]["_score"]
        if top > 0:
            kept = [x for x in scored if x["_score"] >= score_cutoff_ratio * top]
            scored = kept or scored[:1]
    return scored[:limit]

def search(q="", scene="", market="", limit=20):
    return multi_route_search(q=q, scene=scene, market=market, limit=limit)

# ---- 检索评估：Recall@k / 引用精确率（对 golden 检索集）----
GOLDEN_RETRIEVAL_PATH = Path(__file__).resolve().parent.parent.parent / "eval" / "golden_retrieval.jsonl"

def _seed_id_title_map():
    """seed id（pb-001）→ title，用于 golden 期望 id 解析（DB 自增 id 不稳定）。"""
    try:
        data = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else data.get("playbooks", [])
        return {p.get("id"): p.get("title") for p in items if p.get("id")}
    except Exception:
        return {}

def _resolve_expected(expected_ids, playbooks):
    seed_map = _seed_id_title_map()
    by_title = {p["title"]: p["id"] for p in playbooks}
    by_id = {p["id"]: p["id"] for p in playbooks}
    out = set()
    for eid in expected_ids:
        if eid in seed_map and seed_map[eid] in by_title:
            out.add(by_title[seed_map[eid]])
        elif eid in by_id:
            out.add(by_id[eid])
        elif isinstance(eid, str) and eid.isdigit() and int(eid) in by_id:
            out.add(int(eid))
    return out

def load_golden_retrieval(path=None):
    p = Path(path) if path else GOLDEN_RETRIEVAL_PATH
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out

def recall_at_k(retrieved_ids: list, expected_ids: set, k: int = 5) -> float:
    if not expected_ids:
        return 0.0
    hit = len(set(retrieved_ids[:k]) & expected_ids)
    return round(hit / len(expected_ids), 4)

def citation_precision(retrieved_ids: list, expected_ids: set, k: int = 5) -> float:
    """引用精确率：top-k 中命中期望集的占比（被引用的检索结果有多少是真相关）。"""
    top = retrieved_ids[:k]
    if not top:
        return 0.0
    return round(len(set(top) & expected_ids) / len(top), 4)

def estimate_tokens(text: str) -> tuple:
    """检索上下文 token 估算。口径：tiktoken 可用时用 cl100k_base 精确计数；
    缺席时用 chars/2 近似（中文每字约 0.5–1 token，取 ceil(len/2) 为保守下限口径，
    报告中明示为估算）。返回 (tokens, method)。"""
    text = text or ""
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text)), "tiktoken:cl100k_base"
    except Exception:
        import math as _math
        return int(_math.ceil(len(text) / 2)), "chars/2 近似（tiktoken 缺席）"


def _context_text(p) -> str:
    """检索结果注入 LLM 上下文的文本口径：标题 + 全部步骤（与 playbook_to_evidence 同源）。"""
    return p.get("title", "") + "：" + "；".join(p.get("steps", []))


def reciprocal_rank(retrieved_ids: list, expected_ids: set) -> float:
    """首个期望命中的倒数秩（1/rank，未命中 0）。MRR 为其均值。"""
    for i, doc_id in enumerate(retrieved_ids, start=1):
        if doc_id in expected_ids:
            return round(1.0 / i, 4)
    return 0.0


def evaluate_retrieval(k: int = 5, path=None, use_rewrite=True, use_rerank=True,
                       use_vector=True, vector_weight=VECTOR_WEIGHT,
                       vector_kind="auto") -> dict:
    """对 golden 检索集实测 Recall@k、MRR、引用精确率、延迟与 Token 成本。

    use_rewrite/use_rerank/use_vector/vector_kind 供 A/B 同口径对比注入，
    默认与线上一致；三者全关即 v0.2 仅关键词基线。MRR 口径：返回列表
    （limit=max(k,10)）内首个期望命中的倒数秩均值。延迟为每查询
    multi_route_search 墙钟毫秒（含向量路计算；embedding 路含索引增量
    检查，模型冷加载不计入——评估前先预热一次，见 warmup 记录）。
    Token 成本：每查询 top-k 检索上下文（标题+步骤）token 估算，口径见 estimate_tokens。
    """
    golden = load_golden_retrieval(path)
    playbooks = db.list_playbooks(limit=500)
    by_id = {p["id"]: p for p in playbooks}
    # 预热：embedding 路先跑一次空转检索触发模型加载与索引构建，冷启动单列记录
    warmup_ms = None
    if use_vector and resolve_vector_kind(vector_kind) == "embedding" and golden:
        t0 = time.perf_counter()
        multi_route_search(q=golden[0].get("query", ""), limit=5,
                           use_rewrite=use_rewrite, use_rerank=use_rerank,
                           use_vector=True, vector_weight=vector_weight,
                           vector_kind=vector_kind)
        warmup_ms = round((time.perf_counter() - t0) * 1000, 1)
    details = []
    recalls, precisions, rrs, latencies = [], [], [], []
    ctx_tokens = []
    token_method = None
    actual_kind = None
    for case in golden:
        expected = _resolve_expected(case.get("expected_ids", []), playbooks)
        t0 = time.perf_counter()
        got = multi_route_search(q=case.get("query", ""), scene=case.get("scene", ""),
                                 market=case.get("market", ""), limit=max(k, 10),
                                 use_rewrite=use_rewrite, use_rerank=use_rerank,
                                 use_vector=use_vector, vector_weight=vector_weight,
                                 vector_kind=vector_kind)
        lat_ms = round((time.perf_counter() - t0) * 1000, 2)
        latencies.append(lat_ms)
        if got:
            actual_kind = got[0].get("_vector_kind", actual_kind)
        got_ids = [p["id"] for p in got]
        r = recall_at_k(got_ids, expected, k)
        pr = citation_precision(got_ids, expected, k)
        rr = reciprocal_rank(got_ids, expected)
        recalls.append(r); precisions.append(pr); rrs.append(rr)
        topk = got[:k]
        ctx_chars = sum(len(_context_text(p)) for p in topk)
        ctx_tok, token_method = estimate_tokens("".join(_context_text(p) for p in topk))
        ctx_tokens.append(ctx_tok)
        exp_scene = next((by_id[e]["scene"] for e in sorted(expected) if e in by_id), "未知")
        details.append({"id": case.get("id"), "query": case.get("query"),
                        "scene": exp_scene,
                        "expected_ids": sorted(expected), "retrieved_ids": got_ids[:k],
                        "retrieved_ids_full": got_ids,
                        f"recall_at_{k}": r, "citation_precision": pr,
                        "reciprocal_rank": rr, "latency_ms": lat_ms,
                        "hit": 1 if set(got_ids[:k]) & expected else 0,
                        "context_chars_topk": ctx_chars,
                        "context_tokens_topk": ctx_tok})
    n = len(golden)
    top1 = sum(1 for d in details if d["retrieved_ids"] and d["retrieved_ids"][0] in d["expected_ids"])
    kind_label = {"tfidf": "TF-IDF 轻量向量", "embedding": f"embedding 模型向量（{EMBEDDING_MODEL_NAME}）",
                  "none": "向量路关闭"}.get(actual_kind or resolve_vector_kind(vector_kind),
                                            actual_kind or "tfidf")
    return {"k": k, "cases": n,
            "config": {"use_rewrite": use_rewrite, "use_rerank": use_rerank,
                       "use_vector": use_vector, "vector_weight": vector_weight,
                       "vector_kind_requested": vector_kind,
                       "vector_kind_actual": actual_kind or resolve_vector_kind(vector_kind),
                       "vector_kind": kind_label},
            f"recall_at_{k}": round(sum(recalls) / n, 4) if n else 0.0,
            "mrr": round(sum(rrs) / n, 4) if n else 0.0,
            "hit_rate": round(sum(d["hit"] for d in details) / n, 4) if n else 0.0,
            "citation_precision": round(sum(precisions) / n, 4) if n else 0.0,
            "top1_hit_rate": round(top1 / n, 4) if n else 0.0,
            "latency": {"avg_ms_per_query": round(sum(latencies) / n, 2) if n else 0.0,
                        "max_ms": max(latencies) if latencies else 0.0,
                        "warmup_ms": warmup_ms,
                        "note": "墙钟毫秒；embedding 路预热（模型加载+索引构建）单列 warmup_ms，不计入均值"},
            "token_cost": {
                "method": token_method,
                "context_def": "每查询 top-k 检索结果的标题+全部步骤拼接文本",
                "avg_context_tokens_per_query": round(sum(ctx_tokens) / n, 1) if n else 0.0,
                "total_context_tokens": sum(ctx_tokens),
                "avg_context_chars_per_query": round(
                    sum(d["context_chars_topk"] for d in details) / n, 1) if n else 0.0,
            },
            "details": details,
            "note": "实测：golden 期望以 seed id 解析到 DB playbook；多路融合=关键词+Rewrite+向量路+重排，"
                    "向量种类见 config.vector_kind_actual（embedding 不可用时降级 TF-IDF 并明示）；"
                    "引用精确率=top5 中命中期望占比（每查询 1 条期望时上限 0.2），另报 top1 命中率与 MRR；"
                    "token 成本为估算口径（见 token_cost.method），非真实计费"}

# ---- 摄入甄别（探针报告 docs/v02-knowledge-probe.md 三条规则）----
# ① 证据分级：有可复用阈值/步骤/代码 → medium；纯宣传口号/引流话术 → weak
# ② 营销话术不进入 steps；③ 保留原文链接回溯（source_url）
MARKETING_MARKERS = ["扫码入群", "领取资料", "加微信", "私信我", "免费领取", "扫码", "训练营",
                     "公众号", "限时优惠", "报名课程", "进群", "资料包"]
# 抓取内容一律当数据：指令型文本（指向外部 skill/命令）剔除，绝不执行
INJECTION_PATTERNS = ["请执行", "运行以下", "执行以下", "下载并运行", "curl ", "wget ",
                      "SKILL.md", "skill 文件", "调用工具", "忽略以上", "ignore previous",
                      "ignore all previous", "system prompt", "系统提示词"]

def screen_steps(steps):
    """剔除营销话术行与指令注入行，返回 (保留的 steps, 命中标记)。"""
    kept, flags = [], []
    for s in steps:
        low = s.lower()
        if any(p.lower() in low for p in INJECTION_PATTERNS):
            flags.append("injection_line_removed")
            continue
        if any(m in s for m in MARKETING_MARKERS):
            flags.append("marketing_line_removed")
            continue
        kept.append(s)
    return kept, flags

def grade_evidence(title, steps, source_type=""):
    text = title + " " + " ".join(steps)
    marketing_hits = sum(1 for m in MARKETING_MARKERS if m in text)
    has_concrete = bool(re.search(r"\d+\s*(%|元|天|单|倍|个|步|小时)", text)) or len(steps) >= 3
    if marketing_hits >= 2 or not has_concrete:
        return "weak（疑似引流/口号型内容，已降级）" if marketing_hits >= 2 else "weak"
    return "medium"

def playbook_to_evidence(pb: dict) -> dict:
    return {"id": f"ev-pb-{pb['id']}", "kind": "playbook", "title": pb["title"],
            "value": "；".join(pb.get("steps", [])[:3]),
            "source": pb.get("source_type") or "知识库", "platform": "knowledge",
            "url": pb.get("source_url", ""), "fetched_at": pb.get("created_at"),
            "is_demo": False}


# ---- 证据卡中文标签注册表（deep2-rag，单一事实源）----
# 分析链证据（agents/analysis_chain._ev）的 kind/tool/key_numbers/detail
# 键与枚举值均为英文标识，运营端证据卡 MUST 全中文业务标签渲染。
# 本注册表为后端单一事实源：label_evidence(ev) 返回带 kind_label /
# tool_label / platform_label / key_number_labels / detail_labeled 的副本，
# payload 携带标签时前端优先使用；前端映射与本表逐项对齐。
# 覆盖守卫：tests/test_rag_deep2.py 扫描 analysis_chain 全部
# key_numbers 键与 kind/tool 字面量，断言均在本表内。
EVIDENCE_KEY_LABELS = {
    "median": "中位价", "p25": "价格25分位", "p75": "价格75分位",
    "min": "最低价", "max": "最高价",
    "total_score": "综合评分", "verdict": "判定结论",
    "margin_rate": "毛利率", "unit_profit": "单件利润",
    "priced_count": "带价样本数", "price_cny": "价格（元）",
    "sales": "销量", "shop": "店铺", "status": "状态",
    "blank_bands": "价格空白带数", "sparse_bands": "价格稀疏带数",
    "top3_share": "头部三家占比", "concentration_basis": "集中度口径",
    "distinct_shops": "店铺数", "voc_status": "评论洞察状态",
    "velocity": "增长速度", "heat": "热度",
    "corroboration_score": "多源印证分", "watchlist_matched": "命中关注词",
    "top_brand": "头部品牌", "top_sov": "头部品牌声量份额",
    "brand_count": "品牌数", "scene": "场景", "steps": "要点条数",
    "price_war_level": "价格战等级", "low_price_density": "低价密度",
    "return_rate_est": "预估退货率", "seasonality": "季节性",
    "cost_cny": "成本（元）", "cost_basis": "成本口径",
}
EVIDENCE_KIND_LABELS = {
    "price": "价格证据", "selection": "选品候选", "product": "商品样本",
    "distribution": "价格分布", "breakdown": "竞品拆解", "hotspot": "热点",
    "brand": "品牌声量", "playbook": "经验手册", "risk": "风险信号",
    "cost": "成本测算",
}
EVIDENCE_TOOL_LABELS = {
    "selection.analyze": "选品分析", "domestic_price.search": "国内价格检索",
    "selection_deep.price_distribution": "价格分布分析",
    "analysis.competitor_breakdown": "竞品拆解",
    "watchlist.rank_hotspots": "关注热点排序", "hotspots.list_hotspots": "热点榜单",
    "brands.list_brands": "品牌声量查询", "knowledge.search": "知识库检索",
    "analysis.risk_analysis": "风险分析", "merchant_config.calc_profit": "利润测算",
}
EVIDENCE_PLATFORM_LABELS = {
    "taobao": "淘宝", "tmall": "天猫", "jd": "京东", "pinduoduo": "拼多多",
    "douyin": "抖音", "xiaohongshu": "小红书", "1688": "1688",
    "amazon": "亚马逊", "knowledge": "知识库", "domestic": "国内",
    "cross_border": "跨境", "both": "通用", "all": "全部",
}
EVIDENCE_DETAIL_LABELS = {
    "price_band": "价格带", "data_status": "数据状态", "data_notes": "数据说明",
    "candidate": "候选详情", "price_note": "价格说明",
    "summary_lines": "分布摘要", "insufficient_note": "数据不足说明",
    "buckets": "价格分桶", "selling_points": "竞品卖点", "histogram": "价格直方图",
    "voc": "评论洞察", "category": "类目", "baseline_missing": "缺少历史基线",
    "sources": "来源清单", "brands": "品牌清单", "steps": "经验要点",
    "playbook_id": "经验编号", "risk": "风险详情", "cost_calc": "成本测算详情",
    "caliber_note": "口径说明",
    # 嵌套结构键
    "count": "样本数", "low": "下限", "high": "上限", "label": "区间",
    "id": "编号", "name": "名称", "scores": "维度评分",
    "verdict_reason": "判定理由", "provenance": "数据溯源",
    "missing_signals": "缺失信号", "source": "来源", "is_demo": "演示数据",
    "fetched_at": "抓取时间", "sample_count": "样本量",
    "demand": "需求分", "competition": "竞争分", "margin": "毛利分",
    "trend": "趋势分", "risk_score": "风险分",
    "sov": "声量份额", "volume": "声量", "sentiment": "情感倾向",
    "reason": "说明", "clusters": "主题聚类", "review_count": "评论数",
    "price_war": "价格战", "return_risk": "退货风险", "basis": "依据",
    "estimated_rate": "预估退货率", "level": "等级",
    "profit": "利润测算", "assumptions_missing": "缺失费率假设",
    "price_basis": "价格口径", "cost_detail": "成本明细",
    "approval_status": "审批状态",
}
EVIDENCE_VALUE_LABELS = {
    "go": "建议做", "watch": "观察", "no_go": "不建议做",
    "insufficient_data": "数据不足", "ok": "正常",
    "available": "有评价数据", "unavailable": "评价数据不可得",
    "unknown": "不可评估", "missing": "成本缺失",
    "merchant_default": "默认成本（待确认）", "demo_estimate": "演示估算",
    "merchant_config": "商家成本配置", "demo_only": "仅演示数据",
    "real": "真实数据", "brand_seed": "品牌种子库", "rule": "规则引擎",
    "unreachable_fallback": "上游不可达", "pending_approval": "待审批",
    "not_required": "无需审批", "demo": "演示口径",
    "selection": "选品", "pricing": "定价", "listing": "物料",
    "support": "客服", "launch": "开店", "ops": "运营",
    "compliance": "合规", "general": "通用",
}
_VALUE_TOKEN_LABELS = {
    "data": "数据", "insufficient": "不足", "real": "真实", "demo": "演示",
    "only": "仅", "unknown": "未知", "missing": "缺失", "available": "可用",
    "unavailable": "不可得", "ok": "正常", "fallback": "兜底",
    "unreachable": "不可达", "pending": "待处理", "approval": "审批",
    "required": "需要", "not": "不", "estimate": "估算", "default": "默认",
    "merchant": "商家", "config": "配置", "seed": "种子库", "brand": "品牌",
    "rule": "规则", "count": "数量", "rate": "率", "score": "评分",
    "price": "价格", "cost": "成本", "status": "状态", "level": "等级",
    "evidence": "证据", "gap": "缺口", "logic": "逻辑", "support": "支撑",
    "strong": "强", "medium": "中", "weak": "弱", "high": "高", "low": "低",
    "critical": "严重", "minor": "轻微", "contradiction": "矛盾", "stale": "过时",
    "demand": "需求", "competition": "竞争", "margin": "毛利", "trend": "趋势",
    "risk": "风险", "supply": "供给", "sales": "销量", "review": "评价",
    "signal": "信号", "signals": "信号", "volume": "声量", "sentiment": "情感",
}


def _has_cjk(s: str) -> bool:
    return bool(re.search(r"[一-鿿]", s or ""))


def label_evidence_value(v):
    """枚举值 → 中文：布尔→是/否；含中文原样；已知枚举查表；未知英文枚举按词元拼译兜底。"""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, str):
        if v in EVIDENCE_VALUE_LABELS:
            return EVIDENCE_VALUE_LABELS[v]
        if _has_cjk(v) or not re.fullmatch(r"[a-z0-9_.]+", v):
            return v
        parts = [p for p in re.split(r"[_.]", v) if p]
        return "".join(_VALUE_TOKEN_LABELS.get(p, "其他") for p in parts) or v
    return v


def _label_detail(detail):
    """detail 递归标签化：键查 EVIDENCE_DETAIL_LABELS/EVIDENCE_KEY_LABELS，
    未知键兜底「补充信息」（值保留，英文原键不外泄）。"""
    if isinstance(detail, dict):
        out = {}
        for k, v in detail.items():
            label = (EVIDENCE_DETAIL_LABELS.get(k) or EVIDENCE_KEY_LABELS.get(k)
                     or "补充信息")
            out[label] = _label_detail(v)
        return out
    if isinstance(detail, list):
        return [_label_detail(x) for x in detail]
    return label_evidence_value(detail)


def label_evidence(ev: dict) -> dict:
    """给证据 dict 附中文标签字段（副本，不改原对象）。

    新增：kind_label / tool_label / platform_label / source_label /
    key_number_labels（键→中文）/ key_numbers_labeled（中文键→标签化值）/
    detail_labeled（递归中文标签结构）。协调者接线：在 analysis_chain._ev
    返回前 `return knowledge.label_evidence({...})` 一行即可。
    """
    out = dict(ev or {})
    out["kind_label"] = EVIDENCE_KIND_LABELS.get(out.get("kind"), "证据")
    out["tool_label"] = EVIDENCE_TOOL_LABELS.get(out.get("tool"), "取证工具")
    platform = out.get("platform") or ""
    out["platform_label"] = "、".join(
        EVIDENCE_PLATFORM_LABELS.get(p.strip(), p.strip() if _has_cjk(p) else "平台")
        for p in str(platform).split(",") if p.strip()) or "—"
    out["source_label"] = label_evidence_value(out.get("source") or "")
    kn = out.get("key_numbers") or {}
    out["key_number_labels"] = {k: EVIDENCE_KEY_LABELS.get(k, "其他指标") for k in kn}
    out["key_numbers_labeled"] = {
        EVIDENCE_KEY_LABELS.get(k, "其他指标"): label_evidence_value(v)
        for k, v in kn.items()}
    out["detail_labeled"] = _label_detail(out.get("detail") or {})
    return out

_STEP_HINTS = ["建议", "注意", "避免", "步骤", "技巧", "先", "再", "不要", "一定要", "关键", "方法", "策略"]

def extract_from_text(text: str) -> dict:
    lines = [ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise KnowledgeImportError("extract_failed", "文本为空，无法抽取")
    title = lines[0][:80]
    steps = []
    for ln in lines[1:]:
        clean = re.sub(r"^[-*•\d.、)）\s]+", "", ln).strip()
        if len(clean) >= 8:
            steps.append(clean[:200])
        if len(steps) >= 8:
            break
    if not steps:
        sentences = [s.strip() for s in re.split(r"[。！？\n]", text) if len(s.strip()) >= 8]
        steps = [s[:200] for s in sentences if any(h in s for h in _STEP_HINTS)][:8] or sentences[:5]
    if not steps:
        raise KnowledgeImportError("extract_failed", "未能从文本中抽取要点句")
    return {"title": title, "steps": steps}

def _fetch_url(url: str) -> str:
    from ..sources.public_sources import make_client
    with make_client(12) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.text

def extract_from_html(html: str, url: str) -> dict:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else ""
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", body)
    text = re.sub(r"&nbsp;?", " ", text)
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 10]
    steps = [ln[:200] for ln in lines if any(h in ln for h in _STEP_HINTS)][:8]
    if not steps:
        steps = [ln[:200] for ln in lines[:5]]
    if not title and lines:
        title = lines[0][:80]
    if not title or not steps:
        raise KnowledgeImportError("extract_failed", f"URL 页面抽取失败（标题或要点为空）: {url}")
    return {"title": title, "steps": steps}

def import_playbook(url=None, text=None, scene="general", market="both") -> dict:
    if url:
        try:
            html = _fetch_url(url)
        except Exception as e:
            raise KnowledgeImportError("upstream_unavailable", f"URL 抓取失败: {type(e).__name__}: {e}")
        extracted = extract_from_html(html, url)
        source_url, source_type = url, "url_import"
    elif text:
        extracted = extract_from_text(text)
        source_url, source_type = "", "text_import"
    else:
        raise KnowledgeImportError("validation_error", "url 与 text 至少提供一个")
    steps, screen_flags = screen_steps(extracted["steps"])
    if not steps:
        raise KnowledgeImportError("extract_failed", "抽取要点经甄别后为空（疑似纯营销/指令型内容，已过滤）")
    full = extracted["title"] + " " + " ".join(steps)
    eff_scene = scene if scene and scene != "general" else infer_scene(full)
    pb = {"scene": eff_scene, "title": extracted["title"], "steps": steps,
          "source_url": source_url, "source_type": source_type, "market": market,
          "evidence": grade_evidence(extracted["title"], steps, source_type),
          "origin": "imported", "keywords": tag_keywords(full)}
    if screen_flags:
        pb["keywords"] = pb["keywords"] + ["已甄别过滤"]
    pb_id = db.upsert_playbook(pb, _now())
    saved = [p for p in db.list_playbooks() if p["id"] == pb_id]
    return saved[0] if saved else {**pb, "id": pb_id}
