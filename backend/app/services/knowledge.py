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

def search(q="", scene="", market="", limit=20):
    items = db.search_playbooks(q=q, scene="", market="", limit=500)
    if scene:
        allowed = SCENE_ALIASES.get(scene, {scene})
        items = [p for p in items if p["scene"] in allowed]
    if market and market not in ("all", "both"):
        allowed_m = MARKET_ALIASES.get(market, {market, "both", "通用"})
        items = [p for p in items if p["market"] in allowed_m]
    return items[:limit]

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
