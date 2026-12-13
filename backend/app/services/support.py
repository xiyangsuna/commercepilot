
import re, uuid
from datetime import datetime, timezone
from ..seed import POLICIES
from .. import db

RULES = [
    ("complaint", ["投诉","太差","骗子","complaint","差劲","垃圾"], "POL-COMP-01", ["triage","complaint_specialist"]),
    ("return", ["退货","退款","return","refund"], "POL-RETURN-01", ["triage","return_specialist"]),
    ("address_change", ["改地址","地址写错","地址","address"], "POL-ADDR-01", ["triage","address_specialist"]),
    ("order_status", ["包裹","物流","到哪","tracking","签收","package","快递"], "POL-SHIP-01", ["triage","order_specialist"]),
    ("pre_sale", ["多少钱","有货吗","咨询","price","stock","规格","优惠"], "POL-PRESALE-01", ["triage","pre_sale_specialist"]),
]

DRAFTS = {
    "order_status": "您好，已为您查询物流进度（政策 POL-SHIP-01：下单后 48 小时内发货，物流轨迹实时更新）。您的包裹正在运输中，可凭订单号在物流页实时查看，预计 48 小时内更新轨迹。",
    "return": "您好，符合退货条件（政策 POL-RETURN-01：签收后 7 天内可申请无理由退货，退款原路返回）。请在订单页提交退货申请，寄回后我们将及时处理退款。",
    "address_change": "您好，已收到改地址请求（政策 POL-ADDR-01：订单未发货时可修改收货地址）。若尚未发货我们将立即更新；已发货则协助联系快递转寄。",
    "complaint": "非常抱歉给您带来不好的体验（政策 POL-COMP-01：投诉 24 小时内专人回访处理）。我们已升级处理，专员将在 24 小时内与您联系核实并解决。",
    "pre_sale": "您好，感谢咨询（政策 POL-PRESALE-01：规格、库存与活动以详情页为准）。当前商品有货，价格与活动详见详情页，还有其他问题随时告诉我。",
}

def classify(text: str):
    low=text.lower()
    for cat, kws, pol, path in RULES:
        hits=[k for k in kws if k.lower() in low]
        if hits:
            return cat, hits, [pol], path
    return "pre_sale", [], ["POL-PRESALE-01"], ["triage","pre_sale_specialist"]

def make_ticket(text: str, order_hint=None, draft_override=None):
    cat, hits, pols, path = classify(text)
    priority = "high" if cat=="complaint" else "normal"
    draft = draft_override if draft_override is not None else DRAFTS[cat]
    now = datetime.now(timezone.utc).isoformat()
    t={"id":f"TKT-{uuid.uuid4().hex[:8]}","text":text,"category":cat,"priority":priority,
       "status":"pending_approval","policy_ids":pols,"draft":draft,"created_at":now,
       "first_response_minutes":5,"approved_by":None,"approved_at":None,"is_demo":False,
       "matched_rules":hits,"handoff_path":path}
    db.save_ticket(t)
    return t

def seed_tickets():
    if db.ticket_count()>0: return
    from ..seed import SEED_TICKETS
    for i,(text,cat) in enumerate(SEED_TICKETS):
        now=datetime.now(timezone.utc).isoformat()
        t={"id":f"TKT-seed-{i+1}","text":text,"category":cat,"priority":"high" if cat=="complaint" else "normal",
           "status":"pending_approval","policy_ids":[ {"order_status":"POL-SHIP-01","return":"POL-RETURN-01","address_change":"POL-ADDR-01","complaint":"POL-COMP-01","pre_sale":"POL-PRESALE-01"}[cat] ],
           "draft":DRAFTS[cat],"created_at":now,"first_response_minutes": 3+i,"approved_by":None,"approved_at":None,"is_demo":True,
           "matched_rules":[],"handoff_path":["triage", {"order_status":"order_specialist","return":"return_specialist","address_change":"address_specialist","complaint":"complaint_specialist","pre_sale":"pre_sale_specialist"}[cat]]}
        db.save_ticket(t)

def sla(tickets):
    vals=[t["first_response_minutes"] for t in tickets if t.get("first_response_minutes") is not None]
    avg=round(sum(vals)/len(vals),1) if vals else 0
    timeout=sum(1 for v in vals if v>60)
    return {"avg_first_response_minutes":avg,"timeout_count":timeout,"total":len(tickets)}
