"""交付沉淀回流（v0.3 第二批集成，Boss JD FDE「交付沉淀反哺」能力项）。

Pipeline 完成后，把 Listing/Launch 产物摘要沉淀回系统记忆：
(a) case 记录：复用 cases 表（schema 无 kind 列，以 id 前缀 case-pipe- 与
    analysis_id=pipeline_id 编码 kind=pipeline），后续分析可经
    cases.find_similar_cases 检索到先例；
(b) playbook 候选条目：playbooks 表无 status 列，故入库带
    origin=imported、evidence=weak、source_type=pipeline:{id}，
    title 标注「交付沉淀·待复核」（逻辑状态 pending_review，人工复核后
    再升级证据等级）；可经 knowledge.search 检索到。

幂等：case id 与 playbook (title, source_url) 均由 pipeline_id 确定性
生成，重复沉淀不产生重复记录。调用点由协调者接线（pipeline 完成路径），
本模块不改 main.py / pipeline_graph.py。
"""
from datetime import datetime, timezone

from . import db
from .cases import extract_keywords
from .services import knowledge

PENDING_MARK = "交付沉淀·待复核"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _listing_summary(listing: dict) -> list:
    steps = []
    if listing.get("title_cn"):
        steps.append(f"定稿标题：{listing['title_cn']}")
    for sp in (listing.get("selling_points") or [])[:3]:
        text = (sp.get("text") or "").strip()
        if text:
            steps.append(f"卖点：{text[:80]}")
    for ps in (listing.get("pricing_script") or [])[:2]:
        steps.append(f"定价话术：{ps[:80]}")
    return steps[:5]


def _launch_summary(launch: dict) -> list:
    steps = []
    rec = ((launch.get("platform_recommendation") or {}).get("recommended") or {})
    if rec.get("platform"):
        reasons = "；".join(rec.get("reasons", [])[:2])
        steps.append(f"推荐平台：{rec['platform']}" + (f"（{reasons}）" if reasons else ""))
    for sku in (launch.get("sku_plan") or [])[:3]:
        steps.append(f"SKU {sku.get('sku')}：¥{sku.get('price_cny')}（{sku.get('role')}）")
    for item in (launch.get("checklist") or [])[:2]:
        steps.append(f"上架检查：{item.get('item')}（{item.get('owner')}）")
    for wk in (launch.get("calendar_30d") or [])[:1]:
        steps.append(f"运营节奏：第 {wk.get('week')} 周 {wk.get('theme')}")
    return steps[:5]


def sediment_pipeline(pipeline_id: str) -> dict:
    """把完成态 pipeline 的 Listing/Launch 产物沉淀为 case + playbook 候选。

    返回沉淀结果；pipeline 不存在或未完成时返回 ok=False 与原因（不写库）。
    """
    payload = db.get_pipeline(pipeline_id)
    if not payload:
        return {"ok": False, "pipeline_id": pipeline_id, "error": "not_found",
                "detail": "pipeline 记录不存在"}
    if payload.get("status") != "completed":
        return {"ok": False, "pipeline_id": pipeline_id, "error": "not_completed",
                "detail": f"pipeline 状态为 {payload.get('status')}，仅完成态可沉淀"}
    category = payload.get("category", "")
    market = payload.get("market", "both")
    arts = payload.get("artifacts", {})
    listing = (arts.get("listing") or {}).get("payload", {}) or {}
    launch = (arts.get("launch") or {}).get("payload", {}) or {}
    sel = (arts.get("selection") or {}).get("payload", {}) or {}
    candidate = sel.get("candidate") or {}

    listing_steps = _listing_summary(listing)
    launch_steps = _launch_summary(launch)
    conclusion_parts = []
    if candidate.get("name"):
        conclusion_parts.append(
            f"候选 {candidate['name']}（总分 {candidate.get('total_score')}，"
            f"判定 {candidate.get('verdict')}）")
    rec = ((launch.get("platform_recommendation") or {}).get("recommended") or {})
    if rec.get("platform"):
        conclusion_parts.append(f"推荐平台 {rec['platform']}")
    if listing.get("title_cn"):
        conclusion_parts.append(f"Listing 定稿「{listing['title_cn']}」")
    conclusion = "；".join(conclusion_parts) or f"{category} 开店交付完成（产物摘要为空）"

    # 长期记忆写入门控（P2 §10.3）：沉淀写入前过 should_write_memory，
    # 拒绝项记录原因不静默丢弃。完成态 pipeline 的交付属成功回执
    # （receipt）；产物无任何证据支撑（无候选判定且无证据引用）时
    # 结论降为未证实推测，门控拒绝写入 case。
    from .agent_memory_rules import record_memory_write, should_write_memory
    evidence_ids = []
    for sp in (listing.get("selling_points") or []):
        evidence_ids.extend(sp.get("evidence_ids") or [])
    has_evidence = bool(evidence_ids) or candidate.get("verdict") is not None
    memory_gate, memory_rejections = [], []

    def _gate(target, entry):
        allowed, reason = should_write_memory(entry)
        memory_gate.append({"target": target, "allowed": allowed,
                            "reason": reason, "kind": entry.get("kind")})
        if not allowed:
            memory_rejections.append({"target": target, "reason": reason,
                                      "kind": entry.get("kind")})
        return allowed, reason

    case_entry = {
        "kind": "receipt" if has_evidence else "speculation",
        "content": conclusion, "source": f"pipeline:{pipeline_id}",
        "execution_status": "succeeded",
        "receipt_id": f"pipeline:{pipeline_id}",
        "evidence_ids": evidence_ids, "scope": category or "pipeline",
        "target": "case",
    }
    # (a) case 记录（kind=pipeline 以 id 前缀 + analysis_id 编码）
    case_id = None
    if _gate("case", case_entry)[0]:
        case_id = f"case-pipe-{pipeline_id}"
        db.save_case(case_id, pipeline_id, f"[pipeline] {category} 开店交付", category,
                     extract_keywords(f"{category} 开店 Listing 运营", category),
                     conclusion, candidate.get("verdict"), None,
                     payload.get("updated_at") or _now())
        record_memory_write(case_entry, "delivery_sediment", "case", case_id)

    # (b) playbook 候选（pending_review：weak + 标题标注，待人工复核升级）
    playbook_ids, playbook_titles = [], []
    candidates = []
    if launch_steps:
        candidates.append({
            "scene": "开店", "title": f"{PENDING_MARK}：{category} 开店交付（{pipeline_id}）",
            "steps": launch_steps})
    if listing_steps:
        candidates.append({
            "scene": "运营", "title": f"{PENDING_MARK}：{category} Listing 交付（{pipeline_id}）",
            "steps": listing_steps})
    for cand in candidates:
        pb_entry = {
            "kind": "receipt", "content": "；".join(cand["steps"]),
            "source": f"pipeline:{pipeline_id}",
            "execution_status": "succeeded",
            "receipt_id": f"pipeline:{pipeline_id}",
            "evidence_ids": evidence_ids, "scope": cand["scene"],
            "target": "playbook", "title": cand["title"],
        }
        if not _gate(f"playbook:{cand['scene']}", pb_entry)[0]:
            continue
        pb = {**cand,
              "source_url": f"pipeline://{pipeline_id}",
              "source_type": f"pipeline:{pipeline_id}",
              "market": market, "evidence": "weak", "origin": "imported",
              "keywords": knowledge.tag_keywords(
                  cand["title"] + " " + " ".join(cand["steps"]))}
        # 幂等：同 (title, source_url) 已沉淀则复用既有 id（upsert 的 REPLACE 会换新 id）
        existing = [p for p in db.list_playbooks(limit=500)
                    if p["title"] == pb["title"] and p["source_url"] == pb["source_url"]]
        pb_id = existing[0]["id"] if existing else db.upsert_playbook(pb, _now())
        playbook_ids.append(pb_id)
        playbook_titles.append(cand["title"])
        record_memory_write(pb_entry, "delivery_sediment", "playbook", pb_id)

    # 沉淀后自检：可被知识库检索到
    found = knowledge.search(q=category, limit=20) if category else []
    found_titles = {p["title"] for p in found}
    searchable = all(t in found_titles for t in playbook_titles) if playbook_titles else False

    return {"ok": True, "pipeline_id": pipeline_id, "kind": "pipeline",
            "case_id": case_id, "conclusion": conclusion,
            "playbook_ids": playbook_ids, "playbook_titles": playbook_titles,
            "playbook_status": "pending_review（evidence=weak，标题已标注待复核）",
            "searchable": searchable,
            "memory_gate": memory_gate,
            "memory_rejections": memory_rejections}
