
import time
from .runtime import ExpertOutput
from .tools_registry import search_hotspots, get_brand, analyze_selection, triage_ticket
from .guardrails import apply_guardrail, check_selection_conclusion
from ..services.brands import list_brands
from ..services.support import DRAFTS, make_ticket
from ..services.hotspots import top_hotspots
from ..sources.registry import list_sources

def _ev(items):
    out=[]
    for h in items[:5]:
        for e in h.get("evidence",[])[:1]:
            out.append({"source":e["source"],"title":e["title"],"url":e["url"],"is_demo":e.get("is_demo",True)})
    return out

def scout(task):
    srcs=list_sources()["items"]
    hs=search_hotspots(task.get("market","all"),5)
    return ExpertOutput(agent="Scout", conclusion=f"已盘点 {len(srcs)} 个数据源，证据池含 {len(hs)} 条热点候选。", evidence=_ev(hs), data={"source_count":len(srcs),"hotspot_ids":[h["id"] for h in hs]})

def trend(task):
    hs=search_hotspots(task.get("market","all"),5)
    top=hs[0] if hs else {}
    return ExpertOutput(agent="Trend", conclusion=f"热点首位「{top.get('topic','')}」速度 {top.get('velocity','')}，佐证分 {top.get('corroboration_score','')}。", evidence=_ev(hs), data={"hotspots":hs})

def brand(task):
    items=list_brands(task.get("market","all"))["items"][:5]
    top=items[0] if items else {}
    ev=[{"source":"演示品牌库","title":f"{b['name']} SOV {b['sov']:.1%}","url":"https://example.com/demo/brands","is_demo":True} for b in items[:3]]
    return ExpertOutput(agent="Brand", conclusion=f"SOV 首位 {top.get('name','')} 占 {top.get('sov',0):.1%}，共分析 {len(items)} 个品牌。", evidence=ev, data={"brands":items})

def selector(task):
    goal=task.get("goal","")
    keyword=task.get("keyword") or goal
    res=analyze_selection(keyword, "both" if task.get("market") in (None,"all") else task["market"])
    cands=res["candidates"]
    go=[c for c in cands if c["verdict"]=="go"]
    tripped=False
    for c in go:
        chk=check_selection_conclusion(c, evidence_count=1)
        if chk["tripped"]: tripped=True
    top=cands[0] if cands else {}
    ev=[{"source":"演示品类库","title":f"{c['name']} 总分 {c['total_score']}","url":"https://example.com/demo/selection","is_demo":True} for c in cands[:3]]
    return ExpertOutput(agent="Selector", conclusion=f"共 {len(cands)} 个候选，go {len(go)} 个；首选 {top.get('name','')} 总分 {top.get('total_score','')}。", evidence=ev, data={"selection":cands}, guardrail_tripped=tripped)

def support(task):
    text=task.get("support_text") or "我的包裹到哪了？想查一下物流"
    tri=triage_ticket(text)
    rule_draft=DRAFTS[tri["category"]]
    candidate_draft=task.get("draft_override") or rule_draft
    final, tripped, reasons = apply_guardrail(candidate_draft, rule_draft)
    ticket=make_ticket(text, draft_override=final)
    ev=[{"source":"政策库","title":pid,"url":"https://example.com/demo/policies","is_demo":True} for pid in tri["policy_ids"]]
    return ExpertOutput(agent="Support", conclusion=f"工单已分流为 {tri['category']}，草稿引用 {','.join(tri['policy_ids'])}，待人工审批。" + ("（护栏拦截，已降级规则草稿）" if tripped else ""),
        evidence=ev, data={"ticket":ticket,"triage":tri}, guardrail_tripped=tripped, handoff_path=tri["handoff_path"])

def reporter(task):
    parts=task.get("conclusions_summary","")
    return ExpertOutput(agent="Reporter", conclusion=f"报告已汇总：{parts}" if parts else "报告已汇总各专家结论与证据。", evidence=task.get("evidence",[])[:3], data={})

RULE_HANDLERS = {"Scout":scout,"Trend":trend,"Brand":brand,"Selector":selector,"Support":support,"Reporter":reporter}
