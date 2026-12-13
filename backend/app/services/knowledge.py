"""知识库：playbook 种子加载、检索、手动导入抽取。Agent 的经验记忆。"""
import json, re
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
    for pb in items:
        if not isinstance(pb, dict) or not pb.get("title") or not pb.get("source_url") or not pb.get("steps"):
            skipped += 1
            continue
        pb.setdefault("keywords", tag_keywords(pb["title"] + " " + " ".join(pb["steps"])))
        db.upsert_playbook(pb, _now())
        loaded += 1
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

def _keyword_score(p, terms, base_terms):
    """BM25-ish：标题×3 / 关键词×2 / 步骤×1 词频，文档长度归一；原词权重高于扩展词。"""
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

# ---- 向量路：纯 Python TF-IDF 轻量向量（非 embedding 模型向量）----
# 口径：对 playbook title+steps 建词表，中文字符 bigram 分词，TF-IDF 加权，
# 余弦相似度。无外部依赖、离线确定性。升级路径：把 _vector_scores 的
# 向量来源替换为 embedding 模型（如 bge/m3e）编码即可，融合接口不变
# （doc_id -> 相似度分），届时以同一 golden 集 A/B 验证收益再切换。
VECTOR_WEIGHT = 2.0  # 向量路融合权重（可配：multi_route_search(vector_weight=...)）
VECTOR_MIN_COS = 0.03  # 向量路单独召回的余弦下限（低于此视为无关）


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


def _vector_scores(items, q: str) -> dict:
    """向量路：{playbook_id: 余弦相似度}。TF-IDF 轻量向量，见上方口径说明。"""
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


def multi_route_search(q="", scene="", market="", limit=20,
                       use_rewrite=True, use_rerank=True,
                       use_vector=True, vector_weight=VECTOR_WEIGHT):
    """多路检索：关键词路 + Rewrite 路 + TF-IDF 向量路融合，场景/市场硬过滤，重排序输出。

    返回条目附 _score/_routes/_rewrite/_vector_cos 供评估与可观测使用。
    融合：_score = (重排序分 或 纯关键词分) + vector_weight × 余弦相似度；
    向量路可单独召回关键词未命中的条目（余弦 ≥ VECTOR_MIN_COS）。
    use_rewrite/use_rerank/use_vector 供 A/B 同口径对比注入（默认全开）：
    三者全关 = v0.2 仅关键词基线。向量为 TF-IDF 轻量向量，非 embedding 模型向量。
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
    vec_scores = _vector_scores(items, q) if use_vector else {}
    scored = []
    for p in items:
        kw, routes = _keyword_score(p, terms, rw["base_terms"])
        cos = vec_scores.get(p["id"], 0.0)
        if kw <= 0 and cos < VECTOR_MIN_COS:
            continue
        score = _rerank_score(p, kw, scene, market, scene_hint) if use_rerank else round(kw, 4)
        if use_vector and cos > 0:
            score = round(score + vector_weight * cos, 4)
            if "vector" not in routes:
                routes = routes + ["vector"]
        scored.append({**p, "_score": score, "_routes": routes, "_rewrite": rw,
                       "_vector_cos": cos})
    scored.sort(key=lambda x: -x["_score"])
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


def evaluate_retrieval(k: int = 5, path=None, use_rewrite=True, use_rerank=True,
                       use_vector=True, vector_weight=VECTOR_WEIGHT) -> dict:
    """对 golden 检索集实测 Recall@k、引用精确率与 Token 成本（离线确定性）。

    use_rewrite/use_rerank/use_vector 供 A/B 与改进前后对比注入，默认与线上
    一致（全开）；三者全关即 v0.2 仅关键词基线。
    Token 成本：每查询 top-k 检索上下文（标题+步骤）token 估算，口径见 estimate_tokens。
    """
    golden = load_golden_retrieval(path)
    playbooks = db.list_playbooks(limit=500)
    by_id = {p["id"]: p for p in playbooks}
    details = []
    recalls, precisions = [], []
    ctx_tokens = []
    token_method = None
    for case in golden:
        expected = _resolve_expected(case.get("expected_ids", []), playbooks)
        got = multi_route_search(q=case.get("query", ""), scene=case.get("scene", ""),
                                 market=case.get("market", ""), limit=max(k, 10),
                                 use_rewrite=use_rewrite, use_rerank=use_rerank,
                                 use_vector=use_vector, vector_weight=vector_weight)
        got_ids = [p["id"] for p in got]
        r = recall_at_k(got_ids, expected, k)
        pr = citation_precision(got_ids, expected, k)
        recalls.append(r); precisions.append(pr)
        topk = got[:k]
        ctx_chars = sum(len(_context_text(p)) for p in topk)
        ctx_tok, token_method = estimate_tokens("".join(_context_text(p) for p in topk))
        ctx_tokens.append(ctx_tok)
        exp_scene = next((by_id[e]["scene"] for e in sorted(expected) if e in by_id), "未知")
        details.append({"id": case.get("id"), "query": case.get("query"),
                        "scene": exp_scene,
                        "expected_ids": sorted(expected), "retrieved_ids": got_ids[:k],
                        f"recall_at_{k}": r, "citation_precision": pr,
                        "hit": 1 if set(got_ids[:k]) & expected else 0,
                        "context_chars_topk": ctx_chars,
                        "context_tokens_topk": ctx_tok})
    n = len(golden)
    top1 = sum(1 for d in details if d["retrieved_ids"] and d["retrieved_ids"][0] in d["expected_ids"])
    return {"k": k, "cases": n,
            "config": {"use_rewrite": use_rewrite, "use_rerank": use_rerank,
                       "use_vector": use_vector, "vector_weight": vector_weight,
                       "vector_kind": "TF-IDF 轻量向量（非 embedding 模型向量）"},
            f"recall_at_{k}": round(sum(recalls) / n, 4) if n else 0.0,
            "hit_rate": round(sum(d["hit"] for d in details) / n, 4) if n else 0.0,
            "citation_precision": round(sum(precisions) / n, 4) if n else 0.0,
            "top1_hit_rate": round(top1 / n, 4) if n else 0.0,
            "token_cost": {
                "method": token_method,
                "context_def": "每查询 top-k 检索结果的标题+全部步骤拼接文本",
                "avg_context_tokens_per_query": round(sum(ctx_tokens) / n, 1) if n else 0.0,
                "total_context_tokens": sum(ctx_tokens),
                "avg_context_chars_per_query": round(
                    sum(d["context_chars_topk"] for d in details) / n, 1) if n else 0.0,
            },
            "details": details,
            "note": "离线实测：golden 期望以 seed id 解析到 DB playbook；多路融合=关键词+Rewrite+TF-IDF 向量路+重排"
                    "（TF-IDF 为轻量向量非 embedding 模型向量，升级路径见 _vector_scores 注释）；"
                    "引用精确率=top5 中命中期望占比（每查询 1 条期望时上限 0.2），另报 top1 命中率；"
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
