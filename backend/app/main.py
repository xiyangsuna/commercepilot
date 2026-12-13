
import os
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
from datetime import datetime, timezone
from fastapi import FastAPI, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from .config import engine_mode, executor_name, VERSION
from . import db
from .models import ProfitRequest, SelectionRequest, TriageRequest, ApproveRequest, ImportRequest, TeamRunRequest, ResumeRequest
from .services.hotspots import list_hotspots, top_hotspots
from .services.brands import list_brands, brand_detail
from .services.selection import calc_profit, analyze
from .services.support import make_ticket, seed_tickets, sla, classify, DRAFTS
from .services.reports import daily_report
from .seed import TREND_SERIES
from .sources.registry import list_sources
from .sources.importer import import_records
from .sources.public_sources import refresh_all
from .agents.guardrails import apply_guardrail

app = FastAPI(title="CommercePilot", version=VERSION)
# 本地全栈联调与静态演示跨源访问（演示项目放宽来源，生产应收紧为自有域名）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

def err(code, message, status):
    return JSONResponse(status_code=status, content={"error":{"code":code,"message":message}})

@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return err("validation_error", str(exc.errors()[:2]), 422)

@app.on_event("startup")
def startup():
    db.init_db(); seed_tickets()

# 确保 TestClient 无 startup 事件时也初始化
db.init_db()

@app.get("/api/health")
def health():
    return {"status":"ok","engine_mode":engine_mode(),"executor":executor_name(),"version":VERSION,"demo_data":True}

@app.get("/api/dashboard/summary")
def dashboard(market: str = "all"):
    seed_tickets()
    hs=list_hotspots(market,1,100)["items"]
    brands=list_brands(market)
    sel=analyze("宠物用品","both",10000)["candidates"]
    tickets=db.list_tickets()
    avg_v=round(sum(h["velocity"] for h in hs)/len(hs),2) if hs else 0
    return {"kpis":{"hotspot_count":len(hs),"brand_count":brands["total"],"avg_velocity":avg_v,
            "pending_tickets":sum(1 for t in tickets if t["status"]=="pending_approval"),
            "go_candidates":sum(1 for c in sel if c["verdict"]=="go")},
            "trend_series":TREND_SERIES,"top_hotspots":top_hotspots(market,5),
            "engine_mode":engine_mode(),"is_demo":True}

@app.get("/api/hotspots")
def hotspots(market: str = "all", page: int = 1, page_size: int = 20):
    return list_hotspots(market, page, page_size)

@app.get("/api/brands")
def brands(market: str = "all"):
    return list_brands(market)

@app.get("/api/brands/{name}")
def brand_one(name: str):
    d=brand_detail(name)
    if not d: return err("not_found", f"品牌 {name} 不存在", 404)
    return d

@app.post("/api/selection/profit")
def profit(req: ProfitRequest):
    if req.price_cny<=0: return err("validation_error","price_cny 必须 > 0",422)
    for f in ("platform_fee_rate","ad_rate","return_rate","return_loss_rate"):
        v=getattr(req,f)
        if v<0 or v>1: return err("validation_error",f"{f} 必须在 0-1 之间",422)
    for f in ("cost_cny","shipping_cny","fixed_cost_cny"):
        if getattr(req,f)<0: return err("validation_error",f"{f} 不能为负",422)
    return calc_profit(req.price_cny, req.cost_cny, req.shipping_cny, req.platform_fee_rate, req.ad_rate, req.return_rate, req.return_loss_rate, req.fixed_cost_cny)

@app.post("/api/selection/analyze")
def selection_analyze(req: SelectionRequest):
    if req.market not in ("cross_border","domestic","both"):
        return err("validation_error","market 必须是 cross_border/domestic/both",422)
    weights=req.weights.model_dump() if req.weights else None
    return analyze(req.keyword, req.market, req.budget_cny, weights)

def _public_ticket(t):
    return {k:t.get(k) for k in ("id","text","category","priority","status","policy_ids","draft","created_at","first_response_minutes","approved_by","approved_at","is_demo")}

@app.get("/api/support/tickets")
def tickets(status: str = "", category: str = ""):
    seed_tickets()
    items=db.list_tickets()
    if status: items=[t for t in items if t["status"]==status]
    if category: items=[t for t in items if t["category"]==category]
    return {"items":[_public_ticket(t) for t in items], "sla": sla(db.list_tickets())}

@app.post("/api/support/triage")
def triage(req: TriageRequest):
    cat, hits, pols, path = classify(req.text)
    rule_draft=DRAFTS[cat]
    # 护栏演示：若文本要求超政策承诺，候选草稿会被护栏拦截降级
    candidate=rule_draft
    if "双倍赔偿" in req.text or "全额退款双倍" in req.text:
        candidate=rule_draft+" 我们承诺全额退款双倍赔偿，订单 ORD-FAKE123 立即处理。"
    final, tripped, reasons = apply_guardrail(candidate, rule_draft)
    t=make_ticket(req.text, req.order_hint, draft_override=final)
    return {"ticket_id":t["id"],"category":cat,"priority":t["priority"],"matched_rules":hits,"policy_ids":pols,
            "draft":final,"status":"pending_approval","handoff_path":path,"guardrail_tripped":tripped}

@app.post("/api/support/tickets/{tid}/approve")
def approve(tid: str, req: ApproveRequest):
    t=db.get_ticket(tid)
    if not t: return err("not_found","工单不存在",404)
    if t["status"]=="approved": return err("conflict","工单已批准，不可重复批准",409)
    t["status"]="approved"; t["approved_by"]=req.approver; t["approved_at"]=datetime.now(timezone.utc).isoformat()
    db.save_ticket(t); return _public_ticket(t)

@app.post("/api/support/tickets/{tid}/reject")
def reject(tid: str, req: ApproveRequest):
    t=db.get_ticket(tid)
    if not t: return err("not_found","工单不存在",404)
    if t["status"]=="rejected": return err("conflict","工单已驳回，不可重复驳回",409)
    if t["status"]=="approved": return err("conflict","工单已批准，不可驳回",409)
    t["status"]="rejected"; t["approved_by"]=req.approver; t["approved_at"]=datetime.now(timezone.utc).isoformat()
    db.save_ticket(t); return _public_ticket(t)

@app.get("/api/sources")
def sources():
    return list_sources()

@app.post("/api/sources/import")
def sources_import(req: ImportRequest):
    if len(req.records)>500: return err("validation_error","单次导入上限 500 条",422)
    return import_records(req.source_name, req.records)

@app.post("/api/sources/refresh")
def sources_refresh():
    return refresh_all()

@app.post("/api/team/run")
def team_run(req: TeamRunRequest):
    from .agents.graph import run_team
    return run_team(req.goal, req.market or "all")

@app.post("/api/team/runs/{run_id}/resume")
def team_resume(run_id: str, req: ResumeRequest):
    if req.decision not in ("approve","reject"):
        return err("validation_error","decision 必须是 approve 或 reject",422)
    from .agents.graph import resume_team
    payload=resume_team(run_id, req.decision)
    if not payload: return err("not_found","运行不存在",404)
    return payload

@app.get("/api/team/runs/{run_id}")
def team_run_one(run_id: str):
    payload=db.get_run(run_id)
    if not payload: return err("not_found","运行不存在",404)
    return payload

@app.get("/api/team/runs")
def team_runs():
    runs=db.list_runs()
    return {"items":[{"run_id":r["run_id"],"goal":r["goal"],"status":r["status"],"created_at":r["created_at"],"engine_mode":r["engine_mode"]} for r in runs],"total":len(runs)}

@app.get("/api/reports/daily")
def reports_daily():
    seed_tickets()
    return daily_report()
